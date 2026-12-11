"""Export only the public, display-ready auction one-price cache fields."""
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3

from auction_one_price import SOURCE, START_DATE
import intraday

ROW_FIELDS = ("date", "code", "name", "boards", "match_price", "match_volume", "broken_time", "source", "fetched_at")
COVERAGE_FIELDS = ("date", "status", "candidate_count", "checked_count", "accepted_count", "missing_count", "source", "fetched_at")


def export(archive_path, output):
    cache = intraday.store_path(archive_path)
    rows, coverage = [], []
    if cache.is_file():
        with closing(sqlite3.connect(cache.resolve().as_uri() + "?mode=ro", uri=True, timeout=20)) as conn:
            conn.row_factory = sqlite3.Row
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {"auction_one_price_days", "auction_one_price_coverage"}.issubset(tables):
                rows = [{field: row[field] for field in ROW_FIELDS} for row in conn.execute(
                    "SELECT date,code,name,boards,match_price,match_volume,broken_time,source,fetched_at "
                    "FROM auction_one_price_days WHERE date>=? ORDER BY date,code", (START_DATE,))]
                coverage = [{field: row[field] for field in COVERAGE_FIELDS} for row in conn.execute(
                    "SELECT date,status,candidate_count,checked_count,accepted_count,missing_count,source,fetched_at "
                    "FROM auction_one_price_coverage WHERE date>=? ORDER BY date", (START_DATE,))]
    payload = {"schema": 1, "scope": {"start": START_DATE,
                "end": max((item["date"] for item in coverage), default=None),
                "definition": "09:25 实际撮合价等于当日涨停价"},
               "coverage": coverage, "rows": rows}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as compressed:
            compressed.write(encoded)
    return {"rows": len(rows), "coverage_days": len(coverage), "end": payload["scope"]["end"]}
