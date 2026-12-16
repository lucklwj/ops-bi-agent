"""Test isolation: keep all runtime artifacts out of the repository data dir."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# These variables must be set before the first backend import.  backend.config
# reads them at import time and the module-level Store/roots are based on them.
_TEST_DATA_ROOT = Path(tempfile.mkdtemp(prefix="ops-bi-tests-"))
_PREPARED = ROOT / "data" / "prepared"
if _PREPARED.is_dir():
    shutil.copytree(_PREPARED, _TEST_DATA_ROOT / "prepared")

os.environ["DATA_DIR"] = str(_TEST_DATA_ROOT)
os.environ["BI_DB_FILE"] = "test.sqlite3"
os.environ["ENV"] = "test"
os.environ["STORAGE_PROVIDER"] = "local"
os.environ["ALLOW_LOCAL_STORAGE"] = "1"
os.environ["DATA_EGRESS"] = "relaxed"
os.environ["AUTH_REQUIRED"] = "false"
# Tests are offline by contract: never spend real model calls, even when a
# developer has a .env with DEEPSEEK_API_KEY.
os.environ["LLM_PROVIDER"] = "mock"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def drain_background_tasks():
    """Do not let a test leave workers or cached sessions for the next test."""
    yield
    from backend.task_tracker import wait_for_background_tasks

    ok, pending = wait_for_background_tasks(timeout=30.0)
    if not ok:
        raise AssertionError(f"background tasks still running after test: {pending}")

    from backend import api as api_module
    from backend import inspection_service
    from backend import locks as locks_module

    state = api_module._STATE
    if state is not None:
        state.close()
        api_module._STATE = None
    api_module._LOGIN_ATTEMPTS.clear()
    api_module._REPORT_RATE.clear()
    with locks_module._GUARD:
        locks_module._LOCKS.clear()
    inspection_service._ACTIVE.clear()


def pytest_sessionfinish(session, exitstatus) -> None:
    """Remove the isolated runtime tree after the session."""
    shutil.rmtree(_TEST_DATA_ROOT, ignore_errors=True)
