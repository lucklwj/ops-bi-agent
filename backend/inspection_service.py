"""Background execution for deterministic dataset inspection."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .config import SETTINGS
from .inspection import inspect_dataset
from .locks import dataset_lock
from .models import DatasetMeta, MetricRef
from .store import STORE
from .task_tracker import TaskTracker

LOG = logging.getLogger("bi.inspection")
INSPECTION_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="inspection")
INSPECTION_TASKS = TaskTracker()
_LOCK = threading.Lock()
_ACTIVE: set[tuple[str, str]] = set()


def fingerprint(meta: DatasetMeta) -> str:
    return f"{meta.id}:{meta.rows}:{meta.anchor}"


def schedule_inspection(
    owner_id: str,
    dataset_id: str,
    loader: Callable[[], tuple[DatasetMeta, dict[str, MetricRef], Any, str]],
    *,
    force: bool = False,
) -> dict[str, Any]:
    if not SETTINGS.inspection_enabled:
        return {"status": "disabled", "findings": [], "error": None}
    existing = STORE.get_inspection(owner_id, dataset_id)
    key = (owner_id, dataset_id)
    if not force and existing and existing.get("status") in {"ok", "pending", "running"}:
        return existing
    with _LOCK:
        if key in _ACTIVE:
            return STORE.get_inspection(owner_id, dataset_id) or {"status": "pending", "findings": []}
        _ACTIVE.add(key)
    STORE.upsert_inspection(owner_id, dataset_id, "", "pending")

    def run() -> None:
        try:
            with dataset_lock(dataset_id):
                meta, metrics, duck_path, _ = loader()
                fp = fingerprint(meta)
                STORE.upsert_inspection(owner_id, dataset_id, fp, "running")
                findings = inspect_dataset(meta, metrics, duck_path)
                STORE.upsert_inspection(owner_id, dataset_id, fp, "ok", findings=findings)
        except Exception as exc:  # noqa: BLE001 - inspection must never break chat
            LOG.exception("inspection failed for %s/%s", owner_id, dataset_id)
            STORE.upsert_inspection(
                owner_id,
                dataset_id,
                "",
                "error",
                error=f"巡检失败：{type(exc).__name__}",
            )
        finally:
            with _LOCK:
                _ACTIVE.discard(key)

    def tracked_run() -> None:
        with INSPECTION_TASKS.track("inspection"):
            run()

    try:
        INSPECTION_EXECUTOR.submit(tracked_run)
    except Exception:
        with _LOCK:
            _ACTIVE.discard(key)
        raise
    return STORE.get_inspection(owner_id, dataset_id) or {"status": "pending", "findings": []}
