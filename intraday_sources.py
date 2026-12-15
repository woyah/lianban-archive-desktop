"""Explicit local collection for the complete main-board picker and auctions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import threading
import re
import sqlite3

import database as db
import intraday
import tdx_minutes

AUCTION_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_Bill.GetBillList"
BROKEN_POOL_SOURCE = "选股宝公开破板池（全市场）"
THS_BROKEN_SOURCE = "同花顺公开炸板池（沪深，含 ST）"
THS_BROKEN_URL = "https://data.10jqka.com.cn/dataapi/limit_up/open_limit_pool"
_lock = threading.Lock()
_stock_locks = {}
_workers = threading.BoundedSemaphore(4)


def fetch_json(url, params, raw_dir, label, *, timeout=(4, 10), attempts=2):
    import requests
    referer = "https://vip.stock.finance.sina.com.cn/" if "sina" in url else "https://quote.eastmoney.com/"
    if url == THS_BROKEN_URL:
        referer = "https://data.10jqka.com.cn/limit_up/"
    for attempt in range(attempts):
        try:
            response = requests.get(url, params=params, timeout=timeout, headers={
                "User-Agent": "Mozilla/5.0", "Referer": referer})
            response.raise_for_status()
            break
        except requests.RequestException:
            if attempt + 1 >= attempts:
                raise
    payload = response.json()
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(response.content).hexdigest()[:12]
    path = raw_dir / f"{label}_{datetime.now(db.TZ):%Y%m%dT%H%M%S%f}_{digest}.json"
    path.write_bytes(response.content)
    return payload, str(path)


def save_catalog(archive_path, records, total, source="主板目录"):
    if len(records) != total or len({r["code"] for r in records}) != total:
        raise ValueError("主板目录分页缺失或重复，保留原目录")
    if any(not intraday.is_mainboard(r["code"]) or not r["name"].strip() for r in records):
        raise ValueError("主板目录包含非主板股票或无效名称")
    stamp = db.now_iso()
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        conn.execute("CREATE TEMP TABLE incoming_codes (code TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO incoming_codes VALUES (?)", [(r["code"],) for r in records])
        conn.executemany("INSERT INTO universe VALUES (?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET name=excluded.name,market=excluded.market,source=excluded.source,fetched_at=excluded.fetched_at",
                         [(r["code"], r["name"], db.market_for(r["code"]), source, stamp) for r in records])
        # This removes stale database rows only, never files or historical sessions.
        conn.execute("DELETE FROM universe WHERE code NOT IN (SELECT code FROM incoming_codes)")
        conn.execute("INSERT OR REPLACE INTO universe_meta VALUES ('snapshot',?)", (json.dumps({"total": total, "fetched_at": stamp}),))
    with closing(db.connect(archive_path)) as conn, conn:
        conn.executemany("INSERT OR IGNORE INTO stocks VALUES (?,?,?,?)", [(r["code"], r["name"], db.market_for(r["code"]), stamp[:10]) for r in records])
    return {"total": total, "fetched_at": stamp}


def sync_catalog(archive_path):
    """Query every legal 00/60 code slot; keep only provider-identified A shares.

    A bounded quote request avoids incomplete directory pagination. Every batch
    is retained so the exact requested ranges and returned symbols are auditable.
    """
    import requests
    raw = Path(archive_path).resolve().parent / "intraday_raw"
    raw.mkdir(parents=True, exist_ok=True)
    symbols = [f"sz{n:06}" for n in range(10000)] + [f"sh{n:06}" for n in range(600000, 610000)]
    batches = [symbols[i:i + 500] for i in range(0, len(symbols), 500)]
    def batch(items):
        for attempt in range(2):
            try:
                response = requests.get("https://qt.gtimg.cn/q=" + ",".join(items), timeout=(4, 12))
                response.raise_for_status()
                response.encoding = "gbk"
                if not response.text.lstrip().startswith("v_"):
                    raise ValueError("主板行情目录响应不是证券报价")
                break
            except requests.RequestException:
                if attempt:
                    raise
        (raw / f"quote_catalog_{items[0]}_{datetime.now(db.TZ):%Y%m%dT%H%M%S}.txt").write_text(response.text, encoding="utf-8")
        result = []
        for symbol, body in re.findall(r'v_((?:sz|sh)\d{6})="([^"]*)"', response.text):
            cells = body.split("~")
            if symbol not in items or len(cells) < 31 or cells[2] != symbol[2:]:
                raise ValueError("行情目录代码与请求不一致")
            if "GP-A" in cells and not cells[1].endswith("退") and not cells[1].startswith("退市"):
                result.append({"code": cells[2], "name": cells[1]})
        return result
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = [row for group in pool.map(batch, batches) for row in group]
    if not 3000 <= len(records) <= 5000:
        raise ValueError("全号段行情目录数量异常，未覆盖本地目录")
    return save_catalog(archive_path, records, len(records), "腾讯沪深主板行情目录（00/60 全号段核验）")


def collect_broken_pool(archive_path, day, *, date_filters=None):
    """Fetch one selected day's failed-limit names, never every stock's minutes."""
    intraday.validate_day(day)
    with closing(sqlite3.connect(Path(archive_path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        if day not in intraday.trading_dates(conn, include_live=True):
            raise ValueError("该日期不在项目已知交易日历中")
    if intraday.broken_pool_view(archive_path, day)["needs_collection"]:
        fetch_broken_pool(archive_path, day)
    if date_filters is not None:
        return intraday.date_broken_view(archive_path, day, include_live=True, **date_filters)
    return intraday.overview(archive_path, day, include_live=True)


def _xgb_broken_rows(payload, day):
    import provider
    if not isinstance(payload, dict) or payload.get("code") != 20000 or not isinstance(payload.get("data"), list) or not payload["data"]:
        raise ValueError("来源暂未提供该日可核验的破板名单，保留已有缓存")
    records = {}
    for item in payload["data"]:
        symbol = str(item.get("symbol", ""))
        if not re.fullmatch(r"\d{6}\.(SS|SH|SZ|BJ)", symbol):
            raise ValueError("破板来源股票代码无效")
        code, name = symbol[:6], re.sub(r"\s+", "", str(item.get("stock_chi_name") or ""))
        first = provider._time_on_day(item["first_limit_up"], "first_limit_up", day) if item.get("first_limit_up") else None
        last = provider._time_on_day(item["last_limit_up"], "last_limit_up", day) if item.get("last_limit_up") else None
        broken = provider._time_on_day(item.get("last_break_limit_up"), "last_break_limit_up", day)
        if (not name or item.get("limit_up_days") != 0 or item.get("break_limit_up_times", 0) <= 0
                or any(clock and clock > broken for clock in (first, last))):
            raise ValueError("来源未证明该股票触板后未封住，保留已有缓存")
        close = intraday.number(item.get("price"), positive=True)
        change = provider._number(item.get("change_percent"), "change_percent") * 100
        if change <= -100:
            raise ValueError("破板股票涨跌幅无效")
        if code in records:
            raise ValueError("破板名单存在重复股票")
        records[code] = {"date": day, "code": code, "name": name, "market": db.market_for(code), "boards": 0,
                         "stock_type": "broken", "close": close, "pct_change": change,
                         "first_time": first, "broken_time": broken}
    return list(records.values())


def ths_broken_rows(payload, day):
    """Reject incomplete or cross-day lists; a last seal is not a last break."""
    import provider
    from public_market import a_share_symbol
    data = payload.get('data') if isinstance(payload, dict) and payload.get('status_code') == 0 else None
    if not isinstance(data, dict) or not isinstance(data.get('page'), dict):
        raise ValueError('同花顺未提供该日可核验的炸板池')
    page, items = data['page'], data.get('info')
    if (not isinstance(items, list) or not items or page.get('page') != 1
            or page.get('count') != 1 or page.get('total') != len(items)):
        raise ValueError('同花顺炸板池为空或分页不完整')
    records = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('同花顺炸板池记录无效')
        code, name = item.get('code'), item.get('name')
        if (not isinstance(code, str) or not a_share_symbol(code) or db.market_for(code) == '北交所'
                or code in records or not isinstance(name, str) or not name.strip()):
            raise ValueError('同花顺炸板池代码或简称无效、重复')
        # Some historical records lack change_tag but report a positive open count.
        if item.get('change_tag') not in ('LIMIT_FAILED', None) or item.get('is_again_limit') not in (0, None):
            raise ValueError('同花顺未确认该股票开板未封')
        if item.get('change_tag') is None:
            provider._positive_integer(item.get('open_num'), 'open_num')
        first = provider._time_on_day(item.get('first_limit_up_time'), 'first_limit_up_time', day)
        last = provider._time_on_day(item.get('last_limit_up_time'), 'last_limit_up_time', day)
        broken = provider._time_on_day(item['last_open_time'], 'last_open_time', day) if item.get('last_open_time') else None
        close = provider._number(item.get('latest'), 'latest')
        change = provider._number(item.get('change_rate'), 'change_rate')
        if (not '09:25:00' <= first <= last <= (broken or '15:00:00') <= '15:00:00'
                or close <= 0 or change <= -100):
            raise ValueError('同花顺炸板时间或价格无效')
        records[code] = dict(date=day, code=code, name=''.join(name.split()), market=db.market_for(code), boards=0,
                             stock_type='broken', close=close, pct_change=change, first_time=first,
                             last_time=last, broken_time=broken)
    return list(records.values())


def fetch_ths_broken(archive_path, day):
    raw_dir = intraday.store_path(archive_path).parent / 'intraday_raw'
    params = dict(page=1, limit=200, date=day.replace('-', ''), order_field='first_limit_up_time', order_type=0,
                  filter='HS,GEM2STAR,ST', field='code,name,market_id,latest,change_rate,first_limit_up_time,'
                  'last_limit_up_time,open_num,last_open_time,change_tag,is_again_limit')
    payload, raw_path = fetch_json(THS_BROKEN_URL, params, raw_dir, f'ths_broken_{day}', timeout=(3, 6), attempts=1)
    rows = ths_broken_rows(payload, day)
    with closing(sqlite3.connect(Path(archive_path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        sealed = {r[0] for r in conn.execute('SELECT code FROM events WHERE date=?', (day,))}
    if any(row['code'] in sealed for row in rows):
        raise ValueError('同花顺炸板池与当日收盘涨停档案冲突')
    return rows, raw_path


def last_broken_minute(row):
    """Optional batch backfill step. Never fetch per-stock trades on a date-page request."""
    from auction_one_price import upper_limit_price
    from public_market import a_share_symbol
    previous = intraday.previous_close(row)
    upper = upper_limit_price(row, previous)
    if upper is None:
        return None
    limit = int(upper * 100)
    pages = []
    tdx_minutes.auction_history(a_share_symbol(row['code']), row['date'], previous, trade_pages=pages)
    before = broken = None
    for page in reversed(pages):
        for clock, price in page:
            if price > limit:
                raise ValueError('成交价高于当日涨停价')
            if before == limit and price < limit:
                broken = f'{clock // 60:02}:{clock % 60:02}'
            before = price
    if before != round(row['close'] * 100):
        raise ValueError('通达信末笔成交与炸板池收盘价不符')
    return broken if broken and broken >= row['last_time'][:5] else None


def save_broken_pool(conn, day, rows, source, raw_path, *, missing_only=False):
    values = (day, json.dumps(rows, ensure_ascii=False, allow_nan=False), source, db.now_iso(), raw_path)
    sql = 'INSERT INTO broken_pools(date,stocks_json,source,fetched_at,raw_path) VALUES (?,?,?,?,?)'
    if not missing_only:
        sql += (' ON CONFLICT(date) DO UPDATE SET stocks_json=excluded.stocks_json,source=excluded.source,'
                'fetched_at=excluded.fetched_at,raw_path=excluded.raw_path')
        if source == THS_BROKEN_SOURCE:
            # A narrower fallback must not displace a close or its verified break minutes.
            sql += " WHERE broken_pools.fetched_at < excluded.date || 'T15:00' OR broken_pools.stocks_json='[]'"
    conn.execute(sql, values)


def fetch_broken_pool(archive_path, day):
    """A failed full-market request can fall back to a separately labelled Shanghai/Shenzhen pool."""
    import provider
    intraday.validate_day(day)
    raw_dir = intraday.store_path(archive_path).parent / 'intraday_raw'
    try:
        payload, raw_path = fetch_json(provider.POOL_URL, {'pool_name': 'limit_up_broken', 'date': day}, raw_dir,
                                       f'broken_{day}', timeout=(3, 6), attempts=1)
        rows = _xgb_broken_rows(payload, day)
        source = BROKEN_POOL_SOURCE
    except (OSError, ValueError, provider.ProviderError, KeyError, TypeError, AttributeError):
        try:
            rows, raw_path = fetch_ths_broken(archive_path, day)
        except (OSError, ValueError, provider.ProviderError) as exc:
            raise ValueError(f'{day} 选股宝与同花顺均未取得可核验的炸板名单，保留已有缓存。') from exc
        source = THS_BROKEN_SOURCE
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        save_broken_pool(conn, day, rows, source, raw_path)


def tencent_reference(payload, symbol, day):
    data = payload["data"][symbol]
    quote = data.get("qt", {}).get(symbol, [])
    if len(quote) > 30 and str(quote[30]).startswith(day.replace("-", "")):
        return intraday.number(quote[4], positive=True), "腾讯当日昨收字段"
    previous = sorted((r for r in data.get("data", []) if r.get("date", "") < day.replace("-", "")), key=lambda r: r["date"])
    for session in reversed(previous):
        closing = [r.split() for r in session.get("data", []) if r.split()[0] == "1500"]
        if closing:
            return intraday.number(closing[-1][1], positive=True), "前交易日分时收盘参考（未校正除权）"
    raise ValueError("来源未提供可核对的当日昨收或前交易日收盘参考")


def normalize_auction(payload, symbol, points):
    if not isinstance(payload, list):
        raise ValueError("竞价来源返回无效")
    rows = [r for r in payload if r.get("symbol") == symbol and r.get("ticktime") == "09:25:00"]
    if not rows:
        return []
    if len(rows) != 1:
        raise ValueError("竞价撮合记录重复")
    row = rows[0]
    price, volume = intraday.number(row["price"], positive=True), intraday.number(row["volume"])
    opening = next((p for p in points if p["time"] == "09:30"), None)
    if opening and (abs(price - opening["price"]) > 0.011 or volume > opening["volume"]):
        raise ValueError("竞价撮合价量与所选日期分时开盘记录不一致")
    return [{"time": "09:25", "price": price, "volume": volume, "amount": round(price * volume, 2)}]


def collect_historical_minutes(archive_path, day, code, detail):
    symbol = ("sh" if code.startswith("6") else "bj" if code.startswith(("4", "8", "92")) else "sz") + code
    data = tdx_minutes.stock_history(symbol, day)
    event = {**detail["stock"], "minute_sampling": "end", "previous_close": data["previous_close"],
             "reference_basis": "通达信提供的所选日昨收"}
    if event.get("close") and event.get("pct_change") is not None and abs(intraday.previous_close(detail["stock"]) - data["previous_close"]) > .021:
        raise ValueError("历史分时昨收与所选日档案不符")
    intraday.validate_points(data["points"], event)
    directory = Path(archive_path).resolve().parent / "intraday_raw"
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data["raw"]).hexdigest()[:16]
    raw_path = directory / f"tdx_minutes_{day}_{code}_{digest}.bin"
    raw_path.write_bytes(data["raw"])
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn:
        intraday.save_session(conn, event, data["points"], "通达信历史分时（分钟末）", raw_path)


def collect_requested(archive_path, day, code, *, force=False):
    detail = intraday.stock_view(archive_path, day, code, include_live=True)  # validates date, code and membership
    key = (str(Path(archive_path).resolve()), code)
    with _lock:
        stock_lock = _stock_locks.setdefault(key, threading.Lock())
    with stock_lock, _workers:
        detail = intraday.stock_view(archive_path, day, code, include_live=True)
        raw_dir = Path(archive_path).resolve().parent / "intraday_raw"
        symbol = ("sh" if code.startswith("6") else "sz") + code
        historical_partial = detail["status"] != "ok" and day < db.now_iso()[:10]
        if (not detail["points"] or detail["needs_refresh"] or historical_partial
                or force and detail["status"] != "ok"):
            try:
                payload, raw_path = fetch_json(intraday.TENCENT_URL, {"code": symbol}, raw_dir, f"mainboard_{code}")
                event = dict(detail["stock"])
                points = intraday.normalize_tencent(payload, event)
                if not event.get("close"):
                    event["previous_close"], event["reference_basis"] = tencent_reference(payload, symbol, day)
                with closing(intraday.connect(intraday.store_path(archive_path))) as conn:
                    intraday.save_session(conn, event, points, "腾讯财经分时", raw_path)
                if day < db.now_iso()[:10] and intraday.validate_points(points, event)[0] != "ok":
                    collect_historical_minutes(archive_path, day, code, intraday.stock_view(archive_path, day, code))
            except Exception as exc:
                try:
                    if day >= datetime.now(db.TZ).date().isoformat():
                        raise ValueError("当日仍由实时分时来源更新")
                    collect_historical_minutes(archive_path, day, code, detail)
                except (OSError, ValueError) as historical_error:
                    with closing(intraday.connect(intraday.store_path(archive_path))) as conn:
                        intraday.save_error(conn, day, code, f"近期分时：{str(exc)[:120]}；历史分时：{str(historical_error)[:160]}")
            detail = intraday.stock_view(archive_path, day, code, include_live=True)
        if day == db.now_iso()[:10] and detail["points"] and (force or detail["auction"]["status"] == "unchecked"):
            source, raw_path, points = "新浪财经 09:25 撮合记录", "", []
            try:
                payload, raw_path = fetch_json(AUCTION_URL, {"symbol": symbol, "num": 60, "page": 1, "sort": "ticktime", "asc": 1, "volume": 0, "amount": 0, "type": 0, "day": day}, raw_dir, f"auction_{day}_{code}")
                points = normalize_auction(payload, symbol, detail["points"])
                note = "仅含 09:25 实际撮合价量；09:15—09:24 虚拟匹配走势未取得。竞价量从 09:30 累计首柱扣除，避免重复。" if points else "来源未返回该日 09:25 撮合记录；未用 09:30 数据代替。"
            except Exception as exc:
                note = f"竞价暂不可用：{type(exc).__name__}；未用 09:30 数据代替。"
            with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
                previous = conn.execute("SELECT status FROM auctions WHERE date=? AND code=?", (day, code)).fetchone()
                if points or not previous or previous[0] != "match_only":
                    conn.execute("INSERT OR REPLACE INTO auctions VALUES (?,?,?,?,?,?,?,?)", (day, code, "match_only" if points else "unavailable", json.dumps(points, ensure_ascii=False, allow_nan=False), note, source, db.now_iso(), raw_path))
        import auction_history
        auction_history.collect(archive_path, day, code, force=force)
        return intraday.stock_view(archive_path, day, code, include_live=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="同步完整沪深主板目录，或采集指定个股分时及 09:25 竞价撮合记录")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--date")
    parser.add_argument("--codes", nargs="+")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    path = args.db or db.local_db_path()
    if args.catalog:
        print(json.dumps(sync_catalog(path), ensure_ascii=False), flush=True)
    if args.date and args.codes:
        for code in args.codes:
            detail = collect_requested(path, args.date, code, force=args.force)
            print(json.dumps({"code": code, "status": detail["status"], "points": len(detail["points"]), "auction": detail["auction"]["status"]}, ensure_ascii=False), flush=True)
