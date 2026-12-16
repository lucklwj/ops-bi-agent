"""Non-destructive maintenance report/cleanup for runtime data directories.

Default mode is dry-run.  Business uploads/reports are never removed unless an
explicit opt-in flag is passed and --apply is used.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import SETTINGS  # noqa: E402
from backend.store import STORE  # noqa: E402

MAX_AGE_SECONDS = 24 * 60 * 60


def _age(path: Path) -> float:
    try:
        return max(0.0, time.time() - path.stat().st_mtime)
    except OSError:
        return 0.0


def _remove(path: Path, *, apply: bool) -> bool:
    if not path.exists():
        return False
    if not apply:
        return True
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)
    return True


def _candidate_temp(data_dir: Path) -> list[Path]:
    found: list[Path] = []
    for path in data_dir.iterdir():
        if not path.is_dir() or path.name == "tmp":
            continue
        if not (path.name.startswith("export-") or path.name.startswith("tmp")):
            continue
        if _age(path) >= MAX_AGE_SECONDS:
            found.append(path)
    exports = data_dir / "tmp" / "exports"
    if exports.is_dir():
        found.extend(
            path
            for path in exports.glob("export-*")
            if path.is_dir() and _age(path) >= MAX_AGE_SECONDS
        )
    incoming = data_dir / "uploads" / ".incoming"
    if incoming.is_dir():
        found.extend(
            path
            for path in incoming.iterdir()
            if path.is_file() and _age(path) >= MAX_AGE_SECONDS
        )
    return found


def _candidate_backups(db_path: Path) -> list[Path]:
    pattern = re.compile(re.escape(db_path.name) + r"\.pre-v(\d+)\.bak$")
    backups = sorted(
        (int(pattern.match(path.name).group(1)), path)
        for path in db_path.parent.glob(db_path.name + ".pre-v*.bak")
        if pattern.match(path.name)
    )
    if len(backups) <= 1:
        return []
    return [path for _, path in backups[:-1]]


def _candidate_orphan_uploads() -> list[Path]:
    referenced = {
        str(row["dataset_id"] or row["upload_id"] or "")
        for row in STORE.execute("SELECT upload_id, dataset_id FROM uploads")
    }
    referenced.update(
        str(row["upload_id"] or "")
        for row in STORE.execute("SELECT upload_id FROM uploads")
    )
    found: list[Path] = []
    uploads_root = SETTINGS.data_dir / "uploads"
    if not uploads_root.is_dir():
        return found
    for path in uploads_root.iterdir():
        if not path.is_dir() or not path.name.startswith("up_"):
            continue
        if path.name in referenced:
            continue
        if _age(path) >= MAX_AGE_SECONDS:
            found.append(path)
    return found


def _candidate_test_artifacts() -> list[Path]:
    data_dir = SETTINGS.data_dir
    found: list[Path] = []
    for name in ("test.sqlite3", "test.sqlite3.pre-v13.bak"):
        path = data_dir / name
        if path.exists():
            found.append(path)
    found.extend(data_dir.glob("test.sqlite3.pre-v*.bak"))
    return sorted(set(found))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="delete candidates")
    parser.add_argument("--test-artifacts", action="store_true", help="include test.sqlite3 backups")
    parser.add_argument("--orphan-uploads", action="store_true", help="include unreferenced local upload folders")
    args = parser.parse_args()

    db_path = SETTINGS.db_path
    groups = {
        "temp": _candidate_temp(SETTINGS.data_dir),
        "migration_backups": _candidate_backups(db_path),
    }
    if args.test_artifacts:
        groups["test_artifacts"] = _candidate_test_artifacts()
    if args.orphan_uploads:
        groups["orphan_uploads"] = _candidate_orphan_uploads()

    if not args.apply:
        print("dry-run (pass --apply to delete):")
    for label, paths in groups.items():
        print(f"{label}: {len(paths)}")
        for path in paths[:20]:
            print(f"  {path}")
        if len(paths) > 20:
            print(f"  ... {len(paths) - 20} more")
    if args.apply:
        for paths in groups.values():
            for path in paths:
                _remove(path, apply=True)
        print("applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
