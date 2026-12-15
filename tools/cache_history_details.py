"""Archive dated supplementary detail fields alongside cache_history.py."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import historical_free_float
import intraday
import intraday_sources
import intraday_timeline
import market_values
import provider
from query_cache import QueryCache
from registration import secucode
from tools.cache_history import events, fingerprints, journal, read_connection, snapshot


def valuations(path, day, stocks):
    """Fetch whole validated batches and retain the app's exact cache keys."""
    import requests
    cache = QueryCache(path)
    expected = {secucode(row['code']): row for row in stocks}
    missing = [key for key in expected if cache.get(f'valuation:{key[:6]}:{day}', 'eastmoney-close-v1') is None]
    folder = path.parent / 'intraday_raw'
    folder.mkdir(exist_ok=True)
    for offset in range(0, len(missing), 100):
        batch = missing[offset:offset+100]
        securities = ','.join('"'+code+'"' for code in batch)
        response = requests.get(market_values.VALUATION_URL, params={
            'reportName': 'RPT_VALUEANALYSIS_DET', 'source': 'WEB', 'client': 'WEB', 'pageSize': 500,
            'columns': 'SECUCODE,TRADE_DATE,CLOSE_PRICE,TOTAL_MARKET_CAP,NOTLIMITED_MARKETCAP_A,FREE_SHARES_A',
            'filter': f'(SECUCODE in ({securities}))(TRADE_DATE=\'{day}\')',
        }, headers=market_values.HEADERS, timeout=(4, 12))
        response.raise_for_status()
        payload = response.json()
        result = payload.get('result') or {}
        rows = result.get('data') or []
        if not payload.get('success') or result.get('pages') != 1 or result.get('count') != len(rows):
            raise ValueError('历史估值分页或条数未通过核验')
        checked = {}
        for row in rows:
            code = row['SECUCODE']
            if code not in batch or code in checked or row['TRADE_DATE'][:10] != day:
                raise ValueError('历史估值代码或日期不符')
            price, total, circulating = (market_values.positive_number(row.get(field))
                                         for field in ('CLOSE_PRICE', 'TOTAL_MARKET_CAP', 'NOTLIMITED_MARKETCAP_A'))
            if not price or abs(price-expected[code]['close']) > .011:
                continue
            if total and circulating:
                checked[code] = [price, total, circulating, None]
        digest = hashlib.sha256(response.content).hexdigest()[:16]
        (folder / f'valuations_{day}_{offset}_{digest}.json').write_bytes(response.content)
        for code, values in checked.items():
            cache.put(f'valuation:{code[:6]}:{day}', 'eastmoney-close-v1', json.dumps(values).encode(), retain=True)
        time.sleep(.3)
    saved = sum(cache.get(f'valuation:{code[:6]}:{day}', 'eastmoney-close-v1') is not None for code in expected)
    return {'saved': saved, 'total': len(expected)}


def broken_details(path, day):
    pool = intraday.broken_pool_view(path, day)
    cached = not pool['needs_collection']
    if not cached:
        intraday_sources.fetch_broken_pool(path, day)
        pool = intraday.broken_pool_view(path, day)
    if not pool['rows'] or pool.get('provisional'):
        raise ValueError('未取得收盘炸板池')
    rows = pool['rows']
    added = 0
    if pool['source'] == intraday_sources.THS_BROKEN_SOURCE:
        original = json.dumps(rows, ensure_ascii=False, allow_nan=False)
        for row in rows:
            if row.get('broken_time'):
                continue
            try:
                clock = intraday_sources.last_broken_minute(row)
            except (OSError, ValueError):
                continue
            if clock:
                row.update(broken_time=clock, broken_time_source='通达信历史成交（最后一次由涨停价转为较低成交价的分钟）')
                added += 1
        if added:
            with closing(intraday.connect(intraday.store_path(path))) as conn, conn:
                updated = conn.execute('UPDATE broken_pools SET stocks_json=? WHERE date=? AND source=? AND stocks_json=?',
                                       (json.dumps(rows, ensure_ascii=False, allow_nan=False), day, pool['source'], original))
                if updated.rowcount != 1:
                    raise ValueError('炸板池已变化，保留新数据，请重新核验')
    return {'cached': cached, 'source': pool['source'], 'total': len(rows), 'added': added,
            'missing_times': sum(not row.get('broken_time') for row in rows)}


def supplementary(path, start, end, phases):
    directory = path.parent / 'history-cache' / f'{start}_{end}'
    directory.mkdir(parents=True, exist_ok=True)
    snapshot(path, directory / 'before')
    before = fingerprints(path)
    grouped = {}
    for event in events(path, start, end):
        grouped.setdefault(event['date'], []).append(event)
    with closing(journal(directory)) as progress:
        for phase in phases:
            counts = Counter()
            for index, (day, stocks) in enumerate(grouped.items(), 1):
                prior = progress.execute('SELECT status FROM jobs WHERE phase=? AND date=? AND code=?',
                                         (phase, day, '')).fetchone()
                if phase != 'broken' and prior and prior[0] == 'ok':
                    counts['cached'] += 1
                    continue
                status = 'ok'
                try:
                    if phase == 'clocks':
                        result = intraday_timeline.collect_seal_times(path, day, details=True)
                    elif phase == 'broken':
                        result = broken_details(path, day)
                        if result['missing_times']:
                            status = 'partial'
                    elif phase == 'valuation':
                        result = valuations(path, day, stocks)
                        if result['saved'] < result['total']:
                            status = 'partial'
                    else:
                        result = market_values.collect_free_float_shares(path, day)
                        actual = market_values.cached_free_float_shares(path, day)
                        result['saved'] = len(set(actual['stocks']) & {row['code'] for row in stocks})
                        result['total'] = len(stocks)
                        if result['saved'] < result['total']:
                            status = 'partial'
                    message = json.dumps(result, ensure_ascii=False)
                except Exception as exc:
                    status, message = 'error', f'{type(exc).__name__}: {exc}'[:500]
                counts[status] += 1
                with progress:
                    progress.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?,?)',
                                     (phase, day, '', status, message, db.now_iso()))
                if index % 10 == 0 or index == len(grouped):
                    print(json.dumps({'phase': phase, 'done': index, 'total': len(grouped),
                                      'counts': counts, 'date': day, 'last': message}, ensure_ascii=False), flush=True)
                time.sleep(.3)
    print(json.dumps({'finished': True, 'personal_unchanged': before == fingerprints(path)}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--phases', nargs='+', choices=['clocks', 'broken', 'valuation', 'float'],
                        default=['clocks', 'broken', 'valuation', 'float'])
    args = parser.parse_args()
    intraday.validate_day(args.start)
    intraday.validate_day(args.end)
    if args.start > args.end or args.end > db.now_iso()[:10] or not args.db.is_file():
        parser.error('日期范围或现有档案路径无效')
    supplementary(args.db.resolve(), args.start, args.end, args.phases)


if __name__ == '__main__':
    main()
