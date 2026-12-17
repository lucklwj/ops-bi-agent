"""In-place data updates for uploaded single-table datasets and multi-table projects.

Updates keep the same dataset_id, so owner semantics, planner examples, board
cards and relationships remain attached. Each request stages a new DB/meta and
commits only after schema, key and relationship validation succeed.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from .config import SETTINGS
from .duck import DuckSession, create_upload_database
from .locks import dataset_lock
from .project_uploads import (
    ProjectError,
    build_project_snapshot,
    ensure_project_folder,
)
from .storage import get_storage, storage_enabled
from .store import STORE
from .upload_service import submit_upload_job
from .uploads import (
    UPLOAD_ROOT,
    _archive_upload,
    _generic_meta,
    _suffix_for,
    _validate_content,
    is_upload_id,
    load_upload,
    parse_upload_frame,
    parse_upload_frame_with_labels,
)

LOG = logging.getLogger("bi.update")


def _folder(dataset_id: str) -> Path:
    return UPLOAD_ROOT / dataset_id


def _update_folder(dataset_id: str, update_id: str) -> Path:
    return _folder(dataset_id) / "_updates" / update_id


def _target_files(dataset_id: str, owner_id: str) -> dict[str, dict[str, Any]]:
    return {item["table_name"]: item for item in STORE.list_upload_files(dataset_id, owner_id)}


def _labels_for_file(dataset_id: str, file: dict[str, Any]) -> dict[str, str]:
    path = _folder(dataset_id) / file["file_id"] / "labels.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _dataset_record(owner_id: str, dataset_id: str) -> dict[str, Any]:
    if not is_upload_id(dataset_id):
        raise ProjectError("仅上传数据集支持更新", "DATASET_NOT_UPDATABLE", 409)
    record = STORE.get_upload(dataset_id, owner_id)
    if record is None and is_upload_id(dataset_id):
        # Historical local uploads were stored only as a folder + meta.json.
        # Lazily register them when the new in-place update flow needs a row.
        loaded = load_upload(dataset_id, owner_id)
        if loaded is not None:
            STORE.register_upload(
                dataset_id,
                owner_id,
                loaded["meta"].name,
                "",
                status="ok",
                dataset_id=dataset_id,
                kind="single",
            )
            record = STORE.get_upload(dataset_id, owner_id)
    if record is None or record.get("kind") not in {"single", "project"}:
        raise ProjectError("上传数据集不存在", "NOT_FOUND", 404)
    if record.get("status") != "ok":
        raise ProjectError("数据集尚未就绪", "NOT_READY", 409)
    if record.get("kind") == "project" and not record.get("relations_confirmed"):
        raise ProjectError("请先确认项目的关联关系", "NOT_READY", 409)
    return record


def update_targets(owner_id: str, dataset_id: str) -> dict[str, Any]:
    record = _dataset_record(owner_id, dataset_id)
    ensure_project_folder(dataset_id, owner_id)
    if record["kind"] == "project":
        files = STORE.list_upload_files(dataset_id, owner_id)
        db = _folder(dataset_id) / "session.duckdb"
        duck = DuckSession(db, read_only=True)
        try:
            targets = []
            for file in files:
                described = duck.query(f'DESCRIBE "{file["table_name"]}"')
                columns = [(str(row[0]), str(row[1])) for row in described.rows]
                labels = _labels_for_file(dataset_id, file)
                targets.append(
                    {
                        "table": file["table_name"],
                        "label": file.get("filename") or file["table_name"],
                        "rows": int(file.get("rows") or 0),
                        "columns": [
                            {
                                "name": name,
                                "label": labels.get(name, name),
                                "type": type_name,
                            }
                            for name, type_name in columns
                        ],
                        "key_candidates": [
                            name
                            for name, _ in columns
                            if name.lower() in {"id", "code"} or name.lower().endswith(("_id", "_code"))
                        ],
                    }
                )
        finally:
            duck.close()
        return {
            "dataset_id": dataset_id,
            "kind": "project",
            "data_version": int(record.get("data_version") or 1),
            "targets": targets,
        }
    loaded = load_upload(dataset_id, owner_id)
    if loaded is None:
        raise ProjectError("数据集暂不可用", "DB_MISSING", 409)
    meta = loaded["meta"]
    return {
        "dataset_id": dataset_id,
        "kind": "single",
        "data_version": int(record.get("data_version") or 1),
        "targets": [
            {
                "table": "upload",
                "label": meta.name,
                "rows": meta.rows,
                "columns": [
                    {"name": col["name"], "label": col.get("label", col["name"]), "type": col.get("type", "")}
                    for col in meta.columns
                ],
                "key_candidates": [
                    col["name"]
                    for col in meta.columns
                    if col["name"].lower() in {"id", "code"} or col["name"].lower().endswith(("_id", "_code"))
                ],
            }
        ],
    }


def create_update(owner_id: str, dataset_id: str, files: list[dict[str, Any]]) -> dict[str, Any]:
    # Initialize process state before creating a pending row; get_state() runs
    # startup recovery and stale-status cleanup exactly once.
    from .api import get_state

    get_state()
    record = _dataset_record(owner_id, dataset_id)
    if not files:
        raise ProjectError("至少需要一个更新文件", "NO_FILES", 400)
    if len(files) > SETTINGS.max_upload_files:
        raise ProjectError(f"最多上传 {SETTINGS.max_upload_files} 个文件", "TOO_MANY_FILES", 400)
    if any(
        item.get("status") in {"pending", "processing"}
        for item in STORE.list_dataset_updates(owner_id, dataset_id)
    ):
        raise ProjectError("该数据集已有更新任务进行中", "UPDATE_IN_PROGRESS", 409)
    targets = {item["table"]: item for item in update_targets(owner_id, dataset_id)["targets"]}
    total = 0
    seen_tables: set[str] = set()
    for item in files:
        size = int(item.get("size") or 0)
        if size <= 0:
            raise ProjectError("文件不能为空", "EMPTY_FILE", 400)
        if size > SETTINGS.max_upload_mb * 1024 * 1024:
            raise ProjectError(
                f"文件超过 {SETTINGS.max_upload_mb}MB 上限",
                "FILE_TOO_LARGE",
                413,
                {"filename": item.get("filename"), "max_mb": SETTINGS.max_upload_mb},
            )
        total += size
        _suffix_for(str(item.get("filename") or ""))
        table = str(item.get("target_table") or "")
        if table not in targets:
            raise ProjectError("更新目标表不存在", "UPDATE_TARGET_UNKNOWN", 400, {"target_table": table})
        if table in seen_tables:
            raise ProjectError("同一目标表只能提交一个文件", "UPDATE_TARGET_DUPLICATE", 400, {"target_table": table})
        seen_tables.add(table)
        mode = str(item.get("mode") or "overwrite")
        if mode not in {"overwrite", "append", "upsert"}:
            raise ProjectError("更新模式无效", "UPDATE_MODE_INVALID", 400, {"mode": mode})
        keys = [str(key) for key in (item.get("key_columns") or [])]
        if mode == "upsert" and not keys:
            raise ProjectError("upsert 需要指定主键列", "UPDATE_KEY_REQUIRED", 400)
        allowed = {column["name"] for column in targets[table]["columns"]}
        missing_keys = [key for key in keys if key not in allowed]
        if missing_keys:
            raise ProjectError(
                "主键列不存在",
                "UPDATE_KEY_UNKNOWN",
                400,
                {"missing_columns": missing_keys, "target_table": table},
            )
    if total > SETTINGS.max_upload_project_mb * 1024 * 1024:
        raise ProjectError(
            f"项目总大小超过 {SETTINGS.max_upload_project_mb}MB 上限",
            "PROJECT_TOO_LARGE",
            413,
        )
    update_id = "upd_" + uuid.uuid4().hex[:10]
    STORE.register_dataset_update(update_id, owner_id, dataset_id)
    storage = storage_enabled(SETTINGS)
    descriptor = []
    for item in files:
        file_id = "uf_" + uuid.uuid4().hex[:8]
        filename = str(item.get("filename") or "update.csv")
        suffix = _suffix_for(filename)
        key = f"uploads/{owner_id}/{dataset_id}/updates/{update_id}/{file_id}/source{suffix}"
        if storage:
            url = get_storage().presign_put(key, content_type="application/octet-stream")
            direct = False
        else:
            url = f"/api/datasets/{dataset_id}/updates/{update_id}/files/{file_id}"
            direct = True
        STORE.register_dataset_update_file(
            update_id,
            owner_id,
            dataset_id,
            file_id,
            str(item["target_table"]),
            filename,
            key,
            mode=str(item.get("mode") or "overwrite"),
            key_columns=[str(key) for key in (item.get("key_columns") or [])],
        )
        descriptor.append(
            {
                "file_id": file_id,
                "filename": filename,
                "target_table": str(item["target_table"]),
                "mode": str(item.get("mode") or "overwrite"),
                "key_columns": [str(key) for key in (item.get("key_columns") or [])],
                "upload_url": url,
                "headers": {"Content-Type": "application/octet-stream"},
                "direct": direct,
                "status": "pending",
                "rows": 0,
                "error": None,
            }
        )
    return {
        "update_id": update_id,
        "dataset_id": dataset_id,
        "status": "pending",
        "files": descriptor,
    }


def direct_upload_update(
    owner_id: str,
    dataset_id: str,
    update_id: str,
    file_id: str,
    temp_path: Path,
    filename: str,
) -> dict[str, Any]:
    update = STORE.get_dataset_update(update_id, owner_id, dataset_id)
    if update is None or update.get("status") != "pending":
        raise ProjectError("更新任务不存在或不可上传", "NOT_PENDING", 409)
    file = STORE.get_dataset_update_file(update_id, file_id, owner_id)
    if file is None:
        raise ProjectError("更新文件不存在", "FILE_NOT_FOUND", 404)
    if storage_enabled(SETTINGS):
        raise ProjectError("对象存储模式请使用预签名地址直传", "PRESIGNED_ONLY", 409)
    suffix = _suffix_for(filename)
    if suffix != _suffix_for(str(file.get("filename") or "")):
        raise ProjectError("文件扩展名与更新任务不一致", "SUFFIX_MISMATCH", 400)
    size = temp_path.stat().st_size
    if size <= 0:
        raise ProjectError("文件为空", "EMPTY_FILE", 400)
    if size > SETTINGS.max_upload_mb * 1024 * 1024:
        raise ProjectError("文件超过大小上限", "FILE_TOO_LARGE", 413)
    with temp_path.open("rb") as handle:
        head = handle.read(8192)
    _validate_content(head, suffix)
    folder = _update_folder(dataset_id, update_id) / file_id
    folder.mkdir(parents=True, exist_ok=True)
    shutil.move(str(temp_path), folder / f"source{suffix}")
    STORE.update_dataset_update_file(file_id, status="ready", error=None)
    return {"status": "ready"}


def complete_update(owner_id: str, dataset_id: str, update_id: str) -> dict[str, Any]:
    update = STORE.get_dataset_update(update_id, owner_id, dataset_id)
    if update is None or update.get("status") != "pending":
        raise ProjectError("更新任务状态不可提交", "NOT_PENDING", 409)
    files = STORE.list_dataset_update_files(update_id, owner_id)
    if not files:
        raise ProjectError("更新任务没有文件", "NO_FILES", 400)
    storage = storage_enabled(SETTINGS)
    missing = []
    for file in files:
        if storage:
            if not get_storage().exists(str(file.get("object_key") or "")):
                missing.append(file.get("filename"))
        elif file.get("status") != "ready":
            missing.append(file.get("filename"))
    if missing:
        raise ProjectError(f"以下文件尚未上传：{', '.join(str(item) for item in missing)}", "FILES_MISSING", 409)
    with STORE.transaction():
        if not STORE.transition_dataset_update(
            update_id, owner_id, "pending", "processing", error=None
        ):
            raise ProjectError("更新任务状态不可提交", "NOT_PENDING", 409)
        for file in files:
            STORE.update_dataset_update_file(file["file_id"], status="processing", error=None)
    try:
        submit_upload_job(process_update_job, dataset_id, update_id, owner_id)
    except Exception:
        STORE.update_dataset_update(update_id, status="error", error="任务提交失败")
        raise
    return {"update_id": update_id, "dataset_id": dataset_id, "status": "processing"}


def _error_text(exc: Exception) -> str:
    message = str(exc).strip() or type(exc).__name__
    if isinstance(exc, ProjectError):
        message = f"[{exc.code}] {message}"
    return message[:500]


def _brief_column_list(columns: list[str], limit: int = 6) -> str:
    shown = "、".join(columns[:limit])
    return f"{shown} 等 {len(columns)} 列" if len(columns) > limit else shown


def _pl_family(dtype: pl.DataType) -> str:
    if dtype.is_integer():
        return "int"
    if dtype.is_float():
        return "float"
    if dtype == pl.Utf8:
        return "string"
    if dtype == pl.Date:
        return "date"
    if dtype in (pl.Datetime, pl.Datetime("us"), pl.Datetime("ms"), pl.Datetime("ns")):
        return "timestamp"
    if dtype == pl.Boolean:
        return "bool"
    return str(dtype)


def _read_existing(path: Path) -> pl.DataFrame:
    return pl.read_parquet(path)


def _check_keys(frame: pl.DataFrame, keys: list[str], label: str) -> None:
    if not keys:
        return
    missing = [key for key in keys if key not in frame.columns]
    if missing:
        raise ProjectError("主键列不存在", "UPDATE_KEY_UNKNOWN", 400, {"keys": missing, "scope": label})
    if any(frame.select([pl.col(key).is_null().any().alias(key) for key in keys]).row(0)):
        raise ProjectError("更新主键不能为空", "UPDATE_KEY_NULL", 409, {"keys": keys, "scope": label})
    if frame.select(keys).is_duplicated().any():
        raise ProjectError("更新主键存在重复", "UPDATE_KEY_DUPLICATE", 409, {"keys": keys, "scope": label})


def _merge_frame(
    existing: pl.DataFrame,
    incoming: pl.DataFrame,
    mode: str,
    keys: list[str],
) -> pl.DataFrame:
    existing_columns = list(existing.columns)
    incoming_columns = list(incoming.columns)
    missing = [column for column in existing_columns if column not in incoming_columns]
    extra = [column for column in incoming_columns if column not in existing_columns]
    if missing or extra:
        diff = []
        if missing:
            diff.append(f"缺少列：{_brief_column_list(missing)}")
        if extra:
            diff.append(f"多出列：{_brief_column_list(extra)}")
        raise ProjectError(
            "更新文件的列与当前表不一致（"
            + "；".join(diff)
            + "）。「更新数据」只能替换列结构相同的表；若要关联多张表，请在上传区一次选择多张表创建多表项目",
            "UPDATE_SCHEMA_MISMATCH",
            409,
            {"missing_columns": missing, "extra_columns": extra},
        )
    incoming = incoming.select(existing_columns)
    type_errors = []
    casts = []
    for column in existing_columns:
        old_family = _pl_family(existing.schema[column])
        new_family = _pl_family(incoming.schema[column])
        if old_family != new_family:
            type_errors.append(
                {
                    "column": column,
                    "existing_family": old_family,
                    "incoming_family": new_family,
                }
            )
        else:
            casts.append(pl.col(column).cast(existing.schema[column], strict=False).alias(column))
    if type_errors:
        raise ProjectError(
            "更新文件列类型不兼容",
            "UPDATE_TYPE_MISMATCH",
            409,
            {"columns": type_errors},
        )
    if casts:
        incoming = incoming.with_columns(casts)
    if incoming.height == 0:
        raise ProjectError("更新文件没有数据行", "UPDATE_EMPTY", 400)
    if mode == "overwrite":
        return incoming
    if mode == "append":
        return pl.concat([existing, incoming], how="vertical")
    # upsert: replace rows matching any incoming key, keep the rest, then append new.
    _check_keys(existing, keys, "existing")
    _check_keys(incoming, keys, "incoming")
    new_keys = incoming.select(keys).unique()
    kept = existing.join(new_keys, on=keys, how="anti")
    return pl.concat([kept, incoming], how="vertical")


def _current_target_parquet(dataset_id: str, owner_id: str, kind: str, target: str) -> Path:
    if kind == "single":
        if target != "upload":
            raise ProjectError("单文件数据集只能更新 upload 表", "UPDATE_TARGET_UNKNOWN", 400)
        return _folder(dataset_id) / "data.parquet"
    files = _target_files(dataset_id, owner_id)
    if target not in files:
        raise ProjectError("更新目标表不存在", "UPDATE_TARGET_UNKNOWN", 400)
    return _folder(dataset_id) / files[target]["file_id"] / "data.parquet"


def _evict_sessions(owner_id: str, dataset_id: str) -> None:
    from .api import get_state

    state = get_state()
    with state.lock:
        active = [
            session
            for session in state.sessions.values()
            if session.owner_id == owner_id and session.meta.id == dataset_id and session.active_turn
        ]
        if active:
            raise ProjectError("数据集有正在执行的分析，请稍后重试", "DATASET_BUSY", 409)
        idle = [
            session
            for session in state.sessions.values()
            if session.owner_id == owner_id and session.meta.id == dataset_id
        ]
        for session in idle:
            state.sessions.pop(session.session_id, None)
    for session in idle:
        session.duck.close()


_RECOVERY_DIR = ".recovery"
_ACTIVE_UPDATES: set[tuple[str, str]] = set()
_ACTIVE_UPDATES_LOCK = threading.Lock()


def _recovery_manifest_path(staging_root: Path) -> Path:
    return staging_root / _RECOVERY_DIR / "manifest.json"


def _prepare_update_recovery(staging_root: Path, folder: Path, targets: list[Path]) -> None:
    """Back up every file that will be replaced before the first os.replace."""
    recovery_root = staging_root / _RECOVERY_DIR
    shutil.rmtree(recovery_root, ignore_errors=True)
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for target in targets:
        relative = target.relative_to(folder)
        key = relative.as_posix()
        if key in seen:
            continue
        seen.add(key)
        backup_relative = Path(_RECOVERY_DIR) / relative
        backup = staging_root / backup_relative
        existed = target.exists()
        if existed:
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
        entries.append(
            {
                "path": key,
                "backup": backup_relative.as_posix(),
                "existed": existed,
            }
        )
    recovery_root.mkdir(parents=True, exist_ok=True)
    _recovery_manifest_path(staging_root).write_text(
        json.dumps({"files": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _restore_update_recovery(staging_root: Path, folder: Path) -> bool:
    """Restore files from a recovery manifest; returns False if no manifest."""
    manifest_path = _recovery_manifest_path(staging_root)
    if not manifest_path.exists():
        return False
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in payload.get("files", []):
        target = folder / str(entry["path"])
        if entry.get("existed"):
            backup = staging_root / str(entry["backup"])
            if not backup.exists():
                raise FileNotFoundError(f"recovery backup missing: {backup}")
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(target.name + ".restore")
            shutil.copy2(backup, temp)
            os.replace(temp, target)
        else:
            target.unlink(missing_ok=True)
    return True


def recover_dataset_updates() -> int:
    """Roll back interrupted updates before stale-status cleanup runs."""
    recovered = 0
    for update in STORE.list_incomplete_dataset_updates():
        dataset_id = str(update.get("dataset_id") or "")
        update_id = str(update.get("update_id") or "")
        owner_id = str(update.get("owner_id") or "local")
        if not dataset_id or not update_id:
            continue
        with _ACTIVE_UPDATES_LOCK:
            if (dataset_id, update_id) in _ACTIVE_UPDATES:
                continue
        folder = _folder(dataset_id)
        staging_root = _update_folder(dataset_id, update_id)
        reason = "服务重启导致数据更新中断，已回滚未完成文件替换"
        try:
            if _restore_update_recovery(staging_root, folder):
                reason = "服务重启导致数据更新中断，已回滚未完成文件替换"
        except Exception as exc:  # noqa: BLE001
            LOG.exception("failed to restore interrupted update %s/%s", dataset_id, update_id)
            reason = f"服务重启后恢复更新失败：{type(exc).__name__}"
        with STORE.transaction():
            for file in STORE.list_dataset_update_files(update_id, owner_id):
                if file.get("status") in {"pending", "processing", "ready"}:
                    STORE.update_dataset_update_file(
                        file["file_id"], status="error", error=reason
                    )
            STORE.update_dataset_update(update_id, status="error", error=reason)
            STORE.audit(
                "",
                "dataset_update_recovery",
                f"{dataset_id}:{update_id}:{reason}",
                owner_id,
            )
        shutil.rmtree(staging_root, ignore_errors=True)
        recovered += 1
    return recovered


def process_update_job(dataset_id: str, update_id: str, owner_id: str) -> None:
    update = STORE.get_dataset_update(update_id, owner_id, dataset_id)
    if update is None or update.get("status") != "processing":
        return
    record = STORE.get_upload(dataset_id, owner_id)
    if record is None:
        STORE.update_dataset_update(update_id, status="error", error="数据集不存在")
        return
    files = STORE.list_dataset_update_files(update_id, owner_id)
    folder = _folder(dataset_id)
    kind = str(record.get("kind") or "single")
    staging_root = _update_folder(dataset_id, update_id)
    with _ACTIVE_UPDATES_LOCK:
        _ACTIVE_UPDATES.add((dataset_id, update_id))
    staged_parquet: dict[str, Path] = {}
    staged_labels: dict[str, dict[str, str]] = {}
    update_rows: dict[str, int] = {}
    try:
        for file in files:
            filename = str(file.get("filename") or "update.csv")
            suffix = _suffix_for(filename)
            source = staging_root / file["file_id"] / f"source{suffix}"
            if storage_enabled(SETTINGS):
                source.parent.mkdir(parents=True, exist_ok=True)
                get_storage().download_file(str(file.get("object_key") or ""), source)
            if not source.exists():
                raise ProjectError(f"更新文件不存在：{filename}", "FILE_MISSING", 409)
            actual_size = source.stat().st_size
            if actual_size > SETTINGS.max_upload_mb * 1024 * 1024:
                raise ProjectError("文件超过大小上限", "FILE_TOO_LARGE", 413)
            with source.open("rb") as handle:
                _validate_content(handle.read(8192), suffix)
            if kind == "project":
                incoming, labels = parse_upload_frame_with_labels(source, suffix)
            else:
                incoming, labels = parse_upload_frame(source, suffix), {}
            target = str(file["target_table"])
            existing_path = _current_target_parquet(dataset_id, owner_id, kind, target)
            if not existing_path.exists():
                raise ProjectError("目标表数据不存在", "DB_MISSING", 409)
            existing = _read_existing(existing_path)
            merged = _merge_frame(
                existing,
                incoming,
                str(file.get("mode") or "overwrite"),
                json.loads(str(file.get("key_columns_json") or "[]")),
            )
            target_path = staging_root / f"{file['file_id']}_data.parquet"
            target_path.parent.mkdir(parents=True, exist_ok=True)
            merged.write_parquet(target_path, compression="zstd")
            staged_parquet[target] = target_path
            staged_labels[target] = labels
            update_rows[target] = int(merged.height)
            STORE.update_dataset_update_file(
                file["file_id"], status="ready", rows=int(merged.height), error=None
            )

        if not staged_parquet:
            raise ProjectError("没有可提交的更新文件", "NO_FILES", 400)
        staging_db = staging_root / "session.duckdb"
        if staging_db.exists():
            staging_db.unlink()

        if kind == "project":
            all_tables: dict[str, Path] = {}
            all_labels: dict[str, dict[str, str]] = {}
            for file in STORE.list_upload_files(dataset_id, owner_id):
                table = file["table_name"]
                all_tables[table] = staged_parquet.get(table, _folder(dataset_id) / file["file_id"] / "data.parquet")
                all_labels[table] = staged_labels.get(table, _labels_for_file(dataset_id, file))
            relations = STORE.list_upload_relations(dataset_id, owner_id)
            primary = str(record.get("primary_table") or next(iter(all_tables), ""))
            payload = build_project_snapshot(
                dataset_id,
                owner_id,
                staging_db,
                all_tables,
                primary,
                relations,
                str(record.get("filename") or "上传项目"),
                all_labels,
            )
        else:
            create_upload_database(staging_db, next(iter(staged_parquet.values())), table="upload")
            loaded = load_upload(dataset_id, owner_id)
            if loaded is None:
                raise ProjectError("数据集暂不可用", "DB_MISSING", 409)
            old_meta = loaded["meta"]
            conn = duckdb.connect(str(staging_db))
            try:
                row_count = int(conn.execute('SELECT COUNT(*) FROM "upload"').fetchone()[0] or 0)
                meta, metrics = _generic_meta(
                    dataset_id,
                    old_meta.name,
                    "upload",
                    conn,
                    row_count,
                    time_field=old_meta.time_field or None,
                    labels={column["name"]: column.get("label", column["name"]) for column in old_meta.columns},
                )
            finally:
                conn.close()
            meta.name = old_meta.name
            meta.subtitle = old_meta.subtitle
            meta.source_note = old_meta.source_note
            meta.license = old_meta.license
            meta.unit = old_meta.unit
            payload = {
                "owner_id": owner_id,
                "meta": meta.model_dump(mode="json"),
                "metrics": [metric.model_dump() for metric in metrics.values()],
            }

        with dataset_lock(dataset_id):
            if STORE.has_running_turn_for_dataset(owner_id, dataset_id):
                raise ProjectError("数据集有正在执行的分析，请稍后重试", "DATASET_BUSY", 409)
            inspection = STORE.get_inspection(owner_id, dataset_id)
            if inspection and inspection.get("status") in {"pending", "running"}:
                raise ProjectError("数据集正在执行数据巡检，请稍后重试", "DATASET_BUSY", 409)
            _evict_sessions(owner_id, dataset_id)

            target_paths: list[Path] = [
                folder / "session.duckdb",
                folder / "meta.json",
            ]
            if kind == "project":
                target_files = _target_files(dataset_id, owner_id)
                for table in staged_parquet:
                    target_file = target_files[table]
                    target_paths.append(folder / target_file["file_id"] / "data.parquet")
                    target_paths.append(folder / target_file["file_id"] / "labels.json")
            else:
                target_paths.append(folder / "data.parquet")
            _prepare_update_recovery(staging_root, folder, target_paths)

            if kind == "project":
                for table, path in staged_parquet.items():
                    target_file = _target_files(dataset_id, owner_id)[table]
                    final_parquet = _folder(dataset_id) / target_file["file_id"] / "data.parquet"
                    temp_final = final_parquet.with_name(final_parquet.name + ".update")
                    shutil.copy2(path, temp_final)
                    os.replace(temp_final, final_parquet)
                    labels_path = _folder(dataset_id) / target_file["file_id"] / "labels.json"
                    labels_path.write_text(
                        json.dumps(staged_labels.get(table, {}), ensure_ascii=False), encoding="utf-8"
                    )
            else:
                final_parquet = _folder(dataset_id) / "data.parquet"
                temp_final = final_parquet.with_name(final_parquet.name + ".update")
                shutil.copy2(next(iter(staged_parquet.values())), temp_final)
                os.replace(temp_final, final_parquet)

            os.replace(staging_db, _folder(dataset_id) / "session.duckdb")
            (_folder(dataset_id) / "meta.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            with STORE.transaction():
                if kind == "project":
                    for file in files:
                        target = str(file["target_table"])
                        upload_file = _target_files(dataset_id, owner_id)[target]
                        STORE.update_upload_file(
                            upload_file["file_id"],
                            filename=file.get("filename"),
                            object_key=file.get("object_key"),
                            status="ready",
                            rows=update_rows.get(target, 0),
                            error=None,
                        )
                else:
                    STORE.update_upload(dataset_id, status="ok", error=None)
                version = STORE.increment_data_version(dataset_id, owner_id, update_id)
                STORE.clear_analysis_contexts_for_dataset(owner_id, dataset_id)
                STORE.update_dataset_update(update_id, status="ok", error=None)
                STORE.audit(
                    "",
                    "dataset_update",
                    f"{dataset_id}:{update_id}:v{version}:{','.join(staged_parquet)}",
                    owner_id,
                )
            if kind == "single":
                for raw in _folder(dataset_id).glob("raw.*"):
                    try:
                        raw.unlink(missing_ok=True)
                    except OSError:
                        LOG.warning("could not remove superseded raw upload: %s", raw)
            try:
                _archive_upload(
                    dataset_id,
                    _folder(dataset_id),
                    owner_id,
                    exclude_sources=(kind == "project"),
                    exclude_raw=(kind == "single"),
                )
            except Exception as exc:  # noqa: BLE001 - local commit already won
                LOG.exception("dataset archive failed after update %s/%s", dataset_id, update_id)
                STORE.audit(
                    "",
                    "dataset_update_archive_error",
                    f"{dataset_id}:{update_id}:{type(exc).__name__}",
                    owner_id,
                )
    except Exception as exc:  # noqa: BLE001
        LOG.exception("dataset update failed: %s/%s", dataset_id, update_id)
        reason = _error_text(exc)
        try:
            if _restore_update_recovery(staging_root, folder):
                reason = f"{reason}（已回滚文件替换）"
        except Exception:  # noqa: BLE001
            LOG.exception("dataset update rollback failed: %s/%s", dataset_id, update_id)
        for file in STORE.list_dataset_update_files(update_id, owner_id):
            if file.get("status") == "processing":
                STORE.update_dataset_update_file(file["file_id"], status="error", error=reason)
        STORE.update_dataset_update(update_id, status="error", error=reason)
        STORE.audit("", "dataset_update_error", f"{dataset_id}:{update_id}:{reason}", owner_id)
    finally:
        # Staging is never part of the dataset archive and must not outlive a
        # failed or interrupted update attempt.
        shutil.rmtree(staging_root, ignore_errors=True)
        with _ACTIVE_UPDATES_LOCK:
            _ACTIVE_UPDATES.discard((dataset_id, update_id))


def update_payload(owner_id: str, dataset_id: str, update_id: str) -> dict[str, Any]:
    update = STORE.get_dataset_update(update_id, owner_id, dataset_id)
    if update is None:
        raise ProjectError("更新任务不存在", "NOT_FOUND", 404)
    record = STORE.get_upload(dataset_id, owner_id)
    return {
        "update_id": update_id,
        "dataset_id": dataset_id,
        "status": update.get("status"),
        "error": update.get("error"),
        "data_version": int(record.get("data_version") or 1) if record else None,
        "files": [
            {
                "file_id": item["file_id"],
                "filename": item.get("filename"),
                "target_table": item["target_table"],
                "mode": item["mode"],
                "key_columns": json.loads(item.get("key_columns_json") or "[]"),
                "status": item["status"],
                "rows": item.get("rows") or 0,
                "error": item.get("error"),
            }
            for item in STORE.list_dataset_update_files(update_id, owner_id)
        ],
    }


def list_updates(owner_id: str, dataset_id: str, limit: int = 20) -> list[dict[str, Any]]:
    _dataset_record(owner_id, dataset_id)
    return [
        {
            "update_id": item["update_id"],
            "status": item["status"],
            "error": item["error"],
            "created_at": item["created_at"],
            "updated_at": item["updated_at"],
        }
        for item in STORE.list_dataset_updates(owner_id, dataset_id, limit)
    ]
