"""Walk-forward backtests for frozen historical review anchors.

This module deliberately does not rewrite the archive.  It reads a frozen
historical-review run through SQLite's read-only URI, rebuilds the information
available at each review close, selects up to three non-one-price candidates,
and writes a reproducible JSON/CSV/Markdown report to a caller-supplied output
directory.

The backtest separates three questions:

* whether a candidate reached the next ladder (event accuracy);
* whether the selected set improved on the eligible candidate universe;
* whether the candidate had a normal execution window (a separate layer that
  is intentionally not inferred from a ladder event).

The model-selection step is walk-forward: a review date can only use completed
review-to-next-day pairs whose validation date is not later than that review
date.  No current or future outcome is used to build the current ranking.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import json
import math
import random
import re
import sqlite3
from contextlib import closing
from collections import Counter, defaultdict
from typing import Any, Iterable


STRATEGIES = ("boards", "ladder_rate", "quality", "combined")
DEFAULT_WINDOW_PAIRS = 10
DEFAULT_TRAIN_DAYS = 60
DEFAULT_MIN_TRAIN_DAYS = 30
BOOTSTRAP_SAMPLES = 1000


def open_readonly(path: Path) -> sqlite3.Connection:
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def parse_boards(value: Any) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    match = re.fullmatch(r"(\d+)天(\d+)板", value)
    if match and match.group(1) == match.group(2):
        return int(match.group(2))
    return None


def _date_key(value: str) -> date:
    return date.fromisoformat(value)


def _anchor(payload: dict[str, Any]) -> dict[str, Any] | None:
    anchors = payload.get("anchors") or []
    for item in anchors:
        if isinstance(item, dict) and "ladder_promotion" in str(item.get("anchor_id", "")):
            return item
    return None


def _family(anchor: dict[str, Any]) -> str:
    return str(anchor.get("source_family") or anchor.get("source") or "")


def _code_set(values: Any) -> set[str]:
    result: set[str] = set()
    if not isinstance(values, list):
        return result
    for value in values:
        if isinstance(value, str):
            result.add(value)
        elif isinstance(value, dict) and isinstance(value.get("code"), str):
            result.add(value["code"])
    return result


def _snapshot_complete(payload: dict[str, Any]) -> bool:
    records = payload.get("full_event_snapshot")
    if not isinstance(records, list) or not records:
        return False
    if payload.get("source_coverage_complete") is False:
        return False
    anchors = payload.get("anchors") or []
    if any(isinstance(item, dict) and item.get("source_coverage_complete") is False for item in anchors):
        return False
    observed = payload.get("source_chart_rows_count")
    total = payload.get("source_chart_total_rows")
    if observed is not None and total is not None:
        try:
            return int(observed) == int(total) == len(records)
        except (TypeError, ValueError):
            return False
    return True


def _snapshot(payload: dict[str, Any]) -> dict[str, int]:
    result: dict[str, int] = {}
    for item in payload.get("full_event_snapshot") or []:
        if not isinstance(item, dict) or not isinstance(item.get("code"), str):
            continue
        board = parse_boards(item.get("boards", item.get("corrected_boards")))
        if board is not None:
            result[item["code"]] = board
    return result


def _seconds(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"(\d{2}):(\d{2})(?::(\d{2}))?", value.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    second = int(match.group(3) or 0)
    return hour * 3600 + minute * 60 + second


def _quality(candidate: dict[str, Any]) -> tuple[float, dict[str, float | None]]:
    """Build an evidence-only quality score from review-day fields.

    Missing fields are neutral rather than negative.  This prevents a source
    that does not publish open-count data from being systematically punished.
    """
    parts: list[float] = []
    detail: dict[str, float | None] = {"seal_score": None, "open_score": None, "theme_score": None}
    first_time = _seconds(candidate.get("first_time"))
    if first_time is not None:
        # 09:30 is best; 15:00 is the least informative end of the session.
        detail["seal_score"] = max(0.0, min(1.0, 1 - (first_time - 9 * 3600 - 30 * 60) / (5.5 * 3600)))
        parts.append(float(detail["seal_score"]))
    opens = candidate.get("open_times")
    try:
        if opens is not None:
            open_count = max(0, int(opens))
            detail["open_score"] = 1.0 / (1.0 + open_count)
            parts.append(float(detail["open_score"]))
    except (TypeError, ValueError):
        pass
    if candidate.get("theme_assist") is not None:
        detail["theme_score"] = 1.0 if candidate.get("theme_assist") else 0.0
        parts.append(float(detail["theme_score"]))
    return (sum(parts) / len(parts) if parts else 0.5), detail


@dataclass
class Candidate:
    code: str
    name: str
    boards: int
    first_time: str | None
    open_times: int | None
    theme_assist: bool | None
    status: str
    quality: float = 0.5
    quality_detail: dict[str, float | None] = field(default_factory=dict)
    ladder_rate: float | None = None
    ladder_hits: int = 0
    ladder_sample: int = 0
    score: float = 0.0


@dataclass
class ReviewRow:
    day: str
    next_day: str | None
    source: str
    family: str
    anchor: dict[str, Any]
    candidates: list[Candidate]
    actual: dict[str, int]
    scorable: bool
    coverage: str
    regime: str
    market_height: int | None
    selected: list[Candidate] = field(default_factory=list)
    strategy: str = "combined"
    strategy_reason: str = ""
    pair_count: int = 0


@dataclass(frozen=True)
class PairStats:
    day: str
    next_day: str
    family: str
    hits: dict[int, int]
    samples: dict[int, int]


def _candidate_from_detail(detail: dict[str, Any], excluded: set[str]) -> Candidate | None:
    code = detail.get("code")
    boards = parse_boards(detail.get("boards"))
    if not isinstance(code, str) or boards is None or code in excluded:
        return None
    status = str(detail.get("candidate_status") or "")
    if status in {"large_one_price_watch_only", "excluded_locked_one_price"}:
        return None
    opens = detail.get("open_times")
    try:
        opens = int(opens) if opens is not None else None
    except (TypeError, ValueError):
        opens = None
    candidate = Candidate(
        code=code,
        name=str(detail.get("name") or ""),
        boards=boards,
        first_time=detail.get("first_time") or detail.get("observed_limit_time"),
        open_times=opens,
        theme_assist=detail.get("theme_assist") if isinstance(detail.get("theme_assist"), bool) else None,
        status=status,
    )
    candidate.quality, candidate.quality_detail = _quality({
        "first_time": candidate.first_time,
        "open_times": candidate.open_times,
        "theme_assist": candidate.theme_assist,
    })
    return candidate


def load_reviews(conn: sqlite3.Connection, run_id: str) -> list[ReviewRow]:
    rows: list[ReviewRow] = []
    for record in conn.execute(
        "SELECT date,payload_json FROM generated_daily_reviews WHERE run_id=? ORDER BY date",
        (run_id,),
    ):
        payload = json.loads(record["payload_json"])
        anchor = _anchor(payload)
        if anchor is None:
            continue
        excluded = _code_set(anchor.get("excluded_locked_one_price"))
        candidates = [
            candidate
            for detail in anchor.get("candidate_details") or []
            if isinstance(detail, dict)
            for candidate in [_candidate_from_detail(detail, excluded)]
            if candidate is not None
        ]
        market = anchor.get("market_height") or {}
        series = market.get("series") if isinstance(market, dict) else None
        height = None
        if isinstance(series, list) and series:
            height = parse_boards(series[-1].get("height")) if isinstance(series[-1], dict) else None
        next_day = anchor.get("next_trade_date")
        rows.append(ReviewRow(
            day=record["date"],
            next_day=next_day if isinstance(next_day, str) else None,
            source=str(anchor.get("source") or ""),
            family=_family(anchor),
            anchor=anchor,
            candidates=candidates,
            actual={},
            scorable=False,
            coverage="验证日未取得同源完整涨停池",
            regime=str(market.get("trend") or "unknown") if isinstance(market, dict) else "unknown",
            market_height=height,
        ))
    return rows


def attach_validation(conn: sqlite3.Connection, rows: list[ReviewRow]) -> None:
    for row in rows:
        if not row.next_day:
            row.coverage = "验证日未冻结"
            continue
        day = conn.execute("SELECT status,source,count FROM days WHERE date=?", (row.next_day,)).fetchone()
        if day is None:
            row.coverage = "验证日没有 days 记录"
            continue
        if day["status"] != "ok":
            row.coverage = f"验证日状态为 {day['status']}"
            continue
        if day["source"] != row.source:
            row.coverage = f"验证日来源不一致：{day['source']}"
            continue
        events = conn.execute("SELECT code,boards FROM events WHERE date=? AND source=?", (row.next_day, row.source)).fetchall()
        if day["count"] is not None and int(day["count"]) != len(events):
            row.coverage = f"同源池数量不完整：{len(events)}/{day['count']}"
            continue
        row.actual = {item["code"]: board for item in events if (board := parse_boards(item["boards"])) is not None}
        row.scorable = True
        row.coverage = f"{row.source} complete=True"


def build_pairs(rows: list[ReviewRow]) -> list[PairStats]:
    by_day = {row.day: row for row in rows}
    pairs: list[PairStats] = []
    for row in rows:
        if not row.next_day or row.next_day not in by_day or row.family != by_day[row.next_day].family:
            continue
        next_row = by_day[row.next_day]
        payload = row.anchor
        next_payload = next_row.anchor
        # Anchor-level snapshots are kept in the parent payload, not inside the
        # anchor itself, so callers attach them below when loading pair data.
        prev_snapshot = row.anchor.get("_snapshot")
        next_snapshot = next_row.anchor.get("_snapshot")
        if (not isinstance(prev_snapshot, dict) or not isinstance(next_snapshot, dict)
                or row.anchor.get("_snapshot_complete") is not True
                or next_row.anchor.get("_snapshot_complete") is not True):
            continue
        hits: dict[int, int] = Counter()
        samples: dict[int, int] = Counter()
        for code, board in prev_snapshot.items():
            samples[board] += 1
            if next_snapshot.get(code, -1) >= board + 1:
                hits[board] += 1
        pairs.append(PairStats(row.day, row.next_day, row.family, dict(hits), dict(samples)))
    return pairs


def attach_snapshots(conn: sqlite3.Connection, rows: list[ReviewRow], run_id: str) -> None:
    for row in rows:
        record = conn.execute(
            "SELECT payload_json FROM generated_daily_reviews WHERE run_id=? AND date=?",
            (run_id, row.day),
        ).fetchone()
        payload = json.loads(record["payload_json"]) if record else {}
        row.anchor["_snapshot"] = _snapshot(payload)
        row.anchor["_snapshot_complete"] = _snapshot_complete(payload)


def _prior_pairs(pairs: list[PairStats], row: ReviewRow, window_pairs: int) -> list[PairStats]:
    eligible = [pair for pair in pairs if pair.family == row.family and pair.next_day <= row.day]
    return eligible[-window_pairs:]


def _rate_stats(prior: list[PairStats]) -> tuple[dict[int, tuple[int, int]], float]:
    hits: Counter[int] = Counter()
    samples: Counter[int] = Counter()
    for pair in prior:
        hits.update(pair.hits)
        samples.update(pair.samples)
    total_hits, total_samples = sum(hits.values()), sum(samples.values())
    global_rate = (total_hits + 1) / (total_samples + 2) if total_samples else 0.5
    return {board: (hits[board], samples[board]) for board in samples}, global_rate


def _candidate_features(row: ReviewRow, prior: list[PairStats]) -> list[Candidate]:
    stats, global_rate = _rate_stats(prior)
    for candidate in row.candidates:
        hit, sample = stats.get(candidate.boards, (0, 0))
        # Shrink thin ladder samples toward the rolling global rate.  The
        # smoothing strength is fixed before the walk-forward run.
        candidate.ladder_rate = (hit + global_rate * 10) / (sample + 10)
        candidate.ladder_hits = hit
        candidate.ladder_sample = sample
    row.pair_count = len(prior)
    return row.candidates


def _rank_key(candidate: Candidate, strategy: str, row: ReviewRow) -> tuple[float, ...]:
    rate = candidate.ladder_rate if candidate.ladder_rate is not None else 0.5
    board = min(candidate.boards, 8) / 8
    quality = candidate.quality
    theme = 1.0 if candidate.theme_assist else 0.0
    if strategy == "boards":
        return (board, quality, rate, theme)
    if strategy == "ladder_rate":
        return (rate, quality, board, theme)
    if strategy == "quality":
        return (quality, rate, board, theme)
    # The evidence-quality-first combination is deliberately conservative:
    # market-height state remains a reported segmentation variable instead of
    # a hard penalty that would discard the current highest board by default.
    return (0.55 * quality + 0.25 * rate + 0.15 * board + 0.05 * theme,
            rate, quality, board, theme)


def rank_candidates(row: ReviewRow, strategy: str, limit: int = 3) -> list[Candidate]:
    ranked = sorted(
        row.candidates,
        key=lambda candidate: (
            tuple(-value for value in _rank_key(candidate, strategy, row)),
            candidate.open_times if candidate.open_times is not None else 999,
            candidate.first_time or "99:99:99",
            candidate.code,
        ),
    )
    return ranked[: max(0, min(limit, len(ranked)))]


def _outcome_codes(row: ReviewRow) -> set[str]:
    return {
        candidate.code
        for candidate in row.candidates
        if row.actual.get(candidate.code, -1) >= candidate.boards + 1
    }


def _strategy_score(rows: Iterable[ReviewRow], strategy: str) -> tuple[int, int, int, int]:
    slots = hits = any_hits = rank1 = 0
    for row in rows:
        if not row.scorable:
            continue
        selected = rank_candidates(row, strategy)
        outcomes = _outcome_codes(row)
        slots += len(selected)
        hits += sum(candidate.code in outcomes for candidate in selected)
        any_hits += bool(outcomes.intersection(candidate.code for candidate in selected))
        rank1 += bool(selected and selected[0].code in outcomes)
    return hits, slots, any_hits, rank1


def choose_strategy(history: list[ReviewRow], *, train_days: int, min_train_days: int) -> tuple[str, str]:
    scorable = [row for row in history if row.scorable]
    if len(scorable) < min_train_days:
        return "quality", f"warmup：历史可评分日 {len(scorable)}<{min_train_days}，使用证据质量优先规则"
    train = scorable[-train_days:]
    scored = {strategy: _strategy_score(train, strategy) for strategy in STRATEGIES}
    # Precision is primary; daily Hit@3, rank-1 hits and the pre-registered
    # combined rule break ties without peeking at the current day.
    best = max(
        STRATEGIES,
        key=lambda strategy: (
            scored[strategy][0] / scored[strategy][1] if scored[strategy][1] else -1,
            scored[strategy][2],
            scored[strategy][3],
            strategy == "combined",
        ),
    )
    quality_precision = scored["quality"][0] / scored["quality"][1] if scored["quality"][1] else -1
    best_precision = scored[best][0] / scored[best][1] if scored[best][1] else -1
    if best != "quality" and best_precision < quality_precision + 0.03:
        return "quality", f"过去{len(train)}个可评分日中没有规则超过质量优先规则3个百分点；候选指标={scored}"
    return best, f"过去{len(train)}个可评分日滚动选择；候选指标={scored}"


def run_walk_forward(rows: list[ReviewRow], *, window_pairs: int = DEFAULT_WINDOW_PAIRS,
                     train_days: int = DEFAULT_TRAIN_DAYS,
                     min_train_days: int = DEFAULT_MIN_TRAIN_DAYS) -> None:
    pairs = build_pairs(rows)
    for row in rows:
        prior = _prior_pairs(pairs, row, window_pairs)
        _candidate_features(row, prior)
        strategy, reason = choose_strategy(
            [item for item in rows if item.day < row.day],
            train_days=train_days,
            min_train_days=min_train_days,
        )
        row.strategy, row.strategy_reason = strategy, reason
        row.selected = rank_candidates(row, strategy)
        for candidate in row.candidates:
            candidate.score = _rank_key(candidate, strategy, row)[0]


def _daily_metrics(rows: list[ReviewRow]) -> dict[str, Any]:
    scorable = [row for row in rows if row.scorable]
    selected_rows = [row for row in scorable if row.selected]
    candidate_slots = sum(len(row.candidates) for row in scorable)
    eligible_hits = sum(len(_outcome_codes(row)) for row in scorable)
    selected_slots = sum(len(row.selected) for row in scorable)
    selected_hits = sum(sum(candidate.code in _outcome_codes(row) for candidate in row.selected) for row in scorable)
    any_hits = sum(bool(_outcome_codes(row).intersection(candidate.code for candidate in row.selected)) for row in scorable)
    base_rate = eligible_hits / candidate_slots if candidate_slots else None
    precision = selected_hits / selected_slots if selected_slots else None
    return {
        "scored_days": len(scorable),
        "candidate_days": len([row for row in scorable if row.candidates]),
        "abstention_days": len([row for row in scorable if not row.selected]),
        "selection_coverage": len(selected_rows) / len(scorable) if scorable else None,
        "candidate_slots": candidate_slots,
        "selected_slots": selected_slots,
        "eligible_promotions": eligible_hits,
        "selected_hits": selected_hits,
        "precision_at_3": precision,
        "hit_at_3": any_hits / len(scorable) if scorable else None,
        "eligible_base_rate": base_rate,
        "lift_at_3": precision / base_rate if precision is not None and base_rate else None,
        "recall": selected_hits / eligible_hits if eligible_hits else None,
        "rank_hits": {
            str(rank): sum(
                bool(row.selected and len(row.selected) >= rank and row.selected[rank - 1].code in _outcome_codes(row))
                for row in scorable
            )
            for rank in (1, 2, 3)
        },
        "strategy_usage": dict(Counter(row.strategy for row in scorable)),
        "unscorable_days": [
            {"review_date": row.day, "validation_date": row.next_day, "reason": row.coverage}
            for row in rows if not row.scorable and row.next_day
        ],
    }


def _group_metrics(rows: list[ReviewRow], field: str) -> dict[str, Any]:
    groups: dict[str, list[ReviewRow]] = defaultdict(list)
    for row in rows:
        if row.scorable:
            if field == "regime":
                key = row.regime
            else:
                key = str(row.candidates[0].boards if row.candidates else "unknown")
            groups[key].append(row)
    output: dict[str, Any] = {}
    for key, group in sorted(groups.items(), key=lambda item: str(item[0])):
        metrics = _daily_metrics(group)
        output[str(key)] = {
            "days": metrics["scored_days"],
            "selected_slots": metrics["selected_slots"],
            "hits": metrics["selected_hits"],
            "precision_at_3": metrics["precision_at_3"],
            "hit_at_3": metrics["hit_at_3"],
        }
    return output


def _bootstrap(rows: list[ReviewRow], samples: int = BOOTSTRAP_SAMPLES) -> dict[str, list[float | None]]:
    scorable = [row for row in rows if row.scorable]
    if not scorable:
        return {"precision_at_3": [None, None], "hit_at_3": [None, None], "lift_at_3": [None, None]}
    rng = random.Random(20261223)
    values = {"precision_at_3": [], "hit_at_3": [], "lift_at_3": []}
    for _ in range(samples):
        sample = [scorable[rng.randrange(len(scorable))] for _ in scorable]
        metrics = _daily_metrics(sample)
        for key in values:
            if metrics[key] is not None and math.isfinite(metrics[key]):
                values[key].append(metrics[key])
    result: dict[str, list[float | None]] = {}
    for key, items in values.items():
        if not items:
            result[key] = [None, None]
            continue
        items.sort()
        result[key] = [items[int(0.025 * (len(items) - 1))], items[int(0.975 * (len(items) - 1))]]
    return result


def build_result(rows: list[ReviewRow], *, run_id: str, window_pairs: int,
                 train_days: int, min_train_days: int) -> dict[str, Any]:
    metrics = _daily_metrics(rows)
    saved = {row.day: list(row.selected) for row in rows}
    comparison: dict[str, Any] = {}
    for strategy in STRATEGIES:
        for row in rows:
            row.selected = rank_candidates(row, strategy) if row.scorable else []
        comparison[strategy] = _daily_metrics(rows)
    for row in rows:
        selected_codes = {
            item.get("code") for item in (row.anchor.get("selected") or [])
            if isinstance(item, dict) and isinstance(item.get("code"), str)
        }
        row.selected = [candidate for candidate in row.candidates if candidate.code in selected_codes]
    comparison["frozen_anchor_selection"] = _daily_metrics(rows)
    for row in rows:
        row.selected = saved[row.day]
    result = {
        "run_id": run_id,
        "method": "walk_forward_ladder_rate_quality_v1",
        "historical_reconstruction": True,
        "parameters": {
            "window_pairs": window_pairs,
            "train_days": train_days,
            "min_train_days": min_train_days,
            "top_k": 3,
            "one_price_policy": "exclude large_one_price_watch_only and excluded_locked_one_price from ladder picks",
            "rate_smoothing": "rolling global rate with strength 10",
        },
        "metrics": metrics,
        "baseline_comparison": comparison,
        "confidence_intervals_95": _bootstrap(rows),
        "by_regime": _group_metrics(rows, "regime"),
        "notes": [
            "只使用当前复盘日及更早的同源完整复盘—验证对计算梯队率和选择策略。",
            "大单一字观察独立于三只晋级备选；本报告不把它们计入三只候选。",
            "验证日来源不一致、缺档或未归档记为无法评分，不计入命中或失败。",
            "历史重建不是当时实时发布的预测；当前结果用于评估规则，不代表未来收益。",
        ],
    }
    return result


def rows_to_csv(rows: list[ReviewRow], path: Path) -> None:
    fields = [
        "review_date", "validation_date", "scorable", "coverage", "source_family",
        "regime", "market_height", "pair_count", "strategy", "strategy_reason",
        "selected_count", "selected", "promoted_selected", "promoted_in_universe",
    ]
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            outcomes = _outcome_codes(row) if row.scorable else set()
            writer.writerow({
                "review_date": row.day,
                "validation_date": row.next_day or "",
                "scorable": row.scorable,
                "coverage": row.coverage,
                "source_family": row.family,
                "regime": row.regime,
                "market_height": row.market_height if row.market_height is not None else "",
                "pair_count": row.pair_count,
                "strategy": row.strategy,
                "strategy_reason": row.strategy_reason,
                "selected_count": len(row.selected),
                "selected": "; ".join(f"{c.code} {c.name}" for c in row.selected),
                "promoted_selected": sum(c.code in outcomes for c in row.selected) if row.scorable else "",
                "promoted_in_universe": len(outcomes) if row.scorable else "",
            })


def candidates_to_csv(rows: list[ReviewRow], path: Path) -> None:
    fields = [
        "review_date", "code", "name", "boards", "selected", "rank", "score",
        "ladder_rate", "ladder_hits", "ladder_sample", "quality", "first_time",
        "open_times", "theme_assist", "actual_boards", "outcome", "scorable",
    ]
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            actual_codes = _outcome_codes(row) if row.scorable else set()
            ranks = {candidate.code: index for index, candidate in enumerate(row.selected, 1)}
            for candidate in row.candidates:
                writer.writerow({
                    "review_date": row.day,
                    "code": candidate.code,
                    "name": candidate.name,
                    "boards": candidate.boards,
                    "selected": candidate.code in ranks,
                    "rank": ranks.get(candidate.code, ""),
                    "score": round(candidate.score, 8),
                    "ladder_rate": round(candidate.ladder_rate, 8) if candidate.ladder_rate is not None else "",
                    "ladder_hits": candidate.ladder_hits,
                    "ladder_sample": candidate.ladder_sample,
                    "quality": round(candidate.quality, 8),
                    "first_time": candidate.first_time or "",
                    "open_times": candidate.open_times if candidate.open_times is not None else "",
                    "theme_assist": candidate.theme_assist if candidate.theme_assist is not None else "",
                    "actual_boards": row.actual.get(candidate.code, "") if row.scorable else "",
                    "outcome": "hit" if candidate.code in actual_codes else ("miss" if row.scorable and candidate.code in row.actual else "unscorable"),
                    "scorable": row.scorable,
                })


def markdown_report(result: dict[str, Any]) -> str:
    metrics = result["metrics"]
    ci = result["confidence_intervals_95"]
    pct = lambda value: "不可计算" if value is None else f"{value * 100:.2f}%"
    lines = [
        "# 连板晋级 walk-forward 回测",
        "",
        "本报告基于已冻结的历史复盘锚点重建；不是当时实时发布的预测。",
        "",
        "## 核心结果",
        "",
        f"- 可评分交易日：{metrics['scored_days']} 天；实际有候选的交易日：{metrics['candidate_days']} 天；不可评分验证日：{len(metrics['unscorable_days'])} 天。",
        f"- 三只候选槽位：{metrics['selected_slots']}；命中：{metrics['selected_hits']}；Precision@3：**{pct(metrics['precision_at_3'])}**。",
        f"- 至少一只命中的交易日比例 Hit@3：**{pct(metrics['hit_at_3'])}**。",
        f"- 候选全集自然晋级率：{pct(metrics['eligible_base_rate'])}；Lift@3：**{metrics['lift_at_3']:.2f} 倍**" if metrics['lift_at_3'] is not None else "- 候选全集自然晋级率或 Lift@3：不可计算。",
        f"- Recall：**{pct(metrics['recall'])}**；未强行补足三只，实际选出槽位按当日候选数量决定。",
        "",
        "## 按交易日 bootstrap 的 95% 区间",
        "",
        f"- Precision@3：{pct(ci['precision_at_3'][0])} ～ {pct(ci['precision_at_3'][1])}",
        f"- Hit@3：{pct(ci['hit_at_3'][0])} ～ {pct(ci['hit_at_3'][1])}",
        f"- Lift@3：{('不可计算' if ci['lift_at_3'][0] is None else f'{ci["lift_at_3"][0]:.2f} ～ {ci["lift_at_3"][1]:.2f} 倍')}",
        "",
        "## 策略使用情况",
        "",
    ]
    for key, value in sorted(metrics["strategy_usage"].items()):
        lines.append(f"- `{key}`：{value} 天")
    lines.extend(["", "## 与固定基准比较", "", "| 规则 | Precision@3 | Hit@3 | Lift@3 | Recall | 选中槽位 |", "|---|---:|---:|---:|---:|---:|"])
    for key, item in result["baseline_comparison"].items():
        lift = "不可计算" if item["lift_at_3"] is None else f"{item['lift_at_3']:.2f}x"
        lines.append(
            f"| {key} | {pct(item['precision_at_3'])} | {pct(item['hit_at_3'])} | "
            f"{lift} | {pct(item['recall'])} | {item['selected_slots']} |"
        )
    lines.extend(["", "## 按市场高度状态", "", "| 状态 | 交易日 | 槽位 | 命中 | Precision@3 | Hit@3 |", "|---|---:|---:|---:|---:|---:|"])
    for key, item in result["by_regime"].items():
        lines.append(f"| {key} | {item['days']} | {item['selected_slots']} | {item['hits']} | {pct(item['precision_at_3'])} | {pct(item['hit_at_3'])} |")
    lines.extend(["", "## 口径", ""])
    lines.extend(f"- {note}" for note in result["notes"])
    return "\n".join(lines) + "\n"


def run(archive_path: Path, run_id: str, output_dir: Path, *, window_pairs: int = DEFAULT_WINDOW_PAIRS,
        train_days: int = DEFAULT_TRAIN_DAYS, min_train_days: int = DEFAULT_MIN_TRAIN_DAYS) -> dict[str, Any]:
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"{run_id}-walkforward"
    paths = {
        "summary": output_dir / f"{prefix}-summary.json",
        "report": output_dir / f"{prefix}-report.md",
        "daily": output_dir / f"{prefix}-daily.csv",
        "candidates": output_dir / f"{prefix}-candidates.csv",
    }
    existing = [str(path) for path in paths.values() if path.exists()]
    if existing:
        raise FileExistsError("refusing to overwrite: " + ", ".join(existing))
    with closing(open_readonly(archive_path)) as conn:
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("archive quick_check failed")
        rows = load_reviews(conn, run_id)
        attach_snapshots(conn, rows, run_id)
        attach_validation(conn, rows)
    if not rows:
        raise ValueError(f"历史复盘批次不存在或没有 ladder_promotion 锚点：{run_id}")
    run_walk_forward(rows, window_pairs=window_pairs, train_days=train_days, min_train_days=min_train_days)
    result = build_result(rows, run_id=run_id, window_pairs=window_pairs, train_days=train_days, min_train_days=min_train_days)
    result["artifacts"] = {key: str(path) for key, path in paths.items()}
    with paths["summary"].open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    with paths["report"].open("x", encoding="utf-8") as handle:
        handle.write(markdown_report(result))
    rows_to_csv(rows, paths["daily"])
    candidates_to_csv(rows, paths["candidates"])
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--window-pairs", type=int, default=DEFAULT_WINDOW_PAIRS)
    parser.add_argument("--train-days", type=int, default=DEFAULT_TRAIN_DAYS)
    parser.add_argument("--min-train-days", type=int, default=DEFAULT_MIN_TRAIN_DAYS)
    args = parser.parse_args(argv)
    result = run(
        args.archive,
        args.run_id,
        args.output_dir,
        window_pairs=args.window_pairs,
        train_days=args.train_days,
        min_train_days=args.min_train_days,
    )
    print(json.dumps({"metrics": result["metrics"], "artifacts": result["artifacts"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
