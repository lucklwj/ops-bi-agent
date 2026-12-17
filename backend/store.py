"""SQLite persistence: sessions, turns, per-stage telemetry, dashboards, audit."""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .bootstrap import ensure_runtime
from .config import SETTINGS
from .startup import initialize_process

SCHEMA_VERSION = 14

TURN_STATUSES = ("running", "ok", "error", "empty", "interrupted", "needs_clarification")
UPDATE_MODES = ("overwrite", "append", "upsert")
REPORT_STATUSES = ("queued", "running", "ok", "error", "cancelled", "interrupted")
UPLOAD_STATUSES = ("pending", "processing", "ok", "error")
UPLOAD_FILE_STATUSES = ("pending", "processing", "ready", "error")
EXAMPLE_STATUSES = ("pending", "approved", "rejected")
PLANNER_NOTE_STATUSES = ("pending", "approved", "rejected")
PLANNER_NOTE_SPEC_ROLES = ("bad_example", "repaired_spec", "reference")
INSPECTION_STATUSES = ("pending", "running", "ok", "error")

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    owner_id TEXT DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    dataset_name TEXT,
    kind TEXT,
    last_spec TEXT,
    analysis_context TEXT,
    created_at TEXT,
    updated_at TEXT,
    pinned_at TEXT
);
CREATE TABLE IF NOT EXISTS turns (
    turn_id TEXT PRIMARY KEY,
    session_id TEXT,
    question TEXT,
    spec TEXT,
    sql TEXT,
    chart TEXT,
    insight TEXT,
    result TEXT,
    steps TEXT,
    status TEXT CHECK (status IN ('running','ok','error','empty','interrupted','needs_clarification')),
    clarification TEXT,
    error TEXT,
    repairs INTEGER DEFAULT 0,
    tokens_in INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    latency_ms INTEGER DEFAULT 0,
    mode TEXT,
    feedback TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS turn_stage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    turn_id TEXT,
    stage TEXT,
    label TEXT,
    attempt INTEGER DEFAULT 0,
    latency_ms INTEGER DEFAULT 0,
    tokens_in INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    model TEXT,
    outcome TEXT,
    error_code TEXT,
    ts TEXT
);
CREATE TABLE IF NOT EXISTS boards (
    card_id TEXT PRIMARY KEY,
    owner_id TEXT DEFAULT 'local',
    title TEXT,
    dataset_id TEXT,
    dataset_name TEXT,
    spec TEXT,
    sql TEXT,
    chart TEXT,
    insight TEXT,
    result TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,
    owner_id TEXT DEFAULT 'local',
    session_id TEXT,
    action TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    owner_id TEXT DEFAULT 'local',
    client_request_id TEXT,
    status TEXT CHECK (status IN ('queued','running','ok','error','cancelled','interrupted')),
    card_ids TEXT,
    title TEXT,
    subtitle TEXT,
    scenario TEXT,
    images_dir TEXT,
    result_path TEXT,
    error TEXT,
    model TEXT,
    tokens_in INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    latency_ms INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS uploads (
    upload_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    filename TEXT,
    object_key TEXT,
    status TEXT CHECK (status IN ('pending','processing','ok','error')),
    dataset_id TEXT,
    error TEXT,
    kind TEXT NOT NULL DEFAULT 'single',
    primary_table TEXT,
    relations_confirmed INTEGER NOT NULL DEFAULT 0,
    data_version INTEGER NOT NULL DEFAULT 1,
    last_update_id TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS upload_files (
    file_id TEXT PRIMARY KEY,
    upload_id TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT 'local',
    table_name TEXT NOT NULL,
    filename TEXT,
    object_key TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','processing','ready','error')),
    rows INTEGER DEFAULT 0,
    error TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(upload_id, table_name)
);
CREATE TABLE IF NOT EXISTS upload_relations (
    relation_id TEXT PRIMARY KEY,
    upload_id TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT 'local',
    left_table TEXT NOT NULL,
    left_column TEXT NOT NULL,
    right_table TEXT NOT NULL,
    right_column TEXT NOT NULL,
    join_type TEXT NOT NULL CHECK (join_type IN ('left','inner')),
    created_at TEXT,
    UNIQUE(upload_id, right_table)
);
CREATE TABLE IF NOT EXISTS dataset_updates (
    update_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','processing','ok','error')),
    error TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS dataset_update_files (
    file_id TEXT PRIMARY KEY,
    update_id TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    target_table TEXT NOT NULL,
    filename TEXT,
    object_key TEXT,
    mode TEXT NOT NULL CHECK (mode IN ('overwrite','append','upsert')),
    key_columns_json TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','processing','ready','error')),
    rows INTEGER DEFAULT 0,
    error TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(update_id, target_table)
);
CREATE TABLE IF NOT EXISTS dataset_terms (
    term_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    term TEXT NOT NULL,
    definition TEXT NOT NULL,
    metric_id TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(owner_id, dataset_id, term)
);
CREATE TABLE IF NOT EXISTS custom_metrics (
    metric_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    formula_json TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT 'number',
    default_chart TEXT NOT NULL DEFAULT 'bar',
    caveats_json TEXT,
    synonyms_json TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(owner_id, dataset_id, name)
);
CREATE TABLE IF NOT EXISTS fewshot_examples (
    example_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    question TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected')),
    note TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(owner_id, turn_id)
);
CREATE TABLE IF NOT EXISTS planner_notes (
    note_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    question TEXT NOT NULL,
    reason TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    spec_json TEXT,
    spec_role TEXT,
    failed_spec_json TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected')),
    note TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(owner_id, turn_id, reason)
);
CREATE TABLE IF NOT EXISTS dataset_inspections (
    owner_id TEXT NOT NULL DEFAULT 'local',
    dataset_id TEXT NOT NULL,
    fingerprint TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','running','ok','error')),
    findings_json TEXT,
    error TEXT,
    created_at TEXT,
    updated_at TEXT,
    PRIMARY KEY(owner_id, dataset_id)
);
CREATE TABLE IF NOT EXISTS report_image_drafts (
    draft_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    card_ids_json TEXT NOT NULL,
    created_at TEXT,
    expires_at TEXT,
    used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_uploads_catalog
    ON uploads(owner_id, status, updated_at DESC, upload_id DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path = SETTINGS.db_path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._pre_migration_backup()
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()
        self._prune_old_migration_backups()

    def _pre_migration_backup(self) -> None:
        """Keep one copy before each structural migration that needs it."""
        if not self.path.exists():
            return
        try:
            probe = sqlite3.connect(str(self.path))
            try:
                rows = probe.execute("SELECT MAX(version) FROM schema_version").fetchall()
            finally:
                probe.close()
            version = int(rows[0][0]) if rows and rows[0][0] is not None else 0
        except Exception:  # noqa: BLE001 - legacy/partial DBs are handled by normal migration
            return
        if version < SCHEMA_VERSION:
            backup = self.path.with_name(self.path.name + f".pre-v{SCHEMA_VERSION}.bak")
            if not backup.exists():
                shutil.copy2(self.path, backup)

    def _prune_old_migration_backups(self) -> None:
        """Keep only the current pre-migration backup next to the database."""
        current = self.path.name + f".pre-v{SCHEMA_VERSION}.bak"
        for candidate in self.path.parent.glob(self.path.name + ".pre-v*.bak"):
            if candidate.name == current:
                continue
            try:
                candidate.unlink()
            except OSError:
                pass

    def _migrate(self) -> None:
        """Additive migrations for databases created before schema_version existed."""
        session_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(sessions)")}
        for column in ("last_spec", "analysis_context", "updated_at", "pinned_at"):
            if column not in session_columns:
                self._conn.execute(f"ALTER TABLE sessions ADD COLUMN {column} TEXT")
        if "owner_id" not in session_columns:
            self._conn.execute("ALTER TABLE sessions ADD COLUMN owner_id TEXT DEFAULT 'local'")
        self._conn.execute("UPDATE sessions SET owner_id = 'local' WHERE owner_id IS NULL")
        board_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(boards)")}
        if "owner_id" not in board_columns:
            self._conn.execute("ALTER TABLE boards ADD COLUMN owner_id TEXT DEFAULT 'local'")
        self._conn.execute("UPDATE boards SET owner_id = 'local' WHERE owner_id IS NULL")
        report_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(reports)")}
        if "owner_id" not in report_columns:
            self._conn.execute("ALTER TABLE reports ADD COLUMN owner_id TEXT DEFAULT 'local'")
        self._conn.execute("UPDATE reports SET owner_id = 'local' WHERE owner_id IS NULL")
        audit_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(audit)")}
        if "owner_id" not in audit_columns:
            self._conn.execute("ALTER TABLE audit ADD COLUMN owner_id TEXT DEFAULT 'local'")
        self._conn.execute("UPDATE audit SET owner_id = 'local' WHERE owner_id IS NULL")
        upload_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(uploads)")}
        if "kind" not in upload_columns:
            self._conn.execute("ALTER TABLE uploads ADD COLUMN kind TEXT NOT NULL DEFAULT 'single'")
        if "primary_table" not in upload_columns:
            self._conn.execute("ALTER TABLE uploads ADD COLUMN primary_table TEXT")
        if "relations_confirmed" not in upload_columns:
            self._conn.execute(
                "ALTER TABLE uploads ADD COLUMN relations_confirmed INTEGER NOT NULL DEFAULT 0"
            )
        if "data_version" not in upload_columns:
            self._conn.execute(
                "ALTER TABLE uploads ADD COLUMN data_version INTEGER NOT NULL DEFAULT 1"
            )
        if "last_update_id" not in upload_columns:
            self._conn.execute("ALTER TABLE uploads ADD COLUMN last_update_id TEXT")
        note_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(planner_notes)")}
        if note_columns:
            if "spec_role" not in note_columns:
                self._conn.execute("ALTER TABLE planner_notes ADD COLUMN spec_role TEXT")
            if "failed_spec_json" not in note_columns:
                self._conn.execute("ALTER TABLE planner_notes ADD COLUMN failed_spec_json TEXT")
            self._conn.execute(
                "UPDATE planner_notes SET spec_role = CASE reason "
                "WHEN 'feedback_down' THEN 'bad_example' "
                "WHEN 'repaired' THEN 'repaired_spec' "
                "ELSE 'reference' END WHERE spec_role IS NULL"
            )
        turn_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(turns)")}
        if "steps" not in turn_columns:
            self._conn.execute("ALTER TABLE turns ADD COLUMN steps TEXT")
        if "clarification" not in turn_columns:
            self._conn.execute("ALTER TABLE turns ADD COLUMN clarification TEXT")
        # SQLite cannot widen a CHECK constraint in place. Rebuild only when the
        # old table still rejects the new clarification state.
        table_sql = self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'turns'"
        ).fetchone()
        if table_sql and "needs_clarification" not in (table_sql[0] or ""):
            self._conn.executescript(
                """
                CREATE TABLE turns_v8 (
                    turn_id TEXT PRIMARY KEY,
                    session_id TEXT,
                    question TEXT,
                    spec TEXT,
                    sql TEXT,
                    chart TEXT,
                    insight TEXT,
                    result TEXT,
                    steps TEXT,
                    clarification TEXT,
                    status TEXT CHECK (status IN ('running','ok','error','empty','interrupted','needs_clarification')),
                    error TEXT,
                    repairs INTEGER DEFAULT 0,
                    tokens_in INTEGER DEFAULT 0,
                    tokens_out INTEGER DEFAULT 0,
                    latency_ms INTEGER DEFAULT 0,
                    mode TEXT,
                    feedback TEXT,
                    created_at TEXT
                );
                INSERT INTO turns_v8 (
                    turn_id, session_id, question, spec, sql, chart, insight, result,
                    steps, clarification, status, error, repairs, tokens_in, tokens_out,
                    latency_ms, mode, feedback, created_at
                )
                SELECT turn_id, session_id, question, spec, sql, chart, insight, result,
                    steps, clarification, status, error, repairs, tokens_in, tokens_out,
                    latency_ms, mode, feedback, created_at FROM turns;
                DROP TABLE turns;
                ALTER TABLE turns_v8 RENAME TO turns;
                """
            )
        self._conn.execute("DROP INDEX IF EXISTS idx_reports_request_id")
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_reports_owner_request "
            "ON reports(owner_id, client_request_id) WHERE client_request_id IS NOT NULL"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_owner ON sessions(owner_id)")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_owner_pinned ON sessions(owner_id, pinned_at)"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_boards_owner ON boards(owner_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_reports_owner ON reports(owner_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_uploads_owner ON uploads(owner_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_upload_files_project ON upload_files(upload_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_upload_relations_project ON upload_relations(upload_id)")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_terms_owner_dataset ON dataset_terms(owner_id, dataset_id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_custom_metrics_owner_dataset ON custom_metrics(owner_id, dataset_id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_examples_owner_dataset_status ON fewshot_examples(owner_id, dataset_id, status)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_planner_notes_owner_dataset_status "
            "ON planner_notes(owner_id, dataset_id, status)"
        )
        self._conn.execute(
            "INSERT OR IGNORE INTO schema_version (version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, _now()),
        )

    # -- primitives ------------------------------------------------------
    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group several writes into one SQLite transaction.

        Nested uses join the outer transaction; the outer block commits only
        when it exits successfully.  File operations are handled separately by
        the dataset-update recovery journal.
        """
        with self._lock:
            outer = self._tx_depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE")
            self._tx_depth += 1
            try:
                yield
            except Exception:
                if outer:
                    self._conn.rollback()
                raise
            else:
                if outer:
                    self._conn.commit()
            finally:
                self._tx_depth -= 1

    def execute(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            cursor = self._conn.execute(sql, params)
            rows = cursor.fetchall()
            if self._tx_depth == 0:
                self._conn.commit()
            return rows

    def execute_rowcount(self, sql: str, params: tuple = ()) -> int:
        """Execute a mutation and return affected rows (for conditional transitions)."""
        with self._lock:
            cursor = self._conn.execute(sql, params)
            count = cursor.rowcount
            if self._tx_depth == 0:
                self._conn.commit()
            return count

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- sessions --------------------------------------------------------
    def add_session(self, dataset_id: str, dataset_name: str, kind: str, owner_id: str = "local") -> str:
        session_id = uuid.uuid4().hex[:12]
        now = _now()
        self.execute(
            "INSERT INTO sessions (session_id, owner_id, dataset_id, dataset_name, kind, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, owner_id, dataset_id, dataset_name, kind, now, now),
        )
        return session_id

    def get_session(self, session_id: str, owner_id: str = "local") -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM sessions WHERE session_id = ? AND owner_id = ?",
            (session_id, owner_id),
        )
        return dict(rows[0]) if rows else None

    def list_sessions(self, owner_id: str = "local", limit: int = 30) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT s.session_id, s.dataset_id, s.dataset_name, s.kind, s.created_at, s.pinned_at, "
            "COALESCE((SELECT t.question FROM turns t WHERE t.session_id = s.session_id "
            "ORDER BY t.rowid ASC LIMIT 1), s.dataset_name, s.dataset_id) AS title, "
            "(SELECT COUNT(*) FROM turns t WHERE t.session_id = s.session_id) AS turn_count, "
            "COALESCE((SELECT MAX(t.created_at) FROM turns t WHERE t.session_id = s.session_id), "
            "s.updated_at, s.created_at) AS last_activity_at "
            "FROM sessions s WHERE s.owner_id = ? "
            "AND EXISTS (SELECT 1 FROM turns t WHERE t.session_id = s.session_id) "
            "ORDER BY (s.pinned_at IS NULL) ASC, s.pinned_at DESC, last_activity_at DESC, "
            "s.session_id DESC LIMIT ?",
            (owner_id, max(1, limit)),
        )
        return [dict(row) for row in rows]

    def set_session_pinned(
        self, session_id: str, pinned: bool, owner_id: str = "local"
    ) -> dict[str, Any] | None:
        if self.get_session(session_id, owner_id) is None:
            return None
        if pinned:
            self.execute(
                "UPDATE sessions SET pinned_at = COALESCE(pinned_at, ?) "
                "WHERE session_id = ? AND owner_id = ?",
                (_now(), session_id, owner_id),
            )
        else:
            self.execute(
                "UPDATE sessions SET pinned_at = NULL WHERE session_id = ? AND owner_id = ?",
                (session_id, owner_id),
            )
        return self.get_session(session_id, owner_id)

    def session_has_running_turn(self, session_id: str, owner_id: str = "local") -> bool:
        rows = self.execute(
            "SELECT 1 AS found FROM turns t JOIN sessions s ON s.session_id = t.session_id "
            "WHERE t.session_id = ? AND s.owner_id = ? AND t.status = 'running' LIMIT 1",
            (session_id, owner_id),
        )
        return bool(rows)

    def delete_session(self, session_id: str, owner_id: str | None = None) -> bool:
        with self.transaction():
            rows = self.execute(
                "SELECT owner_id FROM sessions WHERE session_id = ?", (session_id,)
            )
            if not rows:
                return False
            resolved_owner = str(rows[0]["owner_id"] or "local")
            if owner_id is not None and resolved_owner != owner_id:
                return False
            turn_ids = [
                str(row["turn_id"])
                for row in self.execute(
                    "SELECT turn_id FROM turns WHERE session_id = ?", (session_id,)
                )
            ]
            if turn_ids:
                placeholders = ", ".join("?" for _ in turn_ids)
                self.execute(
                    f"DELETE FROM turn_stage WHERE turn_id IN ({placeholders})",
                    tuple(turn_ids),
                )
            self.execute(
                "DELETE FROM turn_stage WHERE session_id = ?", (session_id,)
            )
            self.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
            deleted = self.execute_rowcount(
                "DELETE FROM sessions WHERE session_id = ? AND owner_id = ?",
                (session_id, resolved_owner),
            )
            return deleted > 0

    def update_session_spec(self, session_id: str, spec_json: str) -> None:
        self.execute(
            "UPDATE sessions SET last_spec = ?, updated_at = ? WHERE session_id = ?",
            (spec_json, _now(), session_id),
        )

    def update_session_context(self, session_id: str, context_json: str) -> None:
        self.execute(
            "UPDATE sessions SET analysis_context = ?, updated_at = ? WHERE session_id = ?",
            (context_json, _now(), session_id),
        )

    # -- lifecycle -------------------------------------------------------
    def mark_stale_running(self) -> int:
        """Turns still running after a process restart can never finish."""
        rows = self.execute(
            "SELECT COUNT(*) AS n FROM turns WHERE status = 'running'"
        )
        count = int(rows[0]["n"]) if rows else 0
        if count:
            self.execute(
                "UPDATE turns SET status = 'interrupted', "
                "error = '服务重启导致分析中断' WHERE status = 'running'"
            )
        return count

    # -- turns -----------------------------------------------------------
    def save_turn(self, record: dict[str, Any]) -> None:
        payload = dict(record)
        status = payload.get("status")
        if status is not None and status not in TURN_STATUSES:
            raise ValueError(f"invalid turn status: {status!r}")
        for key in ("spec", "chart", "insight", "result", "steps", "clarification"):
            if payload.get(key) is not None and not isinstance(payload[key], str):
                payload[key] = json.dumps(payload[key], ensure_ascii=False, default=str)
        payload.setdefault("turn_id", uuid.uuid4().hex[:12])
        payload.setdefault("created_at", _now())
        columns = [
            "turn_id",
            "session_id",
            "question",
            "spec",
            "sql",
            "chart",
            "insight",
            "result",
            "steps",
            "clarification",
            "status",
            "error",
            "repairs",
            "tokens_in",
            "tokens_out",
            "latency_ms",
            "mode",
            "feedback",
            "created_at",
        ]
        values = [payload.get(column) for column in columns]
        self.execute(
            f"INSERT OR REPLACE INTO turns ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            tuple(values),
        )

    def update_turn(self, turn_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "status" in fields and fields["status"] not in TURN_STATUSES:
            raise ValueError(f"invalid turn status: {fields['status']!r}")
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self.execute(f"UPDATE turns SET {assignments} WHERE turn_id = ?", (*fields.values(), turn_id))

    def get_turn(self, turn_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        if owner_id is None:
            rows = self.execute("SELECT * FROM turns WHERE turn_id = ?", (turn_id,))
        else:
            rows = self.execute(
                "SELECT t.* FROM turns t JOIN sessions s ON s.session_id = t.session_id "
                "WHERE t.turn_id = ? AND s.owner_id = ?",
                (turn_id, owner_id),
            )
        if not rows:
            return None
        record = dict(rows[0])
        for key in ("spec", "chart", "insight", "result", "steps", "clarification"):
            if record.get(key):
                try:
                    record[key] = json.loads(record[key])
                except json.JSONDecodeError:
                    pass
        return record

    def list_turns(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT turn_id, question, status, error, repairs, latency_ms, mode, created_at, "
            "CASE WHEN chart IS NOT NULL THEN 1 ELSE 0 END AS has_chart "
            "FROM turns WHERE session_id = ? ORDER BY rowid DESC LIMIT ?",
            (session_id, limit),
        )
        return [dict(row) for row in rows]

    # -- telemetry -------------------------------------------------------
    def record_stage(self, **fields: Any) -> None:
        fields.setdefault("ts", _now())
        fields.setdefault("attempt", 0)
        columns = [
            "session_id",
            "turn_id",
            "stage",
            "label",
            "attempt",
            "latency_ms",
            "tokens_in",
            "tokens_out",
            "model",
            "outcome",
            "error_code",
            "ts",
        ]
        self.execute(
            f"INSERT INTO turn_stage ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            tuple(fields.get(column) for column in columns),
        )

    def audit(
        self,
        session_id: str,
        action: str,
        detail: str,
        owner_id: str | None = None,
    ) -> None:
        resolved = owner_id
        if resolved is None and session_id:
            rows = self.execute(
                "SELECT owner_id FROM sessions WHERE session_id = ?", (session_id,)
            )
            if rows and rows[0]["owner_id"]:
                resolved = str(rows[0]["owner_id"])
        self.execute(
            "INSERT INTO audit (ts, owner_id, session_id, action, detail) VALUES (?, ?, ?, ?, ?)",
            (_now(), resolved or "local", session_id, action, detail[:2000]),
        )

    # -- boards ----------------------------------------------------------
    def add_card(self, payload: dict[str, Any], owner_id: str = "local") -> str:
        card_id = uuid.uuid4().hex[:10]
        columns = [
            "card_id",
            "owner_id",
            "title",
            "dataset_id",
            "dataset_name",
            "spec",
            "sql",
            "chart",
            "insight",
            "result",
            "created_at",
        ]
        row = {
            "card_id": card_id,
            "owner_id": owner_id,
            "title": payload.get("title") or "未命名图表",
            "dataset_id": payload.get("dataset_id"),
            "dataset_name": payload.get("dataset_name"),
            "spec": json.dumps(payload.get("spec"), ensure_ascii=False),
            "sql": payload.get("sql"),
            "chart": json.dumps(payload.get("chart"), ensure_ascii=False),
            "insight": json.dumps(payload.get("insight"), ensure_ascii=False),
            "result": json.dumps(payload.get("result"), ensure_ascii=False),
            "created_at": _now(),
        }
        self.execute(
            f"INSERT INTO boards ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            tuple(row[column] for column in columns),
        )
        return card_id

    def update_card(self, card_id: str, **fields: Any) -> None:
        """Persist a refreshed snapshot so reload/export see the same result."""
        allowed = {"title", "spec", "sql", "chart", "insight", "result"}
        json_fields = {"spec", "chart", "insight", "result"}
        encoded: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in json_fields:
                # None is stored as JSON null so a refresh can drop a stale insight.
                encoded[key] = json.dumps(value, ensure_ascii=False)
            elif value is not None:
                encoded[key] = value
        if not encoded:
            return
        assignments = ", ".join(f"{key} = ?" for key in encoded)
        self.execute(
            f"UPDATE boards SET {assignments} WHERE card_id = ?",
            (*encoded.values(), card_id),
        )

    def list_cards(self, owner_id: str = "local") -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM boards WHERE owner_id = ? ORDER BY created_at DESC", (owner_id,)
        )
        return [self._decode_card(dict(row)) for row in rows]

    def get_card(self, card_id: str, owner_id: str = "local") -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM boards WHERE card_id = ? AND owner_id = ?", (card_id, owner_id)
        )
        return self._decode_card(dict(rows[0])) if rows else None

    # -- reports ---------------------------------------------------------
    def create_report_image_draft(
        self,
        draft_id: str,
        owner_id: str,
        card_ids: list[str],
        expires_at: str,
    ) -> None:
        self.execute(
            "INSERT INTO report_image_drafts "
            "(draft_id, owner_id, card_ids_json, created_at, expires_at, used_at) "
            "VALUES (?, ?, ?, ?, ?, NULL)",
            (
                draft_id,
                owner_id,
                json.dumps(card_ids, ensure_ascii=False),
                _now(),
                expires_at,
            ),
        )

    def get_report_image_draft(
        self, draft_id: str, owner_id: str
    ) -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM report_image_drafts "
            "WHERE draft_id = ? AND owner_id = ? AND used_at IS NULL",
            (draft_id, owner_id),
        )
        if not rows:
            return None
        record = dict(rows[0])
        try:
            record["card_ids"] = json.loads(record.get("card_ids_json") or "[]")
        except json.JSONDecodeError:
            record["card_ids"] = []
        return record

    def mark_report_image_draft_used(self, draft_id: str, owner_id: str) -> bool:
        return (
            self.execute_rowcount(
                "UPDATE report_image_drafts SET used_at = ? "
                "WHERE draft_id = ? AND owner_id = ? AND used_at IS NULL",
                (_now(), draft_id, owner_id),
            )
            == 1
        )

    def list_expired_report_image_drafts(self, now: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM report_image_drafts "
            "WHERE used_at IS NULL AND expires_at <= ? ORDER BY expires_at LIMIT ?",
            (now, max(1, limit)),
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            record = dict(row)
            try:
                record["card_ids"] = json.loads(record.get("card_ids_json") or "[]")
            except json.JSONDecodeError:
                record["card_ids"] = []
            out.append(record)
        return out

    def delete_report_image_draft(self, draft_id: str) -> bool:
        return (
            self.execute_rowcount(
                "DELETE FROM report_image_drafts WHERE draft_id = ? AND used_at IS NULL",
                (draft_id,),
            )
            == 1
        )

    def create_report(self, record: dict[str, Any]) -> str:
        payload = dict(record)
        status = payload.get("status", "queued")
        if status not in REPORT_STATUSES:
            raise ValueError(f"invalid report status: {status!r}")
        payload.setdefault("report_id", uuid.uuid4().hex[:12])
        payload.setdefault("status", "queued")
        payload.setdefault("created_at", _now())
        payload.setdefault("updated_at", payload["created_at"])
        if not isinstance(payload.get("card_ids"), str):
            payload["card_ids"] = json.dumps(payload.get("card_ids") or [], ensure_ascii=False)
        columns = [
            "report_id",
            "owner_id",
            "client_request_id",
            "status",
            "card_ids",
            "title",
            "subtitle",
            "scenario",
            "images_dir",
            "result_path",
            "error",
            "model",
            "tokens_in",
            "tokens_out",
            "latency_ms",
            "created_at",
            "updated_at",
        ]
        values = [payload.get(column, "local" if column == "owner_id" else None) for column in columns]
        self.execute(
            f"INSERT INTO reports ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            tuple(values),
        )
        return str(payload["report_id"])

    def get_report(self, report_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        if owner_id is None:
            rows = self.execute("SELECT * FROM reports WHERE report_id = ?", (report_id,))
        else:
            rows = self.execute(
                "SELECT * FROM reports WHERE report_id = ? AND owner_id = ?",
                (report_id, owner_id),
            )
        if not rows:
            return None
        record = dict(rows[0])
        if record.get("card_ids"):
            try:
                record["card_ids"] = json.loads(record["card_ids"])
            except json.JSONDecodeError:
                pass
        return record

    def get_report_by_request_id(
        self, client_request_id: str, owner_id: str | None = None
    ) -> dict[str, Any] | None:
        if owner_id is None:
            rows = self.execute(
                "SELECT * FROM reports WHERE client_request_id = ?", (client_request_id,)
            )
        else:
            rows = self.execute(
                "SELECT * FROM reports WHERE client_request_id = ? AND owner_id = ?",
                (client_request_id, owner_id),
            )
        if not rows:
            return None
        record = dict(rows[0])
        if record.get("card_ids"):
            try:
                record["card_ids"] = json.loads(record["card_ids"])
            except json.JSONDecodeError:
                pass
        return record

    def update_report(self, report_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "status" in fields and fields["status"] not in REPORT_STATUSES:
            raise ValueError(f"invalid report status: {fields['status']!r}")
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self.execute(
            f"UPDATE reports SET {assignments} WHERE report_id = ?",
            (*fields.values(), report_id),
        )

    def start_report(self, report_id: str) -> bool:
        return self.execute_rowcount(
            "UPDATE reports SET status = 'running', error = NULL, updated_at = ? "
            "WHERE report_id = ? AND status = 'queued'",
            (_now(), report_id),
        ) > 0

    def complete_report(self, report_id: str, **fields: Any) -> bool:
        """Publish a finished report only if it is still running (cancel wins)."""
        fields.pop("status", None)
        fields.pop("updated_at", None)
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        return self.execute_rowcount(
            f"UPDATE reports SET status = 'ok', {assignments} "
            "WHERE report_id = ? AND status = 'running'",
            (*fields.values(), report_id),
        ) > 0

    def fail_report(self, report_id: str, error: str, latency_ms: int | None = None) -> bool:
        return self.execute_rowcount(
            "UPDATE reports SET status = 'error', error = ?, latency_ms = COALESCE(?, latency_ms), "
            "updated_at = ? WHERE report_id = ? AND status = 'running'",
            (error, latency_ms, _now(), report_id),
        ) > 0

    def cancel_report(self, report_id: str) -> bool:
        return self.execute_rowcount(
            "UPDATE reports SET status = 'cancelled', error = ?, updated_at = ? "
            "WHERE report_id = ? AND status IN ('queued','running')",
            ("用户已取消报告生成", _now(), report_id),
        ) > 0

    def expire_report(self, report_id: str) -> bool:
        return self.execute_rowcount(
            "UPDATE reports SET status = 'error', error = ?, updated_at = ? "
            "WHERE report_id = ? AND status = 'ok'",
            ("报告文件已过期，请重新生成", _now(), report_id),
        ) > 0

    def interrupt_stale_reports(self) -> int:
        rows = self.execute(
            "SELECT count(*) AS n FROM reports WHERE status IN ('queued','running')"
        )
        count = int(rows[0]["n"]) if rows else 0
        if count:
            self.execute(
                "UPDATE reports SET status = 'interrupted', "
                "error = '服务重启导致报告生成中断', updated_at = ? "
                "WHERE status IN ('queued','running')",
                (_now(),),
            )
        return count

    def interrupt_stale_uploads(self) -> int:
        rows = self.execute(
            "SELECT count(*) AS n FROM uploads WHERE status IN ('pending','processing')"
        )
        count = int(rows[0]["n"]) if rows else 0
        if count:
            self.execute(
                "UPDATE uploads SET status = 'error', "
                "error = '服务重启导致上传中断，请重新上传', updated_at = ? "
                "WHERE status IN ('pending','processing')",
                (_now(),),
            )
        self.execute(
            "UPDATE upload_files SET status = 'error', error = '服务重启导致文件解析中断', "
            "updated_at = ? WHERE status = 'processing'",
            (_now(),),
        )
        self.execute(
            "UPDATE dataset_updates SET status = 'error', error = '服务重启导致数据更新中断', "
            "updated_at = ? WHERE status IN ('pending','processing')",
            (_now(),),
        )
        self.execute(
            "UPDATE dataset_update_files SET status = 'error', error = '服务重启导致数据更新中断', "
            "updated_at = ? WHERE status IN ('pending','processing')",
            (_now(),),
        )
        return count

    def delete_report(self, report_id: str) -> None:
        self.execute("DELETE FROM reports WHERE report_id = ?", (report_id,))

    def delete_card(self, card_id: str, owner_id: str = "local") -> None:
        self.execute(
            "DELETE FROM boards WHERE card_id = ? AND owner_id = ?", (card_id, owner_id)
        )

    # -- uploads ---------------------------------------------------------
    def register_upload(
        self,
        upload_id: str,
        owner_id: str,
        filename: str,
        object_key: str,
        *,
        status: str = "pending",
        dataset_id: str | None = None,
        error: str | None = None,
        kind: str = "single",
    ) -> None:
        if status not in UPLOAD_STATUSES:
            raise ValueError(f"invalid upload status: {status!r}")
        now = _now()
        self.execute(
            "INSERT OR REPLACE INTO uploads "
            "(upload_id, owner_id, filename, object_key, status, dataset_id, error, kind, "
            "primary_table, relations_confirmed, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                upload_id,
                owner_id,
                filename,
                object_key,
                status,
                dataset_id,
                error,
                kind,
                None,
                0,
                now,
                now,
            ),
        )

    def update_upload(self, upload_id: str, **fields: Any) -> None:
        if "status" in fields and fields["status"] not in UPLOAD_STATUSES:
            raise ValueError(f"invalid upload status: {fields['status']!r}")
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self.execute(
            f"UPDATE uploads SET {assignments} WHERE upload_id = ?",
            (*fields.values(), upload_id),
        )

    def list_uploads(self, owner_id: str, *, status: str = "ok") -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM uploads WHERE owner_id = ? AND status = ? "
            "ORDER BY updated_at DESC, upload_id DESC",
            (owner_id, status),
        )
        return [dict(row) for row in rows]

    @staticmethod
    def _upload_catalog_where(owner_id: str, status: str) -> tuple[str, tuple[Any, ...]]:
        return (
            "owner_id = ? AND status = ? "
            "AND (COALESCE(kind, 'single') != 'project' OR relations_confirmed = 1)",
            (owner_id, status),
        )

    def list_uploads_page(
        self, owner_id: str, *, limit: int = 24, offset: int = 0, status: str = "ok"
    ) -> list[dict[str, Any]]:
        where, params = self._upload_catalog_where(owner_id, status)
        rows = self.execute(
            f"SELECT * FROM uploads WHERE {where} "
            "ORDER BY updated_at DESC, upload_id DESC LIMIT ? OFFSET ?",
            (*params, max(1, limit), max(0, offset)),
        )
        return [dict(row) for row in rows]

    def count_uploads(self, owner_id: str, *, status: str = "ok") -> int:
        where, params = self._upload_catalog_where(owner_id, status)
        rows = self.execute(f"SELECT COUNT(*) AS n FROM uploads WHERE {where}", params)
        return int(rows[0]["n"]) if rows else 0

    def get_upload(self, upload_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        if owner_id is None:
            rows = self.execute("SELECT * FROM uploads WHERE upload_id = ?", (upload_id,))
        else:
            rows = self.execute(
                "SELECT * FROM uploads WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
        return dict(rows[0]) if rows else None

    # -- multi-file upload projects --------------------------------------
    def register_upload_file(
        self,
        upload_id: str,
        owner_id: str,
        file_id: str,
        table_name: str,
        filename: str,
        object_key: str | None,
        status: str = "pending",
    ) -> None:
        if status not in UPLOAD_FILE_STATUSES:
            raise ValueError(f"invalid upload file status: {status!r}")
        now = _now()
        self.execute(
            "INSERT INTO upload_files "
            "(file_id, upload_id, owner_id, table_name, filename, object_key, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (file_id, upload_id, owner_id, table_name, filename, object_key, status, now, now),
        )

    def update_upload_file(self, file_id: str, **fields: Any) -> None:
        if "status" in fields and fields["status"] not in UPLOAD_FILE_STATUSES:
            raise ValueError(f"invalid upload file status: {fields['status']!r}")
        if not fields:
            return
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self.execute(
            f"UPDATE upload_files SET {assignments} WHERE file_id = ?",
            (*fields.values(), file_id),
        )

    def get_upload_file(
        self, upload_id: str, file_id: str, owner_id: str
    ) -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM upload_files WHERE upload_id = ? AND file_id = ? AND owner_id = ?",
            (upload_id, file_id, owner_id),
        )
        return dict(rows[0]) if rows else None

    def list_upload_files(self, upload_id: str, owner_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM upload_files WHERE upload_id = ? AND owner_id = ? ORDER BY rowid",
            (upload_id, owner_id),
        )
        return [dict(row) for row in rows]

    def list_unconfirmed_projects(self, owner_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM uploads WHERE owner_id = ? AND kind = 'project' "
            "AND relations_confirmed = 0 AND status IN ('ok','error') "
            "ORDER BY created_at DESC",
            (owner_id,),
        )
        return [dict(row) for row in rows]

    def delete_upload_project(self, upload_id: str, owner_id: str) -> bool:
        project = self.get_upload(upload_id, owner_id)
        if project is None or project.get("kind") != "project":
            return False
        with self.transaction():
            self.execute(
                "DELETE FROM upload_relations WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
            self.execute(
                "DELETE FROM upload_files WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
            return bool(
                self.execute_rowcount(
                    "DELETE FROM uploads WHERE upload_id = ? AND owner_id = ? AND kind = 'project'",
                    (upload_id, owner_id),
                )
            )

    def delete_upload_dataset(self, upload_id: str, owner_id: str) -> dict[str, int]:
        """Hard-delete an uploaded dataset together with everything scoped to it.

        Returns removed row counts, or an empty dict when the dataset does not exist.
        """
        upload = self.get_upload(upload_id, owner_id)
        if upload is None:
            return {}
        counts: dict[str, int] = {}
        with self.transaction():
            session_ids = [
                str(row["session_id"])
                for row in self.execute(
                    "SELECT session_id FROM sessions WHERE owner_id = ? AND dataset_id = ?",
                    (owner_id, upload_id),
                )
            ]
            if session_ids:
                placeholders = ", ".join("?" for _ in session_ids)
                turn_ids = [
                    str(row["turn_id"])
                    for row in self.execute(
                        f"SELECT turn_id FROM turns WHERE session_id IN ({placeholders})",
                        tuple(session_ids),
                    )
                ]
                if turn_ids:
                    turn_marks = ", ".join("?" for _ in turn_ids)
                    self.execute(
                        f"DELETE FROM turn_stage WHERE turn_id IN ({turn_marks})",
                        tuple(turn_ids),
                    )
                self.execute(
                    f"DELETE FROM turn_stage WHERE session_id IN ({placeholders})",
                    tuple(session_ids),
                )
                self.execute(
                    f"DELETE FROM turns WHERE session_id IN ({placeholders})",
                    tuple(session_ids),
                )
                self.execute(
                    f"DELETE FROM sessions WHERE session_id IN ({placeholders})",
                    tuple(session_ids),
                )
            counts["sessions"] = len(session_ids)
            counts["cards"] = self.execute_rowcount(
                "DELETE FROM boards WHERE owner_id = ? AND dataset_id = ?",
                (owner_id, upload_id),
            )
            for table in (
                "dataset_terms",
                "custom_metrics",
                "fewshot_examples",
                "planner_notes",
                "dataset_inspections",
                "dataset_update_files",
                "dataset_updates",
            ):
                self.execute(
                    f"DELETE FROM {table} WHERE owner_id = ? AND dataset_id = ?",
                    (owner_id, upload_id),
                )
            self.execute(
                "DELETE FROM upload_relations WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
            self.execute(
                "DELETE FROM upload_files WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
            counts["uploads"] = self.execute_rowcount(
                "DELETE FROM uploads WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
        return counts if counts["uploads"] else {}

    def clear_upload_relations(self, upload_id: str, owner_id: str | None = None) -> None:
        if owner_id is None:
            self.execute("DELETE FROM upload_relations WHERE upload_id = ?", (upload_id,))
        else:
            self.execute(
                "DELETE FROM upload_relations WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )

    def replace_upload_relations(
        self, upload_id: str, owner_id: str, relations: list[dict[str, Any]]
    ) -> None:
        self.clear_upload_relations(upload_id, owner_id)
        now = _now()
        for item in relations:
            self.execute(
                "INSERT INTO upload_relations "
                "(relation_id, upload_id, owner_id, left_table, left_column, right_table, right_column, "
                "join_type, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "rel_" + uuid.uuid4().hex[:10],
                    upload_id,
                    owner_id,
                    item["left_table"],
                    item["left_column"],
                    item["right_table"],
                    item["right_column"],
                    item["join_type"],
                    now,
                ),
            )

    def list_upload_relations(self, upload_id: str, owner_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM upload_relations WHERE upload_id = ? AND owner_id = ? ORDER BY rowid",
            (upload_id, owner_id),
        )
        return [dict(row) for row in rows]

    def clear_project_session_contexts(self, owner_id: str, dataset_id: str) -> int:
        """Historical turns stay, but follow-up specs/anchors must not outlive a view rebuild."""
        return self.execute_rowcount(
            "UPDATE sessions SET last_spec = NULL, analysis_context = NULL, updated_at = ? "
            "WHERE owner_id = ? AND dataset_id = ?",
            (_now(), owner_id, dataset_id),
        )

    # -- dataset updates (same dataset_id, new data) ---------------------
    def register_dataset_update(
        self,
        update_id: str,
        owner_id: str,
        dataset_id: str,
        *,
        status: str = "pending",
        error: str | None = None,
    ) -> None:
        if status not in UPLOAD_STATUSES:
            raise ValueError(f"invalid update status: {status!r}")
        now = _now()
        self.execute(
            "INSERT OR REPLACE INTO dataset_updates "
            "(update_id, owner_id, dataset_id, status, error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (update_id, owner_id, dataset_id, status, error, now, now),
        )

    def update_dataset_update(self, update_id: str, **fields: Any) -> None:
        if "status" in fields and fields["status"] not in UPLOAD_STATUSES:
            raise ValueError(f"invalid update status: {fields['status']!r}")
        if not fields:
            return
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self.execute(
            f"UPDATE dataset_updates SET {assignments} WHERE update_id = ?",
            (*fields.values(), update_id),
        )

    def get_dataset_update(
        self, update_id: str, owner_id: str, dataset_id: str | None = None
    ) -> dict[str, Any] | None:
        sql = "SELECT * FROM dataset_updates WHERE update_id = ? AND owner_id = ?"
        params: list[Any] = [update_id, owner_id]
        if dataset_id:
            sql += " AND dataset_id = ?"
            params.append(dataset_id)
        rows = self.execute(sql, tuple(params))
        return dict(rows[0]) if rows else None

    def list_incomplete_dataset_updates(self) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM dataset_updates WHERE status = 'processing' ORDER BY created_at"
        )
        return [dict(row) for row in rows]

    def list_dataset_updates(
        self, owner_id: str, dataset_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM dataset_updates WHERE owner_id = ? AND dataset_id = ? "
            "ORDER BY rowid DESC LIMIT ?",
            (owner_id, dataset_id, limit),
        )
        return [dict(row) for row in rows]

    def register_dataset_update_file(
        self,
        update_id: str,
        owner_id: str,
        dataset_id: str,
        file_id: str,
        target_table: str,
        filename: str,
        object_key: str,
        *,
        mode: str = "overwrite",
        key_columns: list[str] | None = None,
        status: str = "pending",
    ) -> None:
        if mode not in UPDATE_MODES:
            raise ValueError(f"invalid update mode: {mode!r}")
        if status not in UPLOAD_FILE_STATUSES:
            raise ValueError(f"invalid update file status: {status!r}")
        now = _now()
        self.execute(
            "INSERT INTO dataset_update_files "
            "(file_id, update_id, owner_id, dataset_id, target_table, filename, object_key, "
            "mode, key_columns_json, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                file_id,
                update_id,
                owner_id,
                dataset_id,
                target_table,
                filename,
                object_key,
                mode,
                json.dumps(key_columns or [], ensure_ascii=False),
                status,
                now,
                now,
            ),
        )

    def update_dataset_update_file(self, file_id: str, **fields: Any) -> None:
        if "status" in fields and fields["status"] not in UPLOAD_FILE_STATUSES:
            raise ValueError(f"invalid update file status: {fields['status']!r}")
        if not fields:
            return
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self.execute(
            f"UPDATE dataset_update_files SET {assignments} WHERE file_id = ?",
            (*fields.values(), file_id),
        )

    def get_dataset_update_file(
        self, update_id: str, file_id: str, owner_id: str
    ) -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM dataset_update_files WHERE update_id = ? AND file_id = ? AND owner_id = ?",
            (update_id, file_id, owner_id),
        )
        return dict(rows[0]) if rows else None

    def list_dataset_update_files(self, update_id: str, owner_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM dataset_update_files WHERE update_id = ? AND owner_id = ? ORDER BY rowid",
            (update_id, owner_id),
        )
        return [dict(row) for row in rows]

    def transition_upload(
        self,
        upload_id: str,
        owner_id: str,
        expected_status: str,
        new_status: str,
        **fields: Any,
    ) -> bool:
        """Compare-and-set an upload's status; returns False on a lost race."""
        if new_status not in UPLOAD_STATUSES:
            raise ValueError(f"invalid upload status: {new_status!r}")
        fields["status"] = new_status
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        return (
            self.execute_rowcount(
                f"UPDATE uploads SET {assignments} "
                "WHERE upload_id = ? AND owner_id = ? AND status = ?",
                (*fields.values(), upload_id, owner_id, expected_status),
            )
            == 1
        )

    def transition_dataset_update(
        self,
        update_id: str,
        owner_id: str,
        expected_status: str,
        new_status: str,
        **fields: Any,
    ) -> bool:
        """Compare-and-set a dataset-update status; returns False on a lost race."""
        if new_status not in UPLOAD_STATUSES:
            raise ValueError(f"invalid update status: {new_status!r}")
        fields["status"] = new_status
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        return (
            self.execute_rowcount(
                f"UPDATE dataset_updates SET {assignments} "
                "WHERE update_id = ? AND owner_id = ? AND status = ?",
                (*fields.values(), update_id, owner_id, expected_status),
            )
            == 1
        )

    def increment_data_version(self, upload_id: str, owner_id: str, update_id: str) -> int:
        with self.transaction():
            rows = self.execute(
                "UPDATE uploads SET data_version = COALESCE(data_version, 1) + 1, "
                "last_update_id = ?, updated_at = ? "
                "WHERE upload_id = ? AND owner_id = ? RETURNING data_version",
                (update_id, _now(), upload_id, owner_id),
            )
        if not rows:
            raise ValueError("dataset not found")
        return int(rows[0]["data_version"])

    def clear_analysis_contexts_for_dataset(self, owner_id: str, dataset_id: str) -> int:
        """Clear both the cached spec and follow-up context after a data change."""
        return self.execute_rowcount(
            "UPDATE sessions SET last_spec = NULL, analysis_context = NULL, updated_at = ? "
            "WHERE owner_id = ? AND dataset_id = ?",
            (_now(), owner_id, dataset_id),
        )

    def has_running_turn_for_dataset(self, owner_id: str, dataset_id: str) -> bool:
        rows = self.execute(
            "SELECT COUNT(*) AS n FROM turns t JOIN sessions s ON s.session_id = t.session_id "
            "WHERE s.owner_id = ? AND s.dataset_id = ? AND t.status = 'running'",
            (owner_id, dataset_id),
        )
        return bool(rows and int(rows[0]["n"]) > 0)

    # -- owner-defined semantics ----------------------------------------
    def add_term(
        self, owner_id: str, dataset_id: str, term: str, definition: str, metric_id: str | None
    ) -> dict[str, Any]:
        now = _now()
        existing = self.execute(
            "SELECT term_id FROM dataset_terms WHERE owner_id = ? AND dataset_id = ? AND term = ?",
            (owner_id, dataset_id, term),
        )
        if existing:
            term_id = existing[0]["term_id"]
            self.execute(
                "UPDATE dataset_terms SET definition = ?, metric_id = ?, updated_at = ? "
                "WHERE term_id = ? AND owner_id = ?",
                (definition, metric_id, now, term_id, owner_id),
            )
        else:
            term_id = "term_" + uuid.uuid4().hex[:10]
            self.execute(
                "INSERT INTO dataset_terms "
                "(term_id, owner_id, dataset_id, term, definition, metric_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (term_id, owner_id, dataset_id, term, definition, metric_id, now, now),
            )
        return {
            "term_id": term_id,
            "owner_id": owner_id,
            "dataset_id": dataset_id,
            "term": term,
            "definition": definition,
            "metric_id": metric_id,
            "updated_at": now,
        }

    def list_terms(self, owner_id: str, dataset_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM dataset_terms WHERE owner_id = ? AND dataset_id = ? ORDER BY term COLLATE NOCASE",
            (owner_id, dataset_id),
        )
        return [dict(row) for row in rows]

    def delete_term(self, term_id: str, owner_id: str, dataset_id: str) -> bool:
        return bool(
            self.execute_rowcount(
                "DELETE FROM dataset_terms WHERE term_id = ? AND owner_id = ? AND dataset_id = ?",
                (term_id, owner_id, dataset_id),
            )
        )

    def add_custom_metric(self, record: dict[str, Any]) -> dict[str, Any]:
        now = _now()
        self.execute(
            "INSERT INTO custom_metrics "
            "(metric_id, owner_id, dataset_id, name, source, formula_json, format, default_chart, "
            "caveats_json, synonyms_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record["metric_id"],
                record["owner_id"],
                record["dataset_id"],
                record["name"],
                record["source"],
                json.dumps(record.get("formula") or {}, ensure_ascii=False),
                record.get("format") or "number",
                record.get("default_chart") or "bar",
                json.dumps(record.get("caveats") or [], ensure_ascii=False),
                json.dumps(record.get("synonyms") or [], ensure_ascii=False),
                now,
                now,
            ),
        )
        return {**record, "created_at": now, "updated_at": now}

    @staticmethod
    def _decode_custom_metric(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        for key, target in (
            ("formula_json", "formula"),
            ("caveats_json", "caveats"),
            ("synonyms_json", "synonyms"),
        ):
            raw = record.pop(key, None)
            try:
                record[target] = json.loads(raw) if raw else ([] if target != "formula" else {})
            except json.JSONDecodeError:
                record[target] = [] if target != "formula" else {}
        return record

    def list_custom_metrics(self, owner_id: str, dataset_id: str) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM custom_metrics WHERE owner_id = ? AND dataset_id = ? ORDER BY name COLLATE NOCASE",
            (owner_id, dataset_id),
        )
        return [self._decode_custom_metric(row) for row in rows]

    def get_custom_metric(
        self, metric_id: str, owner_id: str | None = None
    ) -> dict[str, Any] | None:
        if owner_id is None:
            rows = self.execute("SELECT * FROM custom_metrics WHERE metric_id = ?", (metric_id,))
        else:
            rows = self.execute(
                "SELECT * FROM custom_metrics WHERE metric_id = ? AND owner_id = ?",
                (metric_id, owner_id),
            )
        return self._decode_custom_metric(rows[0]) if rows else None

    def delete_custom_metric(self, metric_id: str, owner_id: str, dataset_id: str) -> bool:
        return bool(
            self.execute_rowcount(
                "DELETE FROM custom_metrics WHERE metric_id = ? AND owner_id = ? AND dataset_id = ?",
                (metric_id, owner_id, dataset_id),
            )
        )

    # -- feedback examples ----------------------------------------------
    def add_example_candidate(
        self, owner_id: str, dataset_id: str, turn_id: str, question: str, spec: dict[str, Any]
    ) -> dict[str, Any]:
        now = _now()
        self.execute(
            "INSERT INTO fewshot_examples "
            "(example_id, owner_id, dataset_id, turn_id, question, spec_json, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?) "
            "ON CONFLICT(owner_id, turn_id) DO UPDATE SET "
            "question = excluded.question, spec_json = excluded.spec_json, "
            "status = CASE WHEN fewshot_examples.status = 'approved' THEN 'approved' ELSE 'pending' END, "
            "updated_at = excluded.updated_at",
            (
                "ex_" + uuid.uuid4().hex[:10],
                owner_id,
                dataset_id,
                turn_id,
                question,
                json.dumps(spec, ensure_ascii=False),
                now,
                now,
            ),
        )
        rows = self.execute(
            "SELECT * FROM fewshot_examples WHERE owner_id = ? AND turn_id = ?",
            (owner_id, turn_id),
        )
        return self._decode_example(rows[0]) if rows else {}

    @staticmethod
    def _decode_example(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        try:
            record["spec"] = json.loads(record.pop("spec_json")) if record.get("spec_json") else None
        except json.JSONDecodeError:
            record["spec"] = None
            record.pop("spec_json", None)
        return record

    def list_examples(
        self, owner_id: str, dataset_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM fewshot_examples WHERE owner_id = ?"
        params: list[Any] = [owner_id]
        if dataset_id:
            sql += " AND dataset_id = ?"
            params.append(dataset_id)
        if status:
            if status not in EXAMPLE_STATUSES:
                raise ValueError(f"invalid example status: {status!r}")
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC"
        return [self._decode_example(row) for row in self.execute(sql, tuple(params))]

    def get_example(self, example_id: str, owner_id: str) -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM fewshot_examples WHERE example_id = ? AND owner_id = ?",
            (example_id, owner_id),
        )
        return self._decode_example(rows[0]) if rows else None

    def set_example_status(
        self, example_id: str, owner_id: str, status: str
    ) -> bool:
        if status not in EXAMPLE_STATUSES:
            raise ValueError(f"invalid example status: {status!r}")
        return bool(
            self.execute_rowcount(
                "UPDATE fewshot_examples SET status = ?, updated_at = ? "
                "WHERE example_id = ? AND owner_id = ?",
                (status, _now(), example_id, owner_id),
            )
        )

    def reject_examples_for_turn(self, turn_id: str, owner_id: str) -> int:
        return self.execute_rowcount(
            "UPDATE fewshot_examples SET status = 'rejected', updated_at = ? "
            "WHERE turn_id = ? AND owner_id = ? AND status != 'rejected'",
            (_now(), turn_id, owner_id),
        )

    # -- negative planner memory -----------------------------------------
    def add_planner_note(
        self,
        owner_id: str,
        dataset_id: str,
        turn_id: str,
        question: str,
        *,
        reason: str,
        spec: dict[str, Any] | None = None,
        spec_role: str | None = None,
        failed_spec: dict[str, Any] | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Stage a negative-memory candidate; it is never injected until approved."""
        now = _now()
        role = spec_role or {
            "feedback_down": "bad_example",
            "repaired": "repaired_spec",
        }.get(reason, "reference")
        if role not in PLANNER_NOTE_SPEC_ROLES:
            raise ValueError(f"invalid planner note spec role: {role!r}")
        self.execute(
            "INSERT INTO planner_notes "
            "(note_id, owner_id, dataset_id, turn_id, question, reason, error_code, "
            "error_message, spec_json, spec_role, failed_spec_json, status, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?) "
            "ON CONFLICT(owner_id, turn_id, reason) DO UPDATE SET "
            "question = excluded.question, error_code = excluded.error_code, "
            "error_message = excluded.error_message, spec_json = excluded.spec_json, "
            "spec_role = excluded.spec_role, failed_spec_json = excluded.failed_spec_json, "
            "note = excluded.note, "
            "status = CASE WHEN planner_notes.status = 'approved' THEN 'approved' ELSE 'pending' END, "
            "updated_at = excluded.updated_at",
            (
                "pn_" + uuid.uuid4().hex[:10],
                owner_id,
                dataset_id,
                turn_id,
                question,
                reason,
                error_code,
                error_message,
                json.dumps(spec, ensure_ascii=False) if spec is not None else None,
                role,
                json.dumps(failed_spec, ensure_ascii=False) if failed_spec is not None else None,
                note,
                now,
                now,
            ),
        )
        rows = self.execute(
            "SELECT * FROM planner_notes WHERE owner_id = ? AND turn_id = ? AND reason = ?",
            (owner_id, turn_id, reason),
        )
        return self._decode_note(rows[0]) if rows else {}

    @staticmethod
    def _decode_note(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        for source, target in (("spec_json", "spec"), ("failed_spec_json", "failed_spec")):
            try:
                record[target] = json.loads(record.pop(source)) if record.get(source) else None
            except json.JSONDecodeError:
                record[target] = None
                record.pop(source, None)
        return record

    def list_planner_notes(
        self, owner_id: str, dataset_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM planner_notes WHERE owner_id = ?"
        params: list[Any] = [owner_id]
        if dataset_id:
            sql += " AND dataset_id = ?"
            params.append(dataset_id)
        if status:
            if status not in PLANNER_NOTE_STATUSES:
                raise ValueError(f"invalid planner note status: {status!r}")
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC"
        return [self._decode_note(row) for row in self.execute(sql, tuple(params))]

    def get_planner_note(self, note_id: str, owner_id: str) -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM planner_notes WHERE note_id = ? AND owner_id = ?",
            (note_id, owner_id),
        )
        return self._decode_note(rows[0]) if rows else None

    def update_planner_note(self, note_id: str, owner_id: str, note: str) -> bool:
        return bool(
            self.execute_rowcount(
                "UPDATE planner_notes SET note = ?, updated_at = ? "
                "WHERE note_id = ? AND owner_id = ?",
                (note, _now(), note_id, owner_id),
            )
        )

    def set_planner_note_status(self, note_id: str, owner_id: str, status: str) -> bool:
        if status not in PLANNER_NOTE_STATUSES:
            raise ValueError(f"invalid planner note status: {status!r}")
        return bool(
            self.execute_rowcount(
                "UPDATE planner_notes SET status = ?, updated_at = ? "
                "WHERE note_id = ? AND owner_id = ?",
                (status, _now(), note_id, owner_id),
            )
        )

    # -- dataset inspections --------------------------------------------
    def get_inspection(self, owner_id: str, dataset_id: str) -> dict[str, Any] | None:
        rows = self.execute(
            "SELECT * FROM dataset_inspections WHERE owner_id = ? AND dataset_id = ?",
            (owner_id, dataset_id),
        )
        if not rows:
            return None
        record = dict(rows[0])
        try:
            record["findings"] = json.loads(record.get("findings_json") or "[]")
        except json.JSONDecodeError:
            record["findings"] = []
        record.pop("findings_json", None)
        return record

    def upsert_inspection(
        self,
        owner_id: str,
        dataset_id: str,
        fingerprint: str,
        status: str,
        *,
        findings: list[dict[str, Any]] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        if status not in INSPECTION_STATUSES:
            raise ValueError(f"invalid inspection status: {status!r}")
        now = _now()
        self.execute(
            "INSERT INTO dataset_inspections "
            "(owner_id, dataset_id, fingerprint, status, findings_json, error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(owner_id, dataset_id) DO UPDATE SET "
            "fingerprint = excluded.fingerprint, status = excluded.status, "
            "findings_json = excluded.findings_json, error = excluded.error, "
            "updated_at = excluded.updated_at",
            (
                owner_id,
                dataset_id,
                fingerprint,
                status,
                json.dumps(findings or [], ensure_ascii=False),
                error,
                now,
                now,
            ),
        )
        return self.get_inspection(owner_id, dataset_id) or {}

    def mark_stale_inspections(self) -> int:
        return self.execute_rowcount(
            "UPDATE dataset_inspections SET status = 'error', error = '服务重启导致巡检中断', "
            "updated_at = ? WHERE status IN ('pending','running')",
            (_now(),),
        )

    @staticmethod
    def _decode_card(record: dict[str, Any]) -> dict[str, Any]:
        for key in ("spec", "chart", "insight", "result"):
            if record.get(key):
                try:
                    record[key] = json.loads(record[key])
                except json.JSONDecodeError:
                    pass
        return record

    # -- monitor ---------------------------------------------------------
    def monitor_summary(self, days: int = 7, owner_id: str | None = None) -> dict[str, Any]:
        since = f"-{max(days, 1)} days"
        if owner_id is None:
            turns = self.execute(
                "SELECT status, repairs, latency_ms, tokens_in, tokens_out, created_at FROM turns "
                "WHERE datetime(created_at) >= datetime('now', ?)",
                (since,),
            )
        else:
            turns = self.execute(
                "SELECT t.status, t.repairs, t.latency_ms, t.tokens_in, t.tokens_out, t.created_at "
                "FROM turns t JOIN sessions s ON s.session_id = t.session_id "
                "WHERE s.owner_id = ? AND datetime(t.created_at) >= datetime('now', ?)",
                (owner_id, since),
            )
        rows = [dict(row) for row in turns]
        latencies = sorted(row["latency_ms"] or 0 for row in rows)
        total = len(rows)

        def percentile(values: list[int], fraction: float) -> int:
            if not values:
                return 0
            index = min(len(values) - 1, max(0, int(round(fraction * (len(values) - 1)))))
            return values[index]

        repaired = [row for row in rows if (row["repairs"] or 0) > 0]
        healed = [row for row in repaired if row["status"] == "ok"]

        if owner_id is None:
            stages = self.execute(
                "SELECT stage, latency_ms, outcome, error_code, ts FROM turn_stage "
                "WHERE datetime(ts) >= datetime('now', ?)",
                (since,),
            )
        else:
            stages = self.execute(
                "SELECT st.stage, st.latency_ms, st.outcome, st.error_code, st.ts FROM turn_stage st "
                "JOIN sessions s ON s.session_id = st.session_id "
                "WHERE s.owner_id = ? AND datetime(st.ts) >= datetime('now', ?)",
                (owner_id, since),
            )
        stage_rows = [dict(row) for row in stages]
        by_stage: dict[str, list[int]] = {}
        for row in stage_rows:
            by_stage.setdefault(row["stage"], []).append(row["latency_ms"] or 0)
        stage_latency = {
            stage: {"p50": percentile(sorted(values), 0.5), "p95": percentile(sorted(values), 0.95), "count": len(values)}
            for stage, values in by_stage.items()
        }

        errors: dict[str, int] = {}
        for row in stage_rows:
            if row["error_code"]:
                errors[row["error_code"]] = errors.get(row["error_code"], 0) + 1
        for row in rows:
            if row["status"] == "error":
                errors["TURN_FAILED"] = errors.get("TURN_FAILED", 0) + 1

        daily: dict[str, dict[str, int]] = {}
        for row in rows:
            day = (row["created_at"] or "")[:10]
            bucket = daily.setdefault(day, {"turns": 0, "tokens_in": 0, "tokens_out": 0})
            bucket["turns"] += 1
            bucket["tokens_in"] += row["tokens_in"] or 0
            bucket["tokens_out"] += row["tokens_out"] or 0

        ok_turns = sum(1 for row in rows if row["status"] == "ok")
        if owner_id is None:
            recent = self.execute(
                "SELECT turn_id, question, status, error, created_at FROM turns "
                "WHERE status IN ('error', 'interrupted') "
                "AND datetime(created_at) >= datetime('now', ?) "
                "ORDER BY created_at DESC LIMIT 10",
                (since,),
            )
        else:
            recent = self.execute(
                "SELECT t.turn_id, t.question, t.status, t.error, t.created_at FROM turns t "
                "JOIN sessions s ON s.session_id = t.session_id "
                "WHERE s.owner_id = ? AND t.status IN ('error', 'interrupted') "
                "AND datetime(t.created_at) >= datetime('now', ?) "
                "ORDER BY t.created_at DESC LIMIT 10",
                (owner_id, since),
            )
        return {
            "range_days": days,
            "total_turns": total,
            "ok_rate": round(ok_turns / total, 3) if total else 0.0,
            "latency": {"p50": percentile(latencies, 0.5), "p95": percentile(latencies, 0.95), "max": latencies[-1] if latencies else 0},
            "tokens": {
                "in": sum(row["tokens_in"] or 0 for row in rows),
                "out": sum(row["tokens_out"] or 0 for row in rows),
            },
            "first_pass_rate": round((total - len(repaired)) / total, 3) if total else 0.0,
            "self_heal_rate": round(len(healed) / len(repaired), 3) if repaired else 0.0,
            "stage_latency": stage_latency,
            "errors": dict(sorted(errors.items(), key=lambda item: item[1], reverse=True)[:8]),
            "daily": dict(sorted(daily.items())),
            "recent_failures": [dict(row) for row in recent],
        }


initialize_process()
ensure_runtime()

STORE = Store()
