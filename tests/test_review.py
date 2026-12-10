from pathlib import Path
from contextlib import closing
import sys
import sqlite3
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import review


class ReviewPlanTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.archive = Path(self.directory.name) / "archive.sqlite3"
        with closing(db.connect(self.archive)):
            pass
        with closing(db.connect(self.archive)) as conn:
            with conn:
                conn.execute("INSERT INTO stocks VALUES (?,?,?,?)", ("600001", "测试股", "sh", "2026-12-09"))
        self.plan = {
            "thesis": "指数止跌，观察高位承接",
            "candidates": [{
                "code": "600001",
                "name": "测试股",
                "role": "三板方向核心",
                "evidence": "同方向有两只二板",
                "expectation": "竞价强于同梯队跟随股",
                "confirm": "竞价强且开盘有承接",
                "invalidation": "竞价明显弱于同梯队",
                "action": "确认后观察，失效则放弃",
            }],
        }

    def tearDown(self):
        self.directory.cleanup()

    def test_plan_round_trips_and_next_session_outcome(self):
        saved = review.save_plan(self.archive, "2026-12-09", self.plan)
        self.assertEqual(saved["date"], "2026-12-09")

        saved_outcome = review.save_outcome(
            self.archive,
            "2026-12-09",
            "2026-12-10",
            "600001",
            {"status": "met", "evidence": "竞价相对更强，开盘承接符合预期"},
            ["2026-12-09", "2026-12-10"],
        )
        self.assertEqual(saved_outcome["status"], "met")

        result = review.view(self.archive, "2026-12-10", ["2026-12-09", "2026-12-10"])
        self.assertEqual(result["previous_plan"]["date"], "2026-12-09")
        self.assertEqual(result["previous_plan"]["candidates"][0]["outcome"]["status"], "met")
        self.assertIsNone(result["current_plan"])

    def test_previous_plan_uses_previous_trading_session(self):
        review.save_plan(self.archive, "2026-12-04", self.plan)
        result = review.view(self.archive, "2026-12-07", ["2026-12-04", "2026-12-07"])
        self.assertEqual(result["previous_plan"]["date"], "2026-12-04")

    def test_outcome_cannot_target_a_non_candidate_or_wrong_session(self):
        review.save_plan(self.archive, "2026-12-09", self.plan)
        with self.assertRaisesRegex(ValueError, "候选"):
            review.save_outcome(
                self.archive,
                "2026-12-09",
                "2026-12-10",
                "600002",
                {"status": "missed", "evidence": "无对应预案"},
                ["2026-12-09", "2026-12-10"],
            )
        with self.assertRaisesRegex(ValueError, "下一个交易日"):
            review.save_outcome(
                self.archive,
                "2026-12-09",
                "2026-12-11",
                "600001",
                {"status": "missed", "evidence": "日期不匹配"},
                ["2026-12-09", "2026-12-10", "2026-12-11"],
            )

    def test_invalid_candidate_fields_are_rejected(self):
        invalid = {**self.plan, "candidates": [{**self.plan["candidates"][0], "code": "bad"}]}
        with self.assertRaisesRegex(ValueError, "证券代码"):
            review.save_plan(self.archive, "2026-12-09", invalid)

        invalid_status = {"status": "unknown", "evidence": "证据"}
        with self.assertRaisesRegex(ValueError, "复核状态"):
            review.save_outcome(
                self.archive,
                "2026-12-09",
                "2026-12-10",
                "600001",
                invalid_status,
                ["2026-12-09", "2026-12-10"],
            )

    def test_candidate_must_exist_in_the_local_stock_directory(self):
        invalid = {**self.plan, "candidates": [{**self.plan["candidates"][0], "code": "600002"}]}
        with self.assertRaisesRegex(ValueError, "股票目录"):
            review.save_plan(self.archive, "2026-12-09", invalid)

    def test_next_session_view_reports_existing_auction_and_minute_cache(self):
        review.save_plan(self.archive, "2026-12-09", self.plan)
        cache = sqlite3.connect(self.archive.parent / "intraday.sqlite3")
        cache.executescript("CREATE TABLE auctions(date TEXT,code TEXT,status TEXT,fetched_at TEXT);"
                            "CREATE TABLE sessions(date TEXT,code TEXT,status TEXT,fetched_at TEXT);")
        cache.execute("INSERT INTO auctions VALUES (?,?,?,?)", ("2026-12-10", "600001", "match_only", db.now_iso()))
        cache.commit()
        cache.close()
        result = review.view(self.archive, "2026-12-10", ["2026-12-09", "2026-12-10"])
        coverage = result["previous_plan"]["candidates"][0]["coverage"]
        self.assertEqual(coverage["auction"], "match_only")
        self.assertEqual(coverage["minutes"], "missing")


if __name__ == "__main__":
    unittest.main()
