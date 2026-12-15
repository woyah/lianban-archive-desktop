"""Resumably cache dated, officially matched 09:25 limit-up candidates."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import auction_history
import auction_one_price
import database
import intraday
import intraday_sources
import tdx_minutes
from public_market import a_share_symbol

TDX_MATCH_SOURCES = frozenset((
    auction_one_price.SOURCE,
    "通达信历史成交（09:25 撮合）",
))


def read_only(path):
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def confirmed_dates(archive_path, start, end=None):
    with closing(read_only(archive_path)) as conn:
        if end is None:
            today = datetime.now(database.TZ).date().isoformat()
            end = conn.execute("SELECT MAX(date) FROM days WHERE status='ok' AND date<?", (today,)).fetchone()[0]
        if not end:
            return [], None
        return [row[0] for row in conn.execute(
            "SELECT date FROM days WHERE status='ok' AND date BETWEEN ? AND ? ORDER BY date", (start, end))], end


def candidates_for_day(archive_path, day):
    with closing(read_only(archive_path)) as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT date,code,name,market,boards,close,pct_change FROM events WHERE date=? ORDER BY code", (day,))]
    broken = {"rows": [], "available": False, "source": None}
    cache = intraday.store_path(archive_path)
    if cache.is_file():
        with closing(read_only(cache)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='broken_pools'").fetchone():
                row = conn.execute("SELECT stocks_json,source,fetched_at FROM broken_pools WHERE date=?", (day,)).fetchone()
                if row and row[2] >= day + 'T15:00':
                    try:
                        records = json.loads(row[0])
                    except (TypeError, json.JSONDecodeError):
                        records = None
                    if row[1] in (intraday_sources.BROKEN_POOL_SOURCE, intraday_sources.THS_BROKEN_SOURCE) and isinstance(records, list) and records:
                        valid_records = [record for record in records if valid_broken_record(record, day)]
                        broken = {"rows": valid_records, "available": len(valid_records) == len(records), "source": row[1]}
    candidates = auction_one_price.merge_candidates(rows, broken["rows"])
    event_codes = {row["code"] for row in rows}
    broken_by_code = {row["code"]: row for row in broken["rows"]}
    for candidate in candidates:
        code = candidate["code"]
        if code in event_codes:
            candidate["limit_touch_source"] = "closing_event"
        elif code in broken_by_code:
            candidate.update({key: broken_by_code[code].get(key) for key in ("close", "pct_change", "first_time")})
            candidate["limit_touch_source"] = "broken_pool"
    return candidates, broken


def valid_broken_record(record, day):
    if not isinstance(record, dict) or record.get("date") != day:
        return False
    if not isinstance(record.get("code"), str) or not re.fullmatch(r"\d{6}", record["code"]):
        return False
    return valid_break_clocks(record)


def valid_break_clocks(record):
    first_time, broken_time = record.get("first_time"), record.get("broken_time")
    time_pattern = r"(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?"
    return (isinstance(first_time, str) and bool(re.fullmatch(time_pattern, first_time))
            and isinstance(broken_time, str) and bool(re.fullmatch(time_pattern, broken_time))
            and first_time[:len(broken_time)] <= broken_time)


def previous_checks(archive_path, day):
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return {}
    with closing(read_only(path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='auction_one_price_checks'").fetchone():
            return {}
        return {row["code"]: dict(row) for row in conn.execute(
            "SELECT * FROM auction_one_price_checks WHERE date=?", (day,))}


def record_check(archive_path, candidate, status, price=None, volume=None, note=""):
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        auction_one_price.save_check(conn, candidate["date"], candidate["code"], status, price, volume,
                                     note, database.now_iso())


def check_candidate(archive_path, candidate):
    day, code = candidate["date"], candidate["code"]
    symbol = a_share_symbol(code)
    if symbol is None:
        return "missing", None, None, "不支持的证券代码"
    try:
        session = tdx_minutes.stock_history(symbol, day)
        previous_close = session["previous_close"]
        expected_previous = intraday.previous_close(candidate)
        if abs(previous_close - expected_previous) > .021:
            return "missing", None, None, "通达信昨收与该日档案推算昨收不符"
        touch_error = validate_limit_touch(candidate, previous_close)
        if touch_error:
            return "missing", None, None, touch_error
        evidence = tdx_minutes.auction_history(symbol, day, previous_close)
        matches = evidence["points"]
        if len(matches) != 1 or matches[0].get("time") != "09:25":
            return "missing", None, None, "历史成交未返回唯一 09:25 正式撮合"
        match = matches[0]
        rule = auction_one_price.is_auction_one_price(candidate, previous_close, match["price"])
        if rule is None:
            return "missing", None, None, "无法确定该证券当日涨停价规则"
        return ("confirmed_one_price" if rule else "confirmed_not_one_price",
                match["price"], int(match["volume"]), "已核验 09:25 正式撮合及涨停价")
    except (OSError, ValueError, RuntimeError, TimeoutError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        return "missing", None, None, f"{type(exc).__name__}: {exc}"[:300]


def validate_limit_touch(candidate, previous_close):
    upper_limit = auction_one_price.upper_limit_price(candidate, previous_close)
    if upper_limit is None:
        return "无法确定该证券当日涨停价规则"
    source = candidate.get("limit_touch_source")
    if source == "closing_event":
        try:
            close = intraday.number(candidate.get("close"), positive=True)
        except (TypeError, ValueError):
            return "档案收盘涨停记录缺少有效收盘价"
        if abs(close - float(upper_limit)) > .011:
            return "档案收盘价与当日涨停价不符"
        return None
    if source == "broken_pool":
        if not valid_break_clocks(candidate):
            return "经核验破板池缺少有效触板时刻"
        return None
    return "候选缺少可核验的涨停触板事实"


def cached_match(archive_path, candidate):
    """Classify one candidate from an existing, formally sourced local 09:25 row."""
    cache = intraday.store_path(archive_path)
    if not cache.is_file():
        return None, None, None, "本地无正式 09:25 撮合缓存"
    with closing(read_only(cache)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "auctions" not in tables:
            return None, None, None, "本地无正式 09:25 撮合缓存"
        row = conn.execute("SELECT status,points_json,source FROM auctions WHERE date=? AND code=?",
                           (candidate["date"], candidate["code"])).fetchone()
        if not row:
            return None, None, None, "本地无正式 09:25 撮合缓存"
        if row["status"] != "match_only" or row["source"] not in TDX_MATCH_SOURCES:
            return "missing", None, None, "已有竞价缓存状态或正式来源不符"
        try:
            points = json.loads(row["points_json"])
        except (TypeError, json.JSONDecodeError):
            return "missing", None, None, "已有正式撮合缓存格式无效"
        if (not isinstance(points, list) or len(points) != 1 or not isinstance(points[0], dict)
                or points[0].get("time") not in ("09:25", "09:25:00")):
            return "missing", None, None, "已有正式撮合缓存不是唯一 09:25 点"
        point = points[0]
        try:
            price = intraday.number(point.get("price"), positive=True)
            volume = point.get("volume")
            if isinstance(volume, bool) or not isinstance(volume, int) or volume <= 0:
                raise ValueError("撮合量无效")
        except (TypeError, ValueError):
            return "missing", None, None, "已有正式撮合缓存价量无效"
    try:
        # Both accepted source labels are written after their adapters pass
        # the requested date's TDX reference close into auction_history().
        # These match-only rows do not persist that reference separately, so
        # derive the archive reference and cross-check the dated touch facts.
        previous_close = intraday.previous_close(candidate)
    except (TypeError, ValueError, KeyError):
        return "missing", None, None, "档案收盘价或涨跌幅缺少有效昨收依据"
    touch_error = validate_limit_touch(candidate, previous_close)
    if touch_error:
        return "missing", None, None, touch_error
    rule = auction_one_price.is_auction_one_price(candidate, previous_close, price)
    if rule is None:
        return "missing", None, None, "无法确定该证券当日涨停价规则"
    return ("confirmed_one_price" if rule else "confirmed_not_one_price",
            price, volume, "复用已核验的通达信历史 09:25 正式撮合")


def save_confirmed_one_price(archive_path, candidate, price, volume):
    checked_at = database.now_iso()
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        auction_one_price.save_day(conn, candidate["date"], [{
            "date": candidate["date"], "code": candidate["code"], "name": candidate["name"],
            "boards": candidate.get("boards") or 0, "match_price": price, "match_volume": volume,
            "broken_time": candidate.get("broken_time"), "source": auction_one_price.SOURCE,
            "fetched_at": checked_at,
        }], {"status": "partial", "candidate_count": 1, "checked_count": 0,
            "missing_count": 1, "source": auction_one_price.SOURCE,
            "note": "逐股回填进行中", "fetched_at": checked_at})


def process_day(archive_path, day, *, fetch_missing_broken=True, cached_only=False):
    candidates, broken = candidates_for_day(archive_path, day)
    if not broken["available"] and fetch_missing_broken:
        try:
            intraday_sources.fetch_broken_pool(archive_path, day)
        except Exception as exc:
            broken["fetch_error"] = f"破板池未取得：{type(exc).__name__}: {exc}"[:300]
        candidates, broken = candidates_for_day(archive_path, day)
    existing = previous_checks(archive_path, day)
    for candidate in candidates:
        prior = existing.get(candidate["code"])
        if prior and prior["status"] in ("confirmed_one_price", "confirmed_not_one_price"):
            if prior["status"] == "confirmed_one_price":
                save_confirmed_one_price(archive_path, candidate, prior["match_price"], prior["match_volume"])
            continue
        status, price, volume, note = cached_match(archive_path, candidate)
        if (status is None or status == "missing") and not cached_only:
            status, price, volume, note = check_candidate(archive_path, candidate)
        elif status is None:
            status = "missing"
            note = "本地无可复用的官方撮合缓存，cached-only 模式不发起联网请求"
        record_check(archive_path, candidate, status, price, volume, note)
        if status != "missing":
            if status == "confirmed_one_price":
                save_confirmed_one_price(archive_path, candidate, price, volume)
        print(f"{day} {candidate['code']} {status} {note}", flush=True)
    checks = previous_checks(archive_path, day)
    candidate_codes = {candidate["code"] for candidate in candidates}
    relevant_checks = {code: checks[code] for code in candidate_codes if code in checks}
    checked_count = sum(row["status"] in ("confirmed_one_price", "confirmed_not_one_price") for row in relevant_checks.values())
    accepted = []
    cache = intraday.store_path(archive_path)
    if cache.is_file():
        with closing(read_only(cache)) as conn:
            accepted = [dict(row) for row in conn.execute(
                "SELECT date,code,name,boards,match_price,match_volume,broken_time,source,fetched_at "
                "FROM auction_one_price_days WHERE date=? ORDER BY boards DESC,code", (day,))
                if row["code"] in candidate_codes]
    missing_count = len(candidates) - checked_count
    complete = (broken["available"] and broken['source'] == intraday_sources.BROKEN_POOL_SOURCE
                and checked_count == len(candidates) and missing_count == 0)
    note_parts = []
    if not broken["available"]:
        note_parts.append(broken.get("fetch_error", "所选日经核验炸板池缺失"))
    elif broken['source'] == intraday_sources.THS_BROKEN_SOURCE:
        note_parts.append('炸板池仅覆盖沪深，北交所未核验')
    if missing_count:
        note_parts.append(f"{missing_count} 个候选未取得有效撮合或涨停价证据")
    stamp = database.now_iso()
    missing_codes = [{"code": candidate["code"], "reason": relevant_checks.get(candidate["code"], {}).get(
        "note", "候选尚未核验")} for candidate in candidates
        if relevant_checks.get(candidate["code"], {}).get("status") not in ("confirmed_one_price", "confirmed_not_one_price")]
    coverage = {"status": "complete" if complete else "partial", "candidate_count": len(candidates),
                "checked_count": checked_count, "missing_count": missing_count,
                "one_price_count": sum(row["status"] == "confirmed_one_price" for row in relevant_checks.values()),
                "missing_codes": missing_codes, "source": auction_one_price.SOURCE,
                "note": "；".join(note_parts) if note_parts else "候选池与全部 09:25 撮合已核验",
                "fetched_at": stamp}
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        auction_one_price.save_day(conn, day, accepted, coverage)
    return coverage


def coverage_summary(archive_path, day):
    candidates, broken = candidates_for_day(archive_path, day)
    checks = previous_checks(archive_path, day)
    candidate_codes = {candidate["code"] for candidate in candidates}
    relevant = {code: checks[code] for code in candidate_codes if code in checks}
    checked = sum(row["status"] in ("confirmed_one_price", "confirmed_not_one_price") for row in relevant.values())
    missing = len(candidates) - checked
    complete = (broken["available"] and broken['source'] == intraday_sources.BROKEN_POOL_SOURCE
                and checked == len(candidates) and missing == 0)
    missing_codes = [{"code": candidate["code"], "reason": relevant.get(candidate["code"], {}).get(
        "note", "候选尚未核验")} for candidate in candidates
        if relevant.get(candidate["code"], {}).get("status") not in ("confirmed_one_price", "confirmed_not_one_price")]
    return {"date": day, "status": "complete" if complete else "partial",
            "candidate_count": len(candidates), "checked_count": checked, "missing_count": missing,
            "one_price_count": sum(row["status"] == "confirmed_one_price" for row in relevant.values()),
            "missing_codes": missing_codes, "broken_pool_available": broken["available"]}


def run(archive_path, start=auction_one_price.START_DATE, end=None, report_only=False, cached_only=False):
    dates, resolved_end = confirmed_dates(archive_path, start, end)
    if not dates:
        return {"start": start, "end": resolved_end, "days": [], "message": "所选范围没有已确认的收盘档案日期"}
    reports = []
    for day in dates:
        if report_only:
            reports.append(coverage_summary(archive_path, day))
        else:
            reports.append({"date": day, **process_day(archive_path, day,
                fetch_missing_broken=not cached_only, cached_only=cached_only)})
    return {"start": dates[0], "end": dates[-1], "days": reports,
            "complete_days": sum(item["status"] == "complete" for item in reports),
            "partial_days": sum(item["status"] != "complete" for item in reports)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="断点续跑补充竞价一字板正式撮合及逐日覆盖")
    parser.add_argument("--start", default=auction_one_price.START_DATE)
    parser.add_argument("--end")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--cached-only", action="store_true", help="只核验已有官方本地撮合缓存，不联网补取")
    args = parser.parse_args()
    archive = Path(database.local_db_path()).resolve()
    report = run(archive, args.start, args.end, args.report_only, args.cached_only)
    target = archive.parent / "auction-one-price-coverage.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(target), "start": report["start"], "end": report["end"],
                      "complete_days": report.get("complete_days"), "partial_days": report.get("partial_days")},
                     ensure_ascii=False))
