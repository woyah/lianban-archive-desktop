from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
import database as db
import intraday
import regional_leaders
from query_cache import QueryCache
from tools.testing import temporary_workspace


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
            {"date": "2026-12-24", "code": "000005", "name": "甘肃非涨停", "boards": 0,
             "pct_change": 3.25, "registered_province": "甘肃省"},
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
        self.assertEqual(groups["甘肃省"]["max_pct_change"], 3.25)
        self.assertEqual([row["code"] for row in groups["甘肃省"]["rows"]], ["000005"])

    def test_missing_percentage_is_not_presented_as_a_leader(self):
        result = regional_leaders.build(
            ["2026-12-24"],
            [{"date": "2026-12-24", "code": "000001", "boards": 2, "registered_province": "浙江省"}],
            "2026-12-24",
        )
        self.assertEqual(result["current"][0]["province"], "浙江省")
        self.assertIsNone(result["current"][0]["max_pct_change"])
        self.assertEqual(result["current"][0]["rows"], [])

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
                cache_path = intraday.store_path(path)
                with closing(intraday.connect(cache_path)) as cache, cache:
                    cache.execute("INSERT INTO regional_market_days VALUES (?,?,?,?)", (
                        "2026-12-24", json.dumps([
                            {"date": "2026-12-24", "code": "000002", "name": "当前甲", "pct_change": 10},
                            {"date": "2026-12-24", "code": "000003", "name": "当前乙", "pct_change": 20},
                        ]), regional_leaders.SOURCE, db.now_iso()))
                result = regional_leaders.view(conn, "2026-12-24", archive_path=path)
                self.assertEqual(result["trading_days"], 1)
                self.assertEqual([row["code"] for row in result["current"][0]["rows"]], ["000003"])
                self.assertEqual(result["current"][0]["max_pct_change"], 20.0)
                self.assertEqual(result["market_status"], "ok")
                response = app.read_api(
                    type("Server", (), {"db_path": str(path), "read_only": True, "query_cache": None})(),
                    "/api/regional-leaders?date=2026-12-24",
                )
                self.assertEqual(response["history"], [])
                self.assertEqual(response["current"][0]["max_pct_change"], 20.0)

    def test_view_fetches_all_stocks_and_shows_region_without_limitups(self):
        root = temporary_workspace(self)
        path = root / "archive.sqlite3"
        day = "2026-12-24"
        with closing(db.connect(path)) as conn:
            db.save_day(conn, day, [{"code": "300001", "name": "涨停股", "boards": 1,
                                     "close": 11, "pct_change": 10}], "fixture")
            db.save_registrations(conn, [
                {"code": "300001", "province": "浙江省"},
                {"code": "000002", "province": "甘肃省"},
                {"code": "000003", "province": "甘肃省"},
            ], "fixture", db.now_iso(), [], 3)
            snapshot = {
                "300001": {"date": day, "code": "300001", "name": "涨停股", "pct_change": 10},
                "000002": {"date": day, "code": "000002", "name": "甘肃甲", "pct_change": 4.5},
                "000003": {"date": day, "code": "000003", "name": "甘肃乙", "pct_change": 4.5},
            }
            server = type("Server", (), {"db_path": str(path), "read_only": False,
                                          "query_cache": QueryCache(path)})()
            with patch.object(
                regional_leaders.public_market, "stock_directory", return_value=snapshot
            ) as fetch:
                result = app.read_api(server, f"/api/regional-leaders?date={day}")
        fetch.assert_called_once_with(day, include_change=True)
        groups = {region["province"]: region for region in result["current"]}
        self.assertEqual(set(groups), {"浙江省", "甘肃省"})
        self.assertEqual([row["code"] for row in groups["甘肃省"]["rows"]], ["000002", "000003"])
        self.assertEqual(groups["甘肃省"]["max_pct_change"], 4.5)
        self.assertEqual(result["market_status"], "ok")

    def test_regional_response_validator_tracks_market_snapshot_cache(self):
        root = temporary_workspace(self)
        path = root / "archive.sqlite3"
        with closing(db.connect(path)):
            pass
        route = "/api/regional-leaders?date=2026-12-24"
        before = app.query_etag(path, route)
        with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
            cache.execute("INSERT INTO regional_market_days VALUES (?,?,?,?)", (
                "2026-12-24", "[]", regional_leaders.SOURCE, db.now_iso()))
        self.assertNotEqual(app.query_etag(path, route), before)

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
                with closing(intraday.connect(intraday.store_path(path))) as cache, cache:
                    cache.execute("INSERT INTO regional_market_days VALUES (?,?,?,?)", (
                        "2026-12-24", json.dumps([{"date": "2026-12-24", "code": "000002",
                            "name": "盘中", "pct_change": 20}]), regional_leaders.SOURCE, db.now_iso()))
                server = type("Server", (), {"db_path": str(path), "read_only": False, "query_cache": QueryCache(path)})()
                result = app.read_api(server, "/api/regional-leaders?date=2026-12-24")
                self.assertTrue(result["provisional"])
                self.assertEqual(result["history"], [])
                self.assertEqual(result["current"][0]["max_pct_change"], 20.0)


if __name__ == "__main__":
    unittest.main()
