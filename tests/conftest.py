"""Test isolation: keep telemetry out of the development database."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("BI_DB_FILE", "test.sqlite3")
# Tests are offline by contract: never spend real model calls, even when a
# developer has a .env with DEEPSEEK_API_KEY.
os.environ["LLM_PROVIDER"] = "mock"

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
