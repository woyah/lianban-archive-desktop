from contextlib import closing
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import database as db
import intraday
import intraday_ths
import limit_up_insights


class LimitUpInsightsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "archive.sqlite3"
        with closing(db.connect(self.path)) as conn, conn:
            for day in ("2025-12-01", "2025-12-02", "2025-12-03"):
                conn.execute("INSERT INTO days(date,status,source,note,count,fetched_at) VALUES (?, 'ok','test','',0,'2025-12-14T00:00:00')", (day,))
            conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)",
                         ("600001", "上海市", "上海市", "上海", "", "test", "2025-12-01T00:00:00"))
            conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)",
                         ("600002", "上海市", "上海市", "上海", "", "test", "2025-12-01T00:00:00"))
            conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)",
                         ("600003", "浙江省", "杭州市", "杭州", "", "test", "2025-12-01T00:00:00"))
            for day, code, boards in (("2025-12-01", "600001", 2), ("2025-12-02", "600001", 4),
                                      ("2025-12-02", "600002", 1), ("2025-12-03", "600003", 3)):
                conn.execute("INSERT INTO events(date,code,name,market,industry,boards,source) VALUES (?,?,?,'沪市主板','测试',?,'test')",
                             (day, code, "样本" + code, boards))
            # More than six regions guards against a silent front-end TOP-N cutoff.
            for index, province in enumerate(("安徽省", "福建省", "甘肃省", "贵州省", "海南省", "河北省", "河南省", "黑龙江省"), 10):
                code = f"600{index:03d}"
                conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?)",
                             (code, province, province, province, "", "test", "2025-12-01T00:00:00"))
                conn.execute("INSERT INTO events(date,code,name,market,industry,boards,source) VALUES ('2025-12-03',?,?, '沪市主板','测试',?,'test')",
                             (code, "样本" + code, index - 8))
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            conn.execute("INSERT INTO sector_cache VALUES (?,?)", ("catalog:THS", json.dumps({"rows": [
                {"code": "THS000001", "name": "机器人概念", "category": "concept"},
                {"code": "THS000002", "name": "机械设备", "category": "industry"}], "status": "ok"})))
            for code in ("600001", "600002", "600003", *(f"600{index:03d}" for index in range(10, 18))):
                conn.execute("INSERT INTO sector_cache VALUES (?,?)", ("stock-sectors:THS:" + code, json.dumps({"parts": {
                    "concept": {"codes": ["THS000001"], "fetched_at": "2025-12-01T10:00:00"},
                    "industry": {"codes": ["THS000002"], "fetched_at": "2025-12-01T10:00:00"}}, "failures": {}})))

    def tearDown(self):
        self.temp.cleanup()

    def test_insights_include_per_stock_history_and_regional_daily_series(self):
        with closing(db.connect(self.path)) as conn, conn:
            result = limit_up_insights.view(conn, self.path, "2025-12-03")
        self.assertEqual(result["window_start"], "2025-12-01")
        self.assertEqual(result["window_end"], "2025-12-03")
        self.assertEqual(result["days"], ["2025-12-01", "2025-12-02", "2025-12-03"])
        self.assertEqual(result["stocks"]["600001"], {"count": 2, "max_boards": 4, "complete": True})
        shanghai = next(row for row in result["regions"] if row["name"] == "上海")
        self.assertEqual(shanghai["counts"], [1, 2, 0])
        self.assertEqual(shanghai["heights"], [2, 4, 0])
        self.assertEqual(shanghai["hot"][1][0], {"name": "机器人概念", "category": "concept", "count": 2})
        self.assertEqual(len(result["regions"]), 34, "the API returns every province-level region, including all-zero regions")
        beijing = next(row for row in result["regions"] if row["name"] == "北京")
        self.assertEqual(beijing["counts"], [0, 0, 0])
        self.assertEqual(beijing["heights"], [0, 0, 0], "zero-activity regions remain visible with zero values")
        anhui = next(row for row in result["regions"] if row["name"] == "安徽")
        self.assertEqual(anhui["counts"], [0, 0, 1])
        self.assertEqual(anhui["heights"], [0, 0, 2], "regional height is the maximum event.boards per date")
        self.assertEqual(result["sector_coverage"], "ok")

    def test_unregistered_region_is_kept_alongside_all_province_series(self):
        with closing(db.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO events(date,code,name,market,industry,boards,source) VALUES ('2025-12-03','699999','待补注册地','沪市主板','测试',2,'test')")
            result = limit_up_insights.view(conn, self.path, "2025-12-03")
        missing = next(row for row in result["regions"] if row["name"] == "地区待补充")
        self.assertEqual(len(result["regions"]), 35, "unregistered stocks add one explicit series without hiding any of the 34 provinces")
        self.assertEqual(missing["counts"], [0, 0, 1])
        self.assertEqual(missing["heights"], [0, 0, 2])

    def test_read_api_exposes_the_insights_without_network_refresh(self):
        result = app.read_api(SimpleNamespace(db_path=self.path), "/api/date/limit-up-insights?date=2025-12-03")
        self.assertEqual(result["date"], "2025-12-03")
        self.assertEqual(result["stocks"]["600001"]["max_boards"], 4)

    def test_industry_only_cache_uses_bundled_catalog_without_requests(self):
        industry = next(row for row in intraday_ths.catalog() if row["category"] == "industry")
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            conn.execute("DELETE FROM sector_cache")
            conn.execute("INSERT INTO sector_cache VALUES (?,?)", ("stock-sectors:THS:600001", json.dumps({
                "parts": {"industry": {"codes": [industry["code"]]}}, "failures": {}})))
        with patch("requests.get", side_effect=AssertionError("offline trends must not fetch")):
            result = app.read_api(SimpleNamespace(db_path=self.path), "/api/date/limit-up-insights?date=2025-12-03")
        shanghai = next(row for row in result["regions"] if row["name"] == "上海")
        self.assertEqual(shanghai["hot"][1], [{"name": industry["name"], "category": "industry", "count": 1}])
        self.assertEqual(result["sector_coverage"], "partial")

    def test_partial_archive_and_missing_sector_cache_are_explicit(self):
        with closing(db.connect(self.path)) as conn, conn:
            conn.execute("DELETE FROM days WHERE date='2025-12-01'")
        with closing(intraday.connect(intraday.store_path(self.path))) as conn, conn:
            conn.execute("DELETE FROM sector_cache")
        with closing(db.connect(self.path)) as conn, conn:
            result = limit_up_insights.view(conn, self.path, "2025-12-03")
        self.assertFalse(result["archive_complete"])
        self.assertEqual(result["sector_coverage"], "missing")


if __name__ == "__main__":
    unittest.main()
