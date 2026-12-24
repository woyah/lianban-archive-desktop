from contextlib import closing
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
import database as db
import regional_leaders
from query_cache import QueryCache


class RegionalLeaderTests(unittest.TestCase):
    def test_current_groups_keep_all_highest_change_ties_per_region(self):
        rows = [
            {"date": "2026-12-24", "code": "000001", "name": "主板甲", "boards": 2,
             "pct_change": 10.0, "registered_province": "浙江省"},
            {"date": "2026-12-24", "code": "000002", "name": "主板乙", "boards": 3,
             "pct_change": 10.0, "registered_province": "浙江省"},
            {"date": "2026-12-24", "code": "300001", "name": "创业板甲", "boards": 1,
             "pct_change": 20.0, "registered_province": "浙江省"},
            {"date": "2026-12-24", "code": "000003", "name": "广东甲", "boards": 4,
             "pct_change": 10.0, "registered_province": "广东省"},
            {"date": "2026-12-23", "code": "000004", "name": "旧记录", "boards": 9,
             "pct_change": 10.0, "registered_province": "浙江省"},
        ]
        result = regional_leaders.build(["2026-12-23", "2026-12-24"], rows, "2026-12-24")
        self.assertEqual(result["history"], [])
        groups = {group["province"]: group for group in result["current"]}
        self.assertEqual(groups["浙江省"]["max_pct_change"], 20.0)
        self.assertEqual([row["code"] for row in groups["浙江省"]["rows"]], ["300001"])
        self.assertEqual(groups["广东省"]["max_pct_change"], 10.0)
        self.assertEqual([row["code"] for row in groups["广东省"]["rows"]], ["000003"])

    def test_missing_percentage_is_not_presented_as_a_leader(self):
        result = regional_leaders.build(
            ["2026-12-24"],
            [{"date": "2026-12-24", "code": "000001", "boards": 2, "registered_province": "浙江省"}],
            "2026-12-24",
        )
        self.assertEqual(result["current"], [])

    def test_view_reads_only_selected_date(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "archive.sqlite3"
            with closing(db.connect(path)) as conn:
                db.save_day(conn, "2026-12-23", [{"code": "000001", "name": "旧记录", "boards": 9,
                                                  "close": 9, "pct_change": 10}], "fixture")
                db.save_day(conn, "2026-12-24", [
                    {"code": "000002", "name": "当前甲", "boards": 2, "close": 10, "pct_change": 10},
                    {"code": "000003", "name": "当前乙", "boards": 1, "close": 20, "pct_change": 20},
                ], "fixture")
                db.save_registrations(conn, [
                    {"code": "000001", "province": "浙江省"},
                    {"code": "000002", "province": "浙江省"},
                    {"code": "000003", "province": "浙江省"},
                ], "fixture", db.now_iso(), [], 3)
                result = regional_leaders.view(conn, "2026-12-24")
                self.assertEqual(result["trading_days"], 1)
                self.assertEqual([row["code"] for row in result["current"][0]["rows"]], ["000003"])
                self.assertEqual(result["current"][0]["max_pct_change"], 20.0)
                response = app.read_api(
                    type("Server", (), {"db_path": str(path), "read_only": True, "query_cache": None})(),
                    "/api/regional-leaders?date=2026-12-24",
                )
                self.assertEqual(response["history"], [])
                self.assertEqual(response["current"][0]["max_pct_change"], 20.0)

    def test_selected_live_day_uses_snapshot(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "archive.sqlite3"
            with closing(db.connect(path)) as conn:
                db.set_settings(conn, range_end="2026-12-24")
                db.save_day(conn, "2026-12-23", [{"code": "000001", "name": "昨日", "boards": 7,
                                                  "close": 7, "pct_change": 10}], "fixture")
                db.save_registrations(conn, [{"code": "000002", "province": "福建省"}], "fixture", db.now_iso(), [], 1)
                import live_pool
                pool = type("Pool", (), {"date": "2026-12-24", "records": [
                    {"code": "000002", "name": "盘中", "boards": 3, "pct_change": 20}
                ], "status": "ok", "source": "fixture", "raw_path": None})()
                live_pool.save_snapshot(conn, pool)
                server = type("Server", (), {"db_path": str(path), "read_only": False, "query_cache": QueryCache(path)})()
                result = app.read_api(server, "/api/regional-leaders?date=2026-12-24")
                self.assertTrue(result["provisional"])
                self.assertEqual(result["history"], [])
                self.assertEqual(result["current"][0]["max_pct_change"], 20.0)


if __name__ == "__main__":
    unittest.main()
