import gzip
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import auction_one_price
import auction_one_price_export
import intraday
import tools.cache_auction_one_price as cache_tool


class AuctionOnePriceExportTests(unittest.TestCase):
    def test_export_is_deterministic_and_contains_only_public_whitelist_fields(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "archive.sqlite3"
            archive.touch()
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                auction_one_price.save_day(conn, "2025-12-01", [{
                    "date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 2,
                    "match_price": 11, "match_volume": 50000, "broken_time": "10:00:00",
                    "source": auction_one_price.SOURCE, "fetched_at": "2025-12-02T10:00:00+08:00",
                }], {"status": "complete", "candidate_count": 1, "checked_count": 1,
                     "missing_count": 0, "source": auction_one_price.SOURCE,
                     "note": "完整", "fetched_at": "2025-12-02T10:00:00+08:00"})
            first, second = root / "one.gz", root / "two.gz"
            auction_one_price_export.export(archive, first)
            auction_one_price_export.export(archive, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            payload = json.loads(gzip.decompress(first.read_bytes()))
            self.assertEqual(payload["schema"], 1)
            self.assertEqual(payload["rows"][0]["code"], "600000")
            forbidden = {"raw_path", "notes", "blacklist", "tags", "error", "checked_at"}
            self.assertFalse(forbidden.intersection(payload["rows"][0]))
            self.assertFalse(forbidden.intersection(payload["coverage"][0]))


    def _fixture(self, root, *, include_broken=True):
        archive = root / "archive.sqlite3"
        import database
        with closing(database.connect(archive)) as conn, conn:
            conn.execute("INSERT INTO days(date,status,source,fetched_at) VALUES(?,?,?,?)",
                         ("2025-12-01", "ok", "test", "2025-12-01T15:00:00+08:00"))
            conn.executemany("INSERT INTO events(date,code,name,market,boards,close,pct_change,source) "
                             "VALUES(?,?,?,?,?,?,?,?)", [
                ("2025-12-01", "600000", "浦发", "SH", 1, 11.0, 10.0, "test"),
                ("2025-12-01", "600001", "邯郸", "SH", 1, 11.0, 10.0, "test"),
            ])
        with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
            if include_broken:
                conn.execute("INSERT INTO broken_pools VALUES (?,?,?,?,?)", (
                    "2025-12-01", json.dumps([{"date": "2025-12-01", "code": "600000",
                        "name": "浦发", "boards": 1, "first_time": "09:35:00",
                        "broken_time": "10:00:00", "close": 11.0, "pct_change": 10.0}], ensure_ascii=False),
                    "选股宝公开破板池（全市场）", "2025-12-01T15:00:00+08:00", ""))
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", (
                "2025-12-01", "600000", "通达信", "ok", "", "2025-12-01T15:00:00+08:00", "", 10.0, "[]"))
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", (
                "2025-12-01", "600001", "通达信", "ok", "", "2025-12-01T15:00:00+08:00", "", 10.0, "[]"))
        return archive

    def test_coverage_counts_only_current_candidates_and_requires_exact_complete_coverage(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            cache_tool.record_check(archive, {"date": "2025-12-01", "code": "999999"},
                                    "confirmed_not_one_price", 10.5, 100, "stale code")
            cache_tool.record_check(archive, {"date": "2025-12-01", "code": "600000"},
                                    "confirmed_not_one_price", 11.0, 100, "checked")
            cache_tool.record_check(archive, {"date": "2025-12-01", "code": "600001"},
                                    "confirmed_one_price", 11.0, 100, "checked")
            report = cache_tool.run(archive, "2025-12-01", "2025-12-01", report_only=True)
            day = report["days"][0]
            self.assertEqual((day["candidate_count"], day["checked_count"], day["missing_count"]), (2, 2, 0))
            self.assertEqual(day["status"], "complete")

    def test_complete_coverage_requires_valid_broken_pool_source(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                conn.execute("UPDATE broken_pools SET source=? WHERE date=?", ("unverified source", "2025-12-01"))
            cache_tool.record_check(archive, {"date": "2025-12-01", "code": "600000"},
                                    "confirmed_not_one_price", 11.0, 100, "checked")
            cache_tool.record_check(archive, {"date": "2025-12-01", "code": "600001"},
                                    "confirmed_not_one_price", 11.0, 100, "checked")
            report = cache_tool.run(archive, "2025-12-01", "2025-12-01", report_only=True)
            self.assertEqual(report["days"][0]["status"], "partial")

    def test_verified_shanghai_shenzhen_breaks_are_candidates_but_not_full_market_coverage(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp), include_broken=False)
            day = '2025-12-01'
            broken = dict(date=day, code='000003', name='样本', boards=0, first_time='09:30:15',
                          broken_time='09:30', close=10.5, pct_change=5)
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                cache_tool.intraday_sources.save_broken_pool(conn, day, [broken],
                    cache_tool.intraday_sources.THS_BROKEN_SOURCE, 'ths.json')
            candidates, pool = cache_tool.candidates_for_day(archive, day)
            self.assertEqual(len(candidates), 3)
            self.assertEqual(pool['rows'], [broken])
            self.assertIsNone(cache_tool.validate_limit_touch(candidates[0], 10))
            for candidate in candidates:
                cache_tool.record_check(archive, candidate, 'confirmed_not_one_price', 10, 100)
            self.assertEqual(cache_tool.coverage_summary(archive, day)['status'], 'partial')

    def test_cached_only_reuses_only_valid_official_auction_rows_without_network(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                # The official 09:25 cache stores a single match row and the
                # local TDX collector validated its dated reference before saving.
                conn.execute("DELETE FROM sessions WHERE date=? AND code=?", ("2025-12-01", "600000"))
                conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", (
                    "2025-12-01", "600000", "match_only",
                    json.dumps([{"time": "09:25", "price": 11.0, "volume": 50000}]),
                    "", auction_one_price.SOURCE, "2025-12-01T15:00:00+08:00", ""))
            with mock.patch.object(cache_tool.tdx_minutes, "stock_history", side_effect=AssertionError("network")), \
                 mock.patch.object(cache_tool.intraday_sources, "fetch_broken_pool", side_effect=AssertionError("network")):
                report = cache_tool.run(archive, "2025-12-01", "2025-12-01", cached_only=True)
            day = report["days"][0]
            self.assertEqual((day["checked_count"], day["one_price_count"], day["missing_count"]), (1, 1, 1))
            self.assertEqual(day["status"], "partial")

    def test_cached_only_reuses_exact_source_written_by_historical_match_adapter(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                conn.execute("DELETE FROM sessions WHERE date=? AND code=?", ("2025-12-01", "600000"))
                conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", (
                    "2025-12-01", "600000", "match_only",
                    json.dumps([{"time": "09:25", "price": 11.0, "volume": 50000}]),
                    "", "通达信历史成交（09:25 撮合）", "2025-12-01T15:00:00+08:00", ""))
            report = cache_tool.run(archive, "2025-12-01", "2025-12-01", cached_only=True)
            self.assertEqual((report["days"][0]["checked_count"], report["days"][0]["one_price_count"]), (1, 1))

    def test_cached_only_rejects_unofficial_or_malformed_match_rows(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                conn.executemany("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", [
                    ("2025-12-01", "600000", "match_only",
                     json.dumps([{"time": "09:25", "price": 11, "volume": 50000}]),
                     "", "other", "2025-12-01T15:00:00+08:00", ""),
                    ("2025-12-01", "600001", "match_only",
                     json.dumps([{"time": "09:25", "price": 11, "volume": 50000},
                                 {"time": "09:25", "price": 11, "volume": 50000}]),
                     "", auction_one_price.SOURCE, "2025-12-01T15:00:00+08:00", ""),
                ])
            report = cache_tool.run(archive, "2025-12-01", "2025-12-01", cached_only=True)
            day = report["days"][0]
            self.assertEqual((day["checked_count"], day["missing_count"]), (0, 2))

    def test_cached_only_rejects_invalid_cached_price_and_volume(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            with closing(intraday.connect(intraday.store_path(archive))) as conn, conn:
                conn.executemany("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)", [
                    ("2025-12-01", "600000", "match_only",
                     json.dumps([{"time": "09:25", "price": 0, "volume": 50000}]),
                     "", auction_one_price.SOURCE, "2025-12-01T15:00:00+08:00", ""),
                    ("2025-12-01", "600001", "match_only",
                     json.dumps([{"time": "09:25", "price": 11, "volume": 0}]),
                     "", "通达信历史成交（09:25 撮合）", "2025-12-01T15:00:00+08:00", ""),
                ])
            report = cache_tool.run(archive, "2025-12-01", "2025-12-01", cached_only=True)
            self.assertEqual((report["days"][0]["checked_count"], report["days"][0]["missing_count"]), (0, 2))

    def test_formal_match_is_missing_when_closing_event_price_does_not_match_limit(self):
        candidate = {"date": "2025-12-01", "code": "600000", "name": "浦发",
                     "close": 10.8, "pct_change": 8.0, "limit_touch_source": "closing_event"}
        with mock.patch.object(cache_tool.tdx_minutes, "stock_history",
                               return_value={"previous_close": 10.0}), \
             mock.patch.object(cache_tool.tdx_minutes, "auction_history",
                               return_value={"points": [{"time": "09:25", "price": 11.0, "volume": 50000}]}):
            status, _, _, note = cache_tool.check_candidate("unused.sqlite3", candidate)
        self.assertEqual(status, "missing")
        self.assertIn("收盘价", note)

    def test_broken_pool_candidate_requires_valid_first_touch_time(self):
        candidate = {"date": "2025-12-01", "code": "600000", "name": "浦发",
                     "close": 10.5, "pct_change": 5.0, "limit_touch_source": "broken_pool",
                     "broken_time": "09:37:00"}
        with mock.patch.object(cache_tool.tdx_minutes, "stock_history",
                               return_value={"previous_close": 10.0}), \
             mock.patch.object(cache_tool.tdx_minutes, "auction_history",
                               return_value={"points": [{"time": "09:25", "price": 10.5, "volume": 50000}]}):
            status, _, _, note = cache_tool.check_candidate("unused.sqlite3", candidate)
        self.assertEqual(status, "missing")
        self.assertIn("触板时刻", note)

    def test_malformed_market_response_marks_one_candidate_missing_and_continues(self):
        with TemporaryDirectory() as temp:
            archive = self._fixture(Path(temp))
            with mock.patch.object(cache_tool.tdx_minutes, "stock_history",
                                   side_effect=[{}, {"previous_close": 10.0}]), \
                 mock.patch.object(cache_tool.tdx_minutes, "auction_history",
                                   return_value={"points": [{"time": "09:25", "price": 11.0, "volume": 50000}]}):
                report = cache_tool.run(archive, "2025-12-01", "2025-12-01")
            day = report["days"][0]
            self.assertEqual((day["checked_count"], day["missing_count"]), (1, 1))

    def test_market_key_type_and_attribute_errors_are_isolated_per_candidate(self):
        good_point = {"time": "09:25", "price": 11.0, "volume": 50000}
        scenarios = (({}, None), (None, None), ({"previous_close": 10.0}, [None]))
        for session_response, malformed_points in scenarios:
            with self.subTest(session_response=session_response, malformed_points=malformed_points), TemporaryDirectory() as temp:
                archive = self._fixture(Path(temp))
                stock_responses = [session_response, {"previous_close": 10.0}]
                auction_responses = [{"points": [good_point]}]
                if malformed_points is not None:
                    auction_responses.insert(0, {"points": malformed_points})
                with (mock.patch.object(cache_tool.tdx_minutes, "stock_history",
                                        side_effect=lambda *args: stock_responses.pop(0)),
                      mock.patch.object(cache_tool.tdx_minutes, "auction_history",
                                        side_effect=lambda *args: auction_responses.pop(0))):
                    report = cache_tool.run(archive, "2025-12-01", "2025-12-01")
                day = report["days"][0]
                self.assertEqual((day["checked_count"], day["missing_count"]), (1, 1))

    def test_overflowing_match_volume_is_recorded_missing(self):
        candidate = {"date": "2025-12-01", "code": "600000", "name": "浦发",
                     "close": 11.0, "pct_change": 10.0, "limit_touch_source": "closing_event"}
        with (mock.patch.object(cache_tool.tdx_minutes, "stock_history",
                                return_value={"previous_close": 10.0}),
              mock.patch.object(cache_tool.tdx_minutes, "auction_history",
                                return_value={"points": [{"time": "09:25", "price": 11.0,
                                                           "volume": float("inf")}]})):
            result = cache_tool.check_candidate("unused.sqlite3", candidate)
        self.assertEqual(result[0], "missing")
        self.assertIn("OverflowError", result[3])


if __name__ == "__main__":
    unittest.main()
