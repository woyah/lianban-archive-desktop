"""Validate and merge the public auction one-price seed into local cache."""
from contextlib import closing
from datetime import date, datetime
import gzip
import hashlib
import json
from pathlib import Path

import auction_one_price
import intraday

RESOURCE = Path(__file__).resolve().parent / "resources/auction-one-price.json.gz"
ROW_FIELDS = {"date", "code", "name", "boards", "match_price", "match_volume", "broken_time", "source", "fetched_at"}
COVERAGE_FIELDS = {"date", "status", "candidate_count", "checked_count", "accepted_count", "missing_count", "source", "fetched_at"}
PAYLOAD_FIELDS = {"schema", "scope", "coverage", "rows"}
SCOPE_FIELDS = {"start", "end", "definition"}
SCOPE_DEFINITION = "09:25 实际撮合价等于当日涨停价"


def apply(archive_path, resource=RESOURCE):
    with closing(intraday.connect(intraday.store_path(archive_path))) as conn, conn:
        raw = Path(resource).read_bytes()
        identity = hashlib.sha256(raw).hexdigest()
        payload = json.loads(gzip.decompress(raw))
        if not isinstance(payload, dict) or set(payload) != PAYLOAD_FIELDS or payload.get("schema") != 1:
            raise ValueError("竞价一字板种子版本无效")
        scope = payload.get("scope")
        if (not isinstance(scope, dict) or set(scope) != SCOPE_FIELDS
                or scope.get("start") != auction_one_price.START_DATE
                or scope.get("definition") != SCOPE_DEFINITION):
            raise ValueError("竞价一字板种子范围无效")
        rows, coverage = payload.get("rows"), payload.get("coverage")
        if not isinstance(rows, list) or not isinstance(coverage, list):
            raise ValueError("竞价一字板种子缺少记录或覆盖清单")
        grouped = {}
        seen_rows = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) != ROW_FIELDS:
                raise ValueError("竞价一字板种子包含未知或缺少字段")
            day = row.get("date")
            try:
                if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                    raise ValueError
            except ValueError:
                raise ValueError("竞价一字板种子日期无效") from None
            if day < auction_one_price.START_DATE:
                raise ValueError("竞价一字板种子日期越界")
            code = row.get("code")
            if not isinstance(code, str) or len(code) != 6 or not code.isdigit():
                raise ValueError("竞价一字板种子代码无效")
            try:
                timestamp = datetime.fromisoformat(row.get("fetched_at"))
            except (TypeError, ValueError):
                raise ValueError("竞价一字板种子核验时间无效") from None
            if row.get("source") != auction_one_price.SOURCE:
                raise ValueError("竞价一字板种子来源无效")
            key = (day, code)
            if key in seen_rows:
                raise ValueError("竞价一字板种子存在重复日期与代码")
            seen_rows.add(key)
            grouped.setdefault(day, []).append(row)
        seen_days = set()
        for item in coverage:
            if not isinstance(item, dict) or set(item) != COVERAGE_FIELDS:
                raise ValueError("竞价一字板覆盖种子包含未知或缺少字段")
            day = item.get("date")
            try:
                valid_day = isinstance(day, str) and date.fromisoformat(day).isoformat() == day
            except ValueError:
                valid_day = False
            if not valid_day or day < auction_one_price.START_DATE or day in seen_days:
                raise ValueError("竞价一字板覆盖日期无效或重复")
            try:
                datetime.fromisoformat(item.get("fetched_at"))
            except (TypeError, ValueError):
                raise ValueError("竞价一字板覆盖核验时间无效") from None
            if item.get("source") != auction_one_price.SOURCE:
                raise ValueError("竞价一字板覆盖来源无效")
            seen_days.add(day)
            day_rows = grouped.get(day, [])
            if any(row["source"] != item["source"] or row["fetched_at"] != item["fetched_at"]
                   for row in day_rows):
                raise ValueError("竞价一字板记录与日期覆盖的来源或核验时间不一致")
            if int(item.get("accepted_count", -1)) != len(day_rows):
                raise ValueError("竞价一字板覆盖记录数量不符")
            coverage_data = {**item, "note": "公开种子导入的覆盖状态"}
            auction_one_price.save_day(conn, day, day_rows, coverage_data)
        if set(grouped) - seen_days:
            raise ValueError("竞价一字板种子存在没有覆盖状态的日期")
        if scope.get("end") != max(seen_days, default=None):
            raise ValueError("竞价一字板种子范围结束日期与覆盖清单不一致")
        # The digest is an audit marker. Re-run the conditional upserts even when
        # it matches so a previously applied seed can repair missing/older cache
        # rows while preserving records with a newer local fetched_at.
        conn.execute("INSERT OR REPLACE INTO universe_meta VALUES ('auction_one_price_seed',?)", (identity,))
