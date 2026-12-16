"""Async processing for presigned TOS dataset uploads."""

from __future__ import annotations

import logging
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from .config import SETTINGS
from .storage import get_storage, storage_enabled
from .store import STORE
from .task_tracker import TaskTracker
from .uploads import ALLOWED_SUFFIXES, UploadError, save_upload_file

LOG = logging.getLogger("bi.upload")
UPLOAD_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="upload")
UPLOAD_TASKS = TaskTracker()


def _run_tracked(task, *args) -> None:
    with UPLOAD_TASKS.track(getattr(task, "__name__", "upload")):
        task(*args)


def submit_upload_job(task, *args) -> None:
    """Submit one upload/project/update job through the shared tracker."""
    UPLOAD_EXECUTOR.submit(_run_tracked, task, *args)


def presign_upload(owner_id: str, filename: str, size: int) -> dict:
    if not storage_enabled(SETTINGS):
        raise UploadError("本地存储模式请使用直传接口")
    if size <= 0 or size > SETTINGS.max_upload_mb * 1024 * 1024:
        raise UploadError(f"文件超过 {SETTINGS.max_upload_mb}MB 上限")
    suffix = Path(filename or "upload.csv").suffix.lower() or ".csv"
    if suffix not in ALLOWED_SUFFIXES:
        raise UploadError("只支持 CSV / TSV / XLSX 文件")
    upload_id = "up_" + uuid4().hex[:8]
    key = f"uploads/{owner_id}/{upload_id}/source{suffix}"
    url = get_storage().presign_put(key, content_type="application/octet-stream")
    STORE.register_upload(upload_id, owner_id, filename, key, status="pending")
    return {
        "upload_id": upload_id,
        "key": key,
        "url": url,
        "headers": {"Content-Type": "application/octet-stream"},
        "expires_at": int(time.time()) + 900,
    }


def submit_upload(upload_id: str, owner_id: str) -> bool:
    record = STORE.get_upload(upload_id, owner_id)
    if record is None or record.get("status") != "pending":
        return False
    if not get_storage().exists(str(record.get("object_key") or "")):
        return False
    if not STORE.transition_upload(
        upload_id, owner_id, "pending", "processing", error=None
    ):
        return False
    try:
        submit_upload_job(process_upload_job, upload_id, owner_id)
    except Exception:
        STORE.update_upload(upload_id, status="error", error="任务提交失败")
        raise
    return True


def process_upload_job(upload_id: str, owner_id: str) -> None:
    record = STORE.get_upload(upload_id, owner_id)
    if record is None or record.get("status") != "processing":
        return
    temp_path: Path | None = None
    try:
        with tempfile.TemporaryDirectory(dir=SETTINGS.data_dir) as tmp:
            suffix = Path(str(record.get("filename") or "upload.csv")).suffix.lower() or ".csv"
            temp_path = Path(tmp) / f"source{suffix}"
            get_storage().download_file(str(record.get("object_key") or ""), temp_path)
            result = save_upload_file(
                str(record.get("filename") or "upload.csv"),
                temp_path,
                owner_id,
                upload_id=upload_id,
            )
        STORE.update_upload(
            upload_id,
            status="ok",
            dataset_id=result["upload_id"],
            error=None,
        )
        STORE.audit("", "upload_ok", f"{upload_id} rows={result.get('rows')}", owner_id)
    except Exception as exc:  # noqa: BLE001
        LOG.exception("presigned upload failed: %s", upload_id)
        STORE.update_upload(upload_id, status="error", error=f"文件解析失败：{type(exc).__name__}")
        STORE.audit("", "upload_error", f"{upload_id} {type(exc).__name__}", owner_id)
