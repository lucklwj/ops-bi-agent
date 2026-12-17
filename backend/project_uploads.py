"""Multi-file upload projects and one-hop relationship modelling.

The public query contract stays one read-only source. A project builds base
tables from Parquet files and exposes one final read-only VIEW named ``upload``;
the rest of the compiler/guard/semantic layer is unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb

from .config import SETTINGS
from .duck import create_project_database
from .storage import get_storage, storage_enabled
from .store import STORE
from .upload_service import submit_upload_job
from .uploads import (
    UPLOAD_ROOT,
    _archive_upload,
    _generic_meta,
    _restore_upload,
    _slug,
    _suffix_for,
    _validate_content,
    is_upload_id,
    parse_upload_frame_with_labels,
)

LOG = logging.getLogger("bi.project")
RESERVED_TABLE_NAMES = {"upload"}


class ProjectError(ValueError):
    def __init__(self, message: str, code: str = "PROJECT_INVALID", status: int = 400, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}


def _error_text(exc: Exception) -> str:
    message = str(exc).strip() or type(exc).__name__
    if isinstance(exc, ProjectError):
        message = f"[{exc.code}] {message}"
    return message[:400]


def _table_name(filename: str, used: set[str]) -> str:
    stem = Path(filename or "table.csv").stem
    base = _slug(stem) or "table"
    base = base[:48]
    if base in RESERVED_TABLE_NAMES:
        base = "tbl_" + base
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}_{index}"
        index += 1
    used.add(candidate)
    return candidate


def _joined_label(label: str, table: str, used_labels: set[str]) -> str:
    """Display label for a joined column: keep it bare, name the table only on collisions."""
    display = label
    if display in used_labels:
        display = f"{label}（{table}）"
        index = 2
        while display in used_labels:
            display = f"{label}（{table}_{index}）"
            index += 1
    used_labels.add(display)
    return display


def _project_folder(project_id: str) -> Path:
    return UPLOAD_ROOT / project_id


def ensure_project_folder(project_id: str, owner_id: str) -> Path:
    if not is_upload_id(project_id):
        raise ProjectError("上传项目 ID 非法", "INVALID_PROJECT_ID", 404)
    folder = _project_folder(project_id)
    if not folder.exists():
        _restore_upload(project_id, owner_id)
    return folder


def _parquet_path(project_id: str, file_id: str) -> Path:
    return _project_folder(project_id) / file_id / "data.parquet"


def _labels_path(project_id: str, file_id: str) -> Path:
    return _project_folder(project_id) / file_id / "labels.json"


def create_project(owner_id: str, name: str, files: list[dict[str, Any]]) -> dict[str, Any]:
    if not files:
        raise ProjectError("至少需要一个文件", "NO_FILES")
    if len(files) > SETTINGS.max_upload_files:
        raise ProjectError(
            f"最多上传 {SETTINGS.max_upload_files} 个文件",
            "TOO_MANY_FILES",
            details={"max_files": SETTINGS.max_upload_files, "actual_files": len(files)},
        )
    total = 0
    for item in files:
        size = int(item.get("size") or 0)
        if size <= 0:
            raise ProjectError("文件不能为空", "EMPTY_FILE")
        if size > SETTINGS.max_upload_mb * 1024 * 1024:
            raise ProjectError(
                f"文件超过 {SETTINGS.max_upload_mb}MB 上限",
                "FILE_TOO_LARGE",
                413,
                {"filename": item.get("filename"), "max_mb": SETTINGS.max_upload_mb, "size": size},
            )
        total += size
        _suffix_for(str(item.get("filename") or ""))
    if total > SETTINGS.max_upload_project_mb * 1024 * 1024:
        raise ProjectError(
            f"项目总大小超过 {SETTINGS.max_upload_project_mb}MB 上限",
            "PROJECT_TOO_LARGE",
            413,
            {"max_mb": SETTINGS.max_upload_project_mb, "size": total},
        )

    project_id = "up_" + uuid4().hex[:8]
    project_name = (name or Path(str(files[0].get("filename") or "项目")).stem).strip()[:100] or "上传项目"
    storage = storage_enabled(SETTINGS)
    targets = []
    used_tables: set[str] = set()
    for item in files:
        filename = str(item.get("filename") or "upload.csv")
        suffix = _suffix_for(filename)
        file_id = "fl_" + uuid4().hex[:8]
        table_name = _table_name(filename, used_tables)
        key = f"uploads/{owner_id}/{project_id}/{file_id}/source{suffix}"
        if storage:
            url = get_storage().presign_put(key, content_type="application/octet-stream")
            direct = False
        else:
            url = f"/api/upload-projects/{project_id}/files/{file_id}"
            direct = True
        targets.append(
            {
                "file_id": file_id,
                "filename": filename,
                "table_name": table_name,
                "object_key": key,
                "upload_url": url,
                "headers": {"Content-Type": "application/octet-stream"},
                "direct": direct,
                "status": "pending",
                "rows": 0,
                "error": None,
            }
        )

    STORE.register_upload(
        project_id,
        owner_id,
        project_name,
        None,
        status="pending",
        kind="project",
    )
    for target in targets:
        STORE.register_upload_file(
            project_id,
            owner_id,
            target["file_id"],
            target["table_name"],
            target["filename"],
            target["object_key"],
            status="pending",
        )
    return {"project_id": project_id, "name": project_name, "status": "pending", "files": targets}


def direct_upload(owner_id: str, project_id: str, file_id: str, temp_path: Path, filename: str) -> dict[str, Any]:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project":
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)
    if project.get("status") != "pending":
        raise ProjectError("项目已提交解析，不能再上传文件", "NOT_PENDING", 409)
    file = STORE.get_upload_file(project_id, file_id, owner_id)
    if file is None:
        raise ProjectError("项目文件不存在", "FILE_NOT_FOUND", 404)
    if storage_enabled(SETTINGS):
        raise ProjectError("对象存储模式请使用预签名地址直传", "PRESIGNED_ONLY", 409)
    suffix = _suffix_for(filename)
    if suffix != _suffix_for(str(file.get("filename") or "")):
        raise ProjectError("文件扩展名与创建项目时不一致", "SUFFIX_MISMATCH", 400)
    size = temp_path.stat().st_size
    if size <= 0:
        raise ProjectError("文件为空", "EMPTY_FILE", 400)
    if size > SETTINGS.max_upload_mb * 1024 * 1024:
        raise ProjectError(f"文件超过 {SETTINGS.max_upload_mb}MB 上限", "FILE_TOO_LARGE", 413)
    with temp_path.open("rb") as handle:
        head = handle.read(8192)
    _validate_content(head, suffix)
    folder = _project_folder(project_id) / file_id
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / f"source{suffix}"
    shutil.move(str(temp_path), source)
    STORE.update_upload_file(
        file_id,
        status="ready",
        object_key=str(file.get("object_key") or ""),
        error=None,
    )
    return {"status": "ready"}


def complete_project(owner_id: str, project_id: str) -> dict[str, Any]:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project":
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)
    if project.get("status") != "pending":
        raise ProjectError("项目状态不允许提交", "NOT_PENDING", 409)
    files = STORE.list_upload_files(project_id, owner_id)
    if not files:
        raise ProjectError("项目没有文件", "NO_FILES", 400)
    storage = storage_enabled(SETTINGS)
    missing = []
    for file in files:
        if storage:
            if not file.get("object_key") or not get_storage().exists(str(file.get("object_key"))):
                missing.append(file.get("filename"))
        elif file.get("status") != "ready":
            missing.append(file.get("filename"))
    if missing:
        raise ProjectError(f"以下文件尚未上传：{', '.join(str(item) for item in missing)}", "FILES_MISSING", 409)
    with STORE.transaction():
        if not STORE.transition_upload(
            project_id, owner_id, "pending", "processing", error=None
        ):
            raise ProjectError("项目状态不允许提交", "NOT_PENDING", 409)
        for file in files:
            STORE.update_upload_file(file["file_id"], status="processing", error=None)
    try:
        submit_upload_job(process_project_job, project_id, owner_id)
    except Exception:
        STORE.update_upload(project_id, status="error", error="任务提交失败")
        raise
    return {"project_id": project_id, "status": "processing"}


def discard_project(owner_id: str, project_id: str) -> None:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project":
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)
    if project.get("relations_confirmed"):
        raise ProjectError("项目已确认关联，不能作为未确认项目清理", "PROJECT_ALREADY_CONFIRMED", 409)
    if project.get("status") not in {"ok", "error"}:
        raise ProjectError("项目正在处理中，暂不能清理", "PROJECT_BUSY", 409)
    files = STORE.list_upload_files(project_id, owner_id)
    if storage_enabled(SETTINGS):
        try:
            storage = get_storage()
            for file in files:
                key = str(file.get("object_key") or "")
                if key:
                    storage.delete(key)
            storage.delete(f"uploads/{owner_id}/{project_id}.zip")
        except Exception as exc:  # noqa: BLE001
            raise ProjectError("对象存储清理失败，请稍后重试", "STORAGE_UNAVAILABLE", 503) from exc
    shutil.rmtree(_project_folder(project_id), ignore_errors=True)
    if not STORE.delete_upload_project(project_id, owner_id):
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)


def process_project_job(project_id: str, owner_id: str) -> None:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project" or project.get("status") != "processing":
        return
    files = STORE.list_upload_files(project_id, owner_id)
    folder = _project_folder(project_id)
    folder.mkdir(parents=True, exist_ok=True)
    tables: dict[str, Path] = {}
    total_size = 0
    try:
        for file in files:
            file_id = file["file_id"]
            filename = str(file.get("filename") or "upload.csv")
            suffix = _suffix_for(filename)
            source = folder / file_id / f"source{suffix}"
            if storage_enabled(SETTINGS):
                source.parent.mkdir(parents=True, exist_ok=True)
                get_storage().download_file(str(file.get("object_key") or ""), source)
            if not source.exists():
                raise ProjectError(f"文件不存在：{filename}", "FILE_MISSING", 409)
            actual_size = source.stat().st_size
            if actual_size > SETTINGS.max_upload_mb * 1024 * 1024:
                raise ProjectError(f"文件超过 {SETTINGS.max_upload_mb}MB 上限", "FILE_TOO_LARGE", 413)
            total_size += actual_size
            if total_size > SETTINGS.max_upload_project_mb * 1024 * 1024:
                raise ProjectError(
                    f"项目总大小超过 {SETTINGS.max_upload_project_mb}MB 上限",
                    "PROJECT_TOO_LARGE",
                    413,
                )
            with source.open("rb") as handle:
                head = handle.read(8192)
            _validate_content(head, suffix)
            frame, labels = parse_upload_frame_with_labels(source, suffix)
            parquet = folder / file_id / "data.parquet"
            frame.write_parquet(parquet, compression="zstd")
            _labels_path(project_id, file_id).write_text(
                json.dumps(labels, ensure_ascii=False), encoding="utf-8"
            )
            tables[file["table_name"]] = parquet
            STORE.update_upload_file(file_id, status="ready", rows=int(frame.height), error=None)
        if not tables:
            raise ProjectError("项目没有可解析的表", "NO_TABLES")
        target = folder / "session.duckdb"
        create_project_database(target, tables)
        first_table = files[0]["table_name"]
        STORE.update_upload(
            project_id,
            status="ok",
            dataset_id=project_id,
            primary_table=first_table,
            relations_confirmed=0,
            error=None,
        )
        _archive_upload(project_id, folder, owner_id, exclude_sources=True)
        STORE.audit("", "project_ok", f"{project_id} tables={len(tables)}", owner_id)
    except Exception as exc:  # noqa: BLE001
        LOG.exception("project upload failed: %s", project_id)
        reason = _error_text(exc)
        # Re-read statuses: files parsed before the failure are already ready
        # and must not be overwritten from the stale start-of-job snapshot.
        current_files = STORE.list_upload_files(project_id, owner_id)
        for file in current_files:
            if file.get("status") == "processing":
                STORE.update_upload_file(
                    file["file_id"],
                    status="error",
                    error=f"项目解析失败：{reason}",
                )
        STORE.update_upload(project_id, status="error", error=f"项目解析失败：{reason}")
        STORE.audit("", "project_error", f"{project_id} {reason}", owner_id)


def _type_family(type_name: str) -> str | None:
    value = (type_name or "").upper()
    if any(token in value for token in ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT")):
        return "int"
    if any(token in value for token in ("VARCHAR", "TEXT", "CHAR", "STRING")):
        return "string"
    if "TIMESTAMP" in value:
        return "timestamp"
    if value.strip() == "DATE" or "DATE" in value and "TIMESTAMP" not in value:
        return "date"
    return None


def _columns(conn: duckdb.DuckDBPyConnection, table: str) -> list[tuple[str, str]]:
    quoted = '"' + table.replace('"', '""') + '"'
    return [(str(row[0]), str(row[1])) for row in conn.execute(f"DESCRIBE {quoted}").fetchall()]


def _diagnose_key(conn: duckdb.DuckDBPyConnection, table: str, column: str) -> dict[str, Any]:
    quoted_table = '"' + table.replace('"', '""') + '"'
    quoted_column = '"' + column.replace('"', '""') + '"'
    row = conn.execute(
        f"SELECT COUNT(*) AS total, COUNT({quoted_column}) AS non_null, "
        f"COUNT(DISTINCT {quoted_column}) AS uniq FROM {quoted_table}"
    ).fetchone()
    total, non_null, uniq = (int(row[0] or 0), int(row[1] or 0), int(row[2] or 0))
    return {
        "total_rows": total,
        "non_null": non_null,
        "unique": uniq,
        "null_count": max(0, total - non_null),
        "duplicate_count": max(0, non_null - uniq),
    }


def _relation_eligible(diagnostic: dict[str, Any]) -> tuple[bool, str]:
    if diagnostic["total_rows"] == 0:
        return False, "右侧表为空"
    if diagnostic["null_count"] > 0:
        return False, f"右侧键有 {diagnostic['null_count']} 行空值"
    if diagnostic["duplicate_count"] > 0:
        return False, f"右侧键有 {diagnostic['duplicate_count']} 条重复值"
    return True, ""


def suggest_relations(owner_id: str, project_id: str, primary_table: str | None = None) -> dict[str, Any]:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project":
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)
    if project.get("status") != "ok":
        raise ProjectError("文件尚未解析完成", "NOT_READY", 409)
    files = STORE.list_upload_files(project_id, owner_id)
    tables = [item["table_name"] for item in files]
    primary = primary_table or str(project.get("primary_table") or (tables[0] if tables else ""))
    if primary not in tables:
        raise ProjectError("主表不在项目中", "PRIMARY_UNKNOWN", 400)
    db_path = _project_folder(project_id) / "session.duckdb"
    if not db_path.exists():
        raise ProjectError("项目数据库暂不可用", "DB_MISSING", 409)
    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        file_by_table = {item["table_name"]: item for item in files}
        columns_payload: dict[str, list[dict[str, Any]]] = {}
        for table in tables:
            labels = _file_labels(project_id, file_by_table[table])
            columns_payload[table] = [
                {
                    "name": name,
                    "label": labels.get(name, name),
                    "type": type_name,
                    "family": _type_family(type_name),
                }
                for name, type_name in _columns(conn, table)
            ]
        primary_cols = dict(_columns(conn, primary))
        suggestions = []
        for table in tables:
            if table == primary:
                continue
            right_cols = dict(_columns(conn, table))
            for name, left_type in primary_cols.items():
                if name not in right_cols or _type_family(left_type) is None:
                    continue
                right_type = right_cols[name]
                if _type_family(left_type) != _type_family(right_type):
                    continue
                try:
                    diagnostic = _diagnose_key(conn, table, name)
                    eligible, reason = _relation_eligible(diagnostic)
                except Exception as exc:  # noqa: BLE001
                    diagnostic = {"total_rows": 0, "non_null": 0, "unique": 0, "null_count": 0, "duplicate_count": 0}
                    eligible, reason = False, f"校验失败：{type(exc).__name__}"
                suggestions.append(
                    {
                        "left_table": primary,
                        "left_column": name,
                        "right_table": table,
                        "right_column": name,
                        "left_type": left_type,
                        "right_type": right_type,
                        "eligible": eligible,
                        "reason": reason,
                        **diagnostic,
                    }
                )
        priority = lambda item: (0 if re.search(r"(_id|^id$|code|编号|编码)", item["right_column"], re.I) else 1, item["right_table"], item["right_column"])
        suggestions.sort(key=priority)
        return {
            "primary_table": primary,
            "tables": tables,
            "columns": columns_payload,
            "suggestions": suggestions,
        }
    finally:
        conn.close()


def preview_relation(
    owner_id: str,
    project_id: str,
    primary_table: str | None,
    left_column: str,
    right_table: str,
    right_column: str,
) -> dict[str, Any]:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project":
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)
    if project.get("status") != "ok":
        raise ProjectError("文件尚未解析完成", "NOT_READY", 409)
    files = STORE.list_upload_files(project_id, owner_id)
    by_table = {item["table_name"]: item for item in files}
    primary = primary_table or str(project.get("primary_table") or next(iter(by_table), ""))
    if primary not in by_table:
        raise ProjectError("主表不在项目中", "PRIMARY_UNKNOWN", 400)
    if right_table not in by_table or right_table == primary:
        raise ProjectError("关联右侧表不合法", "RELATION_TABLE_INVALID", 400)
    if not left_column or not right_column:
        raise ProjectError("关联键不能为空", "RELATION_KEY_EMPTY", 400)
    db_path = _project_folder(project_id) / "session.duckdb"
    if not db_path.exists():
        raise ProjectError("项目数据库暂不可用", "DB_MISSING", 409)
    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        left_cols = dict(_columns(conn, primary))
        right_cols = dict(_columns(conn, right_table))
        if left_column not in left_cols:
            raise ProjectError(f"左侧字段不存在：{left_column}", "RELATION_COLUMN_MISSING", 400)
        if right_column not in right_cols:
            raise ProjectError(f"右侧字段不存在：{right_column}", "RELATION_COLUMN_MISSING", 400)
        left_family = _type_family(left_cols[left_column])
        right_family = _type_family(right_cols[right_column])
        if left_family is None or right_family is None or left_family != right_family:
            raise ProjectError(
                "关联键类型不兼容",
                "RELATION_TYPE_MISMATCH",
                details={
                    "left_table": primary,
                    "left_column": left_column,
                    "left_type": left_cols[left_column],
                    "left_family": left_family,
                    "right_table": right_table,
                    "right_column": right_column,
                    "right_type": right_cols[right_column],
                    "right_family": right_family,
                },
            )
        diagnostic = _diagnose_key(conn, right_table, right_column)
        eligible, reason = _relation_eligible(diagnostic)
        return {
            "left_table": primary,
            "left_column": left_column,
            "right_table": right_table,
            "right_column": right_column,
            "left_type": left_cols[left_column],
            "right_type": right_cols[right_column],
            "eligible": eligible,
            "reason": reason,
            **diagnostic,
        }
    finally:
        conn.close()


def _file_labels(project_id: str, file: dict[str, Any]) -> dict[str, str]:
    path = _labels_path(project_id, file["file_id"])
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def build_project_snapshot(
    project_id: str,
    owner_id: str,
    staging_db: Path,
    tables: dict[str, Path],
    primary_table: str,
    relations: list[dict[str, Any]],
    project_name: str,
    labels_by_table: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Build a project DB + meta payload from existing base Parquet files.

    Used by data updates, which must rebuild the final VIEW without mutating the
    currently published project folder. The caller commits the resulting DB/meta.
    """
    if staging_db.exists():
        staging_db.unlink()
    create_project_database(staging_db, tables)
    conn = duckdb.connect(str(staging_db))
    timeout_timer = threading.Timer(
        max(1, SETTINGS.project_view_timeout_seconds), conn.interrupt
    )
    timeout_timer.daemon = True
    timeout_timer.start()
    try:
        base = {table_name: _columns(conn, table_name) for table_name in tables}
        for relation in relations:
            right_table = str(relation["right_table"])
            left_col = str(relation.get("left_column") or relation.get("left_key") or "")
            right_col = str(relation["right_column"])
            left_cols = dict(base[primary_table])
            right_cols = dict(base[right_table])
            if left_col not in left_cols:
                raise ProjectError(f"左侧字段不存在：{left_col}", "RELATION_COLUMN_MISSING")
            if right_col not in right_cols:
                raise ProjectError(f"右侧字段不存在：{right_col}", "RELATION_COLUMN_MISSING")
            left_family = _type_family(left_cols[left_col])
            right_family = _type_family(right_cols[right_col])
            if left_family is None or right_family is None or left_family != right_family:
                raise ProjectError(
                    "关联键类型不兼容",
                    "RELATION_TYPE_MISMATCH",
                    details={
                        "left_column": left_col,
                        "left_type": left_cols[left_col],
                        "right_column": right_col,
                        "right_type": right_cols[right_col],
                    },
                )
            diagnostic = _diagnose_key(conn, right_table, right_col)
            eligible, reason = _relation_eligible(diagnostic)
            if not eligible:
                raise ProjectError(
                    f"{right_table}.{right_col} 不能作为关联键：{reason}",
                    "RELATION_KEY_INVALID",
                    409,
                    {"right_table": right_table, "right_column": right_col, **diagnostic},
                )
        select_parts = [f'p."{name}" AS "{name}"' for name, _ in base[primary_table]]
        used = {name for name, _ in base[primary_table]}
        label_map: dict[str, str] = {}
        used_labels: set[str] = set()
        primary_labels = labels_by_table.get(primary_table, {})
        for name, _ in base[primary_table]:
            label_map[name] = primary_labels.get(name, name)
            used_labels.add(label_map[name])
        for index, relation in enumerate(relations):
            table = str(relation["right_table"])
            alias = f"j{index + 1}"
            labels = labels_by_table.get(table, {})
            for name, _ in base[table]:
                candidate = f"{table}_{name}"
                suffix = 2
                while candidate in used:
                    candidate = f"{table}_{name}_{suffix}"
                    suffix += 1
                used.add(candidate)
                select_parts.append(f'{alias}."{name}" AS "{candidate}"')
                label_map[candidate] = _joined_label(labels.get(name, name), table, used_labels)
        join_sql = []
        for index, relation in enumerate(relations):
            alias = f"j{index + 1}"
            join_type = "LEFT" if relation.get("join_type", "left") == "left" else "INNER"
            left_col = relation.get("left_column") or relation.get("left_key")
            join_sql.append(
                f'{join_type} JOIN "{relation["right_table"]}" {alias} '
                f'ON p."{left_col}" = {alias}."{relation["right_column"]}"'
            )
        view_sql = (
            f"CREATE VIEW \"upload\" AS SELECT {', '.join(select_parts)} "
            f'FROM "{primary_table}" p ' + " ".join(join_sql)
        )
        temporal = [
            name for name, type_name in base[primary_table]
            if "DATE" in type_name.upper() or "TIMESTAMP" in type_name.upper()
        ]
        primary_time = temporal[0] if temporal else ""
        traps = []
        if relations:
            traps.append(
                f"当前分析视图 upload 由主表 {primary_table} 关联 "
                f"{', '.join(str(item['right_table']) for item in relations)} 构成"
            )
        for relation in relations:
            unmatched = _unmatched_count(conn, primary_table, relation)
            if unmatched:
                total = int(conn.execute(f'SELECT COUNT(*) FROM "{primary_table}"').fetchone()[0] or 0)
                pct = (unmatched / total * 100) if total else 0.0
                if relation.get("join_type", "left") == "left":
                    traps.append(
                        f"LEFT JOIN 有 {unmatched}/{total}（{pct:.1f}%）主表行未匹配到 "
                        f"{relation['right_table']}，{relation['right_table']}_* 字段为空"
                    )
                else:
                    traps.append(
                        f"INNER JOIN 丢弃了 {unmatched}/{total}（{pct:.1f}%）未匹配到 "
                        f"{relation['right_table']} 的主表行"
                    )
        conn.execute(view_sql)
        row_count = int(conn.execute('SELECT COUNT(*) FROM "upload"').fetchone()[0] or 0)
        timeout_timer.cancel()
        conn.close()
        conn = None
        profile = duckdb.connect(str(staging_db))
        try:
            meta, metrics = _generic_meta(
                project_id,
                project_name,
                "upload",
                profile,
                row_count,
                time_field=primary_time,
                labels=label_map,
            )
        finally:
            profile.close()
        meta.traps = [*meta.traps, *traps]
        meta.subtitle = f"多表项目 · {len(tables)} 个文件 · {row_count:,} 行 × {len(meta.columns)} 列"
        return {
            "owner_id": owner_id,
            "meta": meta.model_dump(mode="json"),
            "metrics": [metric.model_dump() for metric in metrics.values()],
            "project": {
                "kind": "project",
                "name": project_name,
                "primary_table": primary_table,
                "relations": [
                    {
                        "left_table": primary_table,
                        "left_column": item.get("left_column") or item.get("left_key", ""),
                        "right_table": item["right_table"],
                        "right_column": item["right_column"],
                        "join_type": item.get("join_type", "left"),
                    }
                    for item in relations
                ],
            },
        }
    finally:
        if conn is not None:
            timeout_timer.cancel()
            conn.close()


def _unmatched_count(
    conn: duckdb.DuckDBPyConnection,
    primary: str,
    relation: dict[str, Any],
) -> int:
    return int(
        conn.execute(
            f'SELECT COUNT(*) FROM "{primary}" p LEFT JOIN "{relation["right_table"]}" j '
            f'ON p."{relation["left_column"]}" = j."{relation["right_column"]}" '
            f'WHERE j."{relation["right_column"]}" IS NULL'
        ).fetchone()[0]
        or 0
    )


def confirm_project_relations(
    owner_id: str,
    project_id: str,
    primary_table: str,
    relations: list[dict[str, Any]],
) -> dict[str, Any]:
    project = STORE.get_upload(project_id, owner_id)
    if project is None or project.get("kind") != "project":
        raise ProjectError("上传项目不存在", "NOT_FOUND", 404)
    if project.get("status") != "ok":
        raise ProjectError("文件尚未解析完成", "NOT_READY", 409)
    files = STORE.list_upload_files(project_id, owner_id)
    by_table = {item["table_name"]: item for item in files}
    if primary_table not in by_table:
        raise ProjectError("主表不在项目中", "PRIMARY_UNKNOWN", 400)
    if len(relations) > SETTINGS.max_project_joins:
        raise ProjectError(
            f"最多支持 {SETTINGS.max_project_joins} 个关联",
            "TOO_MANY_RELATIONS",
            details={"max_relations": SETTINGS.max_project_joins, "actual_relations": len(relations)},
        )
    seen: set[str] = set()
    normalized = []
    for relation in relations:
        right = str(relation.get("right_table") or "")
        left_column = str(relation.get("left_column") or "")
        right_column = str(relation.get("right_column") or "")
        join_type = str(relation.get("join_type") or "left")
        if right not in by_table or right == primary_table:
            raise ProjectError("关联右侧表不合法", "RELATION_TABLE_INVALID")
        if right in seen:
            raise ProjectError("同一右侧表最多关联一次", "DUPLICATE_RELATION_TABLE")
        if join_type not in {"left", "inner"}:
            raise ProjectError("join_type 只能是 left 或 inner", "JOIN_TYPE_INVALID")
        seen.add(right)
        if not left_column or not right_column:
            raise ProjectError("关联键不能为空", "RELATION_KEY_EMPTY")
        normalized.append(
            {
                "right_table": right,
                "left_column": left_column,
                "right_column": right_column,
                "join_type": join_type,
                "left_key": left_column,
                "left_file": by_table[primary_table],
                "right_file": by_table[right],
            }
        )

    tables = {item["table_name"]: _parquet_path(project_id, item["file_id"]) for item in files}
    folder = _project_folder(project_id)
    staging = folder / "session.duckdb.staging"
    if staging.exists():
        staging.unlink()
    try:
        create_project_database(staging, tables)
        conn = duckdb.connect(str(staging))
        timeout_timer = threading.Timer(
            max(1, SETTINGS.project_view_timeout_seconds), conn.interrupt
        )
        timeout_timer.daemon = True
        timeout_timer.start()
        try:
            base: dict[str, list[tuple[str, str]]] = {}
            for table_name in tables:
                base[table_name] = _columns(conn, table_name)
            for relation in normalized:
                left_cols = dict(base[primary_table])
                right_cols = dict(base[relation["right_table"]])
                left_col = relation["left_key"]
                if left_col not in left_cols:
                    raise ProjectError(f"左侧字段不存在：{left_col}", "RELATION_COLUMN_MISSING")
                if relation["right_column"] not in right_cols:
                    raise ProjectError(f"右侧字段不存在：{relation['right_column']}", "RELATION_COLUMN_MISSING")
                left_family = _type_family(left_cols[left_col])
                right_family = _type_family(right_cols[relation["right_column"]])
                if left_family is None or right_family is None or left_family != right_family:
                    raise ProjectError(
                        "关联键类型不兼容",
                        "RELATION_TYPE_MISMATCH",
                        details={
                            "left_table": primary_table,
                            "left_column": left_col,
                            "left_type": left_cols[left_col],
                            "left_family": left_family,
                            "right_table": relation["right_table"],
                            "right_column": relation["right_column"],
                            "right_type": right_cols[relation["right_column"]],
                            "right_family": right_family,
                        },
                    )
                diagnostic = _diagnose_key(conn, relation["right_table"], relation["right_column"])
                eligible, reason = _relation_eligible(diagnostic)
                if not eligible:
                    raise ProjectError(
                        f"{relation['right_table']}.{relation['right_column']} 不能作为关联键：{reason}",
                        "RELATION_KEY_INVALID",
                        409,
                        {
                            "left_table": primary_table,
                            "left_column": left_col,
                            "right_table": relation["right_table"],
                            "right_column": relation["right_column"],
                            **diagnostic,
                        },
                    )
            select_parts = [f'p."{name}" AS "{name}"' for name, _ in base[primary_table]]
            used = {name for name, _ in base[primary_table]}
            label_map: dict[str, str] = {}
            used_labels: set[str] = set()
            primary_file = by_table[primary_table]
            primary_labels = _file_labels(project_id, primary_file)
            for name, _ in base[primary_table]:
                label_map[name] = primary_labels.get(name, name)
                used_labels.add(label_map[name])
            for index, relation in enumerate(normalized):
                table = relation["right_table"]
                alias = f"j{index + 1}"
                labels = _file_labels(project_id, relation["right_file"])
                for name, _ in base[table]:
                    candidate = f"{table}_{name}"
                    suffix = 2
                    while candidate in used:
                        candidate = f"{table}_{name}_{suffix}"
                        suffix += 1
                    used.add(candidate)
                    select_parts.append(f'{alias}."{name}" AS "{candidate}"')
                    label_map[candidate] = _joined_label(labels.get(name, name), table, used_labels)
            join_sql = []
            for index, relation in enumerate(normalized):
                alias = f"j{index + 1}"
                join_type = "LEFT" if relation["join_type"] == "left" else "INNER"
                join_sql.append(
                    f'{join_type} JOIN "{relation["right_table"]}" {alias} '
                    f'ON p."{relation["left_key"]}" = {alias}."{relation["right_column"]}"'
                )
            view_sql = f"CREATE VIEW \"upload\" AS SELECT {', '.join(select_parts)} FROM \"{primary_table}\" p " + " ".join(join_sql)

            temporal = [name for name, type_name in base[primary_table] if "DATE" in type_name.upper() or "TIMESTAMP" in type_name.upper()]
            primary_time = temporal[0] if temporal else ""
            traps = [f"当前分析视图 upload 由主表 {primary_table} 关联 {', '.join(item['right_table'] for item in normalized)} 构成"] if normalized else []
            for relation in normalized:
                unmatched = _unmatched_count(conn, primary_table, relation)
                if unmatched:
                    total = int(conn.execute(f'SELECT COUNT(*) FROM "{primary_table}"').fetchone()[0] or 0)
                    pct = (unmatched / total * 100) if total else 0.0
                    if relation["join_type"] == "left":
                        traps.append(
                            f"LEFT JOIN 有 {unmatched}/{total}（{pct:.1f}%）主表行未匹配到 "
                            f"{relation['right_table']}，{relation['right_table']}_* 字段为空"
                        )
                    else:
                        traps.append(
                            f"INNER JOIN 丢弃了 {unmatched}/{total}（{pct:.1f}%）未匹配到 "
                            f"{relation['right_table']} 的主表行"
                        )
            conn.execute(view_sql)
            row_count = int(conn.execute('SELECT COUNT(*) FROM "upload"').fetchone()[0] or 0)
            # Profile through a fresh normal connection; external access is not
            # needed after the view is built, but _column_profile uses DESCRIBE.
            timeout_timer.cancel()
            conn.close()
            conn = None
            profile = duckdb.connect(str(staging))
            try:
                meta, metrics = _generic_meta(
                    project_id,
                    str(project.get("filename") or "上传项目"),
                    "upload",
                    profile,
                    row_count,
                    time_field=primary_time,
                    labels=label_map,
                )
            finally:
                profile.close()
            meta.traps = [*meta.traps, *traps]
            meta.subtitle = f"多表项目 · {len(tables)} 个文件 · {row_count:,} 行 × {len(meta.columns)} 列"
            payload = {
                "owner_id": owner_id,
                "meta": meta.model_dump(mode="json"),
                "metrics": [metric.model_dump() for metric in metrics.values()],
                "project": {
                    "kind": "project",
                    "name": project.get("filename"),
                    "primary_table": primary_table,
                    "relations": [
                        {
                            "left_table": primary_table,
                            "left_column": item["left_column"],
                            "right_table": item["right_table"],
                            "right_column": item["right_column"],
                            "join_type": item["join_type"],
                        }
                        for item in normalized
                    ],
                },
            }
        except Exception:
            timeout_timer.cancel()
            if conn is not None:
                conn.close()
            raise
        os.replace(staging, folder / "session.duckdb")
        (folder / "meta.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        STORE.replace_upload_relations(project_id, owner_id, payload["project"]["relations"])
        STORE.update_upload(
            project_id,
            status="ok",
            primary_table=primary_table,
            relations_confirmed=1,
            error=None,
        )
        STORE.clear_project_session_contexts(owner_id, project_id)
        _archive_upload(project_id, folder, owner_id, exclude_sources=True)
        STORE.audit("", "project_relations", f"{project_id}:{primary_table}:{len(normalized)}", owner_id)
        return {
            "project_id": project_id,
            "status": "ok",
            "primary_table": primary_table,
            "relations_confirmed": True,
            "dataset": {"id": project_id, "name": project.get("filename")},
        }
    except ProjectError:
        staging.unlink(missing_ok=True)
        raise
    except duckdb.Error as exc:
        staging.unlink(missing_ok=True)
        raise ProjectError("视图构建失败（可能超时或内存不足）", "VIEW_BUILD_FAILED", 409) from exc
    except Exception:
        staging.unlink(missing_ok=True)
        raise
