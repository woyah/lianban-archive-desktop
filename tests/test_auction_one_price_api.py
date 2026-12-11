from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
import auction_one_price
import intraday


class AuctionOnePriceApiTests(unittest.TestCase):
    def test_route_returns_cached_data_and_missing_state_without_network_access(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price.save_day(conn, "2025-12-01", [{
                    "date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 1,
                    "match_price": 11, "match_volume": 12000, "broken_time": None,
                    "fetched_at": "2025-12-02T10:00:00+08:00",
                }], {"status": "partial", "candidate_count": 2, "checked_count": 1,
                     "missing_count": 1, "source": auction_one_price.SOURCE,
                     "note": "部分", "fetched_at": "2025-12-02T10:00:00+08:00"})
            server = SimpleNamespace(db_path=archive, read_only=True)
            with patch("requests.get", side_effect=AssertionError("route must not fetch")):
                cached = app.read_api(server, "/api/date/auction-one-price?date=2025-12-01")
                missing = app.read_api(server, "/api/date/auction-one-price?date=2025-12-02")
            self.assertEqual(cached["status"], "partial")
            self.assertEqual(cached["rows"][0]["match_volume"], 12000)
            self.assertEqual(missing["status"], "missing")
            with self.assertRaises(ValueError):
                app.read_api(server, "/api/date/auction-one-price?date=2025-02-30")

    def test_route_preserves_all_coverage_states_including_complete_empty_day(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            states = ("complete", "pending", "partial")
            with intraday.connect(intraday.store_path(archive)) as conn:
                for day, status in zip(("2025-12-03", "2025-12-04", "2025-12-05"), states):
                    auction_one_price.save_day(conn, day, [], {
                        "status": status, "candidate_count": 0, "checked_count": 0,
                        "missing_count": 0, "source": auction_one_price.SOURCE,
                        "note": f"{status} note", "fetched_at": "2025-12-06T10:00:00+08:00",
                    })
            server = SimpleNamespace(db_path=archive, read_only=True)
            with patch("requests.get", side_effect=AssertionError("route must not fetch")):
                responses = [app.read_api(server, f"/api/date/auction-one-price?date={day}")
                             for day in ("2025-12-03", "2025-12-04", "2025-12-05", "2025-12-06")]
            self.assertEqual([response["status"] for response in responses],
                             ["complete", "pending", "partial", "missing"])
            self.assertEqual(responses[0]["available_through"], "2025-12-05")
            self.assertTrue(all(response["rows"] == [] for response in responses))
            self.assertEqual(responses[0]["coverage"]["accepted_count"], 0)
            self.assertEqual(responses[1]["note"], "pending note")

    def test_complete_day_returns_its_cached_rows(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price.save_day(conn, "2025-12-08", [{
                    "date": "2025-12-08", "code": "000001", "name": "平安银行", "boards": 2,
                    "match_price": 12.34, "match_volume": 5600, "broken_time": "10:15",
                    "fetched_at": "2025-12-09T10:00:00+08:00",
                }], {"status": "complete", "candidate_count": 1, "checked_count": 1,
                    "missing_count": 0, "source": auction_one_price.SOURCE, "note": "核验完成",
                    "fetched_at": "2025-12-09T10:00:00+08:00"})
            result = app.read_api(SimpleNamespace(db_path=archive, read_only=True),
                                  "/api/date/auction-one-price?date=2025-12-08")
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["rows"][0]["code"], "000001")
            self.assertEqual(result["rows"][0]["broken_time"], "10:15")
            self.assertEqual(result["source"], auction_one_price.SOURCE)

    def test_missing_cache_is_read_only_and_does_not_create_intraday_database(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "archive.sqlite3"
            archive.touch()
            server = SimpleNamespace(db_path=archive, read_only=True)
            result = app.read_api(server, "/api/date/auction-one-price?date=2025-12-07")
            self.assertEqual(result["status"], "missing")
            self.assertFalse(intraday.store_path(archive).exists())


if __name__ == "__main__":
    unittest.main()
