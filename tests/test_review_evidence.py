from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import intraday
import review


class ReviewEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.archive = Path(self.directory.name) / "archive.sqlite3"
        self.cache = intraday.store_path(self.archive)

    def tearDown(self):
        self.directory.cleanup()

    def test_candidate_evidence_reports_cached_auction_and_intraday_facts(self):
        with closing(intraday.connect(self.cache)) as conn, conn:
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", (
                "2026-12-09", "600001", "match_only", json.dumps([
                    {"time": "09:25", "price": 10.1, "volume": 1000, "amount": 10100}
                ]), "实际撮合", "通达信", "2026-12-09T09:25:00+08:00", ""))
            conn.execute("CREATE TABLE auction_history (date TEXT,code TEXT,payload_json TEXT,checked_at TEXT,raw_path TEXT,error TEXT,PRIMARY KEY(date,code))")
            conn.execute("INSERT INTO auction_history VALUES (?,?,?,?,?,?)", (
                "2026-12-09", "600001", json.dumps({
                    "status": "full_fields", "source": "竞价过程来源", "fetched_at": "2026-12-09T09:25:00+08:00",
                    "opening_complete": True, "unmatched_available": True,
                    "points": [
                        {"time": "09:15:00", "price": 10, "matched_volume": 100, "unmatched_volume": 200, "unmatched_side": "buy", "kind": "indicative"},
                        {"time": "09:20:00", "price": 10.1, "matched_volume": 300, "unmatched_volume": 100, "unmatched_side": "sell", "kind": "indicative"},
                        {"time": "09:24:59", "price": 10.1, "matched_volume": 1000, "unmatched_volume": 0, "unmatched_side": "none", "kind": "indicative"},
                    ], "note": "竞价过程记录",
                }), "2026-12-09T09:25:00+08:00", "", ""))
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", (
                "2026-12-09", "600001", "测试分时来源", "partial", "缺少部分分钟", "2026-12-09T15:00:00+08:00", "", 10,
                json.dumps([
                    {"time": "09:30", "price": 10.1, "volume": 100, "amount": 1010},
                    {"time": "10:00", "price": 10.5, "volume": 200, "amount": 2100},
                ])))
            conn.execute("INSERT INTO seal_times VALUES (?,?,?,?,?)", (
                "2026-12-09", json.dumps({"600001": {"close": 11, "first_time": "09:45:00", "last_time": "14:50:00", "open_times": 2}}),
                "封板时间来源", "2026-12-09T15:01:00+08:00", ""))
            conn.execute("INSERT INTO broken_pools VALUES (?,?,?,?,?)", (
                "2026-12-09", json.dumps([{"code": "600001", "name": "测试股", "open_times": 2},
                                          {"code": "600004", "name": "掉队股", "open_times": 3}]),
                "炸板池来源", "2026-12-09T15:02:00+08:00", ""))
        with closing(db.connect(self.archive)) as conn, conn:
            conn.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "2026-12-09", "600001", "测试股", "沪市", "行业A", 1, 11, 10, None,
                "09:45:00", "14:50:00", 2, "原因", "测试来源"))
            conn.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "2026-12-09", "600002", "领涨股", "沪市", "行业A", 3, 12, 10, None,
                "09:35:00", "09:35:00", 0, "原因", "测试来源"))
            conn.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "2026-12-09", "600003", "助攻股", "沪市", "行业A", 1, 11, 10, None,
                "10:00:00", "10:00:00", 0, "原因", "测试来源"))
            conn.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "2026-12-09", "600004", "掉队股", "沪市", "行业A", 0, 9.5, -5, None,
                None, None, None, None, "测试来源"))
        evidence = review._cached_coverage(self.archive, "2026-12-09", ["600001"])["600001"]

        self.assertEqual(evidence["auction"], "match_only")
        self.assertEqual(evidence["auction_process"]["status"], "full_fields")
        self.assertEqual(evidence["auction_process"]["key_points"][0]["unmatched_volume"], 200)
        self.assertEqual(len(evidence["auction_process"]["points"]), 3)
        self.assertEqual(evidence["auction_detail"]["actual"]["price"], 10.1)
        self.assertEqual(evidence["minutes_detail"]["status"], "partial")
        self.assertEqual(evidence["minutes_detail"]["point_count"], 2)
        self.assertEqual(evidence["price_feedback"]["first_limit_up"], "09:45:00")
        self.assertEqual(evidence["price_feedback"]["last_limit_up"], "14:50:00")
        self.assertEqual(evidence["price_feedback"]["open_times"], 2)
        self.assertTrue(evidence["broken_board"]["present"])
        self.assertEqual(evidence["related_board"]["status"], "available")
        self.assertEqual(evidence["related_board"]["leaders"][0]["code"], "600002")
        self.assertEqual(evidence["related_board"]["helpers"][0]["code"], "600001")
        self.assertEqual(evidence["related_board"]["dropouts"][0]["code"], "600004")
        self.assertEqual(evidence["related_board"]["industry"], "行业A")

    def test_missing_cache_explains_unavailable_intraday_and_board_feedback(self):
        evidence = review._cached_coverage(self.archive, "2026-12-09", ["600001"])["600001"]

        self.assertEqual(evidence["auction_process"]["status"], "missing")
        self.assertEqual(evidence["minutes_detail"]["status"], "missing")
        self.assertEqual(evidence["price_feedback"]["status"], "missing")
        self.assertEqual(evidence["broken_board"]["present"], False)
        self.assertEqual(evidence["related_board"]["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
