"""Package data/prepared and upload it to TOS for startup bootstrap."""

from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.config import SETTINGS  # noqa: E402
from backend.storage import get_storage, storage_enabled  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", default=SETTINGS.data_bundle_key)
    parser.add_argument("--prepared", type=Path, default=SETTINGS.prepared_dir)
    args = parser.parse_args()
    prepared = args.prepared.resolve()
    if not (prepared / "manifest.json").is_file():
        print(f"manifest.json not found under {prepared}", file=sys.stderr)
        return 1
    if not storage_enabled(SETTINGS):
        print("STORAGE_PROVIDER is local; configure TOS first", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "prepared-data.tar.gz"
        with tarfile.open(bundle, "w:gz") as archive:
            for path in sorted(prepared.rglob("*")):
                archive.add(path, arcname=path.relative_to(prepared))
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        get_storage().upload_file(bundle, args.key, content_type="application/gzip")
    print(f"uploaded key={args.key}")
    print(f"sha256={digest}")
    print("set DATA_BUNDLE_KEY and DATA_BUNDLE_SHA256 in veFaaS env")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
