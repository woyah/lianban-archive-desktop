"""Date-checked, locally cached closing snapshots for three broad indices."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import math
import re

import database as db

INDICES = (("sh000001", "上证指数"), ("sz399001", "深证成指"), ("sz399006", "创业板指"))
SOURCE = "通达信历史指数分钟"


def _valid_day(day):
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except ValueError as exc:
        raise ValueError("日期格式应为 YYYY-MM-DD") from exc
    return day


def normalize_index(symbol, day, series):
    day = _valid_day(day)
    if symbol not in {code for code, _ in INDICES}:
        raise ValueError("指数代码不在支持范围")
    expected_code = symbol[2:]
    if str(getattr(series, "code", "")) != expected_code:
        raise ValueError("指数代码与请求不符")
    trading_date = getattr(series, "trading_date", None)
    if trading_date != date.fromisoformat(day):
        raise ValueError("指数日期与请求不符")
    previous = getattr(series, "prev_close", None)
    if not isinstance(previous, (int, float)) or not math.isfinite(previous) or previous <= 0:
        raise ValueError("指数昨收无效")
    points = getattr(series, "points", None)
    if not isinstance(points, list) or not points:
        raise ValueError("指数收盘数据缺失")
    close_point = points[-1]
    if getattr(close_point, "time_label", None) != "15:00":
        raise ValueError("缺少15:00收盘点，收盘数据不完整")
    point_day = getattr(close_point, "time", None)
    if point_day is None or point_day.date() != date.fromisoformat(day):
        raise ValueError("指数收盘点日期与请求不符")
    close = getattr(close_point, "price", None)
    if not isinstance(close, (int, float)) or not math.isfinite(close) or close <= 0:
        raise ValueError("指数收盘价无效")
    name = dict(INDICES)[symbol]
    return {"code": symbol, "name": name, "close": round(float(close), 4),
            "previous_close": round(float(previous), 4),
            "pct_change": round((float(close) / float(previous) - 1) * 100, 4),
            "status": "ok", "source": SOURCE, "coverage": "完整交易日，含15:00收盘点", "note": ""}


def _cached_rows(archive_path, day):
    with closing(db.connect(archive_path)) as conn:
        rows = conn.execute("SELECT code,name,close,previous_close,pct_change,status,source,fetched_at,note "
                            "FROM market_context_snapshots WHERE date=?", (day,)).fetchall()
    return {row[0]: {"code": row[0], "name": row[1], "close": row[2], "previous_close": row[3],
                     "pct_change": row[4], "status": row[5], "source": row[6],
                     "fetched_at": row[7], "note": row[8], "coverage": "完整交易日，含15:00收盘点" if row[5] == "ok" else "未取得完整收盘"}
            for row in rows}


def _result(day, indexed):
    rows = [indexed.get(code, {"code": code, "name": name, "close": None, "previous_close": None,
                               "pct_change": None, "status": "missing", "source": SOURCE,
                               "fetched_at": None, "coverage": "未采集", "note": "尚未采集"})
            for code, name in INDICES]
    available = sum(row["status"] == "ok" for row in rows)
    return {"date": day, "status": "ok" if available == len(rows) else "partial" if available else "missing",
            "indices": rows, "coverage": f"{available}/{len(rows)} 个指数收盘已核验",
            "note": "只展示已核验的指数收盘表现。成交额与全市场涨跌家数尚未接入。"}


def view(archive_path, day):
    day = _valid_day(day)
    return _result(day, _cached_rows(archive_path, day))


def collect(archive_path, day, force=False):
    day = _valid_day(day)
    cached = _cached_rows(archive_path, day)
    if len(cached) == len(INDICES) and all(row["status"] == "ok" for row in cached.values()) and not force:
        return _result(day, cached)
    import tdx_minutes
    fetched_at = db.now_iso()
    for symbol, name in INDICES:
        if cached.get(symbol, {}).get("status") == "ok" and not force:
            continue
        try:
            normalized = normalize_index(symbol, day, tdx_minutes.index_history(symbol, day))
        except (OSError, ValueError, TimeoutError) as exc:
            normalized = {"code": symbol, "name": name, "close": None, "previous_close": None,
                          "pct_change": None, "status": "missing", "source": SOURCE,
                          "coverage": "未取得完整收盘", "note": str(exc)[:300]}
        normalized["fetched_at"] = fetched_at
        with closing(db.connect(archive_path)) as conn, conn:
            if normalized["status"] == "ok" or not cached.get(symbol, {}).get("status") == "ok":
                conn.execute("INSERT INTO market_context_snapshots VALUES (?,?,?,?,?,?,?,?,?,?) "
                             "ON CONFLICT(date,code) DO UPDATE SET name=excluded.name,close=excluded.close, "
                             "previous_close=excluded.previous_close,pct_change=excluded.pct_change,status=excluded.status, "
                             "source=excluded.source,fetched_at=excluded.fetched_at,note=excluded.note",
                             (day, symbol, name, normalized["close"], normalized["previous_close"],
                              normalized["pct_change"], normalized["status"], SOURCE, fetched_at, normalized["note"]))
    return view(archive_path, day)
