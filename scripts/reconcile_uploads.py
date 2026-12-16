"""One-time backfill of legacy local upload folders into the uploads index."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.uploads import register_local_uploads  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", default="local", help="owner id to reconcile")
    parser.add_argument("--apply", action="store_true", help="write missing upload rows")
    args = parser.parse_args()
    added = register_local_uploads(args.owner, apply=args.apply)
    if args.apply:
        print(f"registered {added} local upload(s) for owner {args.owner}")
    else:
        print(f"dry-run: {added} local upload(s) would be registered for owner {args.owner}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
