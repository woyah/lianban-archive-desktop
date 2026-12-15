"""Validated 09:25 limit-price matches and their dated cache view."""
from __future__ import annotations

from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path
import re
import sqlite3

import database as db
import intraday

START_DATE = "2025-12-01"
SOURCE = "通达信历史 09:25 正式撮合"


def _decimal(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() and result > 0 else None


def limit_rate(stock):
    """Return a known upper-limit fraction; unknown listing sessions stay unknown."""
    if stock.get("no_limit") is True or stock.get("limit_rate") is None and "limit_rate" in stock:
        return None
    code, day = str(stock.get("code", "")), str(stock.get("date", ""))
    if len(code) != 6 or not code.isdigit():
        return None
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    if code.startswith(("4", "8", "92")):
        return Decimal("0.30")
    if code.startswith(("300", "301", "688", "689")):
        return Decimal("0.20")
    name = "".join(str(stock.get("name", "")).upper().split())
    is_risk = name.startswith(("ST", "*ST"))
    if is_risk and day < "2026-07-06":
        return Decimal("0.05")
    return Decimal("0.10")


def upper_limit_price(stock, previous_close):
    previous = _decimal(previous_close)
    rate = limit_rate(stock)
    if previous is None or rate is None:
        return None
    # A-share ordinary stock prices are quoted to the fen.
    return (previous * (Decimal(1) + rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def is_auction_one_price(stock, previous_close, match_price):
    """Classify a dated actual match; return None when the limit cannot be established."""
    upper = upper_limit_price(stock, previous_close)
    matched = _decimal(match_price)
    if upper is None or matched is None:
        return None
    return matched == upper


def classify_match(day, stock, previous_close, match_price):
    """Classify a match only for valid dates in the supported history window."""
    try:
        intraday.validate_day(day)
    except (TypeError, ValueError):
        return None
    if day < START_DATE or not isinstance(stock, dict):
        return None
    stock_day = stock.get("date")
    if stock_day is not None and stock_day != day:
        return None
    return is_auction_one_price({**stock, "date": day}, previous_close, match_price)


def _validate_supported_day(day):
    intraday.validate_day(day)
    if day < START_DATE:
        raise ValueError(f"竞价一字板数据仅支持 {START_DATE} 起的日期")


def merge_candidates(limit_up_rows, broken_rows):
    """Merge closing limit-ups and verified broken-pool rows without losing break data."""
    merged = {}
    for source_rows, is_broken in ((limit_up_rows, False), (broken_rows, True)):
        for raw in source_rows or []:
            row = dict(raw)
            day, code = row.get("date"), row.get("code")
            if not isinstance(day, str) or not isinstance(code, str):
                continue
            key = (day, code)
            existing = merged.get(key, {"date": day, "code": code, "boards": 0, "broken_time": None})
            if not is_broken:
                existing.update(row)
            else:
                existing["broken_time"] = row.get("broken_time") or existing.get("broken_time")
                existing["name"] = existing.get("name") or row.get("name")
                existing["boards"] = max(existing.get("boards") or 0, row.get("boards") or 0)
            merged[key] = existing
    return sorted(merged.values(), key=lambda row: (row["date"], row["code"]))


def save_check(conn, day, code, status, match_price, match_volume, note, checked_at):
    _validate_supported_day(day)
    if not isinstance(code, str) or len(code) != 6 or not code.isdigit():
        raise ValueError("竞价核验股票代码无效")
    if status not in ("confirmed_one_price", "confirmed_not_one_price", "missing"):
        raise ValueError("竞价核验状态无效")
    if status != "missing":
        price = _decimal(match_price)
        if price is None or isinstance(match_volume, bool) or not isinstance(match_volume, int) or match_volume <= 0:
            raise ValueError("竞价核验撮合价量无效")
        match_price = float(price)
    else:
        match_price = match_volume = None
    conn.execute(
        "INSERT INTO auction_one_price_checks VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(date,code) DO UPDATE SET status=excluded.status,match_price=excluded.match_price,"
        "match_volume=excluded.match_volume,note=excluded.note,source=excluded.source,checked_at=excluded.checked_at "
        "WHERE auction_one_price_checks.status='missing' AND excluded.status!='missing'",
        (day, code, status, match_price, match_volume, str(note or "")[:500], SOURCE, checked_at))


def save_day(conn, day, rows, coverage):
    _validate_supported_day(day)
    stamp = coverage.get("fetched_at")
    source = coverage.get("source") or SOURCE
    safe_rows = []
    for row in rows:
        code, name = row.get("code"), row.get("name")
        if row.get("date") != day or not isinstance(code, str) or len(code) != 6 or not code.isdigit() or not isinstance(name, str) or not name:
            raise ValueError("竞价一字板日期、代码或名称无效")
        price, volume = _decimal(row.get("match_price")), row.get("match_volume")
        if price is None or isinstance(volume, bool) or not isinstance(volume, int) or volume <= 0:
            raise ValueError("竞价一字板撮合价量无效")
        safe_rows.append((day, code, name, max(0, int(row.get("boards") or 0)), float(price), volume,
                          row.get("broken_time"), row.get("source") or source, stamp))
    status = coverage.get("status")
    if status not in ("complete", "partial", "pending", "missing"):
        raise ValueError("竞价一字板覆盖状态无效")
    checked = int(coverage.get("checked_count") or 0)
    missing = int(coverage.get("missing_count") or 0)
    candidate_count = int(coverage.get("candidate_count") or 0)
    if (min(checked, missing, candidate_count) < 0
            or checked > candidate_count or missing > candidate_count
            or checked + missing != candidate_count):
        raise ValueError("竞价一字板覆盖数量不一致")
    if status == "complete" and (checked != candidate_count or missing != 0):
        raise ValueError("覆盖不完整时不能标记 complete")
    conn.executemany(
        "INSERT INTO auction_one_price_days VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(date,code) DO UPDATE SET name=excluded.name,boards=excluded.boards,"
        "match_price=excluded.match_price,match_volume=excluded.match_volume,broken_time=excluded.broken_time,"
        "source=excluded.source,fetched_at=excluded.fetched_at "
        "WHERE auction_one_price_days.fetched_at<=excluded.fetched_at", safe_rows)
    conn.execute(
        "INSERT INTO auction_one_price_coverage VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(date) DO UPDATE SET status=excluded.status,candidate_count=excluded.candidate_count,"
        "checked_count=excluded.checked_count,accepted_count=excluded.accepted_count,missing_count=excluded.missing_count,"
        "source=excluded.source,note=excluded.note,fetched_at=excluded.fetched_at "
        "WHERE auction_one_price_coverage.fetched_at<=excluded.fetched_at",
        (day, status, candidate_count, checked, len(safe_rows), missing, source,
         str(coverage.get("note") or "")[:500], stamp))


def unmatched_snapshot(history, day, code):
    """Use the last opening snapshot in the final minute, priced in yuan per share."""
    if (not isinstance(history, dict) or history.get('date') != day or history.get('code') != code
            or history.get('opening_complete') is False or history.get('unmatched_available') is False
            or not isinstance(history.get('points'), list)):
        return None
    latest = None
    for point in history['points']:
        if not isinstance(point, dict):
            continue
        clock = point.get('time')
        if not isinstance(clock, str) or not re.fullmatch(r'09:(?:24:[0-5][0-9]|25:00)', clock):
            continue
        # A separately retained formal trade does not replace the last quote.
        if (clock == '09:25:00' and point.get('kind') != 'indicative'
                and 'unmatched_volume' not in point and 'unmatched_side' not in point):
            continue
        if latest is None or clock >= latest['time']:
            latest = point
    if latest is None or latest.get('date', day) != day or latest.get('code', code) != code:
        return None
    price = _decimal(latest.get('price'))
    volume, side = latest.get('unmatched_volume'), latest.get('unmatched_side')
    if (price is None or price > 1_000_000 or type(volume) not in (int, float)
            or not 0 <= volume <= 10**13 or int(volume) != volume
            or side not in ('buy', 'sell', 'none') or (side == 'none') != (volume == 0)):
        return None
    amount = (price * int(volume)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return {'time': latest['time'], 'price': float(price), 'volume': int(volume), 'side': side, 'amount': float(amount)}


def _provinces(archive_path, rows):
    path = Path(archive_path).resolve()
    if not rows or not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='company_registrations'").fetchone():
            return {}
        codes = [row['code'] for row in rows]
        placeholders = ','.join('?' for _ in codes)
        return dict(conn.execute(f'SELECT code,province FROM company_registrations WHERE code IN ({placeholders})', codes))


def _snapshots(conn, tables, day):
    snapshots = {}
    for table in ('auction_history', 'auction_one_price_snapshots'):
        if table not in tables:
            continue
        for code, payload in conn.execute(
                f'SELECT code,payload_json FROM {table} JOIN auction_one_price_days USING(date,code) WHERE date=?', (day,)):
            if code in snapshots:
                continue
            try:
                snapshot = unmatched_snapshot(json.loads(payload), day, code)
            except (ValueError, TypeError, RecursionError):
                continue
            if snapshot:
                snapshots[code] = snapshot
    return snapshots


def collect_unmatched(archive_path, day, code):
    """Supplement a confirmed card without replacing imported history or formal trades."""
    import tdx_auction

    _validate_supported_day(day)
    if not isinstance(code, str) or not re.fullmatch('[0-9]{6}', code):
        raise ValueError('竞价股票代码无效')
    row = next((row for row in view_day(archive_path, day)['rows'] if row['code'] == code), None)
    if row is None:
        raise ValueError('该股票没有所选日的竞价一字记录')
    result = {'date': day, 'code': code, 'unmatched': row['unmatched']}
    if result['unmatched']:
        return result
    exchange = 'sh' if code.startswith('6') else 'bj' if code.startswith(('4', '8', '92')) else 'sz'
    evidence = tdx_auction.history(exchange + code, day)
    snapshot = unmatched_snapshot(evidence, day, code)
    if not snapshot:
        raise ValueError('未取得该股当天竞价最后一分钟的有效未匹配快照')
    # Store only the dated public quote. Full stock-chart history takes precedence.
    payload = {'date': day, 'code': code, 'points': [{'time': snapshot['time'], 'price': snapshot['price'],
               'unmatched_volume': snapshot['volume'], 'unmatched_side': snapshot['side'], 'kind': 'indicative'}]}
    with closing(sqlite3.connect(intraday.store_path(archive_path), timeout=10)) as conn, conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS auction_one_price_snapshots (
            date TEXT NOT NULL, code TEXT NOT NULL, payload_json TEXT NOT NULL,
            source TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(date,code))''')
        conn.execute('INSERT OR REPLACE INTO auction_one_price_snapshots VALUES (?,?,?,?,?)',
                     (day, code, json.dumps(payload), tdx_auction.SOURCE, db.now_iso()))
    return {**result, 'unmatched': snapshot}


def view_day(archive_path, day):
    intraday.validate_day(day)
    path = intraday.store_path(archive_path)
    missing = {"date": day, "rows": [], "status": "missing", "coverage": None,
               "available_through": None,
               "source": None, "note": "尚无已导入的竞价一字板覆盖记录。"}
    if not path.is_file():
        return missing
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"auction_one_price_days", "auction_one_price_coverage"}.issubset(tables):
            return missing
        coverage = conn.execute("SELECT * FROM auction_one_price_coverage WHERE date=?", (day,)).fetchone()
        available_through = conn.execute(
            "SELECT MAX(date) FROM auction_one_price_coverage").fetchone()[0]
        if coverage is None:
            return {**missing, "available_through": available_through}
        rows = [dict(row) for row in conn.execute(
            "SELECT date,code,name,boards,match_price,match_volume,broken_time,source "
            "FROM auction_one_price_days WHERE date=? ORDER BY boards DESC,code", (day,))]
        snapshots = _snapshots(conn, tables, day) if rows else {}
    provinces = _provinces(archive_path, rows)
    for row in rows:
        row.update(registered_province=provinces.get(row['code']), initials=db.stock_initials(row['name']),
                   unmatched=snapshots.get(row['code']))
    return {"date": day, "rows": rows, "status": coverage["status"],
            "available_through": available_through,
            "coverage": {key: coverage[key] for key in coverage.keys()},
            "source": coverage["source"], "note": coverage["note"]}
