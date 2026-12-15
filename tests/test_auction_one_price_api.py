from io import BytesIO
import json
from pathlib import Path
import sqlite3
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
import auction_one_price
import intraday


class AuctionOnePriceApiTests(unittest.TestCase):
    def test_dated_provider_converts_lots_once_and_separates_the_closing_auction(self):
        import tdx_auction
        raw = pack('<H', 4) + b''.join(pack('<HfIiBB', minute, 12.31, 56, unmatched, 0, second)
             for minute, second, unmatched in [(555, 0, 8), (564, 57, -23), (565, 1, 54), (897, 0, 17)])
        with patch.object(tdx_auction, '_fetch', return_value=raw):
            data = tdx_auction.history('sz000001', '2025-12-08')
        self.assertEqual(auction_one_price.unmatched_snapshot(data, '2025-12-08', '000001'),
                         dict(time='09:24:57', price=12.31, volume=2300, side='sell', amount=28313))

    def test_supplement_route_requires_writable_server_and_validated_request(self):
        handler = object.__new__(app.Handler)
        handler.path = '/api/intraday/auction-unmatched'
        handler.server = SimpleNamespace(db_path='fixture', read_only=True)
        body = b'{"date":"2025-12-08","code":"000001"}'
        handler.headers = {'Content-Type': 'application/json', 'Content-Length': str(len(body))}
        handler.rfile = BytesIO(body)
        handler.reply = lambda result, status=200: status
        with patch('auction_one_price.collect_unmatched') as collect:
            self.assertEqual(handler.do_POST(), 403)
            collect.assert_not_called()
            handler.server.read_only = False
            self.assertEqual(handler.do_POST(), 200)
            collect.assert_called_once_with('fixture', '2025-12-08', '000001')

    def test_snapshot_uses_its_own_price_and_share_quantity_and_preserves_zero(self):
        day, code = '2025-12-08', '000001'
        point = dict(time='09:24:57', price=12.31, matched_volume=5600, unmatched_volume=2300, unmatched_side='buy', kind='indicative')
        history = dict(date=day, code=code, status='full_fields', unmatched_available=True, points=[point])

        def read(**updates):
            return auction_one_price.unmatched_snapshot({**history, **updates}, day, code)

        trade = dict(time='09:25:00', price=12.34, matched_volume=5600)
        self.assertEqual(read(points=[point, trade]), dict(time='09:24:57', price=12.31, volume=2300, side='buy', amount=28313))
        final = dict(point, time='09:25:00', unmatched_side='sell', unmatched_volume=100)
        self.assertEqual(read(points=[point, final, dict(point, time='09:25:01')])['side'], 'sell')
        self.assertEqual(read(points=[point, dict(final, unmatched_side='none', unmatched_volume=0)])['amount'], 0)
        self.assertEqual(read(points=[dict(point, price=1.005, unmatched_volume=1)])['amount'], 1.01)
        for updates in [dict(date='2025-12-09'), dict(code='600000'), dict(unmatched_available=False),
                        dict(opening_complete=False), dict(points=[trade]), dict(points=[dict(point, time='09:17:57')]),
                        dict(points=[dict(point, code='600000')]), dict(points=[dict(point, price=float('nan'))]),
                        dict(points=[point, dict(final, unmatched_volume=None)]), dict(points=[point, dict(final, unmatched_volume=-1)]),
                        dict(points=[dict(point, unmatched_side='none')]), dict(points=[dict(point, unmatched_volume=True)])]:
            with self.subTest(updates=updates):
                self.assertIsNone(read(**updates))

    def test_date_view_joins_registered_province_and_matching_history_only(self):
        with TemporaryDirectory() as temp:
            archive = Path(temp) / 'archive.sqlite3'
            day = '2025-12-08'
            codes = ['000001', '000002', '000003']
            with sqlite3.connect(archive) as conn:
                conn.execute('CREATE TABLE company_registrations (code TEXT PRIMARY KEY,province TEXT,address TEXT)')
                conn.execute("INSERT INTO company_registrations VALUES ('000001','广东省','private')")
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price.save_day(conn, day, [dict(date=day, code=code, name='示例', boards=1,
                    match_price=12.34, match_volume=5600) for code in codes], dict(status='complete', candidate_count=3,
                    checked_count=3, missing_count=0, fetched_at='2025-12-09T10:00:00+08:00'))
                conn.execute('CREATE TABLE auction_history (date TEXT,code TEXT,payload_json TEXT,PRIMARY KEY(date,code))')
                payload = json.dumps(dict(date=day, code=codes[0], status='full_fields', unmatched_available=True,
                    points=[dict(time='09:24:59', price=12.33, unmatched_side='sell', unmatched_volume=400)], raw_path='private'))
                conn.executemany('INSERT INTO auction_history VALUES (?,?,?)',
                    [(day, codes[0], payload), (day, codes[1], payload), (day, codes[2], '{bad'), ('2025-12-09', codes[0], '{}')])
            data = app.read_api(SimpleNamespace(db_path=archive, read_only=True), '/api/date/auction-one-price?date=' + day)
            first, second, third = data['rows']
            self.assertEqual(first['registered_province'], '广东省')
            self.assertEqual(first['unmatched']['amount'], 4932)
            self.assertIsNone(second['registered_province'])
            self.assertIsNone(second['unmatched'])
            self.assertIsNone(third['unmatched'])
            self.assertNotIn('private', json.dumps(data))
            evidence = dict(date=day, code=codes[2], points=[dict(time='09:24:58', price=12.34,
                            unmatched_side='buy', unmatched_volume=100, kind='indicative')])
            with patch('tdx_auction.history', return_value=evidence) as fetch:
                with self.assertRaises(ValueError):
                    auction_one_price.collect_unmatched(archive, day, '600000')
                auction_one_price.collect_unmatched(archive, day, codes[0])
                fetch.assert_not_called()
                with self.assertRaises(ValueError):
                    auction_one_price.collect_unmatched(archive, day, codes[1])
                self.assertEqual(auction_one_price.collect_unmatched(archive, day, codes[2])['unmatched']['amount'], 1234)
                self.assertEqual(auction_one_price.view_day(archive, day)['rows'][2]['unmatched']['amount'], 1234)
                self.assertEqual(fetch.call_count, 2)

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
