"""Resumable, local-only archival of every recorded limit-up in a date range.

Use the same validated storage adapters as the app. No UI filters, credentials,
publication, retention limit, or personal-data writes are involved.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import auction_history
import database as db
import intraday
import intraday_sources
import tdx_minutes

PERSONAL_TABLES = (
    'stock_tag_overrides', 'stock_tag_exclusions', 'tag_aliases', 'tag_nodes',
    'deleted_tags', 'stock_default_tags', 'stock_notes', 'stock_note_entries',
    'stock_note_options', 'stock_blacklist',
)


def read_connection(path):
    conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def fingerprints(path):
    with closing(read_connection(path)) as conn:
        return {table: hashlib.sha256('\n'.join(sorted(
            json.dumps(tuple(row), ensure_ascii=False) for row in conn.execute('SELECT * FROM ' + table)
        )).encode()).hexdigest() for table in PERSONAL_TABLES}


def snapshot(path, directory):
    directory.mkdir(parents=True, exist_ok=True)
    files = [path, intraday.store_path(path), path.with_name(path.name + '.queries.sqlite3'),
             path.with_name(path.stem + '.seals.sqlite3')]
    for source in files:
        target = directory / source.name
        if source.is_file() and not target.exists() and not target.with_suffix('.sqlite3.gz').exists():
            with closing(read_connection(source)) as src, closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                if dst.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise ValueError('数据库快照校验失败：' + source.name)


def events(path, start, end):
    # Intentionally includes ST, GEM, STAR and Beijing records in the source pool.
    with closing(read_connection(path)) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT e.* FROM events e JOIN days d ON e.date=d.date "
            "WHERE e.date BETWEEN ? AND ? AND d.status='ok' ORDER BY e.date,e.code", (start, end))]


def auction_practice_pairs(path, start, end):
    """Map each query day to the preceding archived limit-up list; omit ST."""
    with closing(read_connection(path)) as conn:
        days = [row[0] for row in conn.execute(
            "SELECT date FROM days WHERE status='ok' AND date<=? ORDER BY date", (end,))]
        previous = {day: days[index - 1] for index, day in enumerate(days) if index}
        pairs = []
        for day in days:
            if day < start or day > end or day not in previous:
                continue
            list_day = previous[day]
            for row in conn.execute(
                "SELECT e.* FROM events e WHERE e.date=? ORDER BY e.code", (list_day,)):
                event = dict(row)
                if db.is_st_name(event['name']):
                    continue
                pairs.append({**event, 'date': day, 'list_date': list_day,
                              'reference_close': event.get('close')})
        return pairs


def cached_pairs(path, table, predicate='1'):
    with closing(intraday.connect(intraday.store_path(path))) as conn:
        if not conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone():
            return set()
        return {(r[0], r[1]) for r in conn.execute(f'SELECT date,code FROM {table} WHERE {predicate}')}


def process_ready(payload):
    # Complete user imports also remain untouched.
    return payload.get('status') == 'full_fields' and len(payload.get('points', [])) > 1


def process_pairs(path):
    with closing(intraday.connect(intraday.store_path(path))) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='auction_history'").fetchone():
            return set()
        return {(r[0], r[1]) for r in conn.execute('SELECT date,code,payload_json FROM auction_history')
                if process_ready(json.loads(r[2]))}


def collect_chart(path, event, phase):
    day, code = event['date'], event['code']
    try:
        if phase == 'minutes':
            intraday_sources.collect_historical_minutes(path, day, code, {'stock': event})
            with closing(read_connection(intraday.store_path(path))) as conn:
                row = conn.execute('SELECT status,note FROM sessions WHERE date=? AND code=?', (day, code)).fetchone()
                return row['status'], row['note']
        previous = auction_history.view(path, day, code)
        if phase == 'process':
            # Do not imply an actual trade has been checked just because process
            # snapshots exist. Keep the existing collector's pending-match signal.
            if not previous.get('historical_match_checked'):
                previous['refresh_error'] = '09:25 实际撮合待单独核验'
            data = auction_history.collect_historical_series(path, day, code, previous)
            return ('ok' if process_ready(data) else 'missing'), data.get('refresh_error', '')
        data = auction_history.collect_historical_match(
            path, day, code, previous,
            reference_close=event.get('reference_close'))
        actual = intraday.auction_view(path, day, code)
        if actual['status'] != 'match_only' and '请先取得该日分时' not in data.get('refresh_error', ''):
            # Public nodes occasionally return an invalid response on a reused
            # connection. Reconnect once; the adapter still validates every
            # page, price, date reference and final match before storing it.
            stream = getattr(tdx_minutes._worker, 'stream', None)
            if stream is not None:
                stream.close()
                tdx_minutes._worker.stream = None
            data = auction_history.collect_historical_match(
                path, day, code, data,
                reference_close=event.get('reference_close'))
            actual = intraday.auction_view(path, day, code)
        return ('ok' if actual['status'] == 'match_only' and actual.get('points') else 'missing'), data.get('refresh_error', '')
    except Exception as exc:
        message = f'{type(exc).__name__}: {exc}'[:500]
        if phase == 'minutes':
            with closing(intraday.connect(intraday.store_path(path))) as conn:
                intraday.save_error(conn, day, code, message)
        return 'error', message


def journal(directory):
    conn = sqlite3.connect(directory / 'progress.sqlite3', timeout=30)
    conn.execute('CREATE TABLE IF NOT EXISTS jobs (phase TEXT,date TEXT,code TEXT,status TEXT,'
                 'message TEXT,checked_at TEXT,PRIMARY KEY(phase,date,code))')
    conn.commit()
    return conn


def run_phase(path, rows, phase, directory, workers):
    existing = (cached_pairs(path, 'sessions', "status='ok'") if phase == 'minutes' else
                process_pairs(path) if phase == 'process' else
                cached_pairs(path, 'auctions', "status='match_only' AND points_json<>'[]'"))
    pending = [r for r in rows if (r['date'], r['code']) not in existing]
    print(json.dumps({'phase': phase, 'total': len(rows), 'cached': len(rows)-len(pending), 'pending': len(pending)}), flush=True)
    started, counts = time.monotonic(), Counter()
    with closing(journal(directory)) as progress, ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(collect_chart, path, row, phase): row for row in pending}
        for index, job in enumerate(as_completed(jobs), 1):
            row = jobs[job]
            status, message = job.result()
            counts[status] += 1
            with progress:
                progress.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?,?)',
                                 (phase, row['date'], row['code'], status, message, db.now_iso()))
            if index % 50 == 0 or index == len(jobs):
                print(json.dumps({'phase': phase, 'done': index, 'pending': len(jobs), 'counts': counts,
                                  'date': row['date'], 'seconds': round(time.monotonic()-started)}), flush=True)
    return dict(counts)


def report(path, rows, directory):
    with closing(read_connection(intraday.store_path(path))) as conn:
        minutes = {(r['date'], r['code']): dict(r) for r in conn.execute(
            'SELECT date,code,status,json_array_length(points_json) AS count FROM sessions')}
        process = {(r['date'], r['code']): dict(r) for r in conn.execute(
            "SELECT date,code,json_extract(payload_json,'$.status') AS status,"
            "json_array_length(payload_json,'$.points') AS count FROM auction_history")} if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='auction_history'").fetchone() else {}
        matches = {(r['date'], r['code']) for r in conn.execute(
            "SELECT date,code FROM auctions WHERE status='match_only' AND points_json<>'[]'")}
    totals, months, failures = Counter(), {}, []
    for row in rows:
        key = row['date'], row['code']
        minute, auction = minutes.get(key, {}), process.get(key, {})
        flags = {'records': 1, 'minutes_ok': int(minute.get('status') == 'ok'),
                 'process_ok': int(auction.get('status') == 'full_fields' and auction.get('count', 0) > 1),
                 'match_ok': int(key in matches),
                 'minute_points': minute.get('count', 0), 'auction_points': auction.get('count', 0)}
        totals.update(flags)
        months.setdefault(row['date'][:7], Counter()).update(flags)
        missing = [name for name in ('minutes', 'process', 'match') if not flags[name+'_ok']]
        if missing:
            failures.append({'date': row['date'], 'code': row['code'], 'name': row['name'], 'missing': ','.join(missing)})
    result = {'checked_at': db.now_iso(), 'archive': str(path), 'totals': totals, 'months': months,
              'missing_records': len(failures), 'days': len({r['date'] for r in rows})}
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory,
                                     prefix='coverage-', suffix='.tmp', delete=False) as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        temp = Path(stream.name)
    temp.replace(directory / 'coverage.json')
    with (directory / 'missing.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['date', 'code', 'name', 'missing'])
        writer.writeheader()
        writer.writerows(failures)
    return result


def report_auction_practice(path, rows, directory):
    """Report only the selected-day auction evidence used by practice cards."""
    with closing(read_connection(intraday.store_path(path))) as conn:
        process = {(r['date'], r['code']): dict(r) for r in conn.execute(
            "SELECT date,code,json_extract(payload_json,'$.status') AS status,"
            "json_array_length(payload_json,'$.points') AS count FROM auction_history")} if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='auction_history'").fetchone() else {}
        matches = {(r['date'], r['code']) for r in conn.execute(
            "SELECT date,code FROM auctions WHERE status='match_only' AND points_json<>'[]'")}
    totals, months, failures = Counter(), {}, []
    for row in rows:
        key = row['date'], row['code']
        auction = process.get(key, {})
        flags = {'records': 1,
                 'process_ok': int(auction.get('status') == 'full_fields' and auction.get('count', 0) > 1),
                 'match_ok': int(key in matches),
                 'auction_points': auction.get('count', 0)}
        totals.update(flags)
        months.setdefault(row['date'][:7], Counter()).update(flags)
        missing = [name for name in ('process', 'match') if not flags[name+'_ok']]
        if missing:
            failures.append({'date': row['date'], 'list_date': row['list_date'], 'code': row['code'],
                             'name': row['name'], 'missing': ','.join(missing)})
    result = {'checked_at': db.now_iso(), 'archive': str(path), 'scope': 'auction_practice_pairs',
              'totals': totals, 'months': months, 'missing_records': len(failures),
              'query_days': len({r['date'] for r in rows})}
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory,
                                     prefix='coverage-', suffix='.tmp', delete=False) as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        temp = Path(stream.name)
    temp.replace(directory / 'coverage.json')
    with (directory / 'missing.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['date', 'list_date', 'code', 'name', 'missing'])
        writer.writeheader()
        writer.writerows(failures)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--workers', type=int, default=4, choices=range(1, 9))
    parser.add_argument('--phases', nargs='+', choices=['minutes', 'process', 'match'], default=['minutes', 'process', 'match'])
    parser.add_argument('--limit', type=int)
    parser.add_argument('--code', help='只处理指定的六位股票代码，可与续跑范围组合使用')
    parser.add_argument('--report-only', action='store_true')
    parser.add_argument('--auction-practice-pairs', action='store_true',
                        help='使用 D-1 交易日涨停名单补取 D 日竞价，不处理分钟分时')
    args = parser.parse_args()
    path = args.db.resolve()
    intraday.validate_day(args.start)
    intraday.validate_day(args.end)
    if args.start > args.end or args.end > db.now_iso()[:10] or not path.is_file():
        parser.error('日期范围或现有档案路径无效')
    if args.limit is not None and args.limit < 1:
        parser.error('--limit 必须是正整数')
    if args.code is not None and not re.fullmatch(r'[0-9]{6}', args.code):
        parser.error('--code 必须是六位股票代码')
    directory_name = f'auction-practice_{args.start}_{args.end}' if args.auction_practice_pairs else f'{args.start}_{args.end}'
    directory = path.parent / 'history-cache' / directory_name
    directory.mkdir(parents=True, exist_ok=True)
    if args.auction_practice_pairs:
        if args.phases == ['minutes', 'process', 'match']:
            args.phases = ['process', 'match']
        elif 'minutes' in args.phases:
            parser.error('--auction-practice-pairs 不采集分钟数据，请只选择 process 和/或 match')
        rows = auction_practice_pairs(path, args.start, args.end)
    else:
        rows = events(path, args.start, args.end)
    if args.code:
        rows = [row for row in rows if row['code'] == args.code]
    if args.limit:
        rows = rows[:args.limit]
    before = fingerprints(path)
    if not args.report_only:
        snapshot(path, directory / 'before')
        for phase in args.phases:
            run_phase(path, rows, phase, directory, args.workers)
            (report_auction_practice if args.auction_practice_pairs else report)(path, rows, directory)
    result = (report_auction_practice if args.auction_practice_pairs else report)(path, rows, directory)
    result['personal_unchanged'] = before == fingerprints(path)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
