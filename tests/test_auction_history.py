"""Auction timestamps, units, day isolation and safe cache upgrades."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import importlib.util
import json
import unittest
from unittest.mock import patch

from tools.testing import temporary_workspace
import database as db
import intraday

MODULE = Path(__file__).resolve().parents[1] / "auction_history.py"


class AuctionHistoryTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(MODULE.exists(), "a dated auction-history collector is needed")
        import auction_history
        self.history = auction_history
        historical_source = patch('tdx_auction.history', side_effect=OSError('fixture has no process'))
        historical_source.start()
        self.addCleanup(historical_source.stop)
        self.path = temporary_workspace(self) / "archive.sqlite3"
        with closing(db.connect(self.path)) as conn:
            db.save_day(conn, "2026-12-04", [{"date": "2026-12-04", "code": "002298", "name": "中电鑫龙", "boards": 1, "close": 8.69, "pct_change": 10}], "test")
        self.quote = {"rc": 0, "data": {"f57": "002298", "f60": 790, "f59": 2,
            "f86": int(datetime(2026, 12, 4, 15, 0, tzinfo=db.TZ).timestamp())}}
        self.ticks = {"rc": 0, "data": {"code": "002298", "market": 0, "prePrice": 7.9,
            "details": ["09:15:00,7.93,161,0,4", "09:20:09,7.94,303,0,4", "09:24:57,7.90,1681,0,4", "09:25:00,7.94,2419,257,1", "09:30:00,7.94,2805,11,2"]}}

    def test_public_ticks_keep_seconds_convert_lots_and_do_not_invent_unmatched(self):
        data = self.history.normalize_eastmoney(self.quote, self.ticks, "2026-12-04", "002298")
        self.assertEqual(data["points"][0], {"time": "09:15:00", "price": 7.93, "matched_volume": 16100})
        self.assertEqual(data["points"][-1]["time"], "09:25:00")
        self.assertEqual(data["points"][-1]["matched_volume"], 241900)
        self.assertFalse(data["unmatched_available"])
        self.assertNotIn("unmatched_volume", data["points"][0])
        self.assertEqual(data["status"], "matched_only")

    def test_wrong_day_code_reference_duplicates_and_bad_prices_are_rejected(self):
        for mutate in [lambda q,t: q["data"].update(f57="600000"),
                       lambda q,t: t["data"].update(code="600000"),
                       lambda q,t: t["data"].update(prePrice=8.9),
                       lambda q,t: t["data"]["details"].insert(0,t["data"]["details"][0]),
                       lambda q,t: t["data"]["details"].insert(0,"09:14:59,7.9,10,0,4"),
                       lambda q,t: t["data"]["details"].insert(0,"09:15:00,NaN,10,0,4")]:
            q,t = deepcopy(self.quote),deepcopy(self.ticks); mutate(q,t)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                self.history.normalize_eastmoney(q,t,"2026-12-04","002298")
        with self.assertRaises(ValueError):
            self.history.normalize_eastmoney(self.quote,self.ticks,"2026-12-03","002298")

    def test_old_date_never_fetches_undated_current_ticks(self):
        with patch.object(self.history,"fetch",return_value=(self.quote,"local/quote.json")) as fetch:
            self.history.collect(self.path,"2026-12-03","002298")
        self.assertEqual(fetch.call_count,0)
        result=self.history.view(self.path,"2026-12-03","002298")
        self.assertEqual(result["status"],"unavailable")
        self.assertEqual(result["points"],[])
        self.assertNotIn("raw_path",result)

    def test_practice_match_can_use_previous_list_close_without_same_day_minutes(self):
        evidence = {"points": [{"time": "09:25", "price": 8.01, "volume": 12000, "amount": 96120}],
                    "raw": b"validated dated trade"}
        with patch("intraday._cached", return_value=({}, {})), \
                patch("tdx_minutes.auction_history", return_value=evidence) as collect:
            result = self.history.collect_historical_match(
                self.path, "2026-12-04", "002298", {"status": "unchecked", "points": []},
                reference_close=7.9)
        self.assertEqual(collect.call_args.args, ("sz002298", "2026-12-04", 7.9))
        self.assertEqual(result["status"], "matched_only")
        self.assertEqual(intraday.auction_view(self.path, "2026-12-04", "002298")["points"], evidence["points"])

    def test_collect_upgrades_legacy_cache_without_touching_match_or_personal_data(self):
        with closing(intraday.connect(intraday.store_path(self.path))) as conn,conn:
            conn.execute("INSERT INTO auctions VALUES (?,?,?,?,?,?,?,?)",("2026-12-04","002298","match_only",json.dumps([{"time":"09:25","price":7.94,"volume":241900,"amount":1920686}]),"old","sina","2026-12-04T15:00:00+08:00","private/raw.json"))
        with patch.object(self.history.db,"now_iso",return_value="2026-12-04T15:30:00+08:00"), \
                patch.object(self.history,"fetch",side_effect=[(self.quote,"quote.json"),(self.ticks,"ticks.json")]):
            self.history.collect(self.path,"2026-12-04","002298")
        data=intraday.stock_view(self.path,"2026-12-04","002298")
        self.assertEqual(len(data["auction"]["history"]["points"]),4)
        self.assertEqual(data["auction"]["points"][0]["time"],"09:25")
        self.assertEqual(len(data["auction"]["points"]),1,"old consumers only see actual 09:25 trades")
        with patch.object(self.history,"fetch",side_effect=OSError("offline")):
            self.history.collect(self.path,"2026-12-04","002298",force=True)
        result=self.history.view(self.path,"2026-12-04","002298")
        self.assertEqual(len(result["points"]),4,"failed refresh preserves history")
        self.assertTrue(result["refresh_error"])

    def test_import_complete_history_requires_explicit_units_identity_and_direction(self):
        payload={"schema":1,"date":"2026-12-04","code":"002298","source":"user authorized tick export","volume_unit":"shares","points":[
            {"time":"09:15:00","price":7.93,"matched_volume":16100,"unmatched_volume":2500,"unmatched_side":"buy"},
            {"time":"09:24:57","price":7.9,"matched_volume":168100,"unmatched_volume":1000,"unmatched_side":"sell"},
            {"time":"09:25:00","price":7.94,"matched_volume":241900,"unmatched_volume":0,"unmatched_side":"none"}]}
        self.history.import_data(self.path,payload)
        result=self.history.view(self.path,"2026-12-04","002298")
        self.assertEqual(result["status"],"full_fields")
        self.assertEqual(result["points"][1]["unmatched_side"],"sell")
        for field,value in [("volume_unit","lots"),("code","bad"),("date","bad")]:
            bad=deepcopy(payload);bad[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError): self.history.import_data(self.path,bad)
        with patch.object(self.history,"fetch",side_effect=AssertionError("do not replace complete imported evidence")):
            self.history.collect(self.path,"2026-12-04","002298",force=True)
        self.assertEqual(self.history.view(self.path,"2026-12-04","002298")["status"],"full_fields")


if __name__=="__main__": unittest.main()
