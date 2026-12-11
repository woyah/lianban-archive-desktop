import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import auction_one_price_seed
import intraday


def payload_for(row=None, coverage=None):
    rows = [row] if row else []
    coverage_rows = [coverage] if coverage else []
    return {
        "schema": 1,
        "scope": {
            "start": "2025-12-01",
            "end": max((item["date"] for item in coverage_rows), default=None),
            "definition": "09:25 实际撮合价等于当日涨停价",
        },
        "coverage": coverage_rows,
        "rows": rows,
    }


def write_resource(path, payload):
    path.write_bytes(gzip.compress(json.dumps(payload, ensure_ascii=False).encode(), mtime=0))


class AuctionOnePriceSeedTests(unittest.TestCase):
    def test_seed_merges_idempotently_and_preserves_newer_local_row(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "archive.sqlite3"
            archive.touch()
            resource = root / "seed.json.gz"
            payload = {"schema": 1, "scope": {
                "start": "2025-12-01", "end": "2025-12-01",
                "definition": "09:25 实际撮合价等于当日涨停价",
            }, "coverage": [{
                "date": "2025-12-01", "status": "complete", "candidate_count": 1,
                "checked_count": 1, "accepted_count": 1, "missing_count": 0,
                "source": "通达信历史 09:25 正式撮合", "fetched_at": "2025-12-03T10:00:00+08:00",
            }], "rows": [{
                "date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 2,
                "match_price": 11.0, "match_volume": 50000, "broken_time": None,
                "source": "通达信历史 09:25 正式撮合", "fetched_at": "2025-12-03T10:00:00+08:00",
            }]}
            resource.write_bytes(gzip.compress(json.dumps(payload, ensure_ascii=False).encode(), mtime=0))
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price_seed.apply(archive, resource)
                auction_one_price_seed.apply(archive, resource)
                conn.execute("UPDATE auction_one_price_days SET match_price=12.0,fetched_at=? WHERE code='600000'",
                             ("2025-12-04T10:00:00+08:00",))
                conn.execute("CREATE TABLE unrelated_personal_fixture (value TEXT)")
                conn.execute("INSERT INTO unrelated_personal_fixture VALUES ('keep')")
            auction_one_price_seed.apply(archive, resource)
            with intraday.connect(intraday.store_path(archive)) as conn:
                rows = conn.execute("SELECT COUNT(*),MAX(match_price) FROM auction_one_price_days WHERE code='600000'").fetchone()
                self.assertEqual(tuple(rows), (1, 12.0))
                self.assertEqual(conn.execute("SELECT value FROM unrelated_personal_fixture").fetchone()[0], "keep")
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM auction_one_price_coverage").fetchone()[0], 1)


    def test_reapplying_same_seed_repairs_older_local_row_and_records_digest(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "archive.sqlite3"
            archive.touch()
            resource = root / "seed.json.gz"
            row = {
                "date": "2025-12-02", "code": "600001", "name": "邯郸钢铁", "boards": 1,
                "match_price": 8.8, "match_volume": 12300, "broken_time": None,
                "source": "通达信历史 09:25 正式撮合", "fetched_at": "2025-12-03T10:00:00+08:00",
            }
            coverage = {
                "date": row["date"], "status": "complete", "candidate_count": 1,
                "checked_count": 1, "accepted_count": 1, "missing_count": 0,
                "source": row["source"], "fetched_at": row["fetched_at"],
            }
            write_resource(resource, payload_for(row, coverage))
            with intraday.connect(intraday.store_path(archive)) as conn:
                auction_one_price_seed.apply(archive, resource)
                conn.execute("UPDATE auction_one_price_days SET name='旧名称',match_price=1.0,fetched_at=? WHERE code=?",
                             ("2025-12-02T10:00:00+08:00", row["code"]))
                conn.execute("DELETE FROM auction_one_price_coverage WHERE date=?", (row["date"],))
            auction_one_price_seed.apply(archive, resource)
            with intraday.connect(intraday.store_path(archive)) as conn:
                stored = conn.execute("SELECT name,match_price,fetched_at FROM auction_one_price_days WHERE code=?",
                                      (row["code"],)).fetchone()
                marker = conn.execute("SELECT value FROM universe_meta WHERE key='auction_one_price_seed'").fetchone()
                self.assertEqual(tuple(stored), (row["name"], row["match_price"], row["fetched_at"]))
                self.assertEqual(marker[0], hashlib.sha256(resource.read_bytes()).hexdigest())
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM auction_one_price_coverage WHERE date=?",
                                              (row["date"],)).fetchone()[0], 1)

    def test_rejects_extra_top_level_and_scope_fields(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "archive.sqlite3"
            archive.touch()
            resource = root / "seed.json.gz"
            for payload in (
                {**payload_for(), "private": "unexpected"},
                {**payload_for(), "scope": {**payload_for()["scope"], "private": "unexpected"}},
            ):
                write_resource(resource, payload)
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    auction_one_price_seed.apply(archive, resource)

    def test_rejects_noncanonical_or_mismatched_sources(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "archive.sqlite3"
            archive.touch()
            resource = root / "seed.json.gz"
            stamp = "2025-12-03T10:00:00+08:00"
            expected_source = "通达信历史 09:25 正式撮合"
            row = {"date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 1,
                   "match_price": 11.0, "match_volume": 1000, "broken_time": None,
                   "source": expected_source, "fetched_at": stamp}
            coverage = {"date": row["date"], "status": "complete", "candidate_count": 1,
                        "checked_count": 1, "accepted_count": 1, "missing_count": 0,
                        "source": expected_source, "fetched_at": stamp}
            bad_cases = []
            bad_row_source = dict(row, source="其他来源")
            bad_cases.append(payload_for(bad_row_source, coverage))
            bad_coverage_source = dict(coverage, source="其他来源")
            bad_cases.append(payload_for(row, bad_coverage_source))
            for payload in bad_cases:
                write_resource(resource, payload)
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    auction_one_price_seed.apply(archive, resource)

    def test_rejects_row_timestamp_that_differs_from_day_coverage(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "archive.sqlite3"
            archive.touch()
            resource = root / "seed.json.gz"
            row = {"date": "2025-12-01", "code": "600000", "name": "浦发", "boards": 1,
                   "match_price": 11.0, "match_volume": 1000, "broken_time": None,
                   "source": "通达信历史 09:25 正式撮合", "fetched_at": "2025-12-03T10:00:00+08:00"}
            coverage = {"date": row["date"], "status": "complete", "candidate_count": 1,
                        "checked_count": 1, "accepted_count": 1, "missing_count": 0,
                        "source": row["source"], "fetched_at": "2025-12-04T10:00:00+08:00"}
            write_resource(resource, payload_for(row, coverage))
            with self.assertRaises(ValueError):
                auction_one_price_seed.apply(archive, resource)


if __name__ == "__main__":
    unittest.main()
