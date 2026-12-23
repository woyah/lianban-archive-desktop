from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.testing import temporary_workspace
import review_backtest


class ReviewBacktestTests(unittest.TestCase):
    def setUp(self):
        self.folder = temporary_workspace(self)
        self.archive = self.folder / "archive.sqlite3"
        with closing(sqlite3.connect(self.archive)) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE generated_daily_reviews(
                    date TEXT NOT NULL, run_id TEXT NOT NULL, payload_json TEXT NOT NULL
                );
                CREATE TABLE days(
                    date TEXT PRIMARY KEY, status TEXT NOT NULL, source TEXT NOT NULL, count INTEGER
                );
                CREATE TABLE events(
                    date TEXT NOT NULL, source TEXT NOT NULL, code TEXT NOT NULL, boards TEXT NOT NULL
                );
                """
            )

    def _payload(self, day, next_day, snapshot, candidates, *, complete=True):
        anchor = {
            "anchor_id": f"ladder_promotion:{day}",
            "next_trade_date": next_day,
            "source": "test-source",
            "source_family": "test-family",
            "source_coverage_complete": complete,
            "candidate_details": candidates,
            "candidate_universe": [item["code"] for item in candidates],
            "market_height": {
                "trend": "横盘",
                "series": [{"date": day, "height": 3}],
            },
        }
        return {
            "date": day,
            "source": "test-source",
            "source_chart_rows_count": len(snapshot),
            "source_chart_total_rows": len(snapshot),
            "full_event_snapshot": snapshot,
            "anchors": [anchor],
        }

    def _insert_day(self, day, next_day, snapshot, candidates, *, complete=True):
        payload = self._payload(day, next_day, snapshot, candidates, complete=complete)
        with closing(sqlite3.connect(self.archive)) as conn, conn:
            conn.execute(
                "INSERT INTO generated_daily_reviews VALUES (?,?,?)",
                (day, "test-run", json.dumps(payload, ensure_ascii=False)),
            )
            if next_day:
                conn.execute(
                    "INSERT OR REPLACE INTO days VALUES (?,?,?,?)",
                    (next_day, "ok", "test-source", len(snapshot)),
                )
                for item in snapshot:
                    conn.execute(
                        "INSERT INTO events VALUES (?,?,?,?)",
                        (next_day, "test-source", item["code"], item["boards"]),
                    )

    def test_parse_boards_rejects_non_continuous_labels(self):
        self.assertEqual(review_backtest.parse_boards("3天3板"), 3)
        self.assertEqual(review_backtest.parse_boards("3"), 3)
        self.assertIsNone(review_backtest.parse_boards("3天2板"))

    def test_walk_forward_excludes_one_price_and_keeps_actual_candidate_count(self):
        candidates = [
            {"code": "000001", "name": "甲", "boards": 2, "first_time": "09:31:00", "open_times": 0},
            {"code": "000002", "name": "乙", "boards": 2, "first_time": "09:35:00", "open_times": 1},
            {"code": "000003", "name": "丙", "boards": 3, "candidate_status": "large_one_price_watch_only"},
        ]
        self._insert_day(
            "2026-01-02", "2026-01-05",
            [{"code": "000001", "boards": 2}, {"code": "000002", "boards": 2}],
            candidates,
        )
        self._insert_day(
            "2026-01-05", "2026-01-06",
            [{"code": "000001", "boards": 3}, {"code": "000002", "boards": 2}],
            candidates,
        )
        output = self.folder / "result"
        result = review_backtest.run(
            self.archive,
            "test-run",
            output,
            window_pairs=10,
            train_days=60,
            min_train_days=30,
        )
        self.assertEqual(result["method"], "walk_forward_ladder_rate_quality_v1")
        self.assertGreaterEqual(result["metrics"]["scored_days"], 1)
        self.assertEqual(result["metrics"]["selected_slots"], 4)
        self.assertTrue((output / "test-run-walkforward-summary.json").is_file())
        with (output / "test-run-walkforward-candidates.csv").open(encoding="utf-8-sig") as handle:
            content = handle.read()
        self.assertNotIn("000003", content)

    def test_incomplete_snapshot_does_not_create_a_ladder_pair(self):
        candidates = [{"code": "000001", "name": "甲", "boards": 2}]
        self._insert_day(
            "2026-01-02", "2026-01-05",
            [{"code": "000001", "boards": 2}],
            candidates,
            complete=False,
        )
        self._insert_day(
            "2026-01-05", "2026-01-06",
            [{"code": "000001", "boards": 3}],
            candidates,
        )
        with closing(sqlite3.connect(self.archive.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            rows = review_backtest.load_reviews(conn, "test-run")
            review_backtest.attach_snapshots(conn, rows, "test-run")
            self.assertEqual(review_backtest.build_pairs(rows), [])

    def test_current_validation_result_cannot_change_current_selection(self):
        candidates = [
            {"code": "000001", "name": "甲", "boards": 2, "first_time": "09:31:00", "open_times": 0},
            {"code": "000002", "name": "乙", "boards": 2, "first_time": "09:35:00", "open_times": 1},
            {"code": "000003", "name": "丙", "boards": 2, "first_time": "09:40:00", "open_times": 2},
        ]
        self._insert_day(
            "2026-01-02", "2026-01-05",
            [{"code": "000001", "boards": 2}, {"code": "000002", "boards": 2}, {"code": "000003", "boards": 2}],
            candidates,
        )
        self._insert_day(
            "2026-01-05", "2026-01-06",
            [{"code": "000001", "boards": 3}, {"code": "000002", "boards": 2}, {"code": "000003", "boards": 2}],
            candidates,
        )
        with closing(sqlite3.connect(self.archive.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            first = review_backtest.load_reviews(conn, "test-run")
            review_backtest.attach_snapshots(conn, first, "test-run")
            review_backtest.attach_validation(conn, first)
            review_backtest.run_walk_forward(first, min_train_days=30)
            original = [item.code for item in first[-1].selected]

            second = review_backtest.load_reviews(conn, "test-run")
            review_backtest.attach_snapshots(conn, second, "test-run")
            review_backtest.attach_validation(conn, second)
            second[-1].actual = {"000003": 3}
            review_backtest.run_walk_forward(second, min_train_days=30)
            changed = [item.code for item in second[-1].selected]
        self.assertEqual(original, changed)


if __name__ == "__main__":
    unittest.main()
