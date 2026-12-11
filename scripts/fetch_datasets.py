"""Fetch the two built-in datasets into ``data/raw``.

Neither dataset is committed to git. Online Retail II is CC BY 4.0 and is
downloaded straight from UCI. Customer Personality Analysis is hosted on Kaggle
(login required), so the default path uses a public CSV mirror; pass ``--a`` to
use a file you already have.

    python scripts/fetch_datasets.py
    python scripts/fetch_datasets.py --a C:\\path\\marketing_campaign.csv
    python scripts/fetch_datasets.py --skip-retail
"""

from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.config import SETTINGS  # noqa: E402

RETAIL_URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
MARKETING_URL = (
    "https://raw.githubusercontent.com/amankharwal/Website-data/master/marketing_campaign.csv"
)


def _download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    print(f"  downloading {url}")
    with urllib.request.urlopen(url, timeout=300) as response, tmp.open("wb") as handle:
        shutil.copyfileobj(response, handle, length=1 << 20)
    tmp.replace(target)


def fetch_retail(force: bool = False) -> Path:
    folder = SETTINGS.raw_dir / "online_retail_ii"
    xlsx = folder / "online_retail_II.xlsx"
    if xlsx.exists() and not force:
        print(f"[retail] already present: {xlsx} ({xlsx.stat().st_size / 1e6:.1f} MB)")
        return xlsx
    archive = folder / "online_retail_ii.zip"
    _download(RETAIL_URL, archive)
    with zipfile.ZipFile(archive) as bundle:
        names = [name for name in bundle.namelist() if name.lower().endswith(".xlsx")]
        if not names:
            raise RuntimeError("archive has no .xlsx file")
        with bundle.open(names[0]) as source, xlsx.open("wb") as handle:
            shutil.copyfileobj(source, handle)
    print(f"[retail] ready: {xlsx} ({xlsx.stat().st_size / 1e6:.1f} MB)")
    return xlsx


def fetch_marketing(local: Path | None, force: bool = False) -> Path:
    target = SETTINGS.raw_dir / "customer_personality" / "marketing_campaign.csv"
    if local is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, target)
        print(f"[marketing] copied from {local}: {target}")
        return target
    if target.exists() and not force:
        print(f"[marketing] already present: {target} ({target.stat().st_size / 1024:.0f} KB)")
        return target
    try:
        _download(MARKETING_URL, target)
        print(f"[marketing] ready: {target} ({target.stat().st_size / 1024:.0f} KB)")
    except Exception as exc:  # noqa: BLE001
        print(f"[marketing] download failed ({exc}).")
        print("            download marketing_campaign.csv from Kaggle and run:")
        print("            python scripts/fetch_datasets.py --a <path>")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--a", type=Path, default=None, help="local marketing_campaign.csv")
    parser.add_argument("--force", action="store_true", help="re-download even if present")
    parser.add_argument("--skip-retail", action="store_true")
    args = parser.parse_args()

    if not args.skip_retail:
        fetch_retail(args.force)
    fetch_marketing(args.a, args.force)
    print("\nnext: python scripts/prepare_datasets.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
