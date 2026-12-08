import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import app
import regional_leaders
import live_pool
from query_cache import QueryCache


class RegionalLeaderTests(unittest.TestCase):
    def test_window_and_current_ranks_keep_all_regional_ties(self):
        dates = [(date(2026, 10, 20) + timedelta(days=index)).isoformat() for index in range(31)]
        rows = [
            {"date": dates[0], "code": "000001", "name": "窗口外", "boards": 9, "registered_province": "浙江省"},
            {"date": dates[0], "code": "000002", "name": "早期高板", "boards": 7, "registered_province": "浙江省"},
            {"date": dates[2], "code": "000003", "name": "同高甲", "boards": 5, "registered_province": "浙江省"},
            {"date": dates[3], "code": "000004", "name": "同高乙", "boards": 5, "registered_province": "浙江省"},
            {"date": dates[30], "code": "000005", "name": "当前最高", "boards": 4, "registered_province": "浙江省"},
            {"date": dates[30], "code": "000006", "name": "当前并列", "boards": 4, "registered_province": "浙江省"},
            {"date": dates[30], "code": "000007", "name": "沪市当前", "boards": 6, "registered_province": "上海市"},
            {"date": dates[30], "code": "000008", "name": "无地域", "boards": 8},
        ]

        result = regional_leaders.build(dates, rows)

        self.assertEqual(result["start_date"], dates[1])
        self.assertEqual(result["end_date"], dates[30])
        self.assertEqual(result["trading_days"], 30)
        history = {group["province"]: group for group in result["history"]}
        self.assertEqual(history["浙江省"]["boards"], 5)
        self.assertEqual([row["code"] for row in history["浙江省"]["rows"]], ["000003", "000004"])
        current = {group["province"]: group for group in result["current"]}
        self.assertEqual(current["浙江省"]["boards"], 4)
        self.assertEqual([row["code"] for row in current["浙江省"]["rows"]], ["000005", "000006"])
        self.assertEqual(current["上海市"]["boards"], 6)
        self.assertEqual(current["地区待补充"]["boards"], 8)

    def test_empty_archive_has_empty_rankings(self):
        self.assertEqual(regional_leaders.build([], []), {
            "start_date": None, "end_date": None, "trading_days": 0,
            "current_date": None, "history": [], "current": [],
        })

    def test_selected_day_moves_window_and_excludes_later_records(self):
        dates = [(date(2026, 1, 1) + timedelta(days=index)).isoformat() for index in range(32)]
        rows = [
            {"date": dates[0], "code": "000001", "boards": 8, "registered_province": "福建省"},
            {"date": dates[29], "code": "000002", "boards": 4, "registered_province": "福建省"},
            {"date": dates[30], "code": "000003", "boards": 5, "registered_province": "福建省"},
            {"date": dates[31], "code": "000004", "boards": 9, "registered_province": "福建省"},
        ]
        earlier = regional_leaders.build(dates, rows, dates[29])
        later = regional_leaders.build(dates, rows, dates[30])
        self.assertEqual((earlier["start_date"], earlier["end_date"]), (dates[0], dates[29]))
        self.assertEqual((later["start_date"], later["end_date"]), (dates[1], dates[30]))
        self.assertEqual(earlier["history"][0]["boards"], 8)
        self.assertEqual(later["history"][0]["boards"], 5)
        self.assertEqual(earlier["current"][0]["rows"][0]["code"], "000002")
        self.assertEqual(later["current"][0]["rows"][0]["code"], "000003")
        before = regional_leaders.build(dates, rows, "2025-12-31")
        self.assertEqual(before["trading_days"], 0)
        self.assertEqual(before["history"], [])
        self.assertEqual(before["current"], [])
        missing = regional_leaders.build(dates, rows, dates[28])
        self.assertEqual(missing["current"], [], "never substitute a different day's leaders")
        self.assertEqual(missing["trading_days"], 29)
        nontrading = regional_leaders.build(dates, rows, "2026-02-02")
        self.assertEqual(nontrading["current"], [])
        self.assertEqual(nontrading["current_date"], "2026-02-02")

    def test_view_reads_latest_30_successful_days_and_registered_provinces(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "archive.sqlite3"
            with closing(db.connect(path)) as conn:
                for index in range(32):
                    day = (date(2026, 1, 1) + timedelta(days=index)).isoformat()
                    code = f"{index + 1:06d}"
                    db.save_day(conn, day, [{"code": code, "name": f"股票{index + 1}", "boards": index + 1}], "fixture")
                    if index in (30, 31):
                        province = "浙江省"
                        db.save_registrations(conn, [
                            {"code": code, "province": province},
                        ], "fixture", db.now_iso(), [], 1)

                result = regional_leaders.view(conn)

                self.assertEqual(result["trading_days"], 30)
                self.assertEqual(result["start_date"], "2026-01-03")
                self.assertEqual(result["end_date"], "2026-02-01")
                self.assertEqual(result["history"][0]["boards"], 32)
                self.assertEqual(result["current"][0]["province"], "浙江省")
                response = app.read_api(SimpleNamespace(db_path=str(path), read_only=True, query_cache=None),
                                        "/api/regional-leaders")
                self.assertEqual(response["end_date"], result["end_date"])
                self.assertEqual(response["current"][0]["province"], "浙江省")
                server = SimpleNamespace(db_path=str(path), read_only=True, query_cache=QueryCache(path))
                for day, boards in (("2026-01-30", 30), ("2026-01-31", 31), ("2026-01-30", 30)):
                    response = app.read_api(server, "/api/regional-leaders?date=" + day)
                    self.assertEqual(response["end_date"], day)
                    self.assertEqual(response["current_date"], day)
                    self.assertEqual(response["current"][0]["boards"], boards)
                    self.assertEqual(response["history"][0]["boards"], boards)
                before = app.read_api(server, "/api/regional-leaders?date=2019-12-31")
                self.assertEqual(before["history"], [])
                self.assertEqual(before["current"], [])
                with self.assertRaises(ValueError):
                    app.read_api(server, "/api/regional-leaders?date=2026-02-30")

    def test_selected_live_day_uses_snapshot_until_confirmed(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "archive.sqlite3"
            with closing(db.connect(path)) as conn:
                db.set_settings(conn, range_end="2026-12-08")
                db.save_day(conn, "2026-12-07", [{"code": "000001", "name": "昨日", "boards": 7}], "fixture")
                db.save_registrations(conn, [{"code": "000002", "province": "福建省"}], "fixture", db.now_iso(), [], 1)
                pool = SimpleNamespace(date="2026-12-08", records=[{"code": "000002", "name": "盘中", "boards": 3}],
                                       status="ok", source="fixture", raw_path=None)
                live_pool.save_snapshot(conn, pool, now=datetime(2026, 12, 8, 10, tzinfo=db.TZ))
                server = SimpleNamespace(db_path=str(path), read_only=False, query_cache=QueryCache(path))
                result = app.read_api(server, "/api/regional-leaders?date=2026-12-08")
                self.assertTrue(result["provisional"])
                self.assertEqual(result["current"][0]["province"], "福建省")
                self.assertEqual(result["current"][0]["boards"], 3)
                self.assertEqual(result["history"][0]["rows"][0]["code"], "000001")
                self.assertEqual(result["end_date"], "2026-12-08")
                earlier = regional_leaders.view(conn, "2026-12-07", include_live=True)
                self.assertEqual(earlier["current"][0]["boards"], 7)
                db.save_day(conn, "2026-12-08", [{"code": "000002", "name": "收盘", "boards": 4}], "fixture")
                confirmed = app.read_api(server, "/api/regional-leaders?date=2026-12-08")
                self.assertFalse(confirmed.get("provisional", False))
                self.assertEqual(confirmed["current"][0]["boards"], 4)


if __name__ == "__main__":
    unittest.main()
