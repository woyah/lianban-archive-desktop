"""Regional top consecutive limit-up stocks for the latest archive window."""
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


def build(dates, rows):
    """Build tied regional maxima for the latest 30 archived trading days."""
    window = list(dates[-30:])
    if not window:
        return {"start_date": None, "end_date": None, "trading_days": 0,
                "history": [], "current": []}
    start, end = window[0], window[-1]
    window_rows = [row for row in rows if start <= row.get("date", "") <= end]
    current_rows = [row for row in window_rows if row.get("date") == end]
    return {"start_date": start, "end_date": end, "trading_days": len(window),
            "history": _groups(window_rows), "current": _groups(current_rows)}


def view(conn):
    import database as db

    settings = db.get_settings(conn)
    archive_dates = db.archive_dates(conn, settings)
    if not archive_dates:
        return build([], [])
    end = archive_dates[-1]
    trading_dates = sorted({*settings.get("calendar_dates", ()), *archive_dates})
    trading_dates = [day for day in trading_dates if day <= end]
    window = trading_dates[-30:]
    placeholders = ",".join("?" for _ in window)
    rows = [dict(row) for row in conn.execute(
        "SELECT e.*,r.province AS registered_province FROM events e "
        "LEFT JOIN company_registrations r USING(code) "
        f"WHERE e.date IN ({placeholders}) ORDER BY e.date,e.code", window)]
    return build(trading_dates, rows)
