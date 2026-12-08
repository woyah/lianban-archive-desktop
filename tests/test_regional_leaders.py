import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import app
import regional_leaders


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
            "history": [], "current": [],
        })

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


if __name__ == "__main__":
    unittest.main()
