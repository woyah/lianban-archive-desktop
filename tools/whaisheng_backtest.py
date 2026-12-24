#!/usr/bin/env python3
"""Walk-forward backtests for a ladder-and-relative-strength decision proxy.

The market-data path is read-only. A separate CSV can preserve an author's
self-reported actions without inventing fills, prices, or account returns.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
import csv
import json
from pathlib import Path
import random
import sqlite3
import sys
from typing import Iterable


DEFAULT_SOURCE = "选股宝公开涨停池"
DEFAULT_START = "2025-12-01"
DEFAULT_END = "2026-12-09"
TRADE_ACTIONS = {
    "buy", "sell", "hold", "order_unfilled", "order_pending",
    "no_trade", "watch_only", "position_result",
}
TRADE_COLUMNS = {
    "post_date", "trade_date", "name_original", "code", "position_id", "action",
    "state", "entry_change_pct", "reported_return_pct", "source_url",
    "source_note",
}


@dataclass(frozen=True)
class Event:
    code: str
    name: str
    boards: int
    first_time: str | None
    open_times: int | None


@dataclass(frozen=True)
class Day:
    date: str
    source: str
    status: str
    declared_count: int | None
    note: str
    fetched_at: str | None
    events: tuple[Event, ...]


def _iso_day(value: str, label: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 必须是 YYYY-MM-DD") from exc


def _number(value: str | None, label: str, allow_blank: bool = True) -> float | None:
    if value is None or value.strip() == "":
        if allow_blank:
            return None
        raise ValueError(f"{label} 不能为空")
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label} 不是数字: {value}") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{label} 不是有限数字")
    return number


def load_trade_ledger(path: Path) -> list[dict[str, str | float | None]]:
    """Read actions exactly as reported; never infer fills from a later quote."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError(f"交易台账缺少 CSV 表头: {path}")
        missing = sorted(TRADE_COLUMNS - set(reader.fieldnames))
        if missing:
            raise ValueError("交易台账缺少字段: " + ", ".join(missing))
        rows = []
        for line_number, raw in enumerate(reader, start=2):
            row = {key: (raw.get(key) or "").strip() for key in reader.fieldnames}
            if not any(row.values()):
                continue
            if row["post_date"]:
                row["post_date"] = _iso_day(row["post_date"], f"第 {line_number} 行发帖日期")
            if row["trade_date"]:
                row["trade_date"] = _iso_day(row["trade_date"], f"第 {line_number} 行操作日期")
            if row["action"] not in TRADE_ACTIONS:
                raise ValueError(f"第 {line_number} 行动作无效: {row['action']}")
            if not row["name_original"]:
                raise ValueError(f"第 {line_number} 行缺少原帖中的标的写法")
            row["entry_change_pct"] = _number(row.get("entry_change_pct"), f"第 {line_number} 行买入涨幅")
            row["reported_return_pct"] = _number(row.get("reported_return_pct"), f"第 {line_number} 行自述收益")
            rows.append(row)
    return rows


def load_indexed_inventory(path: Path) -> list[dict[str, str]]:
    """Load the expanded public-post inventory without treating matches as fills."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"id", "trade_date", "name_original", "code", "action", "state", "sourceUrl", "excerpt"}
        if not reader.fieldnames or not required <= set(reader.fieldnames):
            raise ValueError("索引交易库存缺少必需字段")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def summarize_trade_ledger(rows: list[dict[str, str | float | None]]) -> dict:
    actions = Counter(str(row["action"]) for row in rows)
    states = Counter(str(row["state"]) for row in rows if row["state"])
    reported = [row for row in rows if row["reported_return_pct"] is not None]
    realized = [row for row in reported if row["state"] in {"closed", "realized"}]
    mark_to_market = [row for row in reported if row["state"] == "mark_to_market"]

    def return_stats(items):
        values = [float(row["reported_return_pct"]) for row in items]
        return {
            "n": len(values),
            "positive": sum(value > 0 for value in values),
            "non_positive": sum(value <= 0 for value in values),
            "mean_pct": round(sum(values) / len(values), 4) if values else None,
            "median_pct": round(sorted(values)[len(values) // 2] if len(values) % 2 else
                                (sorted(values)[len(values) // 2 - 1] + sorted(values)[len(values) // 2]) / 2, 4)
            if values else None,
        }

    dated = [str(row["trade_date"]) for row in rows if row["trade_date"]]
    position_ids = {str(row.get("position_id") or "").strip() for row in rows}
    position_ids.discard("")
    return {
        "record_count": len(rows),
        "linked_position_count": len(position_ids),
        "rows_without_position_id": sum(not str(row.get("position_id") or "").strip() for row in rows),
        "actions": dict(sorted(actions.items())),
        "states": dict(sorted(states.items())),
        "trade_date_range": [min(dated), max(dated)] if dated else None,
        "rows_without_trade_date": sum(not row["trade_date"] for row in rows),
        "self_reported_closed_returns": return_stats(realized),
        "self_reported_mark_to_market_returns": return_stats(mark_to_market),
        "reported_return_rows_without_realized_status": sum(
            row["state"] not in {"closed", "realized", "mark_to_market"} for row in reported
        ),
    }


def score_reported_buys(rows: list[dict[str, str | float | None]], days: list[Day], all_dates: list[str],
                        source: str, excluded: set[str]) -> dict:
    """Score only limit-up-ladder outcomes for explicitly filled, dated buys.

    This is not a P&L simulation. A missing row on a successful, complete next
    day is a ladder non-promotion; missing entry/next-day coverage is unscorable.
    """
    day_by_date = {day.date: day for day in days}
    following = _successor_dates(all_dates)
    results = []
    for row in rows:
        if row["action"] != "buy" or row["state"] not in {"filled", "filled_later_confirmed"}:
            continue
        trade_date = str(row["trade_date"] or "")
        code = str(row["code"] or "")
        result = {
            "trade_date": trade_date or None,
            "code": code or None,
            "name": row["name_original"],
            "status": "unscorable",
            "reason": None,
            "entry_boards": None,
            "verification_date": None,
            "next_boards": None,
        }
        if not trade_date or not code:
            result["reason"] = "self-report lacks a precise trade date or stock code"
            results.append(result)
            continue
        entry_day = day_by_date.get(trade_date)
        if not _is_usable(entry_day, excluded):
            result["reason"] = "entry date lacks a successful, complete, non-excluded same-source pool"
            results.append(result)
            continue
        entry_event = next((event for event in entry_day.events if event.code == code), None)
        if entry_event is None:
            result["reason"] = "stock was not in this source's limit-up pool on the reported entry date"
            results.append(result)
            continue
        verification_date = following.get(trade_date)
        next_day = day_by_date.get(verification_date or "")
        if not _is_usable(next_day, excluded):
            result["reason"] = "next trading date lacks a successful, complete, non-excluded same-source pool"
            results.append(result)
            continue
        next_event = next((event for event in next_day.events if event.code == code), None)
        result["entry_boards"] = entry_event.boards
        result["verification_date"] = next_day.date
        result["next_boards"] = next_event.boards if next_event else None
        result["status"] = "promoted" if next_event is not None and next_event.boards >= entry_event.boards + 1 else "not_promoted"
        results.append(result)
    scored = [row for row in results if row["status"] in {"promoted", "not_promoted"}]
    promoted = sum(row["status"] == "promoted" for row in scored)
    return {
        "reported_filled_buy_rows": len(results),
        "scored": len(scored),
        "promoted": promoted,
        "not_promoted": len(scored) - promoted,
        "promotion_rate": round(promoted / len(scored), 6) if scored else None,
        "unscorable": len(results) - len(scored),
        "rows": results,
        "outcome_definition": "next same-source complete day has boards >= entry-day boards + 1",
        "account_return": None,
    }


def score_indexed_buy_followups(rows: list[dict[str, str]], days: list[Day], all_dates: list[str],
                                excluded: set[str]) -> dict:
    """Score the broader indexed inventory's dated/code-matched buy rows.

    Each locator row is kept as an independent public statement. Duplicate
    post/stock/date rows are de-duplicated only when they are literally the same
    inventory id, stock code and trade date. Unnamed, undated, or incomplete
    source days remain unscorable.
    """
    day_by_date = {day.date: day for day in days}
    following = _successor_dates(all_dates)
    events_by_day = {day.date: {event.code: event for event in day.events} for day in days}
    seen = set(); scored = []; unscorable = []
    for row in rows:
        if row.get("action") != "buy" or not row.get("code") or not row.get("trade_date"):
            continue
        key = (row.get("id", ""), row["code"], row["trade_date"])
        if key in seen:
            continue
        seen.add(key)
        day = day_by_date.get(row["trade_date"]); next_date = following.get(row["trade_date"]); next_day = day_by_date.get(next_date or "")
        reason = None
        if not _is_usable(day, excluded) or not _is_usable(next_day, excluded):
            reason = "买入日或次日缺少同源成功且完整的涨停池"
        else:
            entry = events_by_day[day.date].get(row["code"])
            if entry is None:
                reason = "股票不在买入日同源涨停池"
        if reason:
            unscorable.append({"id": row.get("id"), "trade_date": row.get("trade_date"), "code": row.get("code"), "name": row.get("name_original"), "reason": reason})
            continue
        next_event = events_by_day[next_day.date].get(row["code"])
        item = {"id": row.get("id"), "trade_date": day.date, "verification_date": next_day.date,
                "code": row["code"], "name": row.get("name_original"), "entry_boards": entry.boards,
                "next_boards": next_event.boards if next_event else None,
                "promoted": bool(next_event and next_event.boards >= entry.boards + 1)}
        scored.append(item)
    return {"inventory_buy_rows": len(scored) + len(unscorable), "scored": len(scored),
            "promoted": sum(item["promoted"] for item in scored),
            "not_promoted": sum(not item["promoted"] for item in scored),
            "promotion_rate": round(sum(item["promoted"] for item in scored) / len(scored), 6) if scored else None,
            "unscorable": len(unscorable), "rows": scored, "unscorable_rows": unscorable,
            "outcome_definition": "next same-source complete day has boards >= entry-day boards + 1"}


def _read_connection(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    conn = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def load_market_days(archive: Path, source: str) -> tuple[list[Day], list[str]]:
    """Read successful and failed date rows without creating or migrating tables."""
    with closing(_read_connection(archive)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"days", "events"} <= tables:
            raise ValueError("档案缺少 days 或 events 表")
        all_dates = [row[0] for row in conn.execute("SELECT DISTINCT date FROM days ORDER BY date")]
        day_rows = conn.execute(
            "SELECT date,status,source,count,note,fetched_at FROM days WHERE source=? ORDER BY date", (source,)
        ).fetchall()
        by_date = {}
        for row in day_rows:
            event_rows = conn.execute(
                "SELECT code,name,boards,first_time,open_times FROM events WHERE date=? AND source=? ORDER BY code",
                (row["date"], source),
            ).fetchall()
            events = tuple(Event(
                code=str(event["code"]), name=str(event["name"]), boards=int(event["boards"]),
                first_time=event["first_time"], open_times=event["open_times"],
            ) for event in event_rows)
            by_date[row["date"]] = Day(
                date=row["date"], source=source, status=row["status"],
                declared_count=row["count"], note=row["note"] or "", fetched_at=row["fetched_at"], events=events,
            )
    return list(by_date.values()), all_dates


def _is_usable(day: Day | None, excluded: set[str]) -> bool:
    if day is None or day.date in excluded or day.status != "ok":
        return False
    return day.declared_count is not None and day.declared_count == len(day.events)


def _successor_dates(all_dates: list[str]) -> dict[str, str]:
    return {current: following for current, following in zip(all_dates, all_dates[1:])}


def _transition_pairs(days: list[Day], all_dates: list[str], excluded: set[str]) -> list[tuple[Day, Day]]:
    by_date = {day.date: day for day in days}
    following = _successor_dates(all_dates)
    pairs = []
    for day in days:
        next_day = by_date.get(following.get(day.date, ""))
        if _is_usable(day, excluded) and _is_usable(next_day, excluded):
            pairs.append((day, next_day))
    return pairs


def _board_transition_prior(pairs: list[tuple[Day, Day]], board: int, window_pairs: int) -> dict:
    relevant = pairs[-window_pairs:]
    denominator = numerator = 0
    for current, following in relevant:
        next_by_code = {event.code: event for event in following.events}
        for event in current.events:
            if event.boards != board:
                continue
            denominator += 1
            later = next_by_code.get(event.code)
            if later is not None and later.boards >= board + 1:
                numerator += 1
    return {
        "promoted": numerator,
        "eligible": denominator,
        "raw_rate": numerator / denominator if denominator else None,
        # Jeffreys-style smoothing prevents a single success/failure from 1–2
        # observations becoming a hard 100%/0% forecast.
        "smoothed_rate": (numerator + 0.5) / (denominator + 1) if denominator else 0.5,
        "pair_count": len(relevant),
    }


def _percentile_scores(values: list[float | str | None], *, lower_is_better: bool) -> list[float | None]:
    available = [(index, value) for index, value in enumerate(values) if value is not None]
    if not available:
        return [None] * len(values)
    ordered = sorted(value for _, value in available)
    if len(ordered) == 1 or ordered[0] == ordered[-1]:
        return [0.5 if value is not None else None for value in values]
    scores = [None] * len(values)
    for index, value in available:
        first = ordered.index(value)
        last = len(ordered) - 1 - ordered[::-1].index(value)
        percentile = (first + last) / 2 / (len(ordered) - 1)
        scores[index] = 1 - percentile if lower_is_better else percentile
    return scores


def _market_regime(day: Day, days: list[Day], all_dates: list[str], excluded: set[str]) -> tuple[str, bool, dict[str, int]]:
    by_date = {item.date: item for item in days}
    date_order = list(all_dates)
    index = date_order.index(day.date)
    prior_dates = date_order[max(0, index - 2):index]
    history = [by_date.get(item) for item in prior_dates]
    if len(history) < 2 or any(not _is_usable(item, excluded) for item in history):
        return "unknown", False, {}
    previous_heights = [max((event.boards for event in item.events), default=0) for item in history]
    today_height = max((event.boards for event in day.events), default=0)
    heights = previous_heights + [today_height]
    if heights[-1] > heights[0] and all(a <= b for a, b in zip(heights, heights[1:])):
        regime = "rising"
    elif heights[-1] < heights[0] and all(a >= b for a, b in zip(heights, heights[1:])):
        regime = "falling"
    elif all(height == heights[0] for height in heights):
        regime = "flat"
    else:
        regime = "mixed"
    return regime, True, {item.date: height for item, height in zip(history + [day], heights)}


def _candidate_features(day: Day, pairs_before: list[tuple[Day, Day]], history_days: list[Day], window_pairs: int, regime: str):
    candidates = [event for event in day.events if event.boards >= 2]
    if not candidates:
        return []
    seal_scores_by_code = {}
    board_groups = {}
    for event in candidates:
        board_groups.setdefault(event.boards, []).append(event)
    for peers in board_groups.values():
        first_scores = _percentile_scores([event.first_time for event in peers], lower_is_better=True)
        open_scores = _percentile_scores([float(event.open_times) if event.open_times is not None else None
                                          for event in peers], lower_is_better=True)
        for index, event in enumerate(peers):
            seal_parts = [score for score in (first_scores[index], open_scores[index]) if score is not None]
            seal_scores_by_code[event.code] = sum(seal_parts) / len(seal_parts) if seal_parts else 0.5
    max_boards = max(event.boards for event in day.events)
    historical = history_days[-3:]
    by_code = {}
    for earlier in historical:
        for event in earlier.events:
            if event.boards >= 2:
                by_code[event.code] = by_code.get(event.code, 0) + 1
    history_available = len(historical) == 3
    features = []
    for event in candidates:
        prior = _board_transition_prior(pairs_before, event.boards, window_pairs)
        recurrence_count = by_code.get(event.code, 0) if history_available else None
        recurrence_score = min(recurrence_count / 2, 1.0) if recurrence_count is not None else 0.5
        seal_score = seal_scores_by_code[event.code]
        established_core = recurrence_count >= 2 if recurrence_count is not None else None
        newly_topped = event.boards == max_boards and established_core is False
        penalty = 0.10 if regime == "falling" and newly_topped else 0.0
        framework_score = 0.35 * prior["smoothed_rate"] + 0.35 * seal_score + 0.30 * recurrence_score - penalty
        features.append({
            "event": event,
            "transition": prior,
            "seal_score": seal_score,
            "recurrence_count": recurrence_count,
            "established_core": established_core,
            "newly_topped": newly_topped,
            "framework_score": framework_score,
        })
    return features


def _rank(features: list[dict], strategy: str) -> list[dict]:
    if strategy == "height_only":
        return sorted(features, key=lambda item: (
            -item["event"].boards,
            item["event"].first_time is None,
            item["event"].first_time or "99:99:99",
            item["event"].open_times is None,
            item["event"].open_times if item["event"].open_times is not None else 10**9,
            item["event"].code,
        ))
    if strategy == "ladder_rate":
        return sorted(features, key=lambda item: (
            -item["transition"]["smoothed_rate"],
            -item["event"].boards,
            -item["seal_score"],
            item["event"].code,
        ))
    if strategy == "framework_proxy":
        return sorted(features, key=lambda item: (
            -item["framework_score"],
            -item["seal_score"],
            -item["event"].boards,
            item["event"].code,
        ))
    raise ValueError(f"未知策略: {strategy}")


def _metrics(scored_days: list[dict], strategy: str, pick_count: int) -> dict:
    chosen = [candidate for day in scored_days for candidate in day[strategy]]
    all_candidates = [candidate for day in scored_days for candidate in day["all_candidates"]]
    selected_promoted = sum(candidate["promoted"] for candidate in chosen)
    natural_promoted = sum(candidate["promoted"] for candidate in all_candidates)
    selected_total = len(chosen)
    natural_total = len(all_candidates)
    hit_days = sum(any(candidate["promoted"] for candidate in day[strategy]) for day in scored_days)
    metrics = {
        "k": pick_count,
        "scored_days": len(scored_days),
        "selected_candidates": selected_total,
        "selected_promotions": selected_promoted,
        "precision_at_k": round(selected_promoted / selected_total, 6) if selected_total else None,
        "hit_days": hit_days,
        "hit_day_rate_at_k": round(hit_days / len(scored_days), 6) if scored_days else None,
        "all_candidates": natural_total,
        "all_promotions": natural_promoted,
        "natural_promotion_rate": round(natural_promoted / natural_total, 6) if natural_total else None,
        "lift_at_k": round((selected_promoted / selected_total) / (natural_promoted / natural_total), 6)
        if selected_total and natural_total and natural_promoted else None,
        "recall_at_k": round(selected_promoted / natural_promoted, 6) if natural_promoted else None,
    }
    if pick_count == 3:
        metrics.update({
            "precision_at_3": metrics["precision_at_k"],
            "hit_day_rate_at_3": metrics["hit_day_rate_at_k"],
            "lift_at_3": metrics["lift_at_k"],
            "recall_at_3": metrics["recall_at_k"],
        })
    return metrics


def _paired_day_bootstrap(scored_days: list[dict], *, repetitions: int, seed: int) -> dict:
    if not scored_days:
        return {"days": 0, "repetitions": repetitions, "precision_delta_pp": None,
                "precision_delta_95pct_ci_pp": [None, None], "hit_day_delta_pp": None,
                "hit_day_delta_95pct_ci_pp": [None, None]}

    def daily_values(day):
        baseline = day["height_only"]
        framework = day["framework_proxy"]
        baseline_precision = sum(candidate["promoted"] for candidate in baseline) / len(baseline) if baseline else 0.0
        framework_precision = sum(candidate["promoted"] for candidate in framework) / len(framework) if framework else 0.0
        baseline_hit = float(any(candidate["promoted"] for candidate in baseline))
        framework_hit = float(any(candidate["promoted"] for candidate in framework))
        return framework_precision - baseline_precision, framework_hit - baseline_hit

    differences = [daily_values(day) for day in scored_days]
    rng = random.Random(seed)
    precision_samples, hit_samples = [], []
    count = len(scored_days)
    for _ in range(repetitions):
        sample = [differences[rng.randrange(count)] for _ in range(count)]
        precision_samples.append(sum(item[0] for item in sample) / count)
        hit_samples.append(sum(item[1] for item in sample) / count)

    def interval(values):
        ordered = sorted(values)
        return [round(ordered[int(0.025 * (len(ordered) - 1))] * 100, 4),
                round(ordered[int(0.975 * (len(ordered) - 1))] * 100, 4)]

    precision_delta = sum(item[0] for item in differences) / count
    hit_delta = sum(item[1] for item in differences) / count
    return {
        "days": count,
        "repetitions": repetitions,
        "sampling_unit": "trading day; paired resampling of both strategies",
        "precision_delta_pp": round(precision_delta * 100, 4),
        "precision_delta_95pct_ci_pp": interval(precision_samples),
        "hit_day_delta_pp": round(hit_delta * 100, 4),
        "hit_day_delta_95pct_ci_pp": interval(hit_samples),
    }


def run_backtest(days: list[Day], all_dates: list[str], *, start_date: str, end_date: str,
                 windows: Iterable[int], pick_count: int, exclude_dates: set[str]) -> dict:
    windows = list(windows)
    day_by_date = {day.date: day for day in days}
    following = _successor_dates(all_dates)
    pairs = _transition_pairs(days, all_dates, exclude_dates)
    pair_by_current = {current.date: (current, next_day) for current, next_day in pairs}
    in_range_source_days = [day for day in days if start_date <= day.date <= end_date]
    quality_problems = []
    for day in in_range_source_days:
        if day.status != "ok":
            quality_problems.append({"date": day.date, "reason": f"status={day.status}", "note": day.note,
                                     "fetched_at": day.fetched_at})
        elif day.declared_count != len(day.events):
            quality_problems.append({"date": day.date, "reason": "declared count differs from event rows",
                                     "declared_count": day.declared_count, "event_rows": len(day.events),
                                     "fetched_at": day.fetched_at})
        elif day.date in exclude_dates:
            quality_problems.append({"date": day.date, "reason": "manual quality exclusion",
                                     "declared_count": day.declared_count, "fetched_at": day.fetched_at,
                                     "note": day.note})
    summary = {"source": days[0].source if days else None, "start_date": start_date, "end_date": end_date,
               "excluded_dates": sorted(exclude_dates), "strategy_definitions": {
                   "height_only": "前三名优先取当前最高板，再按首次封板时间和开板次数排序",
                   "ladder_rate": "按该板位过去 N 个同源相邻交易日对的平滑晋级率排序，高板仅作并列次序",
                   "framework_proxy": "35%同板位滚动晋级率 + 35%当日封板质量 + 30%近三日核心延续；高度连续压缩时惩罚刚创新高",
               }, "archive_coverage": {
                   "source_days": len(in_range_source_days),
                   "first_source_day": min((day.date for day in in_range_source_days), default=None),
                   "last_source_day": max((day.date for day in in_range_source_days), default=None),
                   "first_fetched_at": min((day.fetched_at for day in in_range_source_days if day.fetched_at), default=None),
                   "last_fetched_at": max((day.fetched_at for day in in_range_source_days if day.fetched_at), default=None),
                   "quality_problems": quality_problems,
               }, "runs": {}}
    for window_pairs in windows:
        if window_pairs < 1:
            raise ValueError("晋级率窗口必须至少为 1 个相邻交易日对")
        scored_days = []
        eligible_days = 0
        gap_days = 0
        for current_date in all_dates:
            if not start_date <= current_date <= end_date:
                continue
            day = day_by_date.get(current_date)
            if day is None or day.source != (days[0].source if days else None):
                continue
            eligible_days += 1
            if not _is_usable(day, exclude_dates):
                gap_days += 1
                continue
            pair = pair_by_current.get(current_date)
            if pair is None:
                gap_days += 1
                continue
            next_day = pair[1]
            regime, has_regime, _ = _market_regime(day, days, all_dates, exclude_dates)
            date_index = all_dates.index(current_date)
            prior_dates = all_dates[:date_index]
            last_three_session_dates = prior_dates[-3:]
            contiguous_history = len(last_three_session_dates) == 3
            usable_prior_days = [day_by_date.get(prior) for prior in last_three_session_dates]
            contiguous_history = contiguous_history and all(
                item is not None and item.source == day.source and _is_usable(item, exclude_dates)
                for item in usable_prior_days
            )
            if not contiguous_history:
                usable_prior_days = []
            prior_pairs = [(before, after) for before, after in pairs if before.date < current_date]
            market_max_board = max((event.boards for event in day.events), default=0)
            board_tier_priors = {
                str(board): _board_transition_prior(prior_pairs, board, window_pairs)
                for board in range(1, market_max_board + 1)
            }
            features = _candidate_features(day, prior_pairs, usable_prior_days, window_pairs, regime)
            next_by_code = {event.code: event for event in next_day.events}
            outcome_rows = []
            for item in features:
                event = item["event"]
                later = next_by_code.get(event.code)
                promoted = later is not None and later.boards >= event.boards + 1
                outcome_rows.append({
                    "code": event.code,
                    "name": event.name,
                    "boards": event.boards,
                    "promoted": promoted,
                    "next_boards": later.boards if later is not None else None,
                    "transition_rate": round(item["transition"]["smoothed_rate"], 6),
                    "transition_n": item["transition"]["eligible"],
                    "seal_score": round(item["seal_score"], 6),
                    "recurrence_count": item["recurrence_count"],
                    "established_core": item["established_core"],
                    "newly_topped": item["newly_topped"],
                    "framework_score": round(item["framework_score"], 6),
                })
            rank_lists = {strategy: _rank(features, strategy)[:pick_count]
                          for strategy in ("height_only", "ladder_rate", "framework_proxy")}
            converted = {strategy: [{**next(row for row in outcome_rows if row["code"] == item["event"].code)}
                                     for item in ranked]
                         for strategy, ranked in rank_lists.items()}
            scored_days.append({"date": current_date, "next_date": next_day.date,
                                "regime": regime if has_regime else "unknown",
                                "board_tier_priors": board_tier_priors,
                                "all_candidates": outcome_rows, **converted})
        regimes = {}
        for regime in ("rising", "flat", "falling", "mixed", "unknown"):
            regime_days = [day for day in scored_days if day["regime"] == regime]
            regimes[regime] = {
                strategy: _metrics(regime_days, strategy, pick_count)
                for strategy in ("height_only", "ladder_rate", "framework_proxy")
            }
        months = sorted({day["date"][:7] for day in scored_days})
        by_month = {
            month: {
                strategy: _metrics([day for day in scored_days if day["date"].startswith(month)], strategy, pick_count)
                for strategy in ("height_only", "framework_proxy")
            }
            for month in months
        }
        summary["runs"][str(window_pairs)] = {
            "window_pairs": window_pairs,
            "eligible_dates": eligible_days,
            "unscorable_dates": gap_days,
            "metrics": {strategy: _metrics(scored_days, strategy, pick_count)
                        for strategy in ("height_only", "ladder_rate", "framework_proxy")},
            "framework_proxy_vs_height_only_paired_day_bootstrap": _paired_day_bootstrap(
                scored_days, repetitions=2000, seed=20261224 + window_pairs),
            "metrics_by_market_height_regime": regimes,
            "height_only_vs_framework_proxy_by_month": by_month,
            "daily": scored_days,
        }
    latest_day = max((day for day in in_range_source_days if _is_usable(day, exclude_dates)),
                     key=lambda item: item.date, default=None)
    if latest_day is not None:
        latest_pairs_before = [(before, after) for before, after in pairs if before.date < latest_day.date]
        latest_max_board = max((event.boards for event in latest_day.events), default=0)
        recent_valid_days = sorted(
            (day for day in in_range_source_days if day.date <= latest_day.date and _is_usable(day, exclude_dates)),
            key=lambda item: item.date,
        )[-5:]
        next_day = day_by_date.get(following.get(latest_day.date, ""))
        summary["latest_observed_ladder_snapshot"] = {
            "date": latest_day.date,
            "source": latest_day.source,
            "fetched_at": latest_day.fetched_at,
            "market_max_board": latest_max_board,
            "recent_market_heights": [
                {"date": day.date, "max_board": max((event.boards for event in day.events), default=0)}
                for day in recent_valid_days
            ],
            "tier_rates_by_window": {
                str(window_pairs): {
                    f"{board}_to_{board + 1}": _board_transition_prior(latest_pairs_before, board, window_pairs)
                    for board in range(1, latest_max_board + 1)
                }
                for window_pairs in windows
            },
            "scoring_status": "descriptive only; no complete, non-excluded next-day pool exists for this source"
            if not _is_usable(next_day, exclude_dates)
            else "descriptive only; next-day outcomes are kept in daily backtest rows",
        }
    return summary


def resolve_archive(value: str | None) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    import database  # Project path resolver; it only reads the current storage choice.
    return Path(database.local_db_path()).resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", help="既有 archive.sqlite3；省略时使用 database.local_db_path()")
    parser.add_argument("--trades", type=Path, help="可选的作者自述操作 CSV 台账")
    parser.add_argument("--indexed-inventory", type=Path, help="可选的扩展原帖操作库存 CSV")
    parser.add_argument("--source", default=DEFAULT_SOURCE, help=f"单一行情来源；默认 {DEFAULT_SOURCE}")
    parser.add_argument("--start-date", default=DEFAULT_START)
    parser.add_argument("--end-date", default=DEFAULT_END)
    parser.add_argument("--windows", default="5,10,20", help="滚动梯队样本窗口，相邻成功交易日对数")
    parser.add_argument("--pick-count", type=int, default=3)
    parser.add_argument("--exclude-date", action="append", default=[], help="已知异常日期，可重复传入")
    parser.add_argument("--json-out", type=Path, help="可选 JSON 输出路径；不写数据库")
    args = parser.parse_args(argv)
    start_date = _iso_day(args.start_date, "开始日期")
    end_date = _iso_day(args.end_date, "结束日期")
    if start_date > end_date or args.pick_count < 1:
        raise SystemExit("日期范围或 pick-count 无效")
    windows = [int(value.strip()) for value in args.windows.split(",") if value.strip()]
    if not windows or any(value < 1 for value in windows):
        raise SystemExit("windows 需是一个或多个正整数")
    excluded = {_iso_day(value, "排除日期") for value in args.exclude_date}
    archive = resolve_archive(args.archive)
    days, all_dates = load_market_days(archive, args.source)
    if not days:
        raise SystemExit(f"档案中没有来源为 {args.source!r} 的交易日")
    result = run_backtest(days, all_dates, start_date=start_date, end_date=end_date,
                          windows=windows, pick_count=args.pick_count, exclude_dates=excluded)
    if args.trades:
        trade_rows = load_trade_ledger(args.trades)
        result["self_reported_trade_ledger"] = summarize_trade_ledger(trade_rows)
        result["self_reported_buy_ladder_followups"] = score_reported_buys(
            trade_rows, days, all_dates, args.source, excluded)
    if args.indexed_inventory:
        inventory_rows = load_indexed_inventory(args.indexed_inventory)
        result["indexed_inventory_buy_ladder_followups"] = score_indexed_buy_followups(
            inventory_rows, days, all_dates, excluded)
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(rendered + "\n", encoding="utf-8")
        print(f"Wrote {args.json_out}")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
