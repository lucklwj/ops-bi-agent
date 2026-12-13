"""SQLite persistence: sessions, turns, per-stage telemetry, dashboards, audit."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .bootstrap import ensure_runtime
from .config import SETTINGS
from .startup import initialize_process

SCHEMA_VERSION = 7

TURN_STATUSES = ("running", "ok", "error", "empty", "interrupted")
REPORT_STATUSES = ("queued", "running", "ok", "error", "cancelled", "interrupted")
UPLOAD_STATUSES = ("pending", "processing", "ok", "error")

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
    updated_at TEXT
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
    status TEXT CHECK (status IN ('running','ok','error','empty','interrupted')),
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
    created_at TEXT,
    updated_at TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path = SETTINGS.db_path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Additive migrations for databases created before schema_version existed."""
        session_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(sessions)")}
        for column in ("last_spec", "analysis_context", "updated_at"):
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
        turn_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(turns)")}
        if "steps" not in turn_columns:
            self._conn.execute("ALTER TABLE turns ADD COLUMN steps TEXT")
        self._conn.execute("DROP INDEX IF EXISTS idx_reports_request_id")
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_reports_owner_request "
            "ON reports(owner_id, client_request_id) WHERE client_request_id IS NOT NULL"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_owner ON sessions(owner_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_boards_owner ON boards(owner_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_reports_owner ON reports(owner_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_uploads_owner ON uploads(owner_id)")
        self._conn.execute(
            "INSERT OR IGNORE INTO schema_version (version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, _now()),
        )

    # -- primitives ------------------------------------------------------
    def execute(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            cursor = self._conn.execute(sql, params)
            rows = cursor.fetchall()
            self._conn.commit()
            return rows

    def execute_rowcount(self, sql: str, params: tuple = ()) -> int:
        """Execute a mutation and return affected rows (for conditional transitions)."""
        with self._lock:
            cursor = self._conn.execute(sql, params)
            count = cursor.rowcount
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

    def delete_session(self, session_id: str, owner_id: str | None = None) -> None:
        if owner_id is None:
            self.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        else:
            self.execute(
                "DELETE FROM sessions WHERE session_id = ? AND owner_id = ?",
                (session_id, owner_id),
            )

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
        for key in ("spec", "chart", "insight", "result", "steps"):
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
        for key in ("spec", "chart", "insight", "result", "steps"):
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
            "SELECT count(*) AS n FROM uploads WHERE status = 'processing'"
        )
        count = int(rows[0]["n"]) if rows else 0
        if count:
            self.execute(
                "UPDATE uploads SET status = 'error', "
                "error = '服务重启导致上传中断，请重新上传', updated_at = ? "
                "WHERE status = 'processing'",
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
    ) -> None:
        if status not in UPLOAD_STATUSES:
            raise ValueError(f"invalid upload status: {status!r}")
        now = _now()
        self.execute(
            "INSERT OR REPLACE INTO uploads "
            "(upload_id, owner_id, filename, object_key, status, dataset_id, error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (upload_id, owner_id, filename, object_key, status, dataset_id, error, now, now),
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

    def get_upload(self, upload_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        if owner_id is None:
            rows = self.execute("SELECT * FROM uploads WHERE upload_id = ?", (upload_id,))
        else:
            rows = self.execute(
                "SELECT * FROM uploads WHERE upload_id = ? AND owner_id = ?",
                (upload_id, owner_id),
            )
        return dict(rows[0]) if rows else None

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
