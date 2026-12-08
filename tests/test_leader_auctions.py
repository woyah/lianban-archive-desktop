from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from struct import pack
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import database as db
import intraday
import leader_auctions as auctions
import tdx_minutes


DAY = "2026-12-02"


def tick(price=6.07, lots=25206, at=DAY + "T09:25:00", match=True):
    return SimpleNamespace(price=price, volume=lots, trade_datetime=datetime.fromisoformat(at), is_opening_match=match)


class LeaderAuctionsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="leader-auctions-")
        self.addCleanup(self.directory.cleanup)
        self.archive = Path(self.directory.name) / "archive.sqlite3"
        self.path = intraday.store_path(self.archive)

    def save(self, code, price, *, day=DAY, time="09:25", volume=100, status="match_only"):
        points = [{"time": time, "price": price, "volume": volume}]
        with closing(intraday.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",
                         (day, code, status, json.dumps(points), "已有记录", "原来源", "", ""))

    def test_read_only_missing_database_and_legacy_database(self):
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})
        self.assertFalse(self.path.exists())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE unrelated(value)")
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})

    def test_only_dated_executions_are_written_and_lots_become_shares(self):
        self.save("600000", 8)
        self.save("000721", None, status="unavailable")
        self.save("002527", 10.29, day="2026-12-01")
        ticks = {"sz000721": tick(), "sz002527": tick(at="2026-12-01T09:25:00"),
                 "sh600001": tick(match=False), "sh600002": None, "sh600003": tick(lots=0),
                 "sh600004": tick(at=DAY + "T09:30:00")}
        codes = [symbol[2:] for symbol in ticks] + ["600000", "000721"]
        with patch.object(auctions, "_fetch", return_value={s: (t, auctions.SOURCE) for s, t in ticks.items()}) as fetch:
            self.assertEqual(auctions.collect(self.archive, DAY, codes), 1)
            self.assertEqual(auctions.collect(self.archive, DAY, codes), 0)
            fetch.assert_called_once()
            self.assertEqual(set(fetch.call_args.args[1]), set(ticks))
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {"600000": 8, "000721": 6.07})
        actual = intraday.auction_view(self.archive, DAY, "000721")
        self.assertEqual(actual["points"], [{"time": "09:25", "price": 6.07, "volume": 2520600, "amount": 15300042.0}])
        self.assertEqual(actual["source"], auctions.SOURCE)
        self.assertEqual(intraday.auction_view(self.archive, DAY, "600000")["source"], "原来源")
        self.assertEqual(intraday.auction_view(self.archive, DAY, "002527")["status"], "unchecked")

    def test_concurrent_match_from_another_source_survives(self):
        self.save("000001", 0)
        self.save("000002", 7, volume=0)
        self.save("000003", 7, time="09:30")
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})

        def while_fetching(day, symbols):
            self.assertEqual(auctions.collect(self.archive, day, ["000721"]), 0)
            self.save("000721", 6.08)
            return {symbol: (tick(), auctions.SOURCE) for symbol in symbols}

        with patch.object(auctions, "_fetch", side_effect=while_fetching):
            self.assertEqual(auctions.collect(self.archive, DAY, ["000001", "000721"]), 1)
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {"000001": 6.07, "000721": 6.08})

    def test_temporary_failure_remains_unknown_and_can_retry(self):
        with patch.object(auctions, "_fetch", side_effect=[{}, {"sz000721": (tick(), auctions.SOURCE)}]) as fetch:
            with patch.object(auctions, "monotonic", return_value=100):
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
                self.assertEqual(auctions.cached_prices(self.archive, DAY), {})
            with patch.object(auctions, "monotonic", return_value=401):
                self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 1)
            self.assertEqual(fetch.call_count, 2)

    def test_public_protocol_executes_dated_trades_without_optional_dependency(self):
        # Synthetic wire fixtures exercise the production decoder; no network.
        def integer(number):
            value = abs(number)
            result = bytearray([(value & 63) | (64 if number < 0 else 0)])
            value >>= 6
            if value:
                result[0] |= 128
            while value:
                result.append((value & 127) | (128 if value >> 7 else 0))
                value >>= 7
            return bytes(result)

        minute = pack("<Hf", 1, 10) + integer(1010) + integer(0) + integer(100)
        trade = (pack("<HfH", 1, 10, 565) + integer(1005)
                 + integer(200) + integer(2) + integer(0))
        packets = []

        def response(packet):
            packets.append(packet)
            return minute if packet.startswith(tdx_minutes.HISTORY) else trade

        for day in (DAY, datetime.now(db.TZ).date().isoformat()):
            with self.subTest(day=day), patch.object(tdx_minutes, "_request", side_effect=response), \
                    patch("tdx_auction.history", side_effect=AssertionError("indicative snapshots are not trades")):
                self.assertEqual(auctions.collect(self.archive, day, ["000721"]), 1)
                self.assertEqual(auctions.cached_prices(self.archive, day), {"000721": 10.05})
                point, = intraday.auction_view(self.archive, day, "000721")["points"]
                self.assertEqual(point, {"time": "09:25", "price": 10.05, "volume": 20000, "amount": 201000.0})
                self.assertTrue(all(int.from_bytes(packet[12:16], "little") == int(day.replace("-", ""))
                                    for packet in packets[-2:]))

    def test_public_protocol_failure_keeps_missing_evidence_retryable(self):
        with self.assertLogs(level="WARNING"), patch.object(tdx_minutes, "_request", side_effect=OSError("offline")):
            self.assertEqual(auctions.collect(self.archive, DAY, ["000721"]), 0)
        self.assertEqual(auctions.cached_prices(self.archive, DAY), {})
        self.assertFalse(self.path.exists(), "a temporary miss must not become confirmed evidence")


if __name__ == "__main__":
    unittest.main()
