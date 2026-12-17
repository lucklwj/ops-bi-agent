"""Uploaded CSV -> session database + generic dataset metadata.

An uploaded file has no curated metrics, so we derive a small generic metric set
(row count, sums and averages of numeric columns) and template questions from the
profile. Everything else - compiler, guard, validation - is shared with the
built-in datasets.
"""

from __future__ import annotations

import codecs
import json
import re
import shutil
import tempfile
import uuid
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from .config import SETTINGS
from .duck import create_upload_database
from .models import DatasetMeta, MetricRef
from .prepare import _column_profile
from .storage import StorageError, get_storage, storage_enabled

UPLOAD_ROOT = SETTINGS.data_dir / "uploads"
UPLOAD_ID_RE = re.compile(r"^up_[0-9a-f]{8}$")
ALLOWED_SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xls"}
TIME_NAME_EXACT = {"date", "dt", "time", "日期", "时间", "月份"}


def is_upload_id(value: str) -> bool:
    return bool(UPLOAD_ID_RE.fullmatch(value or ""))


def _is_time_name(name: str) -> bool:
    """True for date-like headers, without substring false positives like update."""
    value = (name or "").strip()
    lowered = value.lower()
    if lowered in TIME_NAME_EXACT:
        return True
    if re.search(r"(_date|_dt|_time)$", lowered):
        return True
    return bool(re.search(r"(日期|时间|月份)$", value))


class UploadError(ValueError):
    pass


def _slug(name: str) -> str:
    text = (name or "").strip().lstrip("\ufeff")
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text:
        text = "col"
    if text[0].isdigit():
        text = f"c_{text}"
    return text.lower() if text.isascii() else text


def _dedupe(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for name in names:
        count = seen.get(name, 0)
        seen[name] = count + 1
        out.append(name if count == 0 else f"{name}_{count + 1}")
    return out


def _detect_encoding(path: Path) -> str:
    """Sniff the file encoding; polars would silently mojibake a GBK file as UTF-8."""
    import codecs

    sample = path.read_bytes()[:262144]
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        decoder.decode(sample)
        return "utf8"
    except UnicodeDecodeError:
        return "gbk"


XLSX_MAGIC = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")


def _validate_content(payload: bytes, suffix: str) -> None:
    """Reject a renamed binary masquerading as a table file."""
    if suffix in {".xlsx", ".xls"}:
        if not payload.startswith(XLSX_MAGIC):
            raise UploadError("文件内容不是有效的 Excel（扩展名与实际类型不符）")
        return
    head = payload[:8192]
    if b"\x00" in head:
        raise UploadError("文件内容疑似二进制，不是文本表格")
    decoded = False
    for encoding in ("utf-8", "gbk"):
        try:
            # final=False tolerates a multi-byte character cut at the 8KB boundary.
            codecs.getincrementaldecoder(encoding)().decode(head, final=False)
            decoded = True
            break
        except UnicodeDecodeError:
            continue
    if not decoded:
        raise UploadError("无法识别文件编码，请另存为 UTF-8 或 GBK 的 CSV")


def _read_table(path: Path) -> pl.DataFrame:
    errors: list[str] = []
    fallback: pl.DataFrame | None = None
    primary = _detect_encoding(path)
    encodings = [primary, "gbk" if primary == "utf8" else "utf8", "utf8-lossy"]
    for separator in (",", ";", "\t", "|"):
        for encoding in encodings:
            try:
                frame = pl.read_csv(
                    path,
                    separator=separator,
                    encoding=encoding,
                    infer_schema_length=2000,
                    try_parse_dates=True,
                    null_values=["", "NA", "N/A", "null", "NULL"],
                )
                if frame.width >= 2:
                    return frame
                fallback = fallback or frame
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{separator!r}/{encoding}: {type(exc).__name__}")
    if fallback is not None:
        return fallback
    raise UploadError(f"无法解析该文件（{'；'.join(errors[:3])}）")


def _identifier_column(name: str) -> bool:
    value = str(name).lower()
    return bool(re.search(r"(^id$|_id$|(^|_)code$|编号|编码)", value))


def _read_table_preserving_id_text(path: Path) -> pl.DataFrame:
    """Project CSV reader: ID/code columns are read as text, preserving 00123.

    Reading them as text also means numeric-looking IDs on the two sides of a
    relationship never silently become different types. The ordinary single-file
    upload reader is intentionally left unchanged.
    """
    errors: list[str] = []
    primary = _detect_encoding(path)
    encodings = [primary, "gbk" if primary == "utf8" else "utf8", "utf8-lossy"]
    best_single: pl.DataFrame | None = None
    for separator in (",", ";", "\t", "|"):
        for encoding in encodings:
            try:
                header = pl.read_csv(
                    path,
                    separator=separator,
                    encoding=encoding,
                    n_rows=0,
                )
                overrides = {
                    str(name): pl.Utf8 for name in header.columns if _identifier_column(str(name))
                }
                frame = pl.read_csv(
                    path,
                    separator=separator,
                    encoding=encoding,
                    infer_schema_length=2000,
                    try_parse_dates=True,
                    null_values=["", "NA", "N/A", "null", "NULL"],
                    schema_overrides=overrides,
                )
                if frame.width >= 2:
                    return frame
                if frame.width == 1 and best_single is None:
                    best_single = frame
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{separator!r}/{encoding}: {type(exc).__name__}")
    if best_single is not None:
        return best_single
    try:
        return _read_table(path)
    except UploadError as exc:
        raise UploadError(f"无法解析该文件（{'；'.join(errors[:3])}）") from exc


def _coerce_frame(frame: pl.DataFrame, *, preserve_integers: bool = False) -> pl.DataFrame:
    clean = _dedupe([_slug(column) for column in frame.columns])
    frame = frame.rename(dict(zip(frame.columns, clean)))
    casts = []
    for name, dtype in frame.schema.items():
        if dtype in (pl.Date, pl.Datetime) or dtype.is_temporal():
            continue
        if _is_time_name(name):
            casts.append(pl.col(name).cast(pl.Utf8, strict=False).alias(name))
        elif preserve_integers and dtype.is_integer():
            casts.append(pl.col(name).cast(pl.Int64, strict=False).alias(name))
        elif dtype.is_numeric():
            casts.append(pl.col(name).cast(pl.Float64, strict=False).alias(name))
        else:
            casts.append(pl.col(name).cast(pl.Utf8, strict=False).alias(name))
    frame = frame.with_columns(casts)

    for name in list(frame.columns):
        dtype = frame.schema[name]
        if dtype == pl.Utf8 and _is_time_name(name):
            text = pl.col(name)
            # "月份" is often YYYY-MM; append a day so it can become a real date.
            normalized = pl.when(text.str.contains(r"^\d{4}-\d{2}$")).then(text + "-01").otherwise(text)
            parsed = frame.select(
                pl.coalesce(
                    [
                        normalized.str.strptime(pl.Datetime, "%Y-%m-%d %H:%M:%S", strict=False),
                        normalized.str.strptime(pl.Datetime, "%Y-%m-%d", strict=False),
                        normalized.str.strptime(pl.Datetime, "%Y/%m/%d", strict=False),
                        normalized.str.strptime(pl.Datetime, "%d/%m/%Y", strict=False),
                        normalized.str.strptime(pl.Datetime, "%Y%m%d", strict=False),
                    ]
                ).alias(name)
            )[name]
            if parsed.null_count() < max(1, int(frame.height * 0.5)):
                frame = frame.with_columns(parsed)
    return frame


def _read_excel_preserving_id_text(path: Path) -> pl.DataFrame:
    header = pl.read_excel(path, engine="calamine", read_options={"n_rows": 0})
    sheet_name: str | None = None
    if isinstance(header, dict):
        sheet_name = next(iter(header))
        header = header[sheet_name]
    overrides = {
        str(name): pl.Utf8 for name in header.columns if _identifier_column(str(name))
    }
    options: dict[str, Any] = {"schema_overrides": overrides}
    if sheet_name is not None:
        options["sheet_name"] = sheet_name
    frame = pl.read_excel(path, engine="calamine", **options)
    if isinstance(frame, dict):
        frame = next(iter(frame.values()))
    return frame


def _raw_upload_frame(raw_path: Path, suffix: str, *, preserve_id_text: bool = False) -> pl.DataFrame:
    if suffix in {".xlsx", ".xls"}:
        if preserve_id_text:
            try:
                frame = _read_excel_preserving_id_text(raw_path)
            except Exception:  # noqa: BLE001 - fall back to standard read on unusual workbooks
                frame = pl.read_excel(raw_path, engine="calamine")
        else:
            frame = pl.read_excel(raw_path, engine="calamine")
        if isinstance(frame, dict):
            frame = next(iter(frame.values()))
    elif preserve_id_text:
        frame = _read_table_preserving_id_text(raw_path)
    else:
        frame = _read_table(raw_path)
    if frame.height > SETTINGS.max_upload_rows:
        frame = frame.head(SETTINGS.max_upload_rows)
    return frame


def parse_upload_frame(raw_path: Path, suffix: str) -> pl.DataFrame:
    """Read one source file with the same validation/coercion as single uploads."""
    return _coerce_frame(_raw_upload_frame(raw_path, suffix))


def parse_upload_frame_with_labels(
    raw_path: Path, suffix: str
) -> tuple[pl.DataFrame, dict[str, str]]:
    """Return normalized frame and normalized-name -> original friendly label."""
    raw = _raw_upload_frame(raw_path, suffix, preserve_id_text=True)
    raw_columns = [str(column) for column in raw.columns]
    frame = _coerce_frame(raw, preserve_integers=True)
    labels = (
        {normalized: original for normalized, original in zip(frame.columns, raw_columns)}
        if len(frame.columns) == len(raw_columns)
        else {}
    )
    return frame, labels


def _generic_meta(
    upload_id: str,
    filename: str,
    table: str,
    conn: duckdb.DuckDBPyConnection,
    row_count: int,
    *,
    time_field: str | None = None,
    labels: dict[str, str] | None = None,
) -> tuple[DatasetMeta, dict[str, MetricRef]]:
    profile = _column_profile(conn, table)
    profile_names = {column["name"] for column in profile}
    for column in profile:
        column["label"] = (labels or {}).get(column["name"], column["name"])
        column["synonyms"] = []
    numeric = [
        column
        for column in profile
        if column["distinct"] > 0 and str(column["type"]).lower() in {"double", "bigint", "integer", "float"}
    ]
    temporal = [column for column in profile if "date" in str(column["type"]).lower() or "time" in str(column["type"]).lower()]
    anchor = date.today()
    if time_field is None:
        time_field = temporal[0]["name"] if temporal else ""
    elif time_field not in profile_names:
        time_field = ""
    if time_field:
        try:
            value = conn.execute(f'SELECT max("{time_field}") FROM {table}').fetchone()[0]
            if isinstance(value, (date, datetime)):
                anchor = value.date() if isinstance(value, datetime) else value
        except Exception:  # noqa: BLE001
            pass

    metrics: dict[str, MetricRef] = {
        "rows": MetricRef(
            id="rows",
            name="行数",
            source=table,
            kind="simple",
            expr="COUNT(*)",
            format="integer",
            default_chart="kpi",
        )
    }
    for column in numeric[:6]:
        name = column["name"]
        label = column.get("label") or name
        column_format = "integer" if str(column["type"]).lower() in {"bigint", "integer", "int"} else "number"
        metrics[f"sum_{name}"] = MetricRef(
            id=f"sum_{name}",
            name=f"{label}合计",
            source=table,
            kind="simple",
            expr=f'SUM("{name}")',
            format=column_format,
            default_chart="bar",
            synonyms=list(dict.fromkeys(item for item in (name, f"{label}合计", label) if item)),
        )
        metrics[f"avg_{name}"] = MetricRef(
            id=f"avg_{name}",
            name=f"{label}均值",
            source=table,
            kind="simple",
            expr=f'AVG("{name}")',
            format=column_format,
            default_chart="bar",
            synonyms=list(dict.fromkeys(item for item in (f"{label}均值", f"{label}平均") if item)),
        )

    dimensions = [column for column in profile if 1 < column["distinct"] <= 200 and column["name"] != time_field]
    questions: list[dict[str, Any]] = []

    def display_name(column: dict[str, Any]) -> str:
        return column.get("label") or column["name"]

    if numeric and dimensions:
        dim, metric = dimensions[0], numeric[0]
        dim_label, metric_label = display_name(dim), display_name(metric)
        questions.append(
            {
                "text": f"各{dim_label}的{metric_label}对比",
                "spec": {
                    "intent": "breakdown",
                    "source": table,
                    "metrics": [f"sum_{metric['name']}"],
                    "dimensions": [dim["name"]],
                    "limit": 15,
                    "chart": "bar",
                },
            }
        )
        questions.append(
            {
                "text": f"{metric_label}最高的 10 个{dim_label}",
                "spec": {
                    "intent": "breakdown",
                    "source": table,
                    "metrics": [f"sum_{metric['name']}"],
                    "dimensions": [dim["name"]],
                    "limit": 10,
                    "sort": "metric_desc",
                    "chart": "bar",
                },
            }
        )
    if numeric:
        metric_label = display_name(numeric[0])
        questions.append(
            {
                "text": f"{metric_label}的整体合计与均值",
                "spec": {
                    "intent": "kpi",
                    "source": table,
                    "metrics": [f"sum_{numeric[0]['name']}", f"avg_{numeric[0]['name']}"],
                    "chart": "kpi",
                },
            }
        )

    meta = DatasetMeta(
        id=upload_id,
        name=filename,
        subtitle=f"上传文件 · {row_count:,} 行 × {len(profile)} 列",
        table=table,
        views={},
        rows=row_count,
        anchor=anchor,
        capabilities={
            "time_series": "transaction" if time_field else "none",
            "transaction_grain": bool(time_field),
            "customer_level": False,
            "returns": False,
            "category": bool(dimensions),
            "rfm": False,
            "upload": True,
        },
        time_field=time_field,
        time_label="时间字段" if time_field else "",
        grain="一行一条记录",
        columns=profile,
        traps=[
            "上传数据未做业务口径校验：指标是通用的行数/求和/均值，业务含义需自行确认",
            "列名已规范化为英文/下划线，原始列名请对照源文件",
        ],
        source_note=f"本地上传：{filename}",
        license="用户提供的数据，仅在本机会话内使用",
        ready=True,
        metrics=[metric.model_dump() for metric in metrics.values()],
        questions=questions,
    )
    return meta, metrics


def _suffix_for(raw_name: str) -> str:
    suffix = Path(raw_name or "upload.csv").suffix.lower() or ".csv"
    if suffix not in ALLOWED_SUFFIXES:
        raise UploadError("只支持 CSV / TSV / XLSX 文件")
    return suffix


def _prepare_upload(
    raw_name: str, upload_id: str | None = None
) -> tuple[str, Path, str, str]:
    original = Path(raw_name or "upload.csv")
    suffix = _suffix_for(original.name)
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    if upload_id is not None:
        if not is_upload_id(upload_id):
            raise UploadError("上传任务 ID 非法")
    else:
        upload_id = "up_" + uuid.uuid4().hex[:8]
    folder = UPLOAD_ROOT / upload_id
    folder.mkdir(parents=True, exist_ok=True)
    return upload_id, folder, original.name, suffix


def _finalize_upload(
    upload_id: str,
    folder: Path,
    filename: str,
    suffix: str,
    raw_path: Path,
    owner_id: str = "local",
) -> dict[str, Any]:
    if suffix in {".xlsx", ".xls"}:
        frame = pl.read_excel(raw_path, engine="calamine")
        if isinstance(frame, dict):
            frame = next(iter(frame.values()))
    else:
        frame = _read_table(raw_path)

    if frame.height > SETTINGS.max_upload_rows:
        frame = frame.head(SETTINGS.max_upload_rows)
    frame = _coerce_frame(frame)

    parquet = folder / "data.parquet"
    frame.write_parquet(parquet, compression="zstd")
    duck_path = folder / "session.duckdb"
    create_upload_database(duck_path, parquet, table="upload")

    loader = duckdb.connect(str(duck_path))
    try:
        row_count = loader.execute("SELECT count(*) FROM upload").fetchone()[0]
        meta, metrics = _generic_meta(upload_id, filename, "upload", loader, int(row_count))
    finally:
        loader.close()

    (folder / "meta.json").write_text(
        json.dumps(
            {
                "owner_id": owner_id,
                "meta": meta.model_dump(mode="json"),
                "metrics": [m.model_dump() for m in metrics.values()],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _archive_upload(upload_id, folder, owner_id)
    return {
        "upload_id": upload_id,
        "meta": meta,
        "metrics": metrics,
        "duck_path": duck_path,
        "rows": int(row_count),
    }


def save_upload(
    raw_name: str,
    payload: bytes,
    owner_id: str = "local",
    upload_id: str | None = None,
) -> dict[str, Any]:
    """Bytes entry point (tests / small programmatic uploads)."""
    if not payload:
        raise UploadError("文件为空")
    if len(payload) > SETTINGS.max_upload_mb * 1024 * 1024:
        raise UploadError(f"文件超过 {SETTINGS.max_upload_mb}MB 上限")
    suffix = _suffix_for(raw_name)
    _validate_content(payload, suffix)
    upload_id, folder, filename, suffix = _prepare_upload(raw_name, upload_id)
    try:
        raw_path = folder / f"raw{suffix}"
        raw_path.write_bytes(payload)
        return _finalize_upload(upload_id, folder, filename, suffix, raw_path, owner_id)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def save_upload_file(
    raw_name: str,
    source: Path,
    owner_id: str = "local",
    upload_id: str | None = None,
) -> dict[str, Any]:
    """Streamed entry point: the API has already written the body to a temp file."""
    size = source.stat().st_size
    if size == 0:
        raise UploadError("文件为空")
    if size > SETTINGS.max_upload_mb * 1024 * 1024:
        raise UploadError(f"文件超过 {SETTINGS.max_upload_mb}MB 上限")
    suffix = _suffix_for(raw_name)
    with source.open("rb") as handle:
        head = handle.read(8192)
    _validate_content(head, suffix)
    upload_id, folder, filename, suffix = _prepare_upload(raw_name, upload_id)
    try:
        raw_path = folder / f"raw{suffix}"
        shutil.move(str(source), raw_path)
        return _finalize_upload(upload_id, folder, filename, suffix, raw_path, owner_id)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _archive_upload(
    upload_id: str,
    folder: Path,
    owner_id: str,
    *,
    exclude_sources: bool = False,
    exclude_raw: bool = False,
) -> None:
    if not storage_enabled(SETTINGS):
        return
    key = f"uploads/{owner_id}/{upload_id}.zip"
    with tempfile.TemporaryDirectory(dir=SETTINGS.data_dir) as tmp:
        archive = Path(tmp) / f"{upload_id}.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in folder.rglob("*"):
                if not path.is_file():
                    continue
                relative = path.relative_to(folder)
                # Dataset-update uploads/staging are transient.  They must never
                # be included in the canonical dataset archive.
                if "_updates" in relative.parts:
                    continue
                # Multi-file projects keep raw sources as independent TOS
                # objects; avoid duplicating them in the project archive.
                if exclude_sources and path.name.startswith("source."):
                    continue
                if exclude_raw and path.name.startswith("raw."):
                    continue
                bundle.write(path, relative)
        get_storage().upload_file(archive, key, content_type="application/zip")


def remove_upload_dataset(owner_id: str, dataset_id: str) -> dict[str, int]:
    """Hard-delete an uploaded dataset: storage objects, local cache and DB rows.

    Callers are responsible for closing cached DuckDB handles and for refusing
    deletes while background jobs are still using the dataset.
    """
    from .store import STORE

    record = STORE.get_upload(dataset_id, owner_id)
    if record is None:
        raise UploadError("上传数据集不存在或已被清理")
    keys: set[str] = {f"uploads/{owner_id}/{dataset_id}.zip"}
    for row in STORE.execute(
        "SELECT object_key FROM upload_files WHERE upload_id = ? AND owner_id = ?",
        (dataset_id, owner_id),
    ):
        if row["object_key"]:
            keys.add(str(row["object_key"]))
    for row in STORE.execute(
        "SELECT object_key FROM dataset_update_files WHERE dataset_id = ? AND owner_id = ?",
        (dataset_id, owner_id),
    ):
        if row["object_key"]:
            keys.add(str(row["object_key"]))
    if record.get("object_key"):
        keys.add(str(record["object_key"]))
    if storage_enabled(SETTINGS):
        try:
            storage = get_storage()
            for key in sorted(keys):
                storage.delete(key)
        except Exception as exc:  # noqa: BLE001
            raise StorageError("对象存储清理失败") from exc
    shutil.rmtree(UPLOAD_ROOT / dataset_id, ignore_errors=True)
    counts = STORE.delete_upload_dataset(dataset_id, owner_id)
    if not counts:
        raise UploadError("上传数据集不存在或已被清理")
    return counts


def _restore_upload(upload_id: str, owner_id: str) -> Path | None:
    if not storage_enabled(SETTINGS):
        return None
    key = f"uploads/{owner_id}/{upload_id}.zip"
    storage = get_storage()
    if not storage.exists(key):
        return None
    folder = UPLOAD_ROOT / upload_id
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SETTINGS.data_dir) as tmp:
        archive = Path(tmp) / f"{upload_id}.zip"
        storage.download_file(key, archive)
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                destination = (folder / member.filename).resolve()
                if folder.resolve() not in destination.parents and destination != folder.resolve():
                    raise UploadError("上传归档包含非法路径")
            bundle.extractall(folder)
    return folder


def register_local_uploads(owner_id: str = "local", *, apply: bool = True) -> int:
    """Backfill the uploads index from legacy local folders; never used per request."""
    from .store import STORE

    added = 0
    for upload_id in local_upload_ids(owner_id):
        if STORE.get_upload(upload_id, owner_id) is not None:
            continue
        try:
            loaded = load_upload(upload_id, owner_id)
        except Exception:  # noqa: BLE001 - skip corrupt legacy folders
            continue
        if loaded is None:
            continue
        if apply:
            STORE.register_upload(
                upload_id,
                owner_id,
                loaded["meta"].name,
                "",
                status="ok",
                dataset_id=upload_id,
                kind="single",
            )
        added += 1
    return added


def local_upload_ids(owner_id: str = "local") -> list[str]:
    """Discover locally present uploads that predate the uploads table index."""
    if not UPLOAD_ROOT.exists():
        return []
    found: list[tuple[float, str]] = []
    for folder in UPLOAD_ROOT.iterdir():
        if not folder.is_dir() or not UPLOAD_ID_RE.fullmatch(folder.name):
            continue
        meta_path = folder / "meta.json"
        if not meta_path.exists():
            continue
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(payload.get("owner_id") or "local") != owner_id:
            continue
        found.append((meta_path.stat().st_mtime, folder.name))
    found.sort(reverse=True)
    return [upload_id for _, upload_id in found]


def local_upload_has_meta(upload_id: str, owner_id: str = "local") -> bool:
    """Cheap local check; never restores from object storage."""
    if not is_upload_id(upload_id):
        return False
    meta_path = UPLOAD_ROOT / upload_id / "meta.json"
    if not meta_path.exists():
        return False
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return str(payload.get("owner_id") or "local") == owner_id


def _legacy_split_label(label: str, tables: set[str]) -> tuple[str, str]:
    if " · " in label:
        prefix, rest = label.split(" · ", 1)
        if prefix in tables and rest:
            return rest, prefix
    return label, ""


def _unique_display(base: str, table: str, used: set[str]) -> str:
    candidate = base
    if candidate in used:
        candidate = f"{base}（{table}）"
        index = 2
        while candidate in used:
            candidate = f"{base}（{table}_{index}）"
            index += 1
    used.add(candidate)
    return candidate


def _normalize_legacy_project_labels(
    meta: DatasetMeta, metrics: dict[str, MetricRef], tables: set[str]
) -> None:
    """Old project meta stored labels as「表名 · 列名」; strip that prefix when loading."""
    used_columns: set[str] = set()
    for column in meta.columns:
        label = str(column.get("label") or "")
        bare, table = _legacy_split_label(label, tables)
        if table:
            label = _unique_display(bare, table, used_columns)
            column["label"] = label
        elif label:
            used_columns.add(label)
        synonyms: list[str] = []
        for item in column.get("synonyms") or []:
            stripped, _ = _legacy_split_label(str(item), tables)
            if stripped and stripped not in synonyms:
                synonyms.append(stripped)
        column["synonyms"] = synonyms

    used_metrics: set[str] = set()
    for metric in metrics.values():
        bare, table = _legacy_split_label(metric.name, tables)
        if not table:
            used_metrics.add(metric.name)
            continue
        metric.name = _unique_display(bare, table, used_metrics)
        synonyms: list[str] = []
        for item in [metric.name, bare, *metric.synonyms]:
            stripped, _ = _legacy_split_label(str(item), tables)
            if stripped and stripped not in synonyms:
                synonyms.append(stripped)
        metric.synonyms = synonyms
    meta.metrics = [metric.model_dump(mode="json") for metric in metrics.values()]


def load_upload(upload_id: str, owner_id: str = "local") -> dict[str, Any] | None:
    if not is_upload_id(upload_id):
        return None
    root = UPLOAD_ROOT.resolve()
    folder = (root / upload_id).resolve()
    if folder.parent != root:
        return None
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        _restore_upload(upload_id, owner_id)
    if not meta_path.exists():
        return None
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    stored_owner = str(payload.get("owner_id") or "local")
    if stored_owner != owner_id:
        return None
    meta = DatasetMeta(**payload["meta"])
    metrics = {entry["id"]: MetricRef(**entry) for entry in payload.get("metrics", [])}
    project = payload.get("project")
    if isinstance(project, dict):
        tables = {
            str(value)
            for value in [
                project.get("primary_table"),
                *[relation.get("right_table") for relation in project.get("relations") or []],
            ]
            if value
        }
        if tables:
            _normalize_legacy_project_labels(meta, metrics, tables)
    return {"upload_id": upload_id, "meta": meta, "metrics": metrics, "duck_path": folder / "session.duckdb"}
