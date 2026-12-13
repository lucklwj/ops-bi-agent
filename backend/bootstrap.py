"""Production startup bootstrap: restore SQLite and prepared datasets from TOS."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path

from .config import SETTINGS, Settings
from .storage import StorageError, get_storage, storage_enabled

LOG = logging.getLogger("bi.bootstrap")
_DONE = False


def _integrity_ok(path: Path) -> bool:
    try:
        connection = sqlite3.connect(str(path))
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            return bool(row and row[0] == "ok")
        finally:
            connection.close()
    except sqlite3.Error:
        return False


def restore_database(storage, settings: Settings = SETTINGS) -> bool:
    if settings.db_path.exists():
        return False
    key = settings.db_backup_key
    if not storage.exists(key):
        return False
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        candidate = Path(tmp) / "restored.sqlite3"
        storage.download_file(key, candidate)
        if not _integrity_ok(candidate):
            raise RuntimeError("TOS 数据库备份损坏，拒绝启动；请修复备份或清空 DB_BACKUP_KEY")
        candidate.replace(settings.db_path)
    LOG.info("restored database from TOS key=%s", key)
    return True


def _extract_bundle(bundle: Path, target: Path) -> None:
    staging = target.parent / f".{target.name}-staging"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(bundle, "r:gz") as archive:
            try:
                archive.extractall(staging, filter="data")
            except TypeError:  # Python < 3.12 fallback (production is 3.12)
                for member in archive.getmembers():
                    destination = (staging / member.name).resolve()
                    if staging.resolve() not in destination.parents and destination != staging.resolve():
                        raise RuntimeError("数据包包含非法路径")
                archive.extractall(staging)
        if not (staging / "manifest.json").is_file():
            raise RuntimeError("数据包缺少 manifest.json")
        shutil.rmtree(target, ignore_errors=True)
        staging.replace(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def restore_prepared_data(storage, settings: Settings = SETTINGS) -> bool:
    manifest_path = settings.prepared_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            datasets = json.loads(manifest_path.read_text(encoding="utf-8")).get("datasets", {})
            complete = all(
                (settings.prepared_dir / f"{dataset_id}.duckdb").is_file()
                for dataset_id in datasets
            )
        except (json.JSONDecodeError, OSError):
            complete = False
        if complete:
            return False
    key = settings.data_bundle_key
    if not key:
        raise RuntimeError("缺少 DATA_BUNDLE_KEY，无法恢复内置数据集")
    if not storage.exists(key):
        raise RuntimeError(f"TOS 数据包不存在：{key}；请先运行 scripts/publish_assets.py")
    with tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        bundle = Path(tmp) / "prepared.tar.gz"
        storage.download_file(key, bundle)
        if settings.data_bundle_sha256:
            digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
            if digest.lower() != settings.data_bundle_sha256.lower():
                raise RuntimeError("数据包 SHA256 校验失败")
        _extract_bundle(bundle, settings.prepared_dir)
    LOG.info("restored prepared datasets from TOS key=%s", key)
    return True


def ensure_runtime(settings: Settings = SETTINGS) -> None:
    """Idempotent and local-only for dev; production restores before Store opens."""
    global _DONE
    if _DONE:
        return
    _DONE = True
    if not settings.is_prod:
        return
    if not storage_enabled(settings):
        if not (settings.prepared_dir / "manifest.json").is_file():
            exc = RuntimeError("生产本地存储模式缺少 data/prepared/manifest.json")
            LOG.error("%s", exc)
            try:
                import sentry_sdk

                sentry_sdk.capture_exception(exc)
            except Exception:  # noqa: BLE001
                pass
            raise exc
        return
    try:
        storage = get_storage(settings)
        restore_database(storage, settings)
        restore_prepared_data(storage, settings)
    except Exception as exc:
        LOG.exception("production startup bootstrap failed")
        try:
            import sentry_sdk

            sentry_sdk.capture_exception(exc)
        except Exception:  # noqa: BLE001 - never mask the startup failure
            pass
        if isinstance(exc, StorageError):
            raise RuntimeError(f"对象存储初始化失败：{exc}") from exc
        raise


def reset_bootstrap() -> None:
    global _DONE
    _DONE = False
