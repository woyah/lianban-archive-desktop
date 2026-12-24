import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import auction_one_price
import intraday


class AuctionOnePriceTests(unittest.TestCase):
    def test_match_is_classified_only_when_official_price_equals_daily_limit(self):
        stock = {"code": "600000", "name": "浦发银行", "date": "2025-12-01"}
        self.assertTrue(auction_one_price.is_auction_one_price(stock, Decimal("10.00"), Decimal("11.00")))
        self.assertFalse(auction_one_price.is_auction_one_price(stock, Decimal("10.00"), Decimal("10.99")))

    def test_new_302_growth_board_code_uses_twenty_percent_limit(self):
        stock = {"code": "302132", "name": "中航成飞", "date": "2026-12-24"}
        self.assertEqual(auction_one_price.limit_rate(stock), Decimal("0.20"))
        self.assertTrue(auction_one_price.is_auction_one_price(stock, Decimal("50.00"), Decimal("60.00")))

    def test_classify_match_rejects_invalid_and_pre_window_days(self):
        stock = {"code": "600000", "name": "浦发银行", "date": "2025-11-30"}
        self.assertIsNone(auction_one_price.classify_match("2025-11-30", stock, 10, 11))
        self.assertIsNone(auction_one_price.classify_match("not-a-day", stock, 10, 11))
        self.assertTrue(auction_one_price.classify_match(
            "2025-12-01", {**stock, "date": "2025-12-01"}, 10, 11))

    def test_writes_reject_pre_window_days_for_rows_coverage_and_checks(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            with intraday.connect(intraday.store_path(archive)) as conn:
                with self.assertRaises(ValueError):
                    auction_one_price.save_check(conn, "2025-11-30", "600001", "missing",
                                                 None, None, "", "2025-12-01T10:00:00+08:00")
                with self.assertRaises(ValueError):
                    auction_one_price.save_day(conn, "2025-11-30", [{
                        "date": "2025-11-30", "code": "600000", "name": "浦发",
                        "match_price": 11, "match_volume": 1,
                    }], {"status": "complete", "candidate_count": 1, "checked_count": 1,
                        "missing_count": 0, "fetched_at": "2025-12-01T10:00:00+08:00"})
                with self.assertRaises(ValueError):
                    auction_one_price.save_day(conn, "2025-11-30", [], {
                        "status": "complete", "candidate_count": 0, "checked_count": 0,
                        "missing_count": 0, "fetched_at": "2025-12-01T10:00:00+08:00"})

    def test_coverage_counts_must_partition_candidates_and_complete_means_all_checked(self):
        invalid_counts = [
            ("partial", 2, 3, 0),  # checked exceeds candidate count
            ("partial", 2, 0, 3),  # missing exceeds candidate count
            ("partial", 2, 1, 0),  # candidates are unaccounted for
            ("partial", 2, 2, 1),  # checked plus missing exceeds candidates
            ("partial", -1, 0, 0),
            ("complete", 2, 1, 1),  # complete coverage has a missing candidate
            ("complete", 2, 1, 0),  # complete coverage has an unchecked candidate
        ]
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            with intraday.connect(intraday.store_path(archive)) as conn:
                for status, candidates, checked, missing in invalid_counts:
                    with self.subTest(status=status, candidates=candidates, checked=checked, missing=missing):
                        with self.assertRaises(ValueError):
                            auction_one_price.save_day(conn, "2025-12-01", [], {
                                "status": status, "candidate_count": candidates,
                                "checked_count": checked, "missing_count": missing,
                                "fetched_at": "2025-12-02T10:00:00+08:00"})
                auction_one_price.save_day(conn, "2025-12-01", [], {
                    "status": "partial", "candidate_count": 2, "checked_count": 1,
                    "missing_count": 1, "fetched_at": "2025-12-02T10:00:00+08:00"})

    def test_risk_warning_stock_uses_five_percent_limit(self):
        stock = {"code": "600001", "name": "*ST示例", "date": "2025-12-01"}
        self.assertTrue(auction_one_price.is_auction_one_price(stock, Decimal("10.00"), Decimal("10.50")))
        self.assertFalse(auction_one_price.is_auction_one_price(stock, Decimal("10.00"), Decimal("11.00")))

    def test_unknown_rule_and_unrestricted_listing_return_unknown(self):
        stock = {"code": "300001", "name": "新上市", "date": "2025-12-01", "limit_rate": None}
        self.assertIsNone(auction_one_price.is_auction_one_price(stock, Decimal("10.00"), Decimal("11.00")))

    def test_candidates_merge_limit_up_and_broken_by_date_and_code(self):
        limit_rows = [{"date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 2}]
        broken_rows = [{"date": "2025-12-01", "code": "600000", "name": "浦发", "broken_time": "10:00:00"},
                       {"date": "2025-12-01", "code": "600001", "name": "邯郸", "broken_time": "10:01:00"}]
        rows = auction_one_price.merge_candidates(limit_rows, broken_rows)
        self.assertEqual([(r["code"], r["boards"], r["broken_time"]) for r in rows],
                         [("600000", 2, "10:00:00"), ("600001", 0, "10:01:00")])

    def test_saved_day_returns_public_rows_and_distinguishes_complete_empty(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price.save_day(conn, "2025-12-01", [{
                    "date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 2,
                    "match_price": 11.0, "match_volume": 50000, "broken_time": None,
                    "source": auction_one_price.SOURCE, "fetched_at": "2025-12-02T10:00:00+08:00",
                    "raw_path": "/private/raw.bin", "notes": "private",
                }], {"status": "complete", "candidate_count": 1, "checked_count": 1,
                     "missing_count": 0, "source": auction_one_price.SOURCE,
                     "note": "完整", "fetched_at": "2025-12-02T10:00:00+08:00"})
            result = auction_one_price.view_day(archive, "2025-12-01")
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["coverage"]["accepted_count"], 1)
            self.assertEqual(result["rows"][0]["match_volume"], 50000)
            self.assertNotIn("raw_path", result["rows"][0])
            self.assertNotIn("notes", result["rows"][0])
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price.save_check(conn, "2025-12-01", "600001", "confirmed_not_one_price",
                                             10.99, 1000, "撮合价低于涨停价", "2025-12-02T10:00:00+08:00")
                self.assertEqual(conn.execute("SELECT status FROM auction_one_price_checks WHERE code='600001'").fetchone()[0],
                                 "confirmed_not_one_price")
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price.save_day(conn, "2025-12-02", [], {
                    "status": "complete", "candidate_count": 0, "checked_count": 0,
                    "missing_count": 0, "source": auction_one_price.SOURCE,
                    "note": "已核对，无记录", "fetched_at": "2025-12-03T10:00:00+08:00"})
            empty = auction_one_price.view_day(archive, "2025-12-02")
            self.assertEqual((empty["status"], empty["rows"]), ("complete", []))


if __name__ == "__main__":
    unittest.main()
