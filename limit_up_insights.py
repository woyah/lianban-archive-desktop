"""Read-only aggregate statistics for limit-up details."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
import json
import sqlite3
from pathlib import Path

import database as db
import intraday
import intraday_ths
from provinces import PROVINCES


WINDOW_START = "2025-12-01"


def _region(province):
    value = (province or "").strip()
    for suffix in ("壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区", "自治区", "省", "市"):
        if value.endswith(suffix):
            value = value[:-len(suffix)]
            break
    return value or "地区待补充"


def _cached_ths(archive_path, codes):
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return {}, {}
    keys = ["catalog:THS", *("stock-sectors:THS:" + code for code in sorted(set(codes)))]
    result = {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as cache:
            if not cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sector_cache'").fetchone():
                return {}, {}
            for offset in range(0, len(keys), 800):
                batch = keys[offset:offset + 800]
                placeholders = ",".join("?" for _ in batch)
                result.update({key: json.loads(payload) for key, payload in cache.execute(
                    f"SELECT key,payload FROM sector_cache WHERE key IN ({placeholders})", batch)})
    except (sqlite3.Error, json.JSONDecodeError):
        return {}, {}
    directory = result.pop("catalog:THS", {})
    return directory, {key.removeprefix("stock-sectors:THS:"): value for key, value in result.items()}


def view(conn, archive_path, day):
    """Aggregate verified limit-up days; THS membership is read from existing cache only."""
    date.fromisoformat(day)
    dates = [row[0] for row in conn.execute(
        "SELECT date FROM days WHERE status='ok' AND date<=? ORDER BY date DESC LIMIT 20", (day,))]
    dates.reverse()
    if not dates:
        return {"date": day, "window_start": WINDOW_START, "window_end": day, "days": [],
                "stocks": {}, "regions": [], "archive_complete": False, "sector_coverage": "missing"}

    start, end = dates[0], dates[-1]
    completeness = conn.execute("SELECT MIN(date) FROM days WHERE status='ok'").fetchone()[0]
    settings = db.get_settings(conn)
    calendar = [value for value in settings.get("calendar_dates", []) if WINDOW_START <= value <= day]
    confirmed = {row[0] for row in conn.execute(
        "SELECT date FROM days WHERE status='ok' AND date BETWEEN ? AND ?", (WINDOW_START, day))}
    if calendar:
        archive_complete = bool(completeness and completeness <= WINDOW_START
                                and set(calendar).issubset(confirmed))
    else:
        archive_complete = bool(completeness and completeness <= WINDOW_START and start <= WINDOW_START)

    stock_rows = conn.execute(
        "SELECT e.code,COUNT(*) count,MAX(e.boards) max_boards FROM events e JOIN days d ON d.date=e.date "
        "WHERE d.status='ok' AND e.date BETWEEN ? AND ? GROUP BY e.code", (WINDOW_START, day)).fetchall()
    stocks = {row["code"]: {"count": row["count"], "max_boards": row["max_boards"],
                            "complete": archive_complete} for row in stock_rows}

    placeholders = ",".join("?" for _ in dates)
    events = conn.execute(
        "SELECT e.date,e.code,e.name,e.boards,COALESCE(r.province,'') province FROM events e "
        "JOIN days d ON d.date=e.date LEFT JOIN company_registrations r ON r.code=e.code "
        f"WHERE d.status='ok' AND e.date IN ({placeholders})", dates).fetchall()
    region_counts = defaultdict(Counter)
    region_heights = defaultdict(dict)
    hot_counts = defaultdict(Counter)
    by_date_codes = defaultdict(list)
    for row in events:
        region = _region(row["province"])
        region_counts[region][row["date"]] += 1
        try:
            boards = max(0, int(row["boards"] or 0))
        except (TypeError, ValueError):
            boards = 0
        region_heights[region][row["date"]] = max(region_heights[region].get(row["date"], 0), boards)
        by_date_codes[row["date"]].append((row["code"], region))

    directory, memberships = _cached_ths(archive_path, [row["code"] for row in events])
    # Per-stock F10 memberships can be cached before the full index directory is opened.
    indexed = {row["code"]: row for row in intraday_ths.catalog()} if memberships else {}
    indexed.update((row["code"], row) for row in directory.get("rows", []) if row.get("code"))
    cache_seen = cache_missing = False
    for current_day, members in by_date_codes.items():
        for code, region in members:
            cache = memberships.get(code, {})
            parts = cache.get("parts", {})
            for category in ("concept", "industry"):
                part = parts.get(category)
                if not part or category in cache.get("failures", {}):
                    cache_missing = True
                if not part:
                    continue
                cache_seen = True
                for sector_code in set(part.get("codes", [])):
                    sector = indexed.get(sector_code)
                    if not sector or sector.get("category") != category or not sector.get("name"):
                        cache_missing = True
                        continue
                    hot_counts[(current_day, region)][(sector["name"], category)] += 1

    regions = []
    region_names = {_region(province) for province in PROVINCES}
    region_names.update(region_counts)
    ordered_regions = sorted(region_names, key=lambda name: (-sum(region_counts[name].values()), name))
    for name in ordered_regions:
        hot = []
        for current_day in dates:
            leaders = sorted(hot_counts[(current_day, name)].items(),
                             key=lambda item: (-item[1], item[0][1] != "concept", item[0][0]))[:3]
            hot.append([{"name": label, "category": category, "count": count}
                        for (label, category), count in leaders])
        regions.append({"name": name,
                        "counts": [region_counts[name][current_day] for current_day in dates],
                        "heights": [region_heights[name].get(current_day, 0) for current_day in dates],
                        "hot": hot})

    sector_coverage = "ok" if cache_seen and not cache_missing else "partial" if cache_seen else "missing"
    return {"date": day, "window_start": WINDOW_START, "window_end": day, "days": dates,
            "stocks": stocks, "regions": regions, "archive_complete": archive_complete,
            "sector_coverage": sector_coverage,
            "sector_note": "同花顺热点沿用本机当前归属缓存，并非逐日历史快照；缓存不足时热点可能不完整。",
            "region_note": "按上市公司注册地汇总 34 个省级地区；未补充注册地的涨停股票单列为“地区待补充”，零值表示已收录档案中未见该地区涨停记录。",
            "archive_note": "" if archive_complete else "档案未覆盖 2025-12-01 至今，次数和最高连数仅按已收录记录统计。"}
