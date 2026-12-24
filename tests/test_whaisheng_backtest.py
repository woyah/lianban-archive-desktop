from contextlib import closing
import csv
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tools.whaisheng_backtest as backtest
from tools.testing import temporary_workspace


class WhaishengBacktestTests(unittest.TestCase):
    def setUp(self):
        self.folder = temporary_workspace(self)
        self.archive = self.folder / "archive.sqlite3"
        with closing(sqlite3.connect(self.archive)) as conn, conn:
            conn.execute("CREATE TABLE days (date TEXT, status TEXT, source TEXT, count INTEGER, note TEXT, fetched_at TEXT)")
            conn.execute("CREATE TABLE events (date TEXT, code TEXT, name TEXT, boards INTEGER, source TEXT, first_time TEXT, open_times INTEGER)")

    def add_day(self, day, events, source="fixture", status="ok", declared_count=None):
        with closing(sqlite3.connect(self.archive)) as conn, conn:
            conn.execute("INSERT INTO days VALUES (?,?,?,?,?,?)",
                         (day, status, source, len(events) if declared_count is None else declared_count, "", "2026-12-24T00:00:00+08:00"))
            conn.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?)", [
                (day, code, name, boards, source, first_time, open_times)
                for code, name, boards, first_time, open_times in events
            ])

    def test_walk_forward_scores_only_adjacent_successful_days(self):
        self.add_day("2026-01-05", [("000001", "甲", 2, "09:40:00", 1), ("000002", "乙", 2, "10:00:00", 3)])
        self.add_day("2026-01-06", [("000001", "甲", 3, "09:30:00", 0), ("000002", "乙", 2, "10:00:00", 1)])
        self.add_day("2026-01-07", [("000001", "甲", 4, "09:30:00", 0), ("000002", "乙", 3, "10:00:00", 2)])
        self.add_day("2026-01-08", [("000001", "甲", 5, "09:30:00", 0), ("000002", "乙", 4, "10:00:00", 2)])
        self.add_day("2026-01-09", [("000001", "甲", 6, "09:30:00", 0), ("000002", "乙", 4, "10:00:00", 1)])
        days, all_dates = backtest.load_market_days(self.archive, "fixture")

        result = backtest.run_backtest(days, all_dates, start_date="2026-01-06", end_date="2026-01-08",
                                       windows=[1], pick_count=1, exclude_dates=set())
        run = result["runs"]["1"]
        self.assertEqual(run["metrics"]["height_only"]["scored_days"], 3)
        self.assertEqual(run["metrics"]["height_only"]["selected_promotions"], 3)
        self.assertEqual(run["daily"][0]["date"], "2026-01-06")
        self.assertEqual(run["daily"][0]["next_date"], "2026-01-07")
        self.assertEqual(run["daily"][0]["board_tier_priors"]["2"]["eligible"], 2)
        self.assertEqual(result["latest_observed_ladder_snapshot"]["date"], "2026-01-08")
        self.assertIn("2_to_3", result["latest_observed_ladder_snapshot"]["tier_rates_by_window"]["1"])

    def test_different_source_and_excluded_day_break_the_pair(self):
        self.add_day("2026-01-05", [("000001", "甲", 2, "09:40:00", 1)], source="fixture")
        self.add_day("2026-01-06", [("000001", "甲", 3, "09:30:00", 0)], source="other")
        self.add_day("2026-01-07", [("000001", "甲", 3, "09:30:00", 0)], source="fixture")
        self.add_day("2026-01-08", [("000001", "甲", 4, "09:30:00", 0)], source="fixture")
        days, all_dates = backtest.load_market_days(self.archive, "fixture")

        result = backtest.run_backtest(days, all_dates, start_date="2026-01-05", end_date="2026-01-07",
                                       windows=[1], pick_count=1, exclude_dates={"2026-01-08"})
        self.assertEqual(result["runs"]["1"]["metrics"]["height_only"]["scored_days"], 0)

    def test_bad_declared_count_is_not_scored(self):
        self.add_day("2026-01-05", [("000001", "甲", 2, "09:40:00", 1)], declared_count=3)
        self.add_day("2026-01-06", [("000001", "甲", 3, "09:30:00", 0)])
        days, all_dates = backtest.load_market_days(self.archive, "fixture")
        result = backtest.run_backtest(days, all_dates, start_date="2026-01-05", end_date="2026-01-05",
                                       windows=[1], pick_count=1, exclude_dates=set())
        self.assertEqual(result["runs"]["1"]["metrics"]["height_only"]["scored_days"], 0)

    def test_self_reported_actions_are_counted_without_inventing_fills(self):
        rows = [
            {"trade_date": "2026-12-03", "action": "sell", "state": "closed", "reported_return_pct": 3.0,
             "position_id": "P1"},
            {"trade_date": "2026-12-03", "action": "order_unfilled", "state": "unfilled", "reported_return_pct": None,
             "position_id": ""},
            {"trade_date": "", "action": "buy", "state": "filled", "reported_return_pct": None,
             "position_id": ""},
        ]
        summary = backtest.summarize_trade_ledger(rows)
        self.assertEqual(summary["record_count"], 3)
        self.assertEqual(summary["actions"]["order_unfilled"], 1)
        self.assertEqual(summary["self_reported_closed_returns"]["mean_pct"], 3.0)
        self.assertEqual(summary["rows_without_trade_date"], 1)
        self.assertEqual(summary["linked_position_count"], 1)
        self.assertEqual(summary["rows_without_position_id"], 2)

    def test_reported_buy_followup_is_a_ladder_event_not_account_return(self):
        self.add_day("2026-01-05", [("000001", "甲", 2, "09:40:00", 1)])
        self.add_day("2026-01-06", [("000001", "甲", 3, "09:30:00", 0)])
        days, all_dates = backtest.load_market_days(self.archive, "fixture")
        rows = [
            {"trade_date": "2026-01-05", "code": "000001", "name_original": "甲", "action": "buy", "state": "filled"},
            {"trade_date": "", "code": "000002", "name_original": "乙", "action": "buy", "state": "filled"},
            {"trade_date": "2026-01-05", "code": "000001", "name_original": "甲", "action": "order_unfilled", "state": "unfilled"},
        ]
        result = backtest.score_reported_buys(rows, days, all_dates, "fixture", set())
        self.assertEqual(result["reported_filled_buy_rows"], 2)
        self.assertEqual(result["promoted"], 1)
        self.assertEqual(result["unscorable"], 1)
        self.assertIsNone(result["account_return"])

    def test_day_cluster_bootstrap_is_deterministic_and_paired(self):
        day = {
            "height_only": [{"promoted": True}],
            "framework_proxy": [{"promoted": True}],
        }
        first = backtest._paired_day_bootstrap([day, day], repetitions=20, seed=7)
        second = backtest._paired_day_bootstrap([day, day], repetitions=20, seed=7)
        self.assertEqual(first, second)
        self.assertEqual(first["precision_delta_95pct_ci_pp"], [0.0, 0.0])
        self.assertEqual(first["hit_day_delta_95pct_ci_pp"], [0.0, 0.0])

    def test_archive_connection_is_read_only(self):
        conn = backtest._read_connection(self.archive)
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM days")

    def test_height_contraction_then_recovery_is_not_called_flat(self):
        self.add_day("2026-01-05", [("000001", "甲", 6, "09:30:00", 0)])
        self.add_day("2026-01-06", [("000001", "甲", 3, "09:30:00", 0)])
        self.add_day("2026-01-07", [("000001", "甲", 4, "09:30:00", 0)])
        days, all_dates = backtest.load_market_days(self.archive, "fixture")
        regime, has_regime, heights = backtest._market_regime(days[-1], days, all_dates, set())
        self.assertTrue(has_regime)
        self.assertEqual(regime, "mixed")
        self.assertEqual(list(heights.values()), [6, 3, 4])

    def test_missing_core_history_is_neutral_not_a_new_core_penalty(self):
        self.add_day("2026-01-05", [("000001", "甲", 2, "09:30:00", 0)])
        days, _ = backtest.load_market_days(self.archive, "fixture")
        features = backtest._candidate_features(days[0], [], [], 5, "falling")
        self.assertIsNone(features[0]["recurrence_count"])
        self.assertIsNone(features[0]["established_core"])
        self.assertFalse(features[0]["newly_topped"])
        self.assertEqual(features[0]["framework_score"], 0.5)

    def test_indexed_operation_inventory_preserves_all_excerpt_rows(self):
        path = Path(__file__).resolve().parents[1] / "skills/whaisheng-ladder-backtest/references/indexed-trade-ledger.csv"
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertGreaterEqual(len({row["id"] for row in rows}), 250)
        self.assertGreaterEqual(len(rows), 500)
        self.assertGreaterEqual(len(rows), 500)
        self.assertTrue(any(row["name_original"] == "未指明标的" for row in rows))
        self.assertTrue(all(row["record_basis"] == "indexed_excerpt" for row in rows))

    def test_indexed_buy_followups_score_only_complete_same_source_pairs(self):
        self.add_day("2026-01-05", [("000001", "甲", 2, "09:40:00", 1)])
        self.add_day("2026-01-06", [("000001", "甲", 3, "09:30:00", 0)])
        days, all_dates = backtest.load_market_days(self.archive, "fixture")
        rows = [
            {"id": "a", "trade_date": "2026-01-05", "code": "000001", "name_original": "甲", "action": "buy", "state": "filled"},
            {"id": "b", "trade_date": "2026-01-05", "code": "", "name_original": "未指明标的", "action": "buy", "state": "filled"},
        ]
        result = backtest.score_indexed_buy_followups(rows, days, all_dates, set())
        self.assertEqual(result["inventory_buy_rows"], 1)
        self.assertEqual(result["scored"], 1)
        self.assertEqual(result["promoted"], 1)


if __name__ == "__main__":
    unittest.main()
