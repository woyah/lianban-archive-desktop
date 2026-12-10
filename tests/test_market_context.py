from datetime import date, datetime
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as db
import market_context


DAY = "2026-12-09"


def history(*, code="000001", day=DAY, last_time="15:00", close=101.25, previous=100):
    selected = date.fromisoformat(day)
    return SimpleNamespace(code=code, trading_date=selected, prev_close=previous,
                           points=[SimpleNamespace(time=datetime.combine(selected, datetime.strptime(last_time, "%H:%M").time()),
                                                   time_label=last_time, price=close, volume=1)])


class MarketContextTests(unittest.TestCase):
    def test_normalize_requires_date_identity_and_confirmed_close(self):
        row = market_context.normalize_index("sh000001", DAY, history())
        self.assertEqual(row["pct_change"], 1.25)
        with self.assertRaisesRegex(ValueError, "收盘"):
            market_context.normalize_index("sh000001", DAY, history(last_time="14:59"))
        with self.assertRaisesRegex(ValueError, "日期"):
            market_context.normalize_index("sh000001", DAY, history(day="2026-12-08"))

    def test_collect_caches_per_index_status_and_view_never_fetches(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "archive.sqlite3"
            with closing(db.connect(archive)):
                pass
            with patch("tdx_minutes.index_history", side_effect=[history(), OSError("offline"), history(code="399006", close=102)]) as fetch:
                first = market_context.collect(archive, DAY)
                self.assertEqual(first["status"], "partial")
                self.assertEqual(fetch.call_count, 3)
            with patch("tdx_minutes.index_history", side_effect=AssertionError("view must remain offline")):
                cached = market_context.view(archive, DAY)
                self.assertEqual(cached["indices"][0]["status"], "ok")
                self.assertEqual(cached["indices"][1]["status"], "missing")
                self.assertEqual(cached["indices"][2]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
