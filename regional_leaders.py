"""Current-day regional limit-up leaders."""
from __future__ import annotations


def _pct_change(row):
    value = row.get("pct_change")
    if value is None:
        value = row.get("change")
    try:
        return round(float(value), 4) if value is not None else None
    except (TypeError, ValueError):
        return None


def _groups(rows):
    """Keep every stock tied at its province's highest daily change."""
    grouped = {}
    for source in rows:
        row = dict(source)
        province = row.get("registered_province") or "地区待补充"
        row["registered_province"] = province
        row["pct_change"] = _pct_change(row)
        change = row["pct_change"]
        if change is None:
            continue
        group = grouped.setdefault(province, {"province": province, "rows": [], "max_pct_change": None})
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
        if group["rows"]:
            result.append(group)
    return sorted(result, key=lambda group: (-group["max_pct_change"], group["province"]))


def build(dates, rows, day=None):
    """Build the selected day's regional highest-change groups only."""
    selected = day or (max(dates) if dates else None)
    if not selected:
        return {"start_date": None, "end_date": None, "trading_days": 0,
                "current_date": None, "history": [], "current": []}
    groups = _groups(row for row in rows if row.get("date") == selected)
    return {"start_date": selected if groups else None, "end_date": selected if groups else None,
            "trading_days": 1 if groups else 0, "current_date": selected,
            "history": [], "current": groups}


def view(conn, day=None, *, include_live=False):
    import database as db
    import live_pool

    settings = db.get_settings(conn)
    archive_dates = db.archive_dates(conn, settings)
    pool = live_pool.snapshot(conn, day) if day and include_live else None
    selected = day or (archive_dates[-1] if archive_dates else None)
    if not selected and not pool:
        return build([], [], day)

    if pool:
        provinces = dict(conn.execute("SELECT code,province FROM company_registrations"))
        result = build([selected], [
            {**row, "date": selected, "registered_province": provinces.get(row["code"])}
            for row in pool["records"]
        ], selected)
        result.update(provisional=True, fetched_at=pool["fetched_at"])
        return result

    rows = [dict(row) for row in conn.execute(
        "SELECT e.*,r.province AS registered_province FROM events e "
        "LEFT JOIN company_registrations r USING(code) WHERE e.date=? ORDER BY e.code",
        (selected,),
    )]
    return build([selected], rows, selected)
