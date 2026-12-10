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
    coverage = {code: {"auction": "missing", "minutes": "missing"} for code in codes}
    if not cache_path.is_file() or not codes:
        return coverage
    placeholders = ",".join("?" for _ in codes)
    uri = cache_path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "auctions" in tables:
            for code, status, fetched_at in conn.execute(
                    f"SELECT code,status,fetched_at FROM auctions WHERE date=? AND code IN ({placeholders})",
                    [day, *codes]):
                coverage[code]["auction"] = status
                coverage[code]["auction_fetched_at"] = fetched_at
        if "sessions" in tables:
            for code, status, fetched_at in conn.execute(
                    f"SELECT code,status,fetched_at FROM sessions WHERE date=? AND code IN ({placeholders})",
                    [day, *codes]):
                coverage[code]["minutes"] = status
                coverage[code]["minutes_fetched_at"] = fetched_at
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
