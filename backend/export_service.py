"""Secure full-result exports (CSV/XLSX) outside the 500-row chart limit."""

from __future__ import annotations

import csv
import logging
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from .compile import SpecError, compile_spec, resolve_spec
from .config import SETTINGS
from .duck import DuckSession, ExportLimitError, jsonable
from .models import DatasetMeta, MetricRef, QuerySpec
from .sqlguard import allowed_tables_for, guard_sql

LOG = logging.getLogger("bi.export")
EXPORT_TMP_TTL_SECONDS = 24 * 60 * 60


def _export_root() -> Path:
    root = SETTINGS.data_dir / "tmp" / "exports"
    root.mkdir(parents=True, exist_ok=True)
    return root


def cleanup_export_temps(max_age_seconds: int = EXPORT_TMP_TTL_SECONDS) -> int:
    """Remove export temp dirs left behind by disconnected downloads."""
    now = time.time()
    removed = 0
    roots = [SETTINGS.data_dir, SETTINGS.data_dir / "tmp" / "exports"]
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.glob("export-*"):
            if not path.is_dir():
                continue
            try:
                age = now - path.stat().st_mtime
            except OSError:
                continue
            if age < max_age_seconds:
                continue
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
    return removed


class ExportError(ValueError):
    def __init__(self, message: str, code: str, status: int = 400, details: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}


@dataclass
class ExportFile:
    path: Path
    filename: str
    media_type: str
    rows: int


def _safe_cell(value: Any) -> Any:
    value = jsonable(value)
    if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


def _labels(meta: DatasetMeta, chart_labels: dict[str, str] | None) -> dict[str, str]:
    labels = {column["name"]: column.get("label", column["name"]) for column in meta.columns}
    for metric in meta.metrics:
        labels[metric.get("id", "")] = metric.get("name", metric.get("id", ""))
    if chart_labels:
        labels.update({str(k): str(v) for k, v in chart_labels.items()})
    return labels


def _safe_filename(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in value)
    return (cleaned or "export")[:80]


def export_spec(
    meta: DatasetMeta,
    metrics: dict[str, MetricRef],
    duck_path: Path,
    spec: QuerySpec,
    *,
    fmt: str,
    labels: dict[str, str] | None = None,
    base_name: str = "analysis",
) -> ExportFile:
    fmt = fmt.lower()
    if fmt not in {"csv", "xlsx"}:
        raise ExportError("只支持 csv 或 xlsx", "EXPORT_FORMAT_INVALID", 400)
    try:
        resolved = resolve_spec(spec, meta, metrics)
        compiled = compile_spec(
            resolved,
            meta,
            metrics,
            limit_override=SETTINGS.max_export_rows + 1,
        )
    except SpecError as exc:
        raise ExportError(str(exc), exc.code, 409) from exc
    guard = guard_sql(compiled.sql, allowed_tables_for(meta))
    if not guard.ok:
        raise ExportError(guard.reason, guard.code, 409)

    labels_map = _labels(meta, labels)
    temp_dir = Path(tempfile.mkdtemp(prefix="export-", dir=_export_root()))
    suffix = ".csv" if fmt == "csv" else ".xlsx"
    path = temp_dir / f"{_safe_filename(base_name)}{suffix}"
    rows_written = 0
    started = time.perf_counter()
    duck = None
    batches = None
    handle = None
    success = False
    try:
        duck = DuckSession(duck_path, read_only=True)
        if fmt == "csv":
            handle = path.open("w", encoding="utf-8-sig", newline="")
            writer = csv.writer(handle)
        else:
            workbook = Workbook(write_only=True)
            sheet = workbook.create_sheet("数据")
            handle = None
            writer = None

        batches = duck.export_batches(
            compiled.sql,
            SETTINGS.max_export_rows,
            timeout_seconds=SETTINGS.export_timeout_seconds,
        )
        for columns, rows in batches:
            if columns:
                values = [labels_map.get(column, column) for column in columns]
                if fmt == "csv":
                    writer.writerow([_safe_cell(value) for value in values])
                else:
                    sheet.append([_safe_cell(value) for value in values])
            if rows:
                for row in rows:
                    clean = [_safe_cell(value) for value in row]
                    if fmt == "csv":
                        writer.writerow(clean)
                    else:
                        sheet.append(clean)
                rows_written += len(rows)
                if fmt == "csv":
                    handle.flush()
                    if path.stat().st_size > SETTINGS.max_export_bytes:
                        raise ExportError("导出文件超过大小上限", "EXPORT_TOO_LARGE", 413)
        if fmt == "csv":
            handle.close()
        else:
            workbook.save(path)
            if path.stat().st_size > SETTINGS.max_export_bytes:
                raise ExportError("导出文件超过大小上限", "EXPORT_TOO_LARGE", 413)
        LOG.info(
            "export %s rows=%s bytes=%s elapsed_ms=%s",
            fmt,
            rows_written,
            path.stat().st_size,
            int((time.perf_counter() - started) * 1000),
        )
        success = True
        return ExportFile(
            path=path,
            filename=f"{_safe_filename(base_name)}{suffix}",
            media_type="text/csv; charset=utf-8" if fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            rows=rows_written,
        )
    except ExportLimitError as exc:
        raise ExportError(
            f"导出超过 {SETTINGS.max_export_rows} 行上限，请增加过滤条件",
            "EXPORT_TOO_LARGE",
            413,
            {"max_rows": SETTINGS.max_export_rows},
        ) from exc
    except ExportError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ExportError(f"导出失败：{type(exc).__name__}", "EXPORT_FAILED", 503) from exc
    finally:
        try:
            if batches is not None:
                batches.close()
        finally:
            if duck is not None:
                duck.close()
            if handle is not None and not handle.closed:
                handle.close()
            if not success:
                shutil.rmtree(temp_dir, ignore_errors=True)
