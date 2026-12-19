"""Dated call-auction evidence; actual trades remain in the legacy auctions table."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3

import database as db
import tdx_minutes
import tdx_auction

QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
DETAIL_URL = "https://push2.eastmoney.com/api/qt/stock/details/get"
SOURCE = "东方财富公开竞价逐笔"


def _path(archive_path):
    return Path(archive_path).resolve().parent / "intraday.sqlite3"


def view(archive_path, day, code):
    missing = {"status": "unchecked", "points": [], "note": "尚未核查竞价过程", "needs_collection": True}
    path = _path(archive_path)
    if not path.is_file():
        return missing
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='auction_history'").fetchone():
            return missing
        row = conn.execute("SELECT payload_json,checked_at,error FROM auction_history WHERE date=? AND code=?", (day, code)).fetchone()
    if not row:
        return missing
    result = json.loads(row[0])
    now = datetime.fromisoformat(db.now_iso())
    age = (now - datetime.fromisoformat(row[1])).total_seconds()
    today = day == now.date().isoformat()
    result["needs_collection"] = result["status"] != "full_fields" and (today and age >= 60 or bool(row[2]) and age >= 600)
    if result.get("precision") == "indicative_ticks" and result.get("opening_complete") is False and age >= 60:
        result["needs_collection"] = True
    if result.get("precision") == "indicative_ticks" and row[2] and age >= 600:
        result["needs_collection"] = True
    if day < db.now_iso()[:10] and result["status"] != "full_fields" and not result.get("historical_series_checked"):
        result["needs_collection"] = True
    if day < now.date().isoformat() and result.get("precision") == "indicative_ticks" and not result.get("historical_match_checked"):
        result["needs_collection"] = True
    if row[2]:
        result["refresh_error"] = row[2]
    return result


def _save(archive_path, day, code, data, raw_path="", error=""):
    import intraday
    with closing(intraday.connect(_path(archive_path))) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS auction_history (
            date TEXT NOT NULL,code TEXT NOT NULL,payload_json TEXT NOT NULL,
            checked_at TEXT NOT NULL,raw_path TEXT NOT NULL,error TEXT NOT NULL,
            PRIMARY KEY(date,code))""")
        conn.execute("INSERT OR REPLACE INTO auction_history VALUES (?,?,?,?,?,?)",
                     (day, code, json.dumps(data, ensure_ascii=False, allow_nan=False), db.now_iso(), raw_path, error))


def _identity(day, code):
    import intraday
    intraday.validate_day(day)
    if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
        raise ValueError("竞价股票代码应为六位数字")


def _quote(quote, day, code):
    data = quote.get("data") if isinstance(quote, dict) and quote.get("rc") == 0 else None
    if not data or data.get("f57") != code:
        raise ValueError("竞价日期核验行情代码不符")
    stamp = datetime.fromtimestamp(float(data["f86"]), db.TZ)
    if stamp.date().isoformat() != day:
        raise ValueError("公开逐笔只提供最新交易日，不能替代所选历史日")
    return data


def normalize_eastmoney(quote, payload, day, code):
    import intraday
    _identity(day, code)
    anchor = _quote(quote, day, code)
    data = payload.get("data") if isinstance(payload, dict) and payload.get("rc") == 0 else None
    if not data or data.get("code") != code or data.get("market") != (1 if code.startswith("6") else 0):
        raise ValueError("竞价逐笔股票代码或市场不符")
    previous_close = intraday.number(data["prePrice"], positive=True)
    if abs(previous_close - intraday.number(anchor["f60"], positive=True) / 10 ** int(anchor["f59"])) > .011:
        raise ValueError("竞价逐笔与日期核验行情昨收不符")
    records = data.get("details")
    if not isinstance(records, list):
        raise ValueError("竞价逐笔列表无效")
    points, previous = [], ""
    for record in records:
        cells = record.split(",")
        if len(cells) < 5 or not re.fullmatch(r"[0-2]\d:[0-5]\d:[0-5]\d", cells[0]):
            raise ValueError("竞价逐笔格式无效")
        clock = cells[0]
        if clock > "09:25:00":
            continue
        if clock < "09:15:00" or clock <= previous:
            raise ValueError("竞价逐笔时间重复、倒序或超出时段")
        if clock < "09:25:00" and cells[4] != "4":
            raise ValueError("来源未标记为虚拟竞价记录")
        previous = clock
        points.append({"time": clock, "price": intraday.number(cells[1], positive=True),
                       "matched_volume": intraday.number(cells[2]) * 100})
    if not points:
        raise ValueError("来源未返回该股票的竞价逐笔")
    return {"date": day, "code": code, "status": "matched_only", "source": SOURCE,
            "points": points, "previous_close": previous_close, "fetched_at": db.now_iso(),
            "unmatched_available": False, "precision": "source_ticks",
            "note": "按来源逐笔展示竞价价格与匹配量（手转股）；未匹配量未提供，不以零代替。仅最新交易日可联网补取，已缓存历史保留。"}


def fetch(url, params, archive_path, label):
    import requests
    response = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}, timeout=(4, 10))
    response.raise_for_status()
    payload = response.json()
    directory = Path(archive_path).resolve().parent / "intraday_raw"
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(response.content).hexdigest()[:12]
    path = directory / f"{label}_{datetime.now(db.TZ):%Y%m%dT%H%M%S%f}_{digest}.json"
    path.write_bytes(response.content)
    return payload, str(path)


def collect(archive_path, day, code, *, force=False):
    _identity(day, code)
    previous = view(archive_path, day, code)
    if previous["status"] == "full_fields" and previous.get("precision") != "indicative_ticks":
        return previous
    if not force and not previous["needs_collection"]:
        return previous
    if day < db.now_iso()[:10]:
        if not previous.get("historical_match_checked") or previous.get("refresh_error") or force:
            previous = collect_historical_match(archive_path, day, code, previous)
        if previous["status"] == "full_fields" and previous.get("opening_complete") is not False:
            return previous
        return collect_historical_series(archive_path, day, code, previous)
    if day == db.now_iso()[:10]:
        previous = collect_historical_series(archive_path, day, code, previous)
        if previous["status"] == "full_fields":
            return previous
    return collect_eastmoney(archive_path, day, code, previous)


def collect_eastmoney(archive_path, day, code, previous):
    """Latest-day fallback, still checked against the requested date and match."""
    raw_paths = []
    try:
        secid = f"{1 if code.startswith('6') else 0}.{code}"
        quote, path = fetch(QUOTE_URL, {"secid": secid, "fields": "f57,f59,f60,f86"}, archive_path, f"auction_date_{day}_{code}")
        raw_paths.append(path)
        # Reject historical requests before asking an endpoint with no date field.
        anchor = quote.get("data") or {}
        if anchor.get("f57") == code and anchor.get("f86") and datetime.fromtimestamp(float(anchor["f86"]), db.TZ).date().isoformat() != day:
            data = {"date": day, "code": code, "status": "unsupported_date", "source": SOURCE, "points": [],
                    "unmatched_available": False, "note": "公开逐笔接口只提供最新交易日；该历史日尚无竞价过程缓存，可导入该日完整竞价文件。"}
        else:
            _quote(quote, day, code)
            ticks, path = fetch(DETAIL_URL, {"secid": secid, "fields1": "f1,f2,f3,f4,f5",
                "fields2": "f51,f52,f53,f54,f55", "pos": -10000, "iscca": 1}, archive_path, f"auction_ticks_{day}_{code}")
            raw_paths.append(path)
            data = normalize_eastmoney(quote, ticks, day, code)
            # A snapshot at a new date must not be paired with an older day's ticks.
            match = next((point for point in data["points"] if point["time"] == "09:25:00"), None)
            import intraday
            actual = next(iter(intraday.auction_view(archive_path, day, code).get("points", [])), None)
            if match and actual and (abs(match["price"] - actual["price"]) > .011 or match["matched_volume"] != actual["volume"]):
                raise ValueError("竞价过程的最终撮合与已核验09:25记录不符")
        if previous.get("points") and not data["points"]:
            raise ValueError(data["note"])
        _retain_evidence(data, previous)
        _save(archive_path, day, code, data, json.dumps(raw_paths))
    except Exception as exc:
        error = "；".join(filter(None, [previous.get("refresh_error"),
            f"东方财富竞价过程获取失败：{type(exc).__name__}: {str(exc)[:160]}"]))[:500]
        data = {key: value for key, value in previous.items() if key not in ("needs_collection", "refresh_error")}
        if not data.get("points"):
            data.update(date=day, code=code, status="error", note="竞价过程未取得，可稍后重试。")
        _save(archive_path, day, code, data, json.dumps(raw_paths), error)
    return view(archive_path, day, code)


def _retain_evidence(data, previous):
    if previous.get("previous_close") and not data.get("previous_close"):
        data["previous_close"] = previous["previous_close"]
    if not previous.get("points"):
        return
    # Repeated live refreshes must not nest another full copy of the same source.
    if previous.get("source") != data["source"]:
        data["previous_evidence"] = {key: previous[key] for key in
            ("source", "precision", "points", "fetched_at", "previous_evidence") if key in previous}
    elif previous.get("previous_evidence"):
        data["previous_evidence"] = previous["previous_evidence"]
    incoming_times = {point["time"] for point in data["points"]}
    retained = [{**point, "source": point.get("source", previous.get("source", "已有竞价缓存"))}
                for point in previous["points"] if point["time"] not in incoming_times]
    data["points"] = sorted(data["points"] + retained, key=lambda point: point["time"])
    if retained:
        data["note"] += f"另保留已有来源的 {len(retained)} 个独有时刻，缺少字段留空。"


def collect_historical_series(archive_path, day, code, previous):
    """Read the dated endpoint for past or current sessions, keeping trades separate."""
    current = day == db.now_iso()[:10]
    data = {key: value for key, value in previous.items() if key not in ("needs_collection", "refresh_error")}
    raw_path = ""
    error = ""
    try:
        symbol = ("sh" if code.startswith("6") else "bj" if code.startswith(("4", "8", "92")) else "sz") + code
        evidence = tdx_auction.history(symbol, day)
        if evidence["date"] != day or evidence["code"] != code:
            raise ValueError("竞价过程日期或代码不符")
        directory = _path(archive_path).parent / "intraday_raw"
        directory.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(evidence["raw"]).hexdigest()[:16]
        raw_path = str(directory / f"tdx_auction_series_{day}_{code}_{digest}.bin")
        Path(raw_path).write_bytes(evidence["raw"])
        points = evidence["points"]
        data = {"date": day, "code": code, "status": "full_fields", "source": tdx_auction.SOURCE,
                "points": points, "historical_match_checked": bool(previous.get("historical_match_checked")), "unmatched_available": True,
                "precision": "indicative_ticks", "fetched_at": db.now_iso(),
                "opening_complete": not current or db.now_iso()[11:19] >= "09:25:00",
                "note": f"已取得 {points[0]['time']}—{points[-1]['time']} 的 {len(points)} 个竞价快照，含价格、虚拟匹配量及未匹配量；按来源实际时刻展示，缺少的时刻不补造。09:25 正式成交单独核验。"}
        _retain_evidence(data, previous)
        error = "" if current else previous.get("refresh_error", "")
    except (OSError, ValueError) as exc:
        error = "；".join(filter(None, [previous.get("refresh_error"), str(exc)]))[:500]
        if current and not data.get("points"):
            data.update(date=day, code=code, status="error", note="竞价过程未取得，可稍后重试。")
    data["historical_series_checked"] = True
    _save(archive_path, day, code, data, raw_path, error)
    return view(archive_path, day, code)


def collect_historical_match(archive_path, day, code, previous, *, reference_close=None):
    import intraday
    source = "通达信历史成交（09:25 撮合）"
    raw_path = ""
    try:
        sessions, _ = intraday._cached(archive_path, day=day, code=code, detail=True)
        session = sessions.get((day, code))
        if session:
            previous_close = session["previous_close"]
        elif reference_close is not None:
            # Auction-practice pairs the selected day with the previous
            # archived day's list. Its closing price is the dated reference
            # needed to validate the 09:25 trade when no minute session exists.
            previous_close = intraday.number(reference_close, positive=True)
        else:
            raise ValueError("请先取得该日分时以核验昨收")
        symbol = ("sh" if code.startswith("6") else "bj" if code.startswith(("4", "8", "92")) else "sz") + code
        evidence = tdx_minutes.auction_history(symbol, day, previous_close)
        matches = evidence["points"]
        if not matches:
            raise ValueError("所选日历史成交未包含 09:25 撮合记录")
        final = next((point for point in previous.get("points", []) if point["time"] == "09:25:00" and point.get("kind") != "indicative"), None)
        if final and len(previous["points"]) > 1:
            if abs(final["price"] - matches[0]["price"]) > .011 or abs(final["matched_volume"] - matches[0]["volume"]) > 100:
                raise ValueError("历史撮合价量与已有竞价过程不一致，保留已有记录")
        directory = _path(archive_path).parent / "intraday_raw"
        directory.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(evidence["raw"]).hexdigest()[:16]
        raw_path = str(directory / f"tdx_auction_{day}_{code}_{digest}.bin")
        Path(raw_path).write_bytes(evidence["raw"])
        note = "已取得所选日 09:25 实际撮合价量；09:15—09:24 虚拟竞价过程及未匹配委托量未提供。"
        data = {"date": day, "code": code, "status": "matched_only", "source": source,
                "points": [{"time": "09:25:00", "price": point["price"], "matched_volume": point["volume"]} for point in matches],
                "historical_match_checked": True, "unmatched_available": False, "precision": "minute_match",
                "fetched_at": db.now_iso(), "note": note}
        if previous.get("points") and len(previous["points"]) > 1:
            data = {key: value for key, value in previous.items() if key not in ("needs_collection", "refresh_error")}
            data["historical_match_checked"] = True
        with closing(intraday.connect(_path(archive_path))) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, "match_only", json.dumps(matches, allow_nan=False), note, source, db.now_iso(), raw_path))
        _save(archive_path, day, code, data, raw_path)
    except (OSError, ValueError) as exc:
        data = {key: value for key, value in previous.items() if key not in ("needs_collection", "refresh_error")}
        if not data.get("points"):
            data.update(date=day, code=code, status="unavailable", source=source, points=[],
                        unmatched_available=False, note="历史竞价暂未取得；09:15—09:24 虚拟竞价过程仍缺失。")
        data["historical_match_checked"] = True
        with closing(intraday.connect(_path(archive_path))) as conn, conn:
            conn.execute("INSERT OR IGNORE INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, "unavailable", "[]", str(exc)[:300], source, db.now_iso(), raw_path))
        _save(archive_path, day, code, data, raw_path, str(exc)[:300])
    return view(archive_path, day, code)


def import_data(archive_path, payload):
    """Import only explicitly identified quote evidence, never personal tables."""
    import intraday
    if not isinstance(payload, dict) or payload.get("schema") != 1 or payload.get("volume_unit") != "shares":
        raise ValueError("竞价文件须使用 schema=1、volume_unit=shares")
    day, code = payload.get("date"), payload.get("code")
    _identity(day, code)
    source = payload.get("source")
    records = payload.get("points")
    if not isinstance(source, str) or not source.strip() or not isinstance(records, list) or not 2 <= len(records) <= 10000:
        raise ValueError("竞价文件缺少来源或有效过程记录")
    points, previous = [], ""
    for row in records:
        clock = row.get("time", "")
        if not re.fullmatch(r"09:(?:1[5-9]|2[0-4]):[0-5]\d|09:25:00", clock) or clock <= previous:
            raise ValueError("导入竞价记录时间无效、重复或倒序")
        if row.get("date", day) != day or row.get("code", code) != code:
            raise ValueError("导入记录日期或代码不符")
        previous = clock
        side = row.get("unmatched_side")
        unmatched = intraday.number(row.get("unmatched_volume"))
        if side not in ("buy", "sell", "none") or (side == "none") != (unmatched == 0):
            raise ValueError("未匹配量的买卖方向无效")
        points.append({"time": clock, "price": intraday.number(row.get("price"), positive=True),
                       "matched_volume": intraday.number(row.get("matched_volume")), "unmatched_volume": unmatched, "unmatched_side": side})
    if points[0]["time"] >= "09:25:00":
        raise ValueError("文件只有撮合记录，没有竞价过程")
    data = {"date": day, "code": code, "status": "full_fields", "source": source.strip()[:200], "points": points,
            "unmatched_available": True, "precision": "imported_ticks", "fetched_at": db.now_iso(),
            "note": "已导入价格、匹配量、未匹配量与买卖方向；覆盖以文件中的实际时刻为准，未补造中间记录。"}
    _save(archive_path, day, code, data)
    return view(archive_path, day, code)
