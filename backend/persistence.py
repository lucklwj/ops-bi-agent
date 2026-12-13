"""Periodic SQLite snapshot uploads for the veFaaS /tmp deployment."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import SETTINGS, Settings
from .storage import Storage, storage_enabled

LOG = logging.getLogger("bi.backup")


class BackupService:
    def __init__(
        self,
        db_path: Path,
        storage: Storage,
        *,
        interval_seconds: int = 300,
        latest_key: str = "db/latest.sqlite3",
        work_dir: Path | None = None,
    ) -> None:
        self.db_path = db_path
        self.storage = storage
        self.interval = max(30, interval_seconds)
        self.latest_key = latest_key
        self.work_dir = work_dir or db_path.parent
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.last_success_at: str | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="db-backup", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        try:
            self.backup_once()
        except Exception:  # noqa: BLE001 - shutdown must not mask the original exit
            LOG.exception("final database backup failed")

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.backup_once()
            except Exception as exc:  # noqa: BLE001
                self.last_error = type(exc).__name__
                LOG.exception("periodic database backup failed")

    def backup_once(self) -> bool:
        if not self.db_path.exists():
            return False
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target_path = self.work_dir / f".backup-{stamp}.sqlite3"
        source = sqlite3.connect(str(self.db_path))
        target = sqlite3.connect(str(target_path))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        try:
            self.storage.upload_file(target_path, self.latest_key, content_type="application/x-sqlite3")
            versioned = str(Path(self.latest_key).parent / f"db-{stamp}.sqlite3").replace("\\", "/")
            self.storage.upload_file(target_path, versioned, content_type="application/x-sqlite3")
            self.last_success_at = stamp
            self.last_error = None
            LOG.info("database backup uploaded key=%s", self.latest_key)
            return True
        finally:
            target_path.unlink(missing_ok=True)


_SERVICE: BackupService | None = None


def start_backup(settings: Settings = SETTINGS) -> BackupService | None:
    global _SERVICE
    if not settings.is_prod or not storage_enabled(settings):
        return None
    if _SERVICE is not None:
        return _SERVICE
    from .storage import get_storage

    _SERVICE = BackupService(
        settings.db_path,
        get_storage(settings),
        interval_seconds=settings.backup_interval_seconds,
        latest_key=settings.db_backup_key,
        work_dir=settings.data_dir,
    )
    _SERVICE.start()
    return _SERVICE


def stop_backup() -> None:
    global _SERVICE
    if _SERVICE is not None:
        _SERVICE.stop()
        _SERVICE = None
