"""DuckDB session handles.

Built-in datasets are opened read-only from a prepared template with external
file access disabled - no per-session copy of the 30 MB database. Uploaded CSVs
get their own small database file in the session directory, still opened through
the same locked-down query path.
"""

from __future__ import annotations

import threading
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from .config import SETTINGS
from .models import ResultSet


class ExportLimitError(RuntimeError):
    """The export query produced more rows than the configured safe cap."""


def jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    return str(value)


class DuckSession:
    """One DuckDB connection, one lock, one timeout timer."""

    def __init__(self, db_path: Path, read_only: bool = True) -> None:
        self.db_path = Path(db_path)
        self.read_only = read_only
        self._conn: duckdb.DuckDBPyConnection | None = None
        self._lock = threading.Lock()

    def open(self) -> None:
        if self._conn is not None:
            return
        config = {
            "enable_external_access": "false",
            "memory_limit": SETTINGS.duck_memory_limit,
            "threads": str(SETTINGS.duck_threads),
            "access_mode": "read_only" if self.read_only else "automatic",
        }
        self._conn = duckdb.connect(str(self.db_path), read_only=self.read_only, config=config)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def query(self, sql: str, max_rows: int | None = None) -> ResultSet:
        limit = max_rows or SETTINGS.max_result_rows
        started = datetime.now()
        with self._lock:
            if self._conn is None:
                self.open()
            assert self._conn is not None
            timer = threading.Timer(SETTINGS.sql_timeout_seconds, self._conn.interrupt)
            timer.daemon = True
            timer.start()
            try:
                cursor = self._conn.execute(sql)
                columns = [description[0] for description in cursor.description or []]
                rows = cursor.fetchmany(limit + 1)
            finally:
                timer.cancel()
        elapsed_ms = int((datetime.now() - started).total_seconds() * 1000)
        truncated = len(rows) > limit
        rows = rows[:limit]
        return ResultSet(
            columns=columns,
            rows=[[jsonable(value) for value in row] for row in rows],
            row_count=len(rows),
            truncated=truncated,
            elapsed_ms=elapsed_ms,
        )

    def export_batches(
        self,
        sql: str,
        max_rows: int,
        *,
        batch_size: int = 2000,
        timeout_seconds: float | None = None,
    ):
        """Yield ``(columns, rows)`` batches without materializing the full result.

        The first yield carries the column header and an empty row batch. The
        lock and timeout are held for the lifetime of the iterator.
        """
        limit = max(1, max_rows)
        with self._lock:
            if self._conn is None:
                self.open()
            assert self._conn is not None
            timer = threading.Timer(
                timeout_seconds or SETTINGS.export_timeout_seconds, self._conn.interrupt
            )
            timer.daemon = True
            timer.start()
            try:
                cursor = self._conn.execute(sql)
                columns = [description[0] for description in cursor.description or []]
                yield columns, []
                total = 0
                while True:
                    rows = cursor.fetchmany(batch_size)
                    if not rows:
                        break
                    total += len(rows)
                    if total > limit:
                        raise ExportLimitError(f"export exceeds {limit} rows")
                    yield [], rows
            finally:
                timer.cancel()

    def scalar(self, sql: str) -> Any:
        with self._lock:
            if self._conn is None:
                self.open()
            assert self._conn is not None
            return self._conn.execute(sql).fetchone()[0]


def create_project_database(
    target: Path,
    tables: dict[str, Path],
    view_sql: str | None = None,
) -> None:
    """Build a multi-table project DB with one writer connection.

    Each source is first converted to its own Parquet file; this function is the
    only place that writes tables (and optionally the final `upload` VIEW) into
    the project DB. It is deliberately not called concurrently for one project.
    """
    if target.exists():
        target.unlink()
    loader = duckdb.connect(str(target))
    try:
        loader.execute(f"SET memory_limit = '{SETTINGS.duck_memory_limit}'")
        for table, parquet in tables.items():
            quoted = '"' + table.replace('"', '""') + '"'
            loader.execute(
                f"CREATE TABLE {quoted} AS SELECT * FROM read_parquet(?)",
                [str(parquet)],
            )
        if view_sql:
            loader.execute(view_sql)
    finally:
        loader.close()


def create_upload_database(target: Path, parquet: Path, table: str = "upload") -> None:
    """Build a fresh session database from a normalized parquet file.

    The loader connection needs file access, so it runs first and is closed before
    the read-only, external-access-disabled query connection is opened.
    """
    if target.exists():
        target.unlink()
    loader = duckdb.connect(str(target))
    try:
        loader.execute(
            f'CREATE TABLE "{table}" AS SELECT * FROM read_parquet(?)',
            [str(parquet)],
        )
    finally:
        loader.close()
