"""Local pre-market plans and human-reviewed next-session outcomes."""
from __future__ import annotations

from contextlib import closing
from datetime import date
import json
import re
import sqlite3
from pathlib import Path

import database as db

OUTCOME_STATES = {"met", "exceeded", "missed", "unresolved"}
CANDIDATE_FIELDS = {
    "name": 40,
    "role": 100,
    "evidence": 500,
    "expectation": 500,
    "confirm": 300,
    "invalidation": 300,
    "action": 300,
}


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError as exc:
        raise ValueError("日期格式应为 YYYY-MM-DD") from exc
    return value


def _text(value, label, maximum, *, required=False):
    if not isinstance(value, str):
        raise ValueError(f"{label}格式无效")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{label}不能为空")
    if len(value) > maximum:
        raise ValueError(f"{label}不能超过{maximum}字")
    return value


def _plan_payload(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        raise ValueError("预案格式无效")
    thesis = _text(payload.get("thesis", ""), "市场判断", 2000)
    if len(payload["candidates"]) > 30:
        raise ValueError("候选数量不能超过30只")
    candidates, seen = [], set()
    for item in payload["candidates"]:
        if not isinstance(item, dict):
            raise ValueError("候选格式无效")
        code = item.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
            raise ValueError("证券代码应为六位数字")
        if code in seen:
            raise ValueError("候选证券代码不能重复")
        seen.add(code)
        candidate = {"code": code}
        for field, maximum in CANDIDATE_FIELDS.items():
            candidate[field] = _text(item.get(field, ""), field, maximum, required=field in ("name", "expectation"))
        candidates.append(candidate)
    return thesis, candidates


def _decode_plan(row, outcomes=()):
    if row is None:
        return None
    by_code = {item["code"]: dict(item) for item in outcomes}
    candidates = json.loads(row["candidates_json"])
    for candidate in candidates:
        candidate["outcome"] = by_code.get(candidate["code"])
    return {"date": row["date"], "thesis": row["thesis"], "candidates": candidates,
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _cached_coverage(archive_path, day, codes):
    cache_path = Path(archive_path).resolve().parent / "intraday.sqlite3"
    coverage = {code: {
        "auction": "missing",
        "auction_process": {"status": "missing", "point_count": 0, "key_points": [], "points": [], "source": None, "fetched_at": None,
                            "opening_complete": None, "unmatched_available": None, "note": "未缓存竞价过程"},
        "minutes": "missing",
        "minutes_detail": {"status": "missing", "point_count": 0, "source": None, "fetched_at": None,
                            "open": None, "note": "未缓存个股分时"},
        "price_feedback": {"status": "missing", "first_limit_up": None, "last_limit_up": None,
                           "open_times": None, "source": None, "fetched_at": None},
        "broken_board": {"status": "missing", "available": False, "present": False,
                         "source": None, "fetched_at": None},
        "related_board": {"status": "unavailable", "leaders": [], "helpers": [], "dropouts": [],
                          "industry": None, "source": None,
                          "note": "未按交易日保存题材归属及板块表现，无法核验同方向领涨、助攻和掉队股票。"},
    } for code in codes}
    if not cache_path.is_file() or not codes:
        return coverage
    placeholders = ",".join("?" for _ in codes)
    uri = cache_path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns = {table: {row[1] for row in conn.execute(f"PRAGMA table_info({table})")} for table in tables}
        if "auctions" in tables:
            fields = columns["auctions"]
            selected = [field for field in ("code", "status", "points_json", "source", "fetched_at", "note") if field in fields]
            for row in conn.execute(f"SELECT {','.join(selected)} FROM auctions WHERE date=? AND code IN ({placeholders})", [day, *codes]):
                item = coverage[row["code"]]
                item["auction"] = row["status"]
                item["auction_fetched_at"] = row["fetched_at"] if "fetched_at" in fields else None
                item["auction_detail"] = {
                    "status": row["status"],
                    "point_count": len(json.loads(row["points_json"])) if "points_json" in fields else None,
                    "source": row["source"] if "source" in fields else None,
                    "fetched_at": row["fetched_at"] if "fetched_at" in fields else None,
                    "note": row["note"] if "note" in fields else None,
                }
                if "points_json" in fields:
                    points = json.loads(row["points_json"])
                    item["auction_detail"]["actual"] = next((point for point in points if point.get("time", "").startswith("09:25")), None)
        if "sessions" in tables:
            fields = columns["sessions"]
            selected = [field for field in ("code", "status", "points_json", "source", "fetched_at", "note") if field in fields]
            for row in conn.execute(f"SELECT {','.join(selected)} FROM sessions WHERE date=? AND code IN ({placeholders})", [day, *codes]):
                points = json.loads(row["points_json"]) if "points_json" in fields else []
                opening = next((point for point in points if point["time"] == "09:30"), None)
                if opening is None:
                    opening = next((point for point in points if "09:30" <= point["time"] <= "09:35"), None)
                coverage[row["code"]]["minutes"] = row["status"]
                coverage[row["code"]]["minutes_detail"] = {
                    "status": row["status"], "point_count": len(points) if "points_json" in fields else None,
                    "source": row["source"] if "source" in fields else None,
                    "fetched_at": row["fetched_at"] if "fetched_at" in fields else None,
                    "open": {"time": opening["time"], "price": opening["price"]} if opening else None,
                    "note": row["note"] if "note" in fields else None,
                }
        if "auction_history" in tables:
            for row in conn.execute(
                    f"SELECT code,payload_json,checked_at,error FROM auction_history WHERE date=? AND code IN ({placeholders})",
                    [day, *codes]):
                payload = json.loads(row["payload_json"])
                points = payload.get("points", [])
                opening_points = [point for point in points if point.get("kind") == "indicative" or point.get("time", "") < "09:25"]
                selected_points = []
                for index in (0, min(5, len(opening_points) - 1), len(opening_points) - 1):
                    if opening_points and opening_points[index] not in selected_points:
                        point = opening_points[index]
                        selected_points.append({key: point[key] for key in (
                            "time", "price", "matched_volume", "unmatched_volume", "unmatched_side") if key in point})
                coverage[row["code"]]["auction_process"] = {
                    "status": payload.get("status", "unknown"),
                    "point_count": len(points), "key_points": selected_points,
                    "points": [{key: point[key] for key in (
                        "time", "price", "matched_volume", "unmatched_volume", "unmatched_side") if key in point}
                        for point in opening_points],
                    "source": payload.get("source"),
                    "fetched_at": payload.get("fetched_at") or row["checked_at"],
                    "opening_complete": payload.get("opening_complete"),
                    "unmatched_available": payload.get("unmatched_available"),
                    "note": payload.get("note") or row["error"] or "已缓存竞价过程",
                    "error": row["error"] or None,
                }
        event_data = {}
        peer_events = []
        with closing(db.connect(archive_path)) as archive:
            event_data = {row["code"]: dict(row) for row in archive.execute(
                f"SELECT code,close,first_time,last_time,open_times FROM events WHERE date=? AND code IN ({placeholders})",
                [day, *codes])}
            peer_events = [dict(row) for row in archive.execute(
                "SELECT code,name,industry,boards,first_time,close FROM events WHERE date=? AND industry IS NOT NULL AND industry!=''",
                (day,))]
        seal_cache = None
        if "seal_times" in tables:
            seal_cache = conn.execute("SELECT stocks_json,source,fetched_at FROM seal_times WHERE date=?", (day,)).fetchone()
        if seal_cache:
            seal_stocks = json.loads(seal_cache["stocks_json"])
            for code in codes:
                event = event_data.get(code)
                supplement = seal_stocks.get(code)
                if not event or not supplement or event["close"] is None or supplement.get("close") is None:
                    continue
                if round(float(event["close"]), 2) != round(float(supplement["close"]), 2):
                    continue
                feedback = coverage[code]["price_feedback"]
                feedback.update(status="ok", source=seal_cache["source"], fetched_at=seal_cache["fetched_at"])
                for field in ("first_limit_up", "last_limit_up", "open_times"):
                    value = supplement.get({"first_limit_up": "first_time", "last_limit_up": "last_time"}.get(field, field))
                    if value is not None:
                        feedback[field] = value
        for code, event in event_data.items():
            feedback = coverage[code]["price_feedback"]
            for target, source in (("first_limit_up", "first_time"), ("last_limit_up", "last_time"), ("open_times", "open_times")):
                if feedback[target] is None and event[source] is not None:
                    feedback[target] = event[source]
                    feedback["status"] = "partial" if feedback["status"] == "missing" else feedback["status"]
                    feedback["source"] = "当日涨停档案"
        broken_codes = set()
        if "broken_pools" in tables:
            row = conn.execute("SELECT stocks_json,source,fetched_at FROM broken_pools WHERE date=?", (day,)).fetchone()
            if row:
                broken_codes = {item.get("code") for item in json.loads(row["stocks_json"])}
                for code in codes:
                    coverage[code]["broken_board"] = {
                        "status": "available", "available": True, "present": code in broken_codes,
                        "source": row["source"], "fetched_at": row["fetched_at"],
                    }
        peer_by_code = {row["code"]: row for row in peer_events}
        for code in codes:
            candidate = peer_by_code.get(code)
            if not candidate or not candidate.get("industry"):
                continue
            peers = [row for row in peer_events if row["industry"] == candidate["industry"]]
            limit_ups = [row for row in peers if row.get("boards", 0) > 0]
            limit_ups.sort(key=lambda row: (-row["boards"], row.get("first_time") or "99:99:99", row["code"]))
            top_board = max((row["boards"] for row in limit_ups), default=0)
            leaders = [row for row in limit_ups if row["boards"] == top_board]
            helpers = [row for row in limit_ups if row["code"] not in {item["code"] for item in leaders}]
            dropouts = [row for row in peers if row["code"] in broken_codes and not row.get("boards")]
            coverage[code]["related_board"] = {
                "status": "partial" if not broken_codes else "available",
                "industry": candidate["industry"],
                "leaders": [{"code": row["code"], "name": row["name"], "boards": row["boards"], "first_time": row["first_time"]} for row in leaders],
                "helpers": [{"code": row["code"], "name": row["name"], "boards": row["boards"], "first_time": row["first_time"]} for row in helpers],
                "dropouts": [{"code": row["code"], "name": row["name"]} for row in dropouts],
                "source": "所选日涨停档案行业字段" + ("、所选日炸板池" if broken_codes else ""),
                "note": "同一所选日行业档案中的高板股列为领涨、其他涨停股列为助攻候选，炸板池同组股票列为掉队。题材关系与行业指数表现未取得。",
            }
    return coverage


def _attach_coverage(plan, archive_path, outcome_day):
    if plan is None:
        return None
    coverage = _cached_coverage(archive_path, outcome_day, [item["code"] for item in plan["candidates"]])
    for candidate in plan["candidates"]:
        candidate["coverage"] = coverage[candidate["code"]]
    return plan


def save_plan(archive_path, day, payload):
    day = _date(day)
    thesis, candidates = _plan_payload(payload)
    if candidates:
        placeholders = ",".join("?" for _ in candidates)
        with closing(db.connect(archive_path)) as conn:
            stocks = {row["code"]: row["name"] for row in conn.execute(
                f"SELECT code,name FROM stocks WHERE code IN ({placeholders})",
                [candidate["code"] for candidate in candidates])}
        missing = [candidate["code"] for candidate in candidates if candidate["code"] not in stocks]
        if missing:
            raise ValueError("候选股票不在本地股票目录中：" + ", ".join(missing))
        for candidate in candidates:
            candidate["name"] = stocks[candidate["code"]]
    now = db.now_iso()
    with closing(db.connect(archive_path)) as conn, conn:
        existing = conn.execute("SELECT created_at FROM review_plans WHERE date=?", (day,)).fetchone()
        created = existing[0] if existing else now
        conn.execute("INSERT INTO review_plans VALUES (?,?,?,?,?) "
                     "ON CONFLICT(date) DO UPDATE SET thesis=excluded.thesis, "
                     "candidates_json=excluded.candidates_json, updated_at=excluded.updated_at",
                     (day, thesis, json.dumps(candidates, ensure_ascii=False), created, now))
        row = conn.execute("SELECT * FROM review_plans WHERE date=?", (day,)).fetchone()
        outcomes = conn.execute("SELECT code,status,evidence,updated_at FROM review_outcomes WHERE plan_date=?", (day,)).fetchall()
    return _decode_plan(row, outcomes)


def _previous_session(calendar_dates, selected_day):
    dates = sorted({_date(day) for day in calendar_dates if day < selected_day})
    return dates[-1] if dates else None


def view(archive_path, day, calendar_dates=None):
    day = _date(day)
    with closing(db.connect(archive_path)) as conn:
        if calendar_dates is None:
            settings = db.get_settings(conn)
            calendar_dates = set(settings.get("calendar_dates") or ()) | {
                row[0] for row in conn.execute("SELECT date FROM days WHERE status='ok'")
            }
        previous_day = _previous_session(calendar_dates, day)
        current = conn.execute("SELECT * FROM review_plans WHERE date=?", (day,)).fetchone()
        previous = conn.execute("SELECT * FROM review_plans WHERE date=?", (previous_day,)).fetchone() if previous_day else None
        current_outcomes = conn.execute("SELECT code,status,evidence,updated_at FROM review_outcomes WHERE plan_date=?", (day,)).fetchall()
        previous_outcomes = conn.execute("SELECT code,status,evidence,updated_at FROM review_outcomes WHERE plan_date=?", (previous_day,)).fetchall() if previous_day else []
    current_plan = _decode_plan(current, current_outcomes)
    previous_plan = _decode_plan(previous, previous_outcomes)
    return {"date": day, "current_plan": current_plan,
            "previous_plan": _attach_coverage(previous_plan, archive_path, day)}


def save_outcome(archive_path, plan_day, outcome_day, code, payload, calendar_dates=None):
    plan_day, outcome_day = _date(plan_day), _date(outcome_day)
    if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
        raise ValueError("证券代码应为六位数字")
    if not isinstance(payload, dict) or payload.get("status") not in OUTCOME_STATES:
        raise ValueError("复核状态无效")
    evidence = _text(payload.get("evidence", ""), "核验依据", 1000)
    with closing(db.connect(archive_path)) as conn:
        if calendar_dates is None:
            settings = db.get_settings(conn)
            calendar_dates = set(settings.get("calendar_dates") or ()) | {
                row[0] for row in conn.execute("SELECT date FROM days WHERE status='ok'")
            }
        next_day = next((day for day in sorted({_date(item) for item in calendar_dates}) if day > plan_day), None)
        plan = conn.execute("SELECT candidates_json FROM review_plans WHERE date=?", (plan_day,)).fetchone()
        if not plan or code not in {item["code"] for item in json.loads(plan[0])}:
            raise ValueError("证券不在该日预案候选中")
        if outcome_day != next_day:
            raise ValueError("核验日期必须是预案后的下一个交易日")
    now = db.now_iso()
    with closing(db.connect(archive_path)) as conn, conn:
        conn.execute("INSERT INTO review_outcomes VALUES (?,?,?,?,?,?) "
                     "ON CONFLICT(plan_date,outcome_date,code) DO UPDATE SET status=excluded.status, "
                     "evidence=excluded.evidence, updated_at=excluded.updated_at",
                     (plan_day, outcome_day, code, payload["status"], evidence, now))
    return {"plan_date": plan_day, "date": outcome_day, "code": code,
            "status": payload["status"], "evidence": evidence, "updated_at": now}
