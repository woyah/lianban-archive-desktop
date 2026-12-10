from contextlib import closing
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import database as db


class ReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.archive = Path(self.directory.name) / "archive.sqlite3"
        with closing(db.connect(self.archive)) as conn:
            with conn:
                db.set_settings(conn, calendar_dates=["2026-12-09", "2026-12-10"])
                conn.execute("INSERT INTO stocks VALUES (?,?,?,?)", ("600001", "测试股", "sh", "2026-12-09"))
                conn.execute("INSERT INTO review_plans VALUES (?,?,?,?,?)", ("2026-12-09", "看承接", "[]", db.now_iso(), db.now_iso()))

    def tearDown(self):
        self.directory.cleanup()

    def test_get_returns_cached_context_and_previous_plan(self):
        result = app.read_api(SimpleNamespace(db_path=self.archive, read_only=True), "/api/review?date=2026-12-10")
        self.assertEqual(result["previous_plan"]["date"], "2026-12-09")
        self.assertEqual(result["market_context"]["status"], "missing")
        self.assertEqual(result["market_context"]["indices"][0]["pct_change"], None)

    def test_review_post_routes_are_blocked_for_read_only_server(self):
        handler = SimpleNamespace(path="/api/review/plan", server=SimpleNamespace(read_only=True), reply=Mock())
        app.Handler.do_POST(handler)
        handler.reply.assert_called_once()
        self.assertEqual(handler.reply.call_args.args[1], 403)

    def test_writable_plan_route_persists_valid_payload(self):
        import json
        payload = {"date": "2026-12-10", "thesis": "观察承接", "candidates": [{
            "code": "600001", "name": "错误名称", "expectation": "竞价强于同梯队",
        }]}
        raw = json.dumps(payload).encode()
        handler = SimpleNamespace(path="/api/review/plan", server=SimpleNamespace(db_path=self.archive, read_only=False),
                                  reply=Mock(), rfile=BytesIO(raw), headers={"Content-Type": "application/json", "Content-Length": str(len(raw))})
        app.Handler.do_POST(handler)
        saved = app.read_api(SimpleNamespace(db_path=self.archive), "/api/review?date=2026-12-10")["current_plan"]
        self.assertEqual(saved["candidates"][0]["name"], "测试股")
        self.assertEqual(saved["thesis"], "观察承接")


if __name__ == "__main__":
    unittest.main()
