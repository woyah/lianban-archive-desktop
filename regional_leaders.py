"""Dated highest-gain stock for every registered region."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import json
import sqlite3
from threading import Lock

import requests
import database as db
import intraday
import public_market

SOURCE = "东方财富 A 股日度涨幅目录"
CURRENT_DAY_TTL = timedelta(seconds=60)
_collection_lock = Lock()


def _pct_change(row):
    value = row.get("pct_change")
    if value is None:
        value = row.get("change")
    try:
        return round(float(value), 4) if value is not None else None
    except (TypeError, ValueError):
        return None


def _groups(rows):
    """Keep every region and its stocks tied at the highest dated gain."""
    grouped = {}
    for source in rows:
        row = dict(source)
        province = row.get("registered_province") or "地区待补充"
        row["registered_province"] = province
        row["pct_change"] = _pct_change(row)
        group = grouped.setdefault(province, {"province": province, "rows": [], "max_pct_change": None})
        change = row["pct_change"]
        if change is None:
            continue
        maximum = group["max_pct_change"]
        if maximum is None or change > maximum:
            group["max_pct_change"] = change
            group["rows"] = [row]
        elif change == maximum:
            group["rows"].append(row)

    result = []
    for group in grouped.values():
        group["rows"].sort(key=lambda row: (
            -(row.get("boards") or 0),
            row.get("first_time") or "99:99:99",
            row.get("code", ""),
        ))
        result.append(group)
    return sorted(result, key=lambda group: (
        group["max_pct_change"] is None,
        -(group["max_pct_change"] or 0),
        group["province"],
    ))


def build(dates, rows, day=None):
    """Build the selected day's regional maximums from all supplied stocks."""
    selected = day or (max(dates) if dates else None)
    if not selected:
        return {"start_date": None, "end_date": None, "trading_days": 0,
                "current_date": None, "history": [], "current": []}
    groups = _groups(row for row in rows if row.get("date") == selected)
    return {"start_date": selected if groups else None, "end_date": selected if groups else None,
            "trading_days": 1 if groups else 0, "current_date": selected,
            "history": [], "current": groups}


def _cached_market_day(archive_path, day):
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='regional_market_days'"
        ).fetchone():
            return None
        row = conn.execute(
            "SELECT records_json,source,fetched_at FROM regional_market_days WHERE date=?", (day,)
        ).fetchone()
    if not row:
        return None
    return {"records": json.loads(row[0]), "source": row[1], "fetched_at": row[2]}


def _cache_is_fresh(day, cached, now):
    if day != now.date().isoformat():
        return True
    try:
        fetched = datetime.fromisoformat(cached["fetched_at"])
    except (KeyError, TypeError, ValueError):
        return False
    return now - fetched < CURRENT_DAY_TTL


def _collect_market_day(archive_path, day):
    records = list(public_market.stock_directory(day, include_change=True).values())
    if not records or any(row.get("date") != day for row in records):
        raise ValueError("东方财富未返回完整的所选日 A 股涨幅")
    fetched_at = db.now_iso()
    path = intraday.store_path(archive_path)
    with closing(intraday.connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO regional_market_days VALUES (?,?,?,?) "
            "ON CONFLICT(date) DO UPDATE SET records_json=excluded.records_json,"
            "source=excluded.source,fetched_at=excluded.fetched_at",
            (day, json.dumps(records, ensure_ascii=False, allow_nan=False), SOURCE, fetched_at),
        )
    return {"records": records, "source": SOURCE, "fetched_at": fetched_at}


def _full_market_view(conn, archive_path, selected, *, include_live):
    now = datetime.now(db.TZ)
    cached = _cached_market_day(archive_path, selected)
    stale = cached is not None and not _cache_is_fresh(selected, cached, now)
    error = ""
    if include_live and (cached is None or stale):
        with _collection_lock:
            cached = _cached_market_day(archive_path, selected)
            stale = cached is not None and not _cache_is_fresh(selected, cached, now)
            if cached is None or stale:
                try:
                    cached = _collect_market_day(archive_path, selected)
                    stale = False
                except (OSError, requests.RequestException, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                    error = str(exc)[:240]

    if cached is None:
        result = build([selected], [], selected)
        result.update(market_status="unavailable", market_source=SOURCE,
                      market_fetched_at=None,
                      market_note=error or "尚未取得所选日全市场涨幅，暂不能计算全部地域。")
        return result

    provinces = {row["code"]: row["province"] for row in conn.execute(
        "SELECT code,province FROM company_registrations")}
    rows = [{**record, "registered_province": provinces.get(record["code"])}
            for record in cached["records"]]
    result = build([selected], rows, selected)
    status = "stale" if stale else "ok"
    note = error if stale and error else ""
    result.update(market_status=status, market_source=cached["source"],
                  market_fetched_at=cached["fetched_at"], market_note=note)
    archived = conn.execute(
        "SELECT 1 FROM days WHERE date=? AND status='ok'", (selected,)
    ).fetchone()
    result["provisional"] = not archived and selected == now.date().isoformat()
    return result


def view(conn, day=None, *, include_live=False, archive_path=None):
    archive_dates = db.archive_dates(conn, db.get_settings(conn))
    selected = day or (archive_dates[-1] if archive_dates else None)
    if not selected:
        result = build([], [], day)
        result.update(market_status="unavailable", market_source=SOURCE,
                      market_fetched_at=None, market_note="暂无可查询的交易日。")
        return result
    if archive_path:
        return _full_market_view(conn, archive_path, selected, include_live=include_live)

    # Keep direct callers useful without claiming the limit-up-only subset is a
    # complete market snapshot.
    rows = [dict(row) for row in conn.execute(
        "SELECT e.*,r.province AS registered_province FROM events e "
        "LEFT JOIN company_registrations r USING(code) WHERE e.date=? ORDER BY e.code",
        (selected,),
    )]
    result = build([selected], rows, selected)
    result.update(market_status="unavailable", market_source=SOURCE,
                  market_fetched_at=None,
                  market_note="需要全市场日涨幅缓存，当前档案只有涨停记录。")
    return result
