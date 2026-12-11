"""Command-line entry point for the public auction one-price seed exporter."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from auction_one_price_export import export

if __name__ == "__main__":
    import argparse
    import database
    import json
    parser = argparse.ArgumentParser(description="导出竞价一字板公开白名单种子")
    parser.add_argument("--output", type=Path, default=ROOT / "resources/auction-one-price.json.gz")
    args = parser.parse_args()
    print(json.dumps(export(database.local_db_path(), args.output), ensure_ascii=False))
