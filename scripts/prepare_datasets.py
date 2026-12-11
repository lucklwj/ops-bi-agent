"""Build parquet + DuckDB templates + manifest from ``data/raw``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.prepare import load_manifest, prepare_all, write_manifest  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--a", type=Path, default=None, help="path to marketing_campaign.csv")
    parser.add_argument("--force", action="store_true", help="rebuild existing datasets")
    args = parser.parse_args()

    result = prepare_all(a_csv=args.a, skip_existing=not args.force)
    datasets = load_manifest().get("datasets", {})
    if datasets:
        for key, record in sorted(datasets.items()):
            print(
                f"[{key}] {record['rows']:,} rows x {len(record['columns'])} cols "
                f"| anchor {record['anchor']} | {record['duckdb_bytes'] / 1e6:.1f} MB"
            )
    else:
        print("no dataset prepared; run scripts/fetch_datasets.py first")
        return 1
    write_manifest(datasets)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
