"""HTTP API: datasets, sessions, streaming chat, turns, boards, monitor.

Every route declares a response model and the shared ``ErrorEnvelope``; the
streaming route follows the documented SSE contract
``stage*/chart/insight/notice -> done | error``.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import ValidationError

from . import schemas
from .agent import TurnContext, run_turn, sse
from .analysis_context import load_context
from .charts import build_chart
from .compile import SpecError, compile_spec, resolve_spec
from .config import SETTINGS
from .duck import DuckSession
from .llm import MockLLM, build_llm, llm_mode_banner
from .metadata import DatasetRegistry
from .models import DatasetMeta, MetricRef, QuerySpec
from .report import PNG_PREFIX, render_card_brief_html, validate_png_data_url
from .report_service import REPORT_EXECUTOR, cleanup_old_reports, process_report_job
from .sqlguard import allowed_tables_for, guard_sql
from .store import STORE
from .uploads import ALLOWED_SUFFIXES, UploadError, is_upload_id, load_upload, save_upload_file
from .validate import validate_result

ROUTER = APIRouter(prefix="/api")
_REPORT_RATE_LOCK = threading.Lock()
_REPORT_RATE: dict[str, list[float]] = {}
_REPORT_RATE_LIMIT = 6
_REPORT_RATE_WINDOW = 60.0


def _check_report_rate(client_host: str) -> None:
    now = time.monotonic()
    with _REPORT_RATE_LOCK:
        # Drop empty/expired buckets so a long-running process does not retain
        # one entry per client address forever.
        for key in list(_REPORT_RATE):
            recent = [
                stamp for stamp in _REPORT_RATE[key] if now - stamp < _REPORT_RATE_WINDOW
            ]
            if recent:
                _REPORT_RATE[key] = recent
            else:
                _REPORT_RATE.pop(key, None)
        recent = _REPORT_RATE.get(client_host, [])
        if len(recent) >= _REPORT_RATE_LIMIT:
            raise HTTPException(429, "报告生成请求过于频繁，请稍后再试")
        recent.append(now)
        _REPORT_RATE[client_host] = recent


# ---------------------------------------------------------------------------
# Runtime state
# ---------------------------------------------------------------------------


@dataclass
class SessionState:
    session_id: str
    meta: DatasetMeta
    metrics: dict[str, MetricRef]
    duck: DuckSession
    kind: str
    last_spec: QuerySpec | None = None
    analysis_context: dict[str, Any] = field(default_factory=dict)
    last_used: float = 0.0
    active_turn: str | None = None
    active_since: float = 0.0
    turn_lock: threading.Lock = field(default_factory=threading.Lock)

    def begin_turn(self, turn: str = "pending") -> bool:
        """One running turn per session; a stale marker older than 10 min is reset."""
        with self.turn_lock:
            if self.active_turn and time.monotonic() - self.active_since < 600:
                return False
            self.active_turn = turn
            self.active_since = time.monotonic()
            return True

    def end_turn(self) -> None:
        with self.turn_lock:
            self.active_turn = None
            self.active_since = 0.0


@dataclass
class AppState:
    registry: DatasetRegistry
    llm: Any
    llm_fallback_reason: str | None = None
    sessions: OrderedDict[str, SessionState] = field(default_factory=OrderedDict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    ttl_seconds: int = 1800
    max_sessions: int = 32

    def touch(self, session: SessionState) -> None:
        with self.lock:
            session.last_used = time.monotonic()
            self.sessions[session.session_id] = session
            self.sessions.move_to_end(session.session_id)

    def evict(self, now: float | None = None) -> None:
        """Close idle/overflow DuckDB handles; never evict a session with a live turn."""
        current = now if now is not None else time.monotonic()
        with self.lock:
            for session_id, session in list(self.sessions.items()):
                if session.active_turn:
                    continue
                if current - session.last_used > self.ttl_seconds:
                    self.sessions.pop(session_id, None)
                    session.duck.close()
            while len(self.sessions) > self.max_sessions:
                victim = next(
                    (
                        (session_id, session)
                        for session_id, session in self.sessions.items()
                        if not session.active_turn
                    ),
                    None,
                )
                if victim is None:
                    break
                session_id, session = victim
                self.sessions.pop(session_id, None)
                session.duck.close()

    def close(self) -> None:
        with self.lock:
            sessions = list(self.sessions.values())
            self.sessions.clear()
        for session in sessions:
            session.duck.close()


_STATE: AppState | None = None


def get_state() -> AppState:
    global _STATE
    if _STATE is None:
        fallback_reason = None
        try:
            llm = build_llm()
        except Exception as exc:  # noqa: BLE001 - SDK init must never break startup
            llm = MockLLM()
            fallback_reason = f"模型客户端初始化失败（{type(exc).__name__}），已回退离线规则模式"
        _STATE = AppState(
            registry=DatasetRegistry(),
            llm=llm,
            llm_fallback_reason=fallback_reason,
            ttl_seconds=SETTINGS.session_ttl_seconds,
            max_sessions=SETTINGS.session_max,
        )
        interrupted = STORE.mark_stale_running()
        if interrupted:
            STORE.audit("system", "resume", f"把 {interrupted} 个中断轮次标记为 interrupted")
        interrupted_reports = STORE.interrupt_stale_reports()
        if interrupted_reports:
            STORE.audit("system", "resume", f"把 {interrupted_reports} 个中断报告标记为 interrupted")
        removed = cleanup_old_reports()
        if removed:
            STORE.audit("system", "cleanup", f"清理 {removed} 个过期报告目录")
    return _STATE


def _mode(state: AppState) -> dict[str, Any]:
    return llm_mode_banner(fallback_reason=state.llm_fallback_reason)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _metric_payload(metric: MetricRef) -> dict[str, Any]:
    try:
        expression = metric.expression()
    except Exception:  # noqa: BLE001
        expression = ""
    return {
        "id": metric.id,
        "name": metric.name,
        "format": metric.format,
        "expression": expression,
        "caveats": metric.caveats,
        "source": metric.source,
        "default_chart": metric.default_chart,
    }


def dataset_payload(meta: DatasetMeta, metrics: dict[str, MetricRef]) -> dict[str, Any]:
    return {
        "id": meta.id,
        "name": meta.name,
        "subtitle": meta.subtitle,
        "table": meta.table,
        "views": list(meta.views),
        "rows": meta.rows,
        "anchor": meta.anchor.isoformat() if meta.anchor else None,
        "capabilities": meta.capabilities,
        "time_field": meta.time_field,
        "time_label": meta.time_label,
        "grain": meta.grain,
        "unit": meta.unit,
        "source": meta.source_note,
        "license": meta.license,
        "ready": meta.ready,
        "missing_reason": meta.missing_reason,
        "traps": meta.traps,
        "columns": [
            {
                "name": column["name"],
                "label": column.get("label", column["name"]),
                "type": column.get("type", ""),
                "null_ratio": column.get("null_ratio", 0),
                "distinct": column.get("distinct", 0),
                "samples": column.get("samples", []),
                "is_constant": column.get("is_constant", False),
            }
            for column in meta.columns
        ],
        "questions": [
            {"text": question.get("text", ""), "spec": question.get("spec") or {}}
            for question in meta.questions
        ],
        "metrics": [_metric_payload(metric) for metric in metrics.values()],
    }


def _session_payload(state: AppState, session: SessionState) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "dataset": dataset_payload(session.meta, session.metrics),
        "mode": _mode(state),
    }


def _resolve_dataset(dataset_id: str) -> tuple[DatasetMeta, dict[str, MetricRef], Path, str]:
    """Built-in datasets come from the registry; uploads from their meta file."""
    if not dataset_id:
        raise HTTPException(400, "缺少 dataset_id")
    if dataset_id.startswith("up_"):
        if not is_upload_id(dataset_id):
            raise HTTPException(404, "上传数据集不存在或已被清理")
        upload = load_upload(dataset_id)
        if upload is None:
            raise HTTPException(404, "上传数据集不存在或已被清理")
        return upload["meta"], upload["metrics"], upload["duck_path"], "upload"
    registry = get_state().registry
    try:
        meta = registry.get(dataset_id)
    except KeyError as exc:
        raise HTTPException(404, "数据集不存在") from exc
    if not meta.ready:
        raise HTTPException(409, meta.missing_reason or "数据集未就绪")
    return meta, registry.metrics(dataset_id), registry.template_path(dataset_id), "builtin"


def _load_session(session_id: str) -> SessionState | None:
    """Memory first, then rebuild from SQLite so a restart does not lose the conversation."""
    state = get_state()
    with state.lock:
        session = state.sessions.get(session_id)
    if session is not None:
        state.touch(session)
        return session
    row = STORE.get_session(session_id)
    if row is None:
        return None
    try:
        meta, metrics, duck_path, kind = _resolve_dataset(row["dataset_id"])
    except HTTPException:
        return None
    last_spec = None
    if row.get("last_spec"):
        try:
            last_spec = QuerySpec(**json.loads(row["last_spec"]))
        except Exception:  # noqa: BLE001 - a corrupt spec must not block the session
            last_spec = None
    session = SessionState(
        session_id=session_id,
        meta=meta,
        metrics=metrics,
        duck=DuckSession(duck_path, read_only=True),
        kind=kind,
        last_spec=last_spec,
        analysis_context=load_context(row.get("analysis_context")),
    )
    with state.lock:
        state.sessions.setdefault(session_id, session)
        cached = state.sessions[session_id]
    state.touch(cached)
    state.evict()
    return cached


# ---------------------------------------------------------------------------
# Health & datasets
# ---------------------------------------------------------------------------


@ROUTER.get("/health", response_model=schemas.HealthOut, responses=schemas.ERROR_RESPONSES)
def health() -> dict[str, Any]:
    state = get_state()
    return {
        "status": "ok",
        "llm": _mode(state),
        "datasets": [
            {"id": meta.id, "ready": meta.ready, "rows": meta.rows} for meta in state.registry.list()
        ],
    }


@ROUTER.get("/datasets", response_model=schemas.DatasetListOut, responses=schemas.ERROR_RESPONSES)
def list_datasets() -> dict[str, Any]:
    state = get_state()
    return {
        "mode": _mode(state),
        "datasets": [
            dataset_payload(meta, state.registry.metrics(meta.id)) for meta in state.registry.list()
        ],
    }


# ---------------------------------------------------------------------------
# Uploads & sessions
# ---------------------------------------------------------------------------


@ROUTER.post("/uploads", response_model=schemas.UploadOut, responses=schemas.ERROR_RESPONSES)
async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
    filename = file.filename or "upload.csv"
    suffix = Path(filename).suffix.lower() or ".csv"
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(400, "只支持 CSV / TSV / XLSX 文件")

    incoming = SETTINGS.data_dir / "uploads" / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    temp_path = incoming / f"{uuid4().hex}{suffix}"
    limit = SETTINGS.max_upload_mb * 1024 * 1024
    total = 0
    try:
        with temp_path.open("wb") as sink:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise HTTPException(413, f"文件超过 {SETTINGS.max_upload_mb}MB 上限")
                sink.write(chunk)
        if total == 0:
            raise HTTPException(400, "文件为空")
        result = save_upload_file(filename, temp_path)
    except HTTPException:
        raise
    except UploadError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"文件解析失败：{type(exc).__name__}") from exc
    finally:
        temp_path.unlink(missing_ok=True)

    meta: DatasetMeta = result["meta"]
    metrics: dict[str, MetricRef] = result["metrics"]
    return {"upload_id": result["upload_id"], "dataset": dataset_payload(meta, metrics)}


@ROUTER.post("/sessions", response_model=schemas.SessionOut, responses=schemas.ERROR_RESPONSES)
def create_session(request: schemas.CreateSessionRequest) -> dict[str, Any]:
    state = get_state()
    meta, metrics, duck_path, kind = _resolve_dataset(request.dataset_id)
    session_id = STORE.add_session(meta.id, meta.name, kind)
    duck = DuckSession(duck_path, read_only=True)
    session = SessionState(session_id=session_id, meta=meta, metrics=metrics, duck=duck, kind=kind)
    state.touch(session)
    state.evict()
    STORE.audit(session_id, "create_session", f"{kind}:{meta.id}")
    return _session_payload(state, session)


@ROUTER.get(
    "/sessions/{session_id}",
    response_model=schemas.SessionOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_session(session_id: str) -> dict[str, Any]:
    session = _load_session(session_id)
    if session is None:
        raise HTTPException(404, "会话不存在或已过期")
    return _session_payload(get_state(), session)


@ROUTER.get(
    "/sessions/{session_id}/turns",
    response_model=schemas.SessionTurnsOut,
    responses=schemas.ERROR_RESPONSES,
)
def list_session_turns(
    session_id: str,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Chronological turn summaries so a refreshed page can rebuild the conversation."""
    if STORE.get_session(session_id) is None:
        raise HTTPException(404, "会话不存在或已过期")
    turns = list(reversed(STORE.list_turns(session_id, limit)))
    return {"session_id": session_id, "turns": turns}


# ---------------------------------------------------------------------------
# Chat (SSE)
# ---------------------------------------------------------------------------


@ROUTER.post(
    "/chat/stream",
    responses={
        200: {
            "description": "SSE：stage*/chart/insight/notice → done | error",
            "content": {"text/event-stream": {}},
        },
        **schemas.ERROR_RESPONSES,
    },
)
def chat_stream(request: schemas.ChatRequest) -> StreamingResponse:
    state = get_state()
    session = _load_session(request.session_id)
    if session is None:
        raise HTTPException(404, "会话不存在或已过期")
    if not session.begin_turn():
        raise HTTPException(409, "该会话已有分析正在进行中，请等待完成或刷新页面")

    with session.turn_lock:
        previous_spec = session.last_spec

    def generate():
        context = TurnContext(
            session_id=session.session_id,
            meta=session.meta,
            metrics=session.metrics,
            duck=session.duck,
            store=STORE,
            llm=state.llm,
            mode=getattr(state.llm, "name", "mock"),
            analysis_context=session.analysis_context,
        )
        current_turn_id: str | None = None
        finished = False
        try:
            for event in run_turn(
                context,
                request.question.strip(),
                spec_override=request.spec,
                previous=previous_spec,
            ):
                data = event.get("data") or {}
                if data.get("turn_id"):
                    current_turn_id = str(data["turn_id"])
                if event.get("event") == "chart":
                    try:
                        spec = QuerySpec(**data["spec"])
                    except Exception:  # noqa: BLE001
                        spec = None
                    if spec is not None:
                        with session.turn_lock:
                            session.last_spec = spec
                            STORE.update_session_spec(
                                session.session_id,
                                json.dumps(spec.model_dump(mode="json"), ensure_ascii=False),
                            )
                yield sse(event)
            finished = True
        except Exception as exc:  # noqa: BLE001 - the stream must always terminate cleanly
            if current_turn_id:
                try:
                    STORE.update_turn(current_turn_id, status="interrupted", error=f"流式响应异常：{type(exc).__name__}")
                except Exception:  # noqa: BLE001
                    pass
            yield sse(
                {
                    "event": "error",
                    "data": {
                        "error": {
                            "code": "INTERNAL",
                            "message": f"服务异常：{type(exc).__name__}",
                        },
                        "suggestions": [item.get("text", "") for item in session.meta.questions[:3]],
                    },
                }
            )
            finished = True
        finally:
            # Client disconnect raises GeneratorExit, which skips the except above.
            if not finished and current_turn_id:
                try:
                    STORE.update_turn(
                        current_turn_id,
                        status="interrupted",
                        error="客户端断开连接，分析已中止",
                    )
                except Exception:  # noqa: BLE001
                    pass
            try:
                row = STORE.get_session(session.session_id)
                if row is not None:
                    session.analysis_context = load_context(row.get("analysis_context"))
            except Exception:  # noqa: BLE001 - memory refresh must not break the stream
                pass
            session.end_turn()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ---------------------------------------------------------------------------
# Turns
# ---------------------------------------------------------------------------


@ROUTER.get("/turns/{turn_id}", response_model=schemas.TurnOut, responses=schemas.ERROR_RESPONSES)
def get_turn(turn_id: str) -> dict[str, Any]:
    record = STORE.get_turn(turn_id)
    if record is None:
        raise HTTPException(404, "查询不存在")
    return record


@ROUTER.post(
    "/turns/{turn_id}/feedback",
    response_model=schemas.OkOut,
    responses=schemas.ERROR_RESPONSES,
)
def feedback(turn_id: str, request: schemas.FeedbackRequest) -> dict[str, str]:
    if STORE.get_turn(turn_id) is None:
        raise HTTPException(404, "查询不存在")
    STORE.update_turn(turn_id, feedback=request.value)
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Boards
# ---------------------------------------------------------------------------


def _insight_for_step(insight: dict[str, Any] | None, step_id: str, step_title: str) -> dict[str, Any] | None:
    """A pinned step card must not claim facts produced by another step."""
    if not isinstance(insight, dict):
        return insight
    data = json.loads(json.dumps(insight, ensure_ascii=False, default=str))
    data["facts"] = [
        fact
        for fact in data.get("facts", [])
        if isinstance(fact, dict) and fact.get("step_id") == step_id
    ]
    data["bullets"] = []
    caveats = [str(item) for item in data.get("caveats", []) if item]
    note = f"该卡片仅包含步骤 {step_title or step_id} 的查询结果"
    if note not in caveats:
        caveats.append(note)
    data["caveats"] = caveats
    return data


@ROUTER.post("/boards", response_model=schemas.PinOut, responses=schemas.ERROR_RESPONSES)
def pin(request: schemas.PinRequest) -> dict[str, Any]:
    turn = STORE.get_turn(request.turn_id)
    if turn is None:
        raise HTTPException(404, "查询不存在")
    if turn.get("status") != "ok":
        raise HTTPException(409, "只有成功完成的查询才能固定到看板")
    if not turn.get("spec") or not turn.get("chart"):
        raise HTTPException(409, "该轮次缺少可复用的口径或图表，不能固定")
    session = STORE.get_session(turn["session_id"] or "")
    if session is None:
        raise HTTPException(409, "原始会话不存在，无法固定该查询")

    steps = turn.get("steps") or []
    selected = None
    if request.step_id:
        selected = next((step for step in steps if step.get("step_id") == request.step_id), None)
        if selected is None:
            raise HTTPException(404, "分析步骤不存在")
        if selected.get("status", "ok") != "ok":
            raise HTTPException(409, "该步骤未成功完成，不能固定")
    elif steps:
        selected = steps[-1]

    chart = turn.get("chart") or {}
    if selected is not None:
        spec = selected.get("spec")
        sql = selected.get("sql")
        chart_data = selected.get("chart")
        result = {"columns": selected.get("columns", []), "rows": selected.get("rows", [])}
        title = request.title or f"{turn.get('question') or '分析卡片'} · {selected.get('title', '')}"[:80]
        insight = _insight_for_step(
            turn.get("insight"), selected.get("step_id", ""), selected.get("title", "")
        )
    else:
        spec = turn.get("spec")
        sql = turn.get("sql")
        chart_data = chart.get("chart") if isinstance(chart, dict) else chart
        result = turn.get("result")
        title = request.title or (turn.get("question") or "分析卡片")[:40]
        insight = turn.get("insight")

    card_id = STORE.add_card(
        {
            "title": title,
            "dataset_id": (session or {}).get("dataset_id"),
            "dataset_name": (session or {}).get("dataset_name"),
            "spec": spec,
            "sql": sql,
            "chart": chart_data,
            "insight": insight,
            "result": result,
        }
    )
    return {"card_id": card_id}


@ROUTER.get("/boards", response_model=schemas.BoardListOut, responses=schemas.ERROR_RESPONSES)
def list_boards() -> dict[str, Any]:
    cards = STORE.list_cards()
    return {"cards": cards, "count": len(cards)}


@ROUTER.delete("/boards/{card_id}", response_model=schemas.OkOut, responses=schemas.ERROR_RESPONSES)
def delete_card(card_id: str) -> dict[str, str]:
    if STORE.get_card(card_id) is None:
        raise HTTPException(404, "卡片不存在")
    STORE.delete_card(card_id)
    STORE.audit("", "delete_card", card_id)
    return {"status": "deleted"}


@ROUTER.post(
    "/boards/{card_id}/refresh",
    response_model=schemas.RefreshOut,
    responses=schemas.ERROR_RESPONSES,
)
def refresh_card(card_id: str) -> dict[str, Any]:
    card = STORE.get_card(card_id)
    if card is None:
        raise HTTPException(404, "卡片不存在")
    try:
        meta, metrics, duck_path, _ = _resolve_dataset(card["dataset_id"])
        spec = QuerySpec(**card["spec"])
        resolved = resolve_spec(spec, meta, metrics)
        compiled = compile_spec(resolved, meta, metrics)
        guard = guard_sql(compiled.sql, allowed_tables_for(meta))
        if not guard.ok:
            raise HTTPException(400, guard.reason)
        duck = DuckSession(duck_path, read_only=True)
        try:
            result = duck.query(compiled.sql)
        finally:
            duck.close()
    except HTTPException:
        raise
    except SpecError as exc:
        raise HTTPException(409, f"卡片口径在当前数据上无法执行：{exc}") from exc
    except (ValidationError, TypeError, ValueError) as exc:
        raise HTTPException(422, "卡片口径无效，请重新固定该图表") from exc
    except duckdb.Error as exc:
        raise HTTPException(503, "查询执行失败，请稍后重试") from exc

    refs = [metrics[metric_id] for metric_id in resolved.metrics if metric_id in metrics]
    issues = validate_result(resolved, refs, result, meta)
    errors = [issue for issue in issues if issue.level == "error"]
    if errors:
        raise HTTPException(422, errors[0].message)

    chart = build_chart(resolved, meta, refs, result)
    STORE.update_card(
        card_id,
        spec=resolved.model_dump(mode="json"),
        sql=compiled.sql,
        chart=chart.model_dump(mode="json"),
        result={"columns": result.columns, "rows": result.rows},
        insight=None,
    )
    return {
        "card_id": card_id,
        "sql": compiled.sql,
        "columns": result.columns,
        "rows": result.rows,
        "row_count": result.row_count,
        "chart": chart.model_dump(mode="json"),
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
    }


def _md_cell(value: Any) -> str:
    """Keep Markdown table cells on one line and prevent `|` from splitting columns."""
    text = "" if value is None else str(value)
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r\n", " ")
        .replace("\n", " ")
        .replace("\r", " ")
    )


@ROUTER.get("/boards/{card_id}/export.md", response_class=PlainTextResponse)
def export_card(card_id: str) -> PlainTextResponse:
    card = STORE.get_card(card_id)
    if card is None:
        raise HTTPException(404, "卡片不存在")
    chart = card.get("chart") or {}
    result = card.get("result") or {}
    columns = result.get("columns", [])
    rows = result.get("rows", [])[:50]
    insight = card.get("insight") or {}

    lines = [f"# {card['title']}", ""]
    lines.append(f"- 数据集：{card.get('dataset_name') or card.get('dataset_id')}")
    if chart.get("note"):
        lines.append(f"- 口径：{chart['note']}")
    lines.append("")
    if insight.get("headline"):
        lines.extend(["## 结论", "", insight["headline"], ""])
    facts = insight.get("facts") or [
        {"text": bullet.get("text", "")} for bullet in insight.get("bullets", [])
    ]
    if facts:
        lines.extend(["## 数据事实", ""])
        lines.extend(f"- {fact.get('text', '')}" for fact in facts)
        lines.append("")
    if insight.get("hypotheses"):
        lines.extend(["## 归因推测（待验证）", ""])
        for hypothesis in insight["hypotheses"]:
            basis = hypothesis.get("basis")
            suffix = f"（依据：{basis}）" if basis else ""
            lines.append(f"- {hypothesis.get('text', '')}{suffix}")
        lines.append("")
    if insight.get("caveats"):
        lines.extend(["## 口径与局限", ""])
        lines.extend(f"- {caveat}" for caveat in insight["caveats"])
        lines.append("")
    if columns and rows:
        labels = chart.get("labels", {})
        header = "| " + " | ".join(_md_cell(labels.get(column, column)) for column in columns) + " |"
        divider = "|" + "|".join(["---"] * len(columns)) + "|"
        lines.extend(["## 数据", "", header, divider])
        for row in rows:
            lines.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
        lines.append("")
    if card.get("sql"):
        lines.extend(["## SQL（只读）", "", "```sql", card["sql"], "```", ""])
    lines.append("> 由「运营对话式自助 BI 助手」导出；数字与 SQL 可复核。")
    return PlainTextResponse(
        "\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{card_id}.md"'},
    )


def _ensure_report_artifact(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """An ok report whose file was cleaned up is no longer usable."""
    if not report or report.get("status") != "ok":
        return report
    path = Path(str(report.get("result_path") or ""))
    if path.is_file():
        return report
    STORE.expire_report(str(report.get("report_id") or ""))
    return STORE.get_report(str(report.get("report_id") or "")) or report


def _report_out(report: dict[str, Any]) -> dict[str, Any]:
    report = _ensure_report_artifact(report) or report
    status = str(report.get("status") or "queued")
    progress = {
        "queued": "排队中",
        "running": "生成中",
        "ok": "已完成",
        "error": "生成失败",
        "cancelled": "已取消",
        "interrupted": "已中断",
    }.get(status, status)
    report_id = str(report.get("report_id") or "")
    return {
        "report_id": report_id,
        "status": status,
        "progress": progress,
        "download_url": f"/api/boards/reports/{report_id}/download" if status == "ok" else None,
        "error": report.get("error"),
        "model": report.get("model"),
        "tokens_in": int(report.get("tokens_in") or 0),
        "tokens_out": int(report.get("tokens_out") or 0),
        "latency_ms": int(report.get("latency_ms") or 0),
        "created_at": report.get("created_at"),
    }


@ROUTER.post(
    "/boards/reports",
    response_model=schemas.ReportJobOut,
    status_code=202,
    responses=schemas.ERROR_RESPONSES,
)
def create_board_report(
    request: schemas.BoardReportRequest, http_request: Request
) -> dict[str, Any]:
    if request.client_request_id:
        existing = STORE.get_report_by_request_id(request.client_request_id)
        if existing is not None:
            return _report_out(existing)
    # Initialize state before creating the row: get_state() also marks stale
    # queued/running reports as interrupted on first use.
    state = get_state()

    ordered_ids: list[str] = []
    seen: set[str] = set()
    for card_id in request.card_ids:
        if card_id not in seen:
            seen.add(card_id)
            ordered_ids.append(card_id)

    for card_id in ordered_ids:
        if STORE.get_card(card_id) is None:
            raise HTTPException(404, f"看板卡片不存在：{card_id}")

    unknown_images = set(request.images) - set(ordered_ids)
    if unknown_images:
        raise HTTPException(422, "图片 key 必须属于所选看板卡片")

    validated_images: list[tuple[str, bytes]] = []
    for card_id, data_url in request.images.items():
        canonical = validate_png_data_url(data_url)
        if canonical is None:
            raise HTTPException(422, "图表截图必须是有效 PNG")
        validated_images.append((card_id, base64.b64decode(canonical[len(PNG_PREFIX) :])))

    # Invalid cards/images must not consume the high-cost-operation quota.
    _check_report_rate(http_request.client.host if http_request.client else "local")

    report_id = uuid4().hex[:12]
    report_dir = SETTINGS.reports_dir / report_id
    images_dir = report_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    try:
        for card_id, raw in validated_images:
            (images_dir / f"{card_id}.png").write_bytes(raw)
        try:
            STORE.create_report(
                {
                    "report_id": report_id,
                    "client_request_id": request.client_request_id,
                    "status": "queued",
                    "card_ids": ordered_ids,
                    "title": (request.title or "").strip() or "运营数据分析综合报告",
                    "subtitle": (request.subtitle or "").strip() or "专项经营复盘与策略优化",
                    "scenario": (request.scenario or "").strip() or "经营汇报、专题复盘、策略评审",
                    "images_dir": str(images_dir),
                }
            )
        except sqlite3.IntegrityError:
            # Concurrent submission with the same idempotency key: the first
            # writer wins; this request reuses its task.
            existing = (
                STORE.get_report_by_request_id(request.client_request_id)
                if request.client_request_id
                else None
            )
            if existing is None:
                raise HTTPException(409, "报告任务提交冲突，请重试")
            import shutil

            shutil.rmtree(report_dir, ignore_errors=True)
            return _report_out(existing)
    except Exception:
        import shutil

        shutil.rmtree(report_dir, ignore_errors=True)
        raise

    STORE.audit("", "report_queued", f"{report_id} cards={len(ordered_ids)}")
    REPORT_EXECUTOR.submit(process_report_job, report_id, state.llm)
    report = STORE.get_report(report_id)
    return _report_out(report or {"report_id": report_id, "status": "queued"})


@ROUTER.get(
    "/boards/reports/{report_id}",
    response_model=schemas.ReportJobOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_board_report(report_id: str) -> dict[str, Any]:
    report = STORE.get_report(report_id)
    if report is None:
        raise HTTPException(404, "报告不存在")
    return _report_out(report)


@ROUTER.post(
    "/boards/reports/{report_id}/cancel",
    response_model=schemas.ReportJobOut,
    responses=schemas.ERROR_RESPONSES,
)
def cancel_board_report(report_id: str) -> dict[str, Any]:
    report = STORE.get_report(report_id)
    if report is None:
        raise HTTPException(404, "报告不存在")
    if STORE.cancel_report(report_id):
        STORE.audit("", "report_cancelled", report_id)
    return _report_out(STORE.get_report(report_id) or report)


@ROUTER.get(
    "/boards/reports/{report_id}/download",
    responses={
        200: {"content": {"text/html": {"schema": {"type": "string"}}}, "description": "HTML 报告"},
        **schemas.ERROR_RESPONSES,
    },
)
def download_board_report(report_id: str) -> FileResponse:
    report = STORE.get_report(report_id)
    if report is None:
        raise HTTPException(404, "报告不存在")
    report = _ensure_report_artifact(report) or report
    if report.get("status") != "ok":
        raise HTTPException(409, "报告尚未生成完成或已过期")
    result_path = Path(str(report.get("result_path") or ""))
    try:
        resolved = result_path.resolve()
        resolved.relative_to(SETTINGS.reports_dir.resolve())
    except (OSError, ValueError):
        raise HTTPException(404, "报告文件不存在")
    if not resolved.is_file():
        raise HTTPException(410, "报告文件已过期，请重新生成")
    return FileResponse(
        resolved,
        media_type="text/html; charset=utf-8",
        filename="bi-analysis-report.html",
    )


@ROUTER.post(
    "/boards/{card_id}/export",
    responses={
        200: {"content": {"text/html": {"schema": {"type": "string"}}}, "description": "HTML 简报"},
        **schemas.ERROR_RESPONSES,
    },
)
def export_card_html(card_id: str, request: schemas.CardExportRequest) -> Response:
    card = STORE.get_card(card_id)
    if card is None:
        raise HTTPException(404, "卡片不存在")
    html_doc = render_card_brief_html(card, image=request.image)
    STORE.audit("", "export_card_html", card_id)
    return Response(
        content=html_doc,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bi-brief-{card_id}.html"'},
    )


# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------


@ROUTER.get("/monitor/summary", response_model=schemas.MonitorOut, responses=schemas.ERROR_RESPONSES)
def monitor(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    return STORE.monitor_summary(days)
