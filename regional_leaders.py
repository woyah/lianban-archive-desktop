"""Regional top consecutive limit-up stocks as of a selected trading day."""
from __future__ import annotations


def _groups(rows):
    best = {}
    for source in rows:
        row = dict(source)
        province = row.get("registered_province") or "地区待补充"
        row["registered_province"] = province
        boards = int(row.get("boards") or 0)
        current = best.get(province)
        if current is None or boards > current["boards"]:
            best[province] = {"province": province, "boards": boards, "rows": [row]}
        elif boards == current["boards"]:
            current["rows"].append(row)
    result = []
    for group in best.values():
        group["rows"].sort(key=lambda row: (row.get("date", ""), row.get("code", "")))
        result.append(group)
    return sorted(result, key=lambda group: (-group["boards"], group["province"]))


def build(dates, rows, day=None):
    """Rank the 30 trading days through day, and that day's records alone."""
    window = sorted({date for date in dates if day is None or date <= day})[-30:]
    if not window:
        return {"start_date": None, "end_date": None, "trading_days": 0,
                "current_date": day, "history": [], "current": []}
    start, end = window[0], window[-1]
    current_date = day or end
    window_rows = [row for row in rows if start <= row.get("date", "") <= end]
    current_rows = [row for row in window_rows if row.get("date") == current_date]
    return {"start_date": start, "end_date": end, "trading_days": len(window),
            "current_date": current_date, "history": _groups(window_rows), "current": _groups(current_rows)}


def view(conn, day=None, *, include_live=False):
    import database as db
    import live_pool

    settings = db.get_settings(conn)
    archive_dates = db.archive_dates(conn, settings)
    pool = live_pool.snapshot(conn, day) if day and include_live else None
    if not archive_dates and not pool:
        return build([], [], day)
    end = day or archive_dates[-1]
    trading_dates = sorted({*settings.get("calendar_dates", ()), *archive_dates,
                            *([day] if pool else [])})
    trading_dates = [day for day in trading_dates if day <= end]
    window = trading_dates[-30:]
    if not window:
        return build([], [], day)
    placeholders = ",".join("?" for _ in window)
    rows = [dict(row) for row in conn.execute(
        "SELECT e.*,r.province AS registered_province FROM events e "
        "LEFT JOIN company_registrations r USING(code) "
        f"WHERE e.date IN ({placeholders}) ORDER BY e.date,e.code", window)]
    result = build(trading_dates, rows, day)
    if pool:
        provinces = dict(conn.execute("SELECT code,province FROM company_registrations"))
        result["current"] = _groups({**row, "date": day, "registered_province": provinces.get(row["code"])}
                                    for row in pool["records"])
        result.update(provisional=True, fetched_at=pool["fetched_at"])
    return result
