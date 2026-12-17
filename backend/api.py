"""HTTP API: datasets, sessions, streaming chat, turns, boards, monitor.

Every route declares a response model and the shared ``ErrorEnvelope``; the
streaming route follows the documented SSE contract
``stage*/chart/insight/notice -> done | error``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.background import BackgroundTask

from . import schemas
from .agent import TurnContext, run_turn, sse
from .analysis_context import load_context
from .auth import auth_cookie, clear_cookie, issue_token, owner_for_code
from .charts import build_chart
from .compile import SpecError, compile_spec, resolve_spec
from .config import SETTINGS
from .duck import DuckSession
from .dataset_updates import (
    complete_update,
    create_update,
    direct_upload_update,
    list_updates,
    recover_dataset_updates,
    update_payload,
    update_targets,
)
from .errors import ApiError
from .export_service import ExportError, cleanup_export_temps, export_spec
from .inspection_service import schedule_inspection
from .llm import DeepSeekLLM, MockLLM, ModelError, ResilientLLM, build_llm, llm_mode_banner
from .locks import dataset_lock
from .metadata import DatasetRegistry
from .models import DatasetMeta, MetricRef, QuerySpec
from .project_uploads import (
    ProjectError,
    complete_project,
    confirm_project_relations,
    create_project,
    direct_upload,
    discard_project,
    ensure_project_folder,
    preview_relation,
    suggest_relations,
)
from .report import PNG_PREFIX, render_card_brief_html, validate_png_data_url
from .report_service import cleanup_old_reports, submit_report_job
from .semantics import (
    SemanticsError,
    list_semantics,
    make_custom_metric,
    merge_semantics,
    validate_term,
)
from .sqlguard import allowed_tables_for, guard_sql
from .storage import StorageError, get_storage, storage_enabled
from .store import STORE
from .upload_service import presign_upload, submit_upload
from .uploads import (
    ALLOWED_SUFFIXES,
    UPLOAD_ROOT,
    UploadError,
    is_upload_id,
    load_upload,
    remove_upload_dataset,
    save_upload_file,
)
from .validate import validate_result

ROUTER = APIRouter(prefix="/api")
LOG = logging.getLogger("bi.api")
_REPORT_RATE_LOCK = threading.Lock()
_REPORT_RATE: dict[str, list[float]] = {}
_REPORT_RATE_LIMIT = 6
_REPORT_RATE_WINDOW = 60.0
_LOGIN_RATE_LOCK = threading.Lock()
_LOGIN_ATTEMPTS: dict[str, list[float]] = {}
_LOGIN_IP_LIMIT = 20
_LOGIN_CODE_LIMIT = 5
_LOGIN_RATE_WINDOW = 300.0


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _prune_rate_bucket(bucket: dict[str, list[float]], key: str, window: float, now: float) -> list[float]:
    recent = [stamp for stamp in bucket.get(key, []) if now - stamp < window]
    if recent:
        bucket[key] = recent
    else:
        bucket.pop(key, None)
    return recent


def _check_login_rate(client_ip: str, code: str) -> None:
    now = time.monotonic()
    code_key = hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]
    ip_key = f"ip:{client_ip}"
    code_attempt_key = f"code:{client_ip}:{code_key}"
    with _LOGIN_RATE_LOCK:
        for key in list(_LOGIN_ATTEMPTS):
            _prune_rate_bucket(_LOGIN_ATTEMPTS, key, _LOGIN_RATE_WINDOW, now)
        if len(_LOGIN_ATTEMPTS.get(ip_key, [])) >= _LOGIN_IP_LIMIT:
            raise HTTPException(429, "登录尝试过于频繁，请稍后再试")
        if len(_LOGIN_ATTEMPTS.get(code_attempt_key, [])) >= _LOGIN_CODE_LIMIT:
            raise HTTPException(429, "登录尝试过于频繁，请稍后再试")


def _record_login_failure(client_ip: str, code: str) -> None:
    now = time.monotonic()
    code_key = hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]
    with _LOGIN_RATE_LOCK:
        _LOGIN_ATTEMPTS.setdefault(f"ip:{client_ip}", []).append(now)
        _LOGIN_ATTEMPTS.setdefault(f"code:{client_ip}:{code_key}", []).append(now)


def _clear_login_failures(client_ip: str, code: str) -> None:
    code_key = hashlib.sha256(code.encode("utf-8")).hexdigest()[:16]
    with _LOGIN_RATE_LOCK:
        _LOGIN_ATTEMPTS.pop(f"code:{client_ip}:{code_key}", None)
        _LOGIN_ATTEMPTS.pop(f"ip:{client_ip}", None)


def _owner(request: Request) -> str:
    return str(getattr(request.state, "user_id", "local"))


def _assert_owner(report: dict[str, Any], request: Request) -> None:
    if str(report.get("owner_id") or "local") != _owner(request):
        raise HTTPException(404, "报告不存在")


def _check_report_rate(owner_id: str) -> None:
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
        recent = _REPORT_RATE.get(owner_id, [])
        if len(recent) >= _REPORT_RATE_LIMIT:
            raise HTTPException(429, "报告生成请求过于频繁，请稍后再试")
        recent.append(now)
        _REPORT_RATE[owner_id] = recent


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
    data_version: int = 0
    owner_id: str = "local"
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
            if (
                isinstance(llm, DeepSeekLLM)
                and SETTINGS.llm_probe_on_startup
                and SETTINGS.llm_api_key
            ):
                try:
                    llm.probe_auth()
                except ModelError as exc:
                    if exc.code != "MODEL_AUTH_FAILED":
                        raise
                    fallback_reason = "DeepSeek 鉴权失败，已回退离线规则模式"
                    llm = MockLLM()
            if isinstance(llm, DeepSeekLLM):
                llm = ResilientLLM(llm, MockLLM())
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
        recovered_updates = recover_dataset_updates()
        if recovered_updates:
            STORE.audit("system", "resume", f"回滚 {recovered_updates} 个中断数据更新")
        interrupted_uploads = STORE.interrupt_stale_uploads()
        if interrupted_uploads:
            STORE.audit("system", "resume", f"把 {interrupted_uploads} 个中断上传标记为 error")
        interrupted_inspections = STORE.mark_stale_inspections()
        if interrupted_inspections:
            STORE.audit("system", "resume", f"把 {interrupted_inspections} 个中断巡检标记为 error")
        removed = cleanup_old_reports()
        if removed:
            STORE.audit("system", "cleanup", f"清理 {removed} 个过期报告目录")
        expired_drafts = _cleanup_report_image_drafts()
        if expired_drafts:
            STORE.audit("system", "cleanup", f"清理 {expired_drafts} 个过期报告图片草稿")
        stale_exports = cleanup_export_temps()
        if stale_exports:
            STORE.audit("system", "cleanup", f"清理 {stale_exports} 个过期导出临时目录")
    return _STATE


def _mode(state: AppState) -> dict[str, Any]:
    fallback_reason = state.llm_fallback_reason or getattr(state.llm, "fallback_reason", None)
    return llm_mode_banner(fallback_reason=fallback_reason)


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


def _resolve_dataset(
    dataset_id: str, owner_id: str = "local"
) -> tuple[DatasetMeta, dict[str, MetricRef], Path, str]:
    """Built-in datasets come from the registry; uploads from their meta file."""
    if not dataset_id:
        raise HTTPException(400, "缺少 dataset_id")
    if dataset_id.startswith("up_"):
        if not is_upload_id(dataset_id):
            raise HTTPException(404, "上传数据集不存在或已被清理")
        try:
            upload = load_upload(dataset_id, owner_id)
        except (UploadError, StorageError) as exc:
            raise HTTPException(503, "上传数据集暂时不可用") from exc
        if upload is None:
            raise HTTPException(404, "上传数据集不存在或已被清理")
        meta, metrics = merge_semantics(STORE, owner_id, upload["meta"], upload["metrics"])
        return meta, metrics, upload["duck_path"], "upload"
    registry = get_state().registry
    try:
        meta = registry.get(dataset_id)
    except KeyError as exc:
        raise HTTPException(404, "数据集不存在") from exc
    if not meta.ready:
        raise HTTPException(409, meta.missing_reason or "数据集未就绪")
    meta, metrics = merge_semantics(STORE, owner_id, meta, registry.metrics(dataset_id))
    return meta, metrics, registry.template_path(dataset_id), "builtin"


def _session_dataset_id(session_id: str, owner_id: str) -> str | None:
    state = get_state()
    with state.lock:
        session = state.sessions.get(session_id)
    if session is not None:
        return session.meta.id if session.owner_id == owner_id else None
    row = STORE.get_session(session_id, owner_id)
    return str(row["dataset_id"]) if row else None


def _current_data_version(dataset_id: str, owner_id: str) -> int:
    if not is_upload_id(dataset_id):
        return 0
    record = STORE.get_upload(dataset_id, owner_id)
    return int(record.get("data_version") or 1) if record else 0


def _load_session(session_id: str, owner_id: str = "local") -> SessionState | None:
    """Memory first, then rebuild from SQLite so a restart does not lose the conversation."""
    state = get_state()
    with state.lock:
        session = state.sessions.get(session_id)
    if session is not None:
        if session.owner_id != owner_id:
            return None
        dataset_id = session.meta.id
    else:
        row = STORE.get_session(session_id, owner_id)
        if row is None:
            return None
        dataset_id = str(row["dataset_id"])
    with dataset_lock(dataset_id):
        with state.lock:
            session = state.sessions.get(session_id)
        if session is not None:
            if session.owner_id != owner_id:
                return None
            current_version = _current_data_version(session.meta.id, owner_id)
            if (
                session.data_version != current_version
                and not session.active_turn
            ):
                try:
                    meta, metrics, duck_path, kind = _resolve_dataset(
                        session.meta.id, owner_id
                    )
                except HTTPException:
                    return session
                old_duck = session.duck
                session.meta = meta
                session.metrics = metrics
                session.duck = DuckSession(duck_path, read_only=True)
                session.kind = kind
                session.data_version = current_version
                session.last_spec = None
                session.analysis_context = {}
                old_duck.close()
            state.touch(session)
            return session
        row = STORE.get_session(session_id, owner_id)
        if row is None:
            return None
        try:
            meta, metrics, duck_path, kind = _resolve_dataset(row["dataset_id"], owner_id)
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
            owner_id=owner_id,
            meta=meta,
            metrics=metrics,
            duck=DuckSession(duck_path, read_only=True),
            kind=kind,
            data_version=_current_data_version(str(row["dataset_id"]), owner_id),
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
# Auth
# ---------------------------------------------------------------------------


@ROUTER.post("/auth/login", response_model=schemas.AuthMeOut, responses=schemas.ERROR_RESPONSES)
def login(
    request: schemas.AuthLoginRequest, response: Response, http_request: Request
) -> dict[str, Any]:
    client_ip = _client_ip(http_request)
    _check_login_rate(client_ip, request.code)
    owner = owner_for_code(request.code)
    if owner is None:
        _record_login_failure(client_ip, request.code)
        raise HTTPException(401, "邀请码不正确")
    _clear_login_failures(client_ip, request.code)
    token, expires = issue_token(owner)
    response.headers.append("set-cookie", auth_cookie(token, expires))
    return {"user_id": owner, "expires_at": expires}


@ROUTER.post("/auth/logout", response_model=schemas.OkOut, responses=schemas.ERROR_RESPONSES)
def logout(response: Response) -> dict[str, str]:
    response.headers.append("set-cookie", clear_cookie())
    return {"status": "ok"}


@ROUTER.get("/auth/me", response_model=schemas.AuthMeOut, responses=schemas.ERROR_RESPONSES)
def me(http_request: Request) -> dict[str, Any]:
    return {"user_id": _owner(http_request), "expires_at": None}


# ---------------------------------------------------------------------------
# Health & datasets
# ---------------------------------------------------------------------------


@ROUTER.get("/health", response_model=schemas.HealthOut, responses=schemas.ERROR_RESPONSES)
def health() -> dict[str, Any]:
    state = get_state()
    return {
        "status": "ok",
        "env": SETTINGS.env,
        "auth_required": SETTINGS.auth_required,
        "storage": SETTINGS.storage_provider,
        "upload_mode": SETTINGS.upload_mode,
        "llm": _mode(state),
        "datasets": [
            {"id": meta.id, "ready": meta.ready, "rows": meta.rows} for meta in state.registry.list()
        ],
    }


def _upload_dataset_cards(owner: str, *, limit: int, offset: int) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in STORE.list_uploads_page(owner, limit=limit, offset=offset):
        dataset_id = str(record.get("dataset_id") or record.get("upload_id") or "")
        if not is_upload_id(dataset_id) or dataset_id in seen:
            continue
        seen.add(dataset_id)
        meta_path = UPLOAD_ROOT / dataset_id / "meta.json"
        if meta_path.is_file():
            try:
                loaded = load_upload(dataset_id, owner)
            except (UploadError, StorageError) as exc:
                LOG.warning("skip unavailable upload %s: %s", dataset_id, type(exc).__name__)
                continue
            except Exception as exc:  # noqa: BLE001
                LOG.warning("skip broken upload %s: %s", dataset_id, type(exc).__name__)
                continue
            if loaded is not None:
                cards.append(dataset_payload(loaded["meta"], loaded["metrics"]))
            continue
        # Never restore from TOS on the home-page listing.  Missing local
        # caches become a lightweight placeholder and restore when opened.
        if not storage_enabled(SETTINGS):
            continue
        cards.append(
            {
                "id": dataset_id,
                "name": str(record.get("filename") or dataset_id),
                "subtitle": "上传数据集 · 本地缓存已清理，打开后按需恢复",
                "table": "upload",
                "views": [],
                "rows": 0,
                "anchor": None,
                "capabilities": {"upload": True},
                "time_field": "",
                "time_label": "",
                "grain": "",
                "unit": "",
                "source": "",
                "license": "",
                "ready": True,
                "missing_reason": None,
                "traps": [],
                "columns": [],
                "questions": [],
                "metrics": [],
            }
        )
    return cards


@ROUTER.get("/datasets", response_model=schemas.DatasetListOut, responses=schemas.ERROR_RESPONSES)
def list_datasets(
    http_request: Request,
    upload_limit: int = Query(default=24, ge=1, le=100),
    upload_offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    state = get_state()
    owner = _owner(http_request)
    uploads_total = STORE.count_uploads(owner)
    uploads = _upload_dataset_cards(owner, limit=upload_limit, offset=upload_offset)
    return {
        "mode": _mode(state),
        "datasets": [
            *(dataset_payload(meta, state.registry.metrics(meta.id)) for meta in state.registry.list()),
            *uploads,
        ],
        "uploads_total": uploads_total,
        "uploads_offset": upload_offset,
        "uploads_limit": upload_limit,
        "uploads_has_more": upload_offset + upload_limit < uploads_total,
    }


@ROUTER.delete(
    "/datasets/{dataset_id}",
    response_model=schemas.OkOut,
    responses=schemas.ERROR_RESPONSES,
)
def delete_dataset(dataset_id: str, http_request: Request) -> dict[str, str]:
    owner = _owner(http_request)
    if not is_upload_id(dataset_id):
        raise ApiError(403, "DATASET_NOT_DELETABLE", "内置数据集不支持删除")
    record = STORE.get_upload(dataset_id, owner)
    if record is None:
        raise HTTPException(404, "上传数据集不存在或已被清理")
    with dataset_lock(dataset_id):
        if str(record.get("status") or "") in {"pending", "processing"}:
            raise ApiError(
                409, "DATASET_BUSY", "数据集正在处理中，暂不能删除", {"blocker": "upload"}
            )
        if STORE.has_running_turn_for_dataset(owner, dataset_id):
            raise ApiError(
                409,
                "DATASET_BUSY",
                "该数据集有正在执行的分析，请等待结束后再删除",
                {"blocker": "turn"},
            )
        state = get_state()
        with state.lock:
            cached = [
                session
                for session in state.sessions.values()
                if session.owner_id == owner and session.meta.id == dataset_id
            ]
        if any(session.active_turn for session in cached):
            raise ApiError(
                409,
                "DATASET_BUSY",
                "该数据集有正在执行的分析，请等待结束后再删除",
                {"blocker": "turn"},
            )
        inspection = STORE.get_inspection(owner, dataset_id)
        if inspection and inspection.get("status") in {"pending", "running"}:
            raise ApiError(
                409, "DATASET_BUSY", "数据集正在执行数据巡检，暂不能删除", {"blocker": "inspection"}
            )
        if STORE.execute(
            "SELECT 1 FROM dataset_updates WHERE owner_id = ? AND dataset_id = ? "
            "AND status IN ('pending','processing') LIMIT 1",
            (owner, dataset_id),
        ):
            raise ApiError(
                409, "DATASET_BUSY", "数据集正在更新，请等待更新结束后再删除", {"blocker": "update"}
            )
        with state.lock:
            for session in cached:
                state.sessions.pop(session.session_id, None)
        for session in cached:
            try:
                session.duck.close()
            except Exception:  # noqa: BLE001
                LOG.warning("failed to close session handle for deleted dataset %s", dataset_id)
        try:
            remove_upload_dataset(owner, dataset_id)
        except UploadError as exc:
            raise HTTPException(404, str(exc)) from exc
        except StorageError as exc:
            raise ApiError(
                503, "STORAGE_UNAVAILABLE", "对象存储清理失败，请稍后重试"
            ) from exc
    STORE.audit("", "delete_dataset", f"{dataset_id}:{record.get('filename') or ''}", owner)
    return {"status": "deleted"}


def _refresh_sessions_for_dataset(owner: str, dataset_id: str) -> None:
    state = get_state()
    candidates = [
        session
        for session in list(state.sessions.values())
        if session.owner_id == owner and session.meta.id == dataset_id and not session.active_turn
    ]
    for session in candidates:
        try:
            meta, metrics, _, _ = _resolve_dataset(dataset_id, owner)
        except HTTPException:
            continue
        session.meta = meta
        session.metrics = metrics


@ROUTER.get(
    "/datasets/{dataset_id}/semantics",
    response_model=schemas.SemanticsOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_dataset_semantics(dataset_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    _resolve_dataset(dataset_id, owner)
    return list_semantics(STORE, owner, dataset_id)


@ROUTER.post(
    "/datasets/{dataset_id}/terms",
    response_model=schemas.TermOut,
    responses=schemas.ERROR_RESPONSES,
)
def create_term(
    dataset_id: str, request: schemas.TermCreateRequest, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    meta, metrics, _, _ = _resolve_dataset(dataset_id, owner)
    try:
        term, definition, metric_id = validate_term(
            meta, metrics, request.term, request.definition, request.metric_id
        )
    except SemanticsError as exc:
        raise HTTPException(400, str(exc)) from exc
    if len(STORE.list_terms(owner, dataset_id)) >= 50 and not any(
        item["term"] == term for item in STORE.list_terms(owner, dataset_id)
    ):
        raise HTTPException(400, "术语数量已达上限")
    record = STORE.add_term(owner, dataset_id, term, definition, metric_id)
    STORE.audit("", "create_term", f"{dataset_id}:{term}", owner)
    _refresh_sessions_for_dataset(owner, dataset_id)
    return record


@ROUTER.delete(
    "/datasets/{dataset_id}/terms/{term_id}",
    response_model=schemas.OkOut,
    responses=schemas.ERROR_RESPONSES,
)
def remove_term(dataset_id: str, term_id: str, http_request: Request) -> dict[str, str]:
    owner = _owner(http_request)
    if not STORE.delete_term(term_id, owner, dataset_id):
        raise HTTPException(404, "术语不存在")
    STORE.audit("", "delete_term", f"{dataset_id}:{term_id}", owner)
    _refresh_sessions_for_dataset(owner, dataset_id)
    return {"status": "deleted"}


@ROUTER.post(
    "/datasets/{dataset_id}/custom-metrics",
    response_model=schemas.CustomMetricOut,
    responses=schemas.ERROR_RESPONSES,
)
def create_custom_metric(
    dataset_id: str, request: schemas.CustomMetricCreateRequest, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    meta, metrics, _, _ = _resolve_dataset(dataset_id, owner)
    if len(STORE.list_custom_metrics(owner, dataset_id)) >= 20:
        raise HTTPException(400, "自定义指标数量已达上限")
    if any(item.get("name") == request.name.strip() for item in STORE.list_custom_metrics(owner, dataset_id)):
        raise HTTPException(409, "已存在同名自定义指标")
    try:
        metric = make_custom_metric(
            meta,
            metrics,
            request.name,
            request.formula,
            fmt=request.format,
            chart=request.default_chart,
            caveats=request.caveats,
            synonyms=request.synonyms,
        )
    except (SemanticsError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    record = STORE.add_custom_metric(
        {
            "metric_id": metric.id,
            "owner_id": owner,
            "dataset_id": dataset_id,
            "name": metric.name,
            "source": metric.source,
            "formula": metric.formula or {},
            "format": metric.format,
            "default_chart": metric.default_chart,
            "caveats": metric.caveats,
            "synonyms": metric.synonyms,
        }
    )
    STORE.audit("", "create_custom_metric", f"{dataset_id}:{metric.id}", owner)
    _refresh_sessions_for_dataset(owner, dataset_id)
    return record


@ROUTER.delete(
    "/datasets/{dataset_id}/custom-metrics/{metric_id}",
    response_model=schemas.OkOut,
    responses=schemas.ERROR_RESPONSES,
)
def remove_custom_metric(dataset_id: str, metric_id: str, http_request: Request) -> dict[str, str]:
    owner = _owner(http_request)
    if STORE.get_custom_metric(metric_id, owner) is None:
        raise HTTPException(404, "自定义指标不存在")
    if any(term.get("metric_id") == metric_id for term in STORE.list_terms(owner, dataset_id)):
        raise HTTPException(409, "该指标仍被业务术语引用，请先删除对应术语")
    if not STORE.delete_custom_metric(metric_id, owner, dataset_id):
        raise HTTPException(404, "自定义指标不存在")
    STORE.audit("", "delete_custom_metric", f"{dataset_id}:{metric_id}", owner)
    _refresh_sessions_for_dataset(owner, dataset_id)
    return {"status": "deleted"}


# ---------------------------------------------------------------------------
# Uploads & sessions
# ---------------------------------------------------------------------------


@ROUTER.post("/uploads", response_model=schemas.UploadOut, responses=schemas.ERROR_RESPONSES)
async def upload(http_request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
    owner = _owner(http_request)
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
        result = save_upload_file(filename, temp_path, owner_id=owner)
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
    if STORE.get_upload(result["upload_id"], owner) is None:
        STORE.register_upload(
            result["upload_id"],
            owner,
            filename,
            "",
            status="ok",
            dataset_id=result["upload_id"],
            kind="single",
        )
    return {"upload_id": result["upload_id"], "dataset": dataset_payload(meta, metrics)}


def _upload_out(upload: dict[str, Any], owner: str) -> dict[str, Any]:
    dataset = None
    dataset_id = upload.get("dataset_id") or upload.get("upload_id")
    if upload.get("status") == "ok":
        loaded = load_upload(str(dataset_id), owner)
        if loaded is not None:
            dataset = dataset_payload(loaded["meta"], loaded["metrics"])
    return {
        "upload_id": upload.get("upload_id"),
        "status": upload.get("status"),
        "filename": upload.get("filename"),
        "dataset": dataset,
        "error": upload.get("error"),
    }


@ROUTER.post("/uploads/presign", response_model=schemas.PresignOut, responses=schemas.ERROR_RESPONSES)
def upload_presign(request: schemas.PresignRequest, http_request: Request) -> dict[str, Any]:
    try:
        return presign_upload(_owner(http_request), request.filename, request.size)
    except UploadError as exc:
        raise HTTPException(409, str(exc)) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc


@ROUTER.post(
    "/uploads/{upload_id}/complete",
    response_model=schemas.UploadJobOut,
    status_code=202,
    responses=schemas.ERROR_RESPONSES,
)
def upload_complete(upload_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    upload = STORE.get_upload(upload_id, owner)
    if upload is None:
        raise HTTPException(404, "上传任务不存在")
    try:
        ready = submit_upload(upload_id, owner)
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    if not ready:
        raise HTTPException(409, "上传文件尚未到达 TOS 或任务状态不可提交")
    return _upload_out(STORE.get_upload(upload_id, owner) or upload, owner)


@ROUTER.get(
    "/uploads/{upload_id}", response_model=schemas.UploadJobOut, responses=schemas.ERROR_RESPONSES
)
def upload_status(upload_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    upload = STORE.get_upload(upload_id, owner)
    if upload is None:
        raise HTTPException(404, "上传任务不存在")
    return _upload_out(upload, owner)


def _project_payload(owner: str, project_id: str, *, include_targets: bool = False) -> dict[str, Any]:
    project = STORE.get_upload(project_id, owner)
    if project is None or project.get("kind") != "project":
        raise HTTPException(404, "上传项目不存在")
    files = STORE.list_upload_files(project_id, owner)
    file_payloads = []
    for item in files:
        payload = {
            "file_id": item["file_id"],
            "filename": item.get("filename"),
            "table_name": item["table_name"],
            "status": item["status"],
            "rows": item.get("rows") or 0,
            "error": item.get("error"),
        }
        if include_targets:
            payload["upload_url"] = None
            payload["headers"] = None
            payload["direct"] = None
        file_payloads.append(payload)
    return {
        "project_id": project_id,
        "name": project.get("filename"),
        "status": project.get("status"),
        "files": file_payloads,
        "primary_table": project.get("primary_table"),
        "relations_confirmed": bool(project.get("relations_confirmed")),
        "needs_relations": project.get("kind") == "project"
        and project.get("status") == "ok"
        and not bool(project.get("relations_confirmed")),
        "error": project.get("error"),
    }


def _project_error(exc: ProjectError) -> ApiError:
    return ApiError(exc.status, exc.code, str(exc), exc.details or None)


def _project_summary(project: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_id": project.get("upload_id"),
        "name": project.get("filename"),
        "status": project.get("status"),
        "needs_relations": project.get("kind") == "project"
        and project.get("status") == "ok"
        and not bool(project.get("relations_confirmed")),
        "error": project.get("error"),
        "created_at": project.get("created_at"),
    }


@ROUTER.get(
    "/upload-projects",
    response_model=schemas.UploadProjectListOut,
    responses=schemas.ERROR_RESPONSES,
)
def list_upload_projects(
    http_request: Request,
    scope: str = Query(default="unconfirmed", max_length=32),
) -> dict[str, Any]:
    if scope != "unconfirmed":
        raise ApiError(400, "BAD_SCOPE", "目前只支持 scope=unconfirmed")
    owner = _owner(http_request)
    return {
        "projects": [
            _project_summary(project)
            for project in STORE.list_unconfirmed_projects(owner)
        ]
    }


@ROUTER.post(
    "/upload-projects",
    response_model=schemas.UploadProjectOut,
    responses=schemas.ERROR_RESPONSES,
)
def create_upload_project(
    request: schemas.UploadProjectCreateRequest, http_request: Request
) -> dict[str, Any]:
    try:
        result = create_project(
            _owner(http_request),
            request.name or "",
            [item.model_dump() for item in request.files],
        )
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    files = result.pop("files", [])
    payload = _project_payload(_owner(http_request), result["project_id"])
    payload["files"] = files
    return payload


@ROUTER.post(
    "/upload-projects/{project_id}/files/{file_id}",
    response_model=schemas.ProjectFileOut,
    responses=schemas.ERROR_RESPONSES,
)
async def upload_project_file(
    project_id: str,
    file_id: str,
    http_request: Request,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    owner = _owner(http_request)
    suffix = Path(file.filename or "upload.csv").suffix.lower() or ".csv"
    incoming = SETTINGS.data_dir / "uploads" / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    temp_path = incoming / f"{uuid4().hex}{suffix}"
    limit = SETTINGS.max_upload_mb * 1024 * 1024
    received = 0
    try:
        with temp_path.open("wb") as sink:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > limit:
                    raise ApiError(
                        413,
                        "FILE_TOO_LARGE",
                        f"文件超过 {SETTINGS.max_upload_mb}MB 上限",
                        {"max_mb": SETTINGS.max_upload_mb, "received": received},
                    )
                sink.write(chunk)
        if received == 0:
            raise ApiError(400, "EMPTY_FILE", "文件为空")
        try:
            direct_upload(owner, project_id, file_id, temp_path, file.filename or "upload.csv")
        except ProjectError as exc:
            raise _project_error(exc) from exc
    finally:
        temp_path.unlink(missing_ok=True)
    record = STORE.get_upload_file(project_id, file_id, owner)
    if record is None:
        raise HTTPException(404, "项目文件不存在")
    return {
        "file_id": record["file_id"],
        "filename": record.get("filename"),
        "table_name": record["table_name"],
        "status": record["status"],
        "rows": record.get("rows") or 0,
        "error": record.get("error"),
    }


@ROUTER.post(
    "/upload-projects/{project_id}/complete",
    response_model=schemas.UploadProjectOut,
    status_code=202,
    responses=schemas.ERROR_RESPONSES,
)
def complete_upload_project(project_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    try:
        complete_project(owner, project_id)
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    return _project_payload(owner, project_id)


@ROUTER.get(
    "/upload-projects/{project_id}",
    response_model=schemas.UploadProjectOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_upload_project(project_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    project = STORE.get_upload(project_id, owner)
    if project is None or project.get("kind") != "project":
        raise HTTPException(404, "上传项目不存在")
    try:
        ensure_project_folder(project_id, owner)
    except StorageError:
        LOG.warning("project restore unavailable: %s", project_id)
    return _project_payload(owner, project_id)


@ROUTER.delete(
    "/upload-projects/{project_id}",
    response_model=schemas.OkOut,
    responses=schemas.ERROR_RESPONSES,
)
def delete_upload_project(project_id: str, http_request: Request) -> dict[str, str]:
    owner = _owner(http_request)
    with dataset_lock(project_id):
        if STORE.has_running_turn_for_dataset(owner, project_id):
            raise ApiError(409, "PROJECT_BUSY", "项目有正在执行的分析，暂不能清理", {"blocker": "turn"})
        inspection = STORE.get_inspection(owner, project_id)
        if inspection and inspection.get("status") in {"pending", "running"}:
            raise ApiError(409, "PROJECT_BUSY", "项目正在执行数据巡检，暂不能清理", {"blocker": "inspection"})
        try:
            discard_project(owner, project_id)
        except ProjectError as exc:
            raise _project_error(exc) from exc
        except StorageError as exc:
            raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    return {"status": "deleted"}


@ROUTER.get(
    "/upload-projects/{project_id}/relations",
    response_model=schemas.RelationSuggestionListOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_project_relations(
    project_id: str,
    http_request: Request,
    primary: str | None = Query(default=None, max_length=64),
) -> dict[str, Any]:
    owner = _owner(http_request)
    project = STORE.get_upload(project_id, owner)
    if project is None or project.get("kind") != "project":
        raise HTTPException(404, "上传项目不存在")
    try:
        ensure_project_folder(project_id, owner)
        return suggest_relations(owner, project_id, primary)
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc


def _ensure_relation_change_allowed(owner: str, project_id: str) -> None:
    project = STORE.get_upload(project_id, owner)
    if project is None or project.get("kind") != "project":
        raise ApiError(404, "NOT_FOUND", "上传项目不存在")
    blockers: list[str] = []
    if STORE.list_terms(owner, project_id):
        blockers.append("terms")
    if STORE.list_custom_metrics(owner, project_id):
        blockers.append("custom_metrics")
    if STORE.list_examples(owner, project_id):
        blockers.append("fewshot_examples")
    if STORE.list_planner_notes(owner, project_id, "approved"):
        blockers.append("planner_notes")
    if any(card.get("dataset_id") == project_id for card in STORE.list_cards(owner)):
        blockers.append("boards")
    if blockers:
        labels = {
            "terms": "业务术语",
            "custom_metrics": "自定义口径",
            "fewshot_examples": "Planner 示例",
            "planner_notes": "Planner 易错提醒",
            "boards": "看板卡片",
        }
        raise ApiError(
            409,
            "PROJECT_RELATIONS_LOCKED",
            "项目已有" + "、".join(labels[item] for item in blockers) + "，不能修改关联关系",
            {"blockers": blockers},
        )
    if STORE.has_running_turn_for_dataset(owner, project_id):
        raise ApiError(
            409,
            "PROJECT_BUSY",
            "项目有正在执行的分析，请等待结束后再修改关联",
            {"blocker": "turn"},
        )
    inspection = STORE.get_inspection(owner, project_id)
    if inspection and inspection.get("status") in {"pending", "running"}:
        raise ApiError(
            409,
            "PROJECT_BUSY",
            "项目正在执行数据巡检，请稍后再修改关联",
            {"blocker": "inspection"},
        )
    state = get_state()
    with state.lock:
        active = [
            session
            for session in state.sessions.values()
            if session.owner_id == owner
            and session.meta.id == project_id
            and session.active_turn
        ]
        if active:
            raise ApiError(
                409,
                "PROJECT_BUSY",
                "项目有正在执行的分析，请等待结束后再修改关联",
                {"blocker": "turn"},
            )
        idle = [
            session
            for session in state.sessions.values()
            if session.owner_id == owner and session.meta.id == project_id
        ]
        for session in idle:
            state.sessions.pop(session.session_id, None)
    for session in idle:
        session.duck.close()


@ROUTER.post(
    "/upload-projects/{project_id}/relations/preview",
    response_model=schemas.RelationSuggestionOut,
    responses=schemas.ERROR_RESPONSES,
)
def preview_project_relation(
    project_id: str,
    request: schemas.RelationPreviewRequest,
    http_request: Request,
) -> dict[str, Any]:
    owner = _owner(http_request)
    project = STORE.get_upload(project_id, owner)
    if project is None or project.get("kind") != "project":
        raise ApiError(404, "NOT_FOUND", "上传项目不存在")
    try:
        ensure_project_folder(project_id, owner)
        return preview_relation(
            owner,
            project_id,
            request.primary_table,
            request.left_column,
            request.right_table,
            request.right_column,
        )
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc


@ROUTER.post(
    "/upload-projects/{project_id}/relations",
    response_model=schemas.UploadProjectOut,
    responses=schemas.ERROR_RESPONSES,
)
def confirm_project_relations_endpoint(
    project_id: str,
    request: schemas.RelationsConfirmRequest,
    http_request: Request,
) -> dict[str, Any]:
    owner = _owner(http_request)
    with dataset_lock(project_id):
        _ensure_relation_change_allowed(owner, project_id)
        try:
            ensure_project_folder(project_id, owner)
            confirm_project_relations(
                owner,
                project_id,
                request.primary_table,
                [item.model_dump() for item in request.relations],
            )
        except ProjectError as exc:
            raise _project_error(exc) from exc
        except StorageError as exc:
            raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    return _project_payload(owner, project_id)


@ROUTER.get(
    "/datasets/{dataset_id}/update-targets",
    response_model=schemas.UpdateTargetsOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_update_targets(dataset_id: str, http_request: Request) -> dict[str, Any]:
    try:
        return update_targets(_owner(http_request), dataset_id)
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc


@ROUTER.post(
    "/datasets/{dataset_id}/updates",
    response_model=schemas.DatasetUpdateOut,
    responses=schemas.ERROR_RESPONSES,
)
def create_dataset_update(
    dataset_id: str,
    request: schemas.DatasetUpdateCreateRequest,
    http_request: Request,
) -> dict[str, Any]:
    owner = _owner(http_request)
    try:
        result = create_update(
            owner,
            dataset_id,
            [item.model_dump() for item in request.files],
        )
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    record = STORE.get_upload(dataset_id, owner)
    return {
        **result,
        "data_version": int(record.get("data_version") or 1) if record else None,
    }


@ROUTER.post(
    "/datasets/{dataset_id}/updates/{update_id}/files/{file_id}",
    response_model=schemas.UpdateFileOut,
    responses=schemas.ERROR_RESPONSES,
)
async def upload_dataset_update_file(
    dataset_id: str,
    update_id: str,
    file_id: str,
    http_request: Request,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    owner = _owner(http_request)
    suffix = Path(file.filename or "update.csv").suffix.lower() or ".csv"
    incoming = SETTINGS.data_dir / "uploads" / ".incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    temp_path = incoming / f"{uuid4().hex}{suffix}"
    limit = SETTINGS.max_upload_mb * 1024 * 1024
    received = 0
    try:
        with temp_path.open("wb") as sink:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > limit:
                    raise ApiError(
                        413,
                        "FILE_TOO_LARGE",
                        f"文件超过 {SETTINGS.max_upload_mb}MB 上限",
                        {"max_mb": SETTINGS.max_upload_mb, "received": received},
                    )
                sink.write(chunk)
        if received == 0:
            raise ApiError(400, "EMPTY_FILE", "文件为空")
        try:
            direct_upload_update(
                owner,
                dataset_id,
                update_id,
                file_id,
                temp_path,
                file.filename or "update.csv",
            )
        except ProjectError as exc:
            raise _project_error(exc) from exc
    finally:
        temp_path.unlink(missing_ok=True)
    record = STORE.get_dataset_update_file(update_id, file_id, owner)
    if record is None:
        raise ApiError(404, "NOT_FOUND", "更新文件不存在")
    return {
        "file_id": record["file_id"],
        "filename": record.get("filename"),
        "target_table": record["target_table"],
        "mode": record["mode"],
        "key_columns": json.loads(record.get("key_columns_json") or "[]"),
        "status": record["status"],
        "rows": record.get("rows") or 0,
        "error": record.get("error"),
    }


@ROUTER.post(
    "/datasets/{dataset_id}/updates/{update_id}/complete",
    response_model=schemas.DatasetUpdateOut,
    status_code=202,
    responses=schemas.ERROR_RESPONSES,
)
def complete_dataset_update(
    dataset_id: str, update_id: str, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    try:
        complete_update(owner, dataset_id, update_id)
    except ProjectError as exc:
        raise _project_error(exc) from exc
    except StorageError as exc:
        raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
    try:
        return update_payload(owner, dataset_id, update_id)
    except ProjectError as exc:
        raise _project_error(exc) from exc


@ROUTER.get(
    "/datasets/{dataset_id}/updates/{update_id}",
    response_model=schemas.DatasetUpdateOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_dataset_update(
    dataset_id: str, update_id: str, http_request: Request
) -> dict[str, Any]:
    try:
        return update_payload(_owner(http_request), dataset_id, update_id)
    except ProjectError as exc:
        raise _project_error(exc) from exc


@ROUTER.get(
    "/datasets/{dataset_id}/updates",
    response_model=schemas.DatasetUpdateListOut,
    responses=schemas.ERROR_RESPONSES,
)
def list_dataset_updates(dataset_id: str, http_request: Request) -> dict[str, Any]:
    try:
        return {"updates": list_updates(_owner(http_request), dataset_id)}
    except ProjectError as exc:
        raise _project_error(exc) from exc


def _inspection_payload(record: dict[str, Any] | None) -> dict[str, Any]:
    record = record or {"status": "pending", "findings": []}
    return {
        "status": record.get("status", "pending"),
        "findings": record.get("findings") or [],
        "error": record.get("error"),
        "updated_at": record.get("updated_at"),
    }


@ROUTER.get(
    "/datasets/{dataset_id}/inspection",
    response_model=schemas.InspectionOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_dataset_inspection(dataset_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    _resolve_dataset(dataset_id, owner)
    record = STORE.get_inspection(owner, dataset_id)
    if record is None and SETTINGS.inspection_enabled:
        record = schedule_inspection(
            owner, dataset_id, lambda: _resolve_dataset(dataset_id, owner)
        )
    return _inspection_payload(record)


@ROUTER.post(
    "/datasets/{dataset_id}/inspection/refresh",
    response_model=schemas.InspectionOut,
    responses=schemas.ERROR_RESPONSES,
)
def refresh_dataset_inspection(dataset_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    _resolve_dataset(dataset_id, owner)
    record = schedule_inspection(
        owner, dataset_id, lambda: _resolve_dataset(dataset_id, owner), force=True
    )
    return _inspection_payload(record)


@ROUTER.post("/sessions", response_model=schemas.SessionOut, responses=schemas.ERROR_RESPONSES)
def create_session(request: schemas.CreateSessionRequest, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    state = get_state()
    with dataset_lock(request.dataset_id):
        upload = STORE.get_upload(request.dataset_id, owner)
        if upload is not None and upload.get("kind") == "project" and not upload.get("relations_confirmed"):
            raise ApiError(
                409,
                "PROJECT_RELATIONS_UNCONFIRMED",
                "请先确认项目的表关联关系",
                {"project_id": request.dataset_id},
            )
        meta, metrics, duck_path, kind = _resolve_dataset(request.dataset_id, owner)
        session_id = STORE.add_session(meta.id, meta.name, kind, owner)
        duck = DuckSession(duck_path, read_only=True)
        session = SessionState(
            session_id=session_id,
            owner_id=owner,
            meta=meta,
            metrics=metrics,
            duck=duck,
            kind=kind,
            data_version=_current_data_version(meta.id, owner),
        )
        state.touch(session)
        state.evict()
        STORE.audit(session_id, "create_session", f"{kind}:{meta.id}", owner)
    if SETTINGS.inspection_enabled:
        try:
            from .inspection_service import schedule_inspection

            schedule_inspection(owner, meta.id, lambda: _resolve_dataset(meta.id, owner))
        except Exception:  # noqa: BLE001 - inspection is a sidecar, not a prerequisite
            LOG.exception("could not schedule inspection for %s", meta.id)
    return _session_payload(state, session)


@ROUTER.get(
    "/sessions",
    response_model=schemas.SessionListOut,
    responses=schemas.ERROR_RESPONSES,
)
def list_sessions(
    http_request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    owner = _owner(http_request)
    return {"sessions": STORE.list_sessions(owner, limit)}


@ROUTER.patch(
    "/sessions/{session_id}",
    response_model=schemas.SessionPinOut,
    responses=schemas.ERROR_RESPONSES,
)
def update_session(
    session_id: str,
    request: schemas.SessionPinRequest,
    http_request: Request,
) -> dict[str, Any]:
    owner = _owner(http_request)
    row = STORE.set_session_pinned(session_id, request.pinned, owner)
    if row is None:
        raise HTTPException(404, "会话不存在或已过期")
    STORE.audit(session_id, "pin_session" if request.pinned else "unpin_session", "updated", owner)
    return {"session_id": session_id, "pinned_at": row.get("pinned_at")}


@ROUTER.delete(
    "/sessions/{session_id}",
    response_model=schemas.SessionDeleteOut,
    responses=schemas.ERROR_RESPONSES,
)
def delete_session(session_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    state = get_state()
    row = STORE.get_session(session_id, owner)
    if row is None:
        raise HTTPException(404, "会话不存在或已过期")
    dataset_id = str(row["dataset_id"])
    with dataset_lock(dataset_id):
        with state.lock:
            cached = state.sessions.get(session_id)
        if cached is not None and cached.owner_id == owner and cached.active_turn:
            raise ApiError(
                409,
                "SESSION_BUSY",
                "当前对话仍在分析，请等待结束后再删除",
                {"blocker": "turn"},
            )
        if STORE.session_has_running_turn(session_id, owner):
            raise ApiError(
                409,
                "SESSION_BUSY",
                "当前对话仍在分析，请等待结束后再删除",
                {"blocker": "turn"},
            )
        deleted = STORE.delete_session(session_id, owner)
        if not deleted:
            raise HTTPException(404, "会话不存在或已过期")
        with state.lock:
            cached = state.sessions.pop(session_id, None)
        if cached is not None:
            cached.duck.close()
    STORE.audit(session_id, "delete_session", "deleted", owner)
    return {"status": "deleted"}


@ROUTER.get(
    "/sessions/{session_id}",
    response_model=schemas.SessionOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_session(session_id: str, http_request: Request) -> dict[str, Any]:
    session = _load_session(session_id, _owner(http_request))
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
    http_request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Chronological turn summaries so a refreshed page can rebuild the conversation."""
    if STORE.get_session(session_id, _owner(http_request)) is None:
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
def chat_stream(request: schemas.ChatRequest, http_request: Request) -> StreamingResponse:
    owner = _owner(http_request)
    state = get_state()
    dataset_id = _session_dataset_id(request.session_id, owner)
    lock = dataset_lock(dataset_id) if dataset_id else nullcontext()
    with lock:
        session = _load_session(request.session_id, owner)
        if session is None:
            raise HTTPException(404, "会话不存在或已过期")
        # Terms/custom metrics can change while a session is warm; refresh before
        # planning so the next turn sees the owner's latest semantics.
        try:
            fresh_meta, fresh_metrics, _, _ = _resolve_dataset(session.meta.id, owner)
            with session.turn_lock:
                session.meta = fresh_meta
                session.metrics = fresh_metrics
        except HTTPException:
            pass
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
            owner_id=owner,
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
                row = STORE.get_session(session.session_id, owner)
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
def get_turn(turn_id: str, http_request: Request) -> dict[str, Any]:
    record = STORE.get_turn(turn_id, _owner(http_request))
    if record is None:
        raise HTTPException(404, "查询不存在")
    return record


def _chart_labels(chart: Any) -> dict[str, str]:
    if isinstance(chart, dict):
        labels = chart.get("labels")
        if isinstance(labels, dict):
            return {str(key): str(value) for key, value in labels.items()}
        nested = chart.get("chart")
        if isinstance(nested, dict) and isinstance(nested.get("labels"), dict):
            return {str(key): str(value) for key, value in nested["labels"].items()}
    return {}


def _export_turn(turn_id: str, owner: str, fmt: str, step_id: str | None) -> FileResponse:
    from .project_uploads import ensure_project_folder

    turn = STORE.get_turn(turn_id, owner)
    if turn is None:
        raise ApiError(404, "NOT_FOUND", "查询不存在")
    session = STORE.get_session(str(turn.get("session_id") or ""), owner)
    if session is None:
        raise ApiError(404, "NOT_FOUND", "原始会话不存在")
    spec = turn.get("spec")
    labels = _chart_labels(turn.get("chart"))
    if step_id:
        step = next((item for item in (turn.get("steps") or []) if item.get("step_id") == step_id), None)
        if step is None:
            raise ApiError(404, "STEP_NOT_FOUND", "分析步骤不存在")
        spec = step.get("spec")
        labels = _chart_labels(step.get("chart"))
    if not isinstance(spec, dict):
        raise ApiError(409, "EXPORT_NO_SPEC", "该查询没有可复用的口径")
    dataset_id = str(session["dataset_id"])
    if dataset_id.startswith("up_"):
        ensure_project_folder(dataset_id, owner)
    with dataset_lock(dataset_id):
        try:
            meta, metrics, duck_path, _ = _resolve_dataset(dataset_id, owner)
            exported = export_spec(
                meta,
                metrics,
                duck_path,
                QuerySpec(**spec),
                fmt=fmt,
                labels=labels,
                base_name=f"query-{turn_id}",
            )
        except ExportError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details) from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ApiError(503, "EXPORT_FAILED", f"导出失败：{type(exc).__name__}") from exc
    STORE.audit(str(turn.get("session_id") or ""), "export_turn", f"{turn_id}:{fmt}:{exported.rows}", owner)
    return FileResponse(
        exported.path,
        media_type=exported.media_type,
        filename=exported.filename,
        background=BackgroundTask(shutil.rmtree, exported.path.parent, ignore_errors=True),
    )


def _export_card(card_id: str, owner: str, fmt: str) -> FileResponse:
    from .project_uploads import ensure_project_folder

    card = STORE.get_card(card_id, owner)
    if card is None:
        raise ApiError(404, "NOT_FOUND", "卡片不存在")
    spec = card.get("spec")
    if not isinstance(spec, dict):
        raise ApiError(409, "EXPORT_NO_SPEC", "该卡片没有可复用的口径")
    dataset_id = str(card.get("dataset_id") or "")
    if not dataset_id:
        raise ApiError(409, "EXPORT_NO_SPEC", "卡片缺少数据集")
    if dataset_id.startswith("up_"):
        ensure_project_folder(dataset_id, owner)
    with dataset_lock(dataset_id):
        try:
            meta, metrics, duck_path, _ = _resolve_dataset(dataset_id, owner)
            exported = export_spec(
                meta,
                metrics,
                duck_path,
                QuerySpec(**spec),
                fmt=fmt,
                labels=_chart_labels(card.get("chart")),
                base_name=f"card-{card_id}",
            )
        except ExportError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details) from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ApiError(503, "EXPORT_FAILED", f"导出失败：{type(exc).__name__}") from exc
    STORE.audit("", "export_card", f"{card_id}:{fmt}:{exported.rows}", owner)
    return FileResponse(
        exported.path,
        media_type=exported.media_type,
        filename=exported.filename,
        background=BackgroundTask(shutil.rmtree, exported.path.parent, ignore_errors=True),
    )


@ROUTER.get("/turns/{turn_id}/export")
def export_turn(
    turn_id: str,
    http_request: Request,
    fmt: str = Query(default="csv", alias="format", pattern="^(csv|xlsx)$"),
    step_id: str | None = Query(default=None, max_length=32),
) -> FileResponse:
    return _export_turn(turn_id, _owner(http_request), fmt, step_id)


@ROUTER.get("/boards/{card_id}/export")
def export_card_full(
    card_id: str,
    http_request: Request,
    fmt: str = Query(default="csv", alias="format", pattern="^(csv|xlsx)$"),
) -> FileResponse:
    return _export_card(card_id, _owner(http_request), fmt)


def _create_example_candidate(turn: dict[str, Any], owner: str) -> str | None:
    """Create a pending Planner example from a successful, approved-up turn.

    The thumbs-up is an insight signal, so this only stages a candidate. A human
    must approve it in the example library before it can enter a prompt.
    """
    try:
        session = STORE.get_session(str(turn.get("session_id") or ""), owner)
        if session is None or turn.get("status") != "ok" or not turn.get("spec"):
            return None
        meta, metrics, _, _ = _resolve_dataset(str(session["dataset_id"]), owner)
        spec = QuerySpec(**turn["spec"])
        resolved = resolve_spec(spec, meta, metrics)
        compiled = compile_spec(resolved, meta, metrics)
        guard = guard_sql(compiled.sql, allowed_tables_for(meta))
        if not guard.ok:
            return None
        record = STORE.add_example_candidate(
            owner,
            meta.id,
            str(turn["turn_id"]),
            str(turn.get("question") or ""),
            resolved.model_dump(mode="json"),
        )
        return str(record.get("status") or "pending")
    except Exception:  # noqa: BLE001 - feedback must not fail because example staging failed
        LOG.exception("could not stage example from turn %s", turn.get("turn_id"))
        return None


def _create_planner_note(
    turn: dict[str, Any],
    owner: str,
    *,
    reason: str,
    error_code: str | None = None,
    error_message: str | None = None,
    note: str | None = None,
) -> str | None:
    """Stage a negative-memory candidate; it still requires explicit approval."""
    try:
        session = STORE.get_session(str(turn.get("session_id") or ""), owner)
        if session is None or not turn.get("question"):
            return None
        record = STORE.add_planner_note(
            owner,
            str(session["dataset_id"]),
            str(turn["turn_id"]),
            str(turn.get("question") or ""),
            reason=reason,
            spec=turn.get("spec") if isinstance(turn.get("spec"), dict) else None,
            error_code=error_code or str(turn.get("status") or "UNKNOWN"),
            error_message=error_message or (str(turn.get("error") or "") or None),
            note=note,
        )
        return str(record.get("status") or "pending")
    except Exception:  # noqa: BLE001 - feedback must not fail because note staging failed
        LOG.exception("could not stage planner note from turn %s", turn.get("turn_id"))
        return None


@ROUTER.post(
    "/turns/{turn_id}/feedback",
    response_model=schemas.FeedbackOut,
    responses=schemas.ERROR_RESPONSES,
)
def feedback(
    turn_id: str, request: schemas.FeedbackRequest, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    turn = STORE.get_turn(turn_id, owner)
    if turn is None:
        raise HTTPException(404, "查询不存在")
    STORE.update_turn(turn_id, feedback=request.value)
    if request.value == "down":
        STORE.reject_examples_for_turn(turn_id, owner)
        feedback_note = (request.note or "").strip()
        note_status = _create_planner_note(
            turn,
            owner,
            reason="feedback_down",
            error_code="FEEDBACK_DOWN",
            error_message=feedback_note or "用户反馈该结果不准确",
            note=feedback_note or "用户反馈结果不准确，复核此问题与修正后的查询计划",
        )
        STORE.audit(str(turn.get("session_id") or ""), "feedback", f"{turn_id}:{request.value}", owner)
        return {
            "status": "ok",
            "example_status": "rejected",
            "note_status": note_status,
        }
    example_status = _create_example_candidate(turn, owner)
    STORE.audit(str(turn.get("session_id") or ""), "feedback", f"{turn_id}:{request.value}", owner)
    return {"status": "ok", "example_status": example_status}


@ROUTER.get(
    "/examples",
    response_model=schemas.ExampleListOut,
    responses=schemas.ERROR_RESPONSES,
)
def list_examples(
    http_request: Request,
    dataset_id: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None, max_length=20),
) -> dict[str, Any]:
    if status and status not in {"pending", "approved", "rejected"}:
        raise HTTPException(400, "示例状态非法")
    examples = STORE.list_examples(_owner(http_request), dataset_id, status)
    return {"examples": examples, "count": len(examples)}


@ROUTER.post(
    "/examples/{example_id}/approve",
    response_model=schemas.ExampleOut,
    responses=schemas.ERROR_RESPONSES,
)
def approve_example(example_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    example = STORE.get_example(example_id, owner)
    if example is None:
        raise HTTPException(404, "示例不存在")
    turn = STORE.get_turn(str(example.get("turn_id") or ""), owner)
    if turn is None or turn.get("status") != "ok" or turn.get("feedback") != "up":
        raise HTTPException(409, "只有点赞且成功的分析才能保存为示例")
    if not isinstance(example.get("spec"), dict):
        raise HTTPException(409, "示例缺少可复用口径")
    try:
        meta, metrics, _, _ = _resolve_dataset(str(example["dataset_id"]), owner)
        spec = QuerySpec(**example["spec"])
        resolved = resolve_spec(spec, meta, metrics)
        compiled = compile_spec(resolved, meta, metrics)
        guard = guard_sql(compiled.sql, allowed_tables_for(meta))
        if not guard.ok:
            raise HTTPException(409, f"示例口径已失效：{guard.reason}")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(409, f"示例口径无法通过校验：{type(exc).__name__}") from exc
    STORE.set_example_status(example_id, owner, "approved")
    STORE.audit("", "approve_example", example_id, owner)
    updated = STORE.get_example(example_id, owner) or example
    return updated


@ROUTER.post(
    "/examples/{example_id}/reject",
    response_model=schemas.ExampleOut,
    responses=schemas.ERROR_RESPONSES,
)
def reject_example(example_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    if STORE.get_example(example_id, owner) is None:
        raise HTTPException(404, "示例不存在")
    STORE.set_example_status(example_id, owner, "rejected")
    STORE.audit("", "reject_example", example_id, owner)
    return STORE.get_example(example_id, owner) or {}


@ROUTER.get(
    "/planner-notes",
    response_model=schemas.PlannerNoteListOut,
    responses=schemas.ERROR_RESPONSES,
)
def list_planner_notes(
    http_request: Request,
    dataset_id: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None, max_length=20),
) -> dict[str, Any]:
    if status and status not in {"pending", "approved", "rejected"}:
        raise HTTPException(400, "提醒状态非法")
    notes = STORE.list_planner_notes(_owner(http_request), dataset_id, status)
    return {"notes": notes, "count": len(notes)}


@ROUTER.patch(
    "/planner-notes/{note_id}",
    response_model=schemas.PlannerNoteOut,
    responses=schemas.ERROR_RESPONSES,
)
def update_planner_note(
    note_id: str,
    request: schemas.PlannerNoteUpdate,
    http_request: Request,
) -> dict[str, Any]:
    owner = _owner(http_request)
    note = STORE.get_planner_note(note_id, owner)
    if note is None:
        raise HTTPException(404, "提醒不存在")
    STORE.update_planner_note(note_id, owner, request.note)
    return STORE.get_planner_note(note_id, owner) or note


@ROUTER.post(
    "/planner-notes/{note_id}/approve",
    response_model=schemas.PlannerNoteOut,
    responses=schemas.ERROR_RESPONSES,
)
def approve_planner_note(note_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    note = STORE.get_planner_note(note_id, owner)
    if note is None:
        raise HTTPException(404, "提醒不存在")
    if isinstance(note.get("spec"), dict) and note.get("spec_role") != "bad_example":
        try:
            meta, metrics, _, _ = _resolve_dataset(str(note["dataset_id"]), owner)
            spec = QuerySpec(**note["spec"])
            resolved = resolve_spec(spec, meta, metrics)
            compiled = compile_spec(resolved, meta, metrics)
            guard = guard_sql(compiled.sql, allowed_tables_for(meta))
            if not guard.ok:
                raise HTTPException(409, f"提醒口径已失效：{guard.reason}")
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(409, f"提醒口径无法通过校验：{type(exc).__name__}") from exc
    STORE.set_planner_note_status(note_id, owner, "approved")
    STORE.audit("", "approve_planner_note", note_id, owner)
    return STORE.get_planner_note(note_id, owner) or note


@ROUTER.post(
    "/planner-notes/{note_id}/reject",
    response_model=schemas.PlannerNoteOut,
    responses=schemas.ERROR_RESPONSES,
)
def reject_planner_note(note_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    if STORE.get_planner_note(note_id, owner) is None:
        raise HTTPException(404, "提醒不存在")
    STORE.set_planner_note_status(note_id, owner, "rejected")
    STORE.audit("", "reject_planner_note", note_id, owner)
    return STORE.get_planner_note(note_id, owner) or {}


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
def pin(request: schemas.PinRequest, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    turn = STORE.get_turn(request.turn_id, owner)
    if turn is None:
        raise HTTPException(404, "查询不存在")
    if turn.get("status") != "ok":
        raise HTTPException(409, "只有成功完成的查询才能固定到看板")
    if not turn.get("spec") or not turn.get("chart"):
        raise HTTPException(409, "该轮次缺少可复用的口径或图表，不能固定")
    session = STORE.get_session(turn["session_id"] or "", owner)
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
        },
        owner,
    )
    return {"card_id": card_id}


@ROUTER.get("/boards", response_model=schemas.BoardListOut, responses=schemas.ERROR_RESPONSES)
def list_boards(http_request: Request) -> dict[str, Any]:
    cards = STORE.list_cards(_owner(http_request))
    return {"cards": cards, "count": len(cards)}


@ROUTER.delete("/boards/{card_id}", response_model=schemas.OkOut, responses=schemas.ERROR_RESPONSES)
def delete_card(card_id: str, http_request: Request) -> dict[str, str]:
    owner = _owner(http_request)
    if STORE.get_card(card_id, owner) is None:
        raise HTTPException(404, "卡片不存在")
    STORE.delete_card(card_id, owner)
    STORE.audit("", "delete_card", card_id, owner)
    return {"status": "deleted"}


def _refresh_card_snapshot(card_id: str, owner: str) -> dict[str, Any]:
    card = STORE.get_card(card_id, owner)
    if card is None:
        raise HTTPException(404, "卡片不存在")
    dataset_id = str(card.get("dataset_id") or "")
    if not dataset_id:
        raise HTTPException(409, "卡片缺少数据集")
    with dataset_lock(dataset_id):
        try:
            meta, metrics, duck_path, _ = _resolve_dataset(dataset_id, owner)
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


@ROUTER.post(
    "/boards/{card_id}/refresh",
    response_model=schemas.RefreshOut,
    responses=schemas.ERROR_RESPONSES,
)
def refresh_card(card_id: str, http_request: Request) -> dict[str, Any]:
    return _refresh_card_snapshot(card_id, _owner(http_request))


@ROUTER.post(
    "/boards/refresh-all",
    response_model=schemas.RefreshAllOut,
    responses=schemas.ERROR_RESPONSES,
)
def refresh_all_cards(
    request: schemas.RefreshAllRequest, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    cards = STORE.list_cards(owner)
    by_id = {card["card_id"]: card for card in cards}
    ordered = [card_id for card_id in request.card_ids if card_id in by_id]
    if not request.card_ids:
        ordered = [card["card_id"] for card in cards[:50]]
    refreshed = []
    failures = []
    for card_id in ordered:
        try:
            refreshed.append(_refresh_card_snapshot(card_id, owner))
        except HTTPException as exc:
            failures.append({"card_id": card_id, "error": str(exc.detail)})
        except Exception as exc:  # noqa: BLE001 - one bad card must not block the rest
            failures.append({"card_id": card_id, "error": f"刷新失败：{type(exc).__name__}"})
    return {"cards": refreshed, "failures": failures}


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
def export_card(card_id: str, http_request: Request) -> PlainTextResponse:
    card = STORE.get_card(card_id, _owner(http_request))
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


def _report_local_path(report_id: str) -> Path:
    return SETTINGS.reports_dir / report_id / "report.html"


def _ensure_report_artifact(
    report: dict[str, Any] | None, owner_id: str | None = None
) -> dict[str, Any] | None:
    """An ok report whose file was cleaned up is no longer usable."""
    if not report or report.get("status") != "ok":
        return report
    owner = str(report.get("owner_id") or owner_id or "local")
    report_id = str(report.get("report_id") or "")
    path = _report_local_path(report_id) if report_id else Path("")
    if path.is_file():
        return report
    if storage_enabled(SETTINGS) and report_id:
        key = f"reports/{owner}/{report_id}.html"
        try:
            storage = get_storage()
            if storage.exists(key):
                storage.download_file(key, path)
                if path.is_file():
                    STORE.update_report(report_id, result_path=str(path))
                    return report
        except Exception:  # noqa: BLE001 - a TOS hiccup degrades to expired/error
            pass
    STORE.expire_report(report_id)
    return STORE.get_report(report_id, owner) or report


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


def _report_download_filename(report: dict[str, Any]) -> str:
    title = str(report.get("title") or "").strip()
    report_id = str(report.get("report_id") or "report")
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", title).strip(" .")[:80]
    return f"{safe or f'bi-analysis-report-{report_id}'}.html"


def _cleanup_report_image_drafts() -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    removed = 0
    for draft in STORE.list_expired_report_image_drafts(now):
        owner = str(draft.get("owner_id") or "local")
        draft_id = str(draft.get("draft_id") or "")
        if storage_enabled(SETTINGS):
            for card_id in draft.get("card_ids") or []:
                try:
                    get_storage().delete(
                        f"report-images/{owner}/{draft_id}/{card_id}.png"
                    )
                except Exception:  # noqa: BLE001 - lifecycle rule is the fallback
                    LOG.warning("failed to delete expired report image draft %s/%s", owner, draft_id)
        if STORE.delete_report_image_draft(draft_id):
            removed += 1
    return removed


@ROUTER.post(
    "/boards/reports/images/presign",
    response_model=schemas.ReportImagePresignOut,
    responses=schemas.ERROR_RESPONSES,
)
def report_images_presign(
    request: schemas.ReportImagePresignRequest, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    if not storage_enabled(SETTINGS):
        raise HTTPException(409, "本地存储模式不需要预签名上传")
    for card_id in request.card_ids:
        if STORE.get_card(card_id, owner) is None:
            raise HTTPException(404, f"看板卡片不存在：{card_id}")
    draft_id = uuid4().hex[:12]
    images = []
    for card_id in request.card_ids:
        key = f"report-images/{owner}/{draft_id}/{card_id}.png"
        try:
            url = get_storage().presign_put(key, content_type="image/png")
        except StorageError as exc:
            raise ApiError(503, "STORAGE_UNAVAILABLE", "对象存储不可用") from exc
        images.append(
            {"card_id": card_id, "key": key, "url": url, "headers": {"Content-Type": "image/png"}}
        )
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
    STORE.create_report_image_draft(draft_id, owner, request.card_ids, expires_at)
    return {"draft_id": draft_id, "images": images}


@ROUTER.post(
    "/boards/reports",
    response_model=schemas.ReportJobOut,
    status_code=202,
    responses=schemas.ERROR_RESPONSES,
)
def create_board_report(
    request: schemas.BoardReportRequest, http_request: Request
) -> dict[str, Any]:
    owner = _owner(http_request)
    if request.client_request_id:
        existing = STORE.get_report_by_request_id(request.client_request_id, owner)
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
        if STORE.get_card(card_id, owner) is None:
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

    image_draft_id = request.image_draft_id if request.image_keys else None
    if image_draft_id:
        draft = STORE.get_report_image_draft(image_draft_id, owner)
        if draft is None:
            raise HTTPException(403, "报告图片草稿不存在、已过期或已使用")
        try:
            expires_at = datetime.fromisoformat(str(draft.get("expires_at") or ""))
        except ValueError as exc:
            raise HTTPException(403, "报告图片草稿已过期") from exc
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(403, "报告图片草稿已过期")
        allowed_cards = set(draft.get("card_ids") or [])
        if not set(request.image_keys) <= allowed_cards:
            raise HTTPException(422, "image_keys 的卡片不属于本次图片草稿")
    for card_id, object_key in request.image_keys.items():
        if card_id not in ordered_ids:
            raise HTTPException(422, "image_keys 的卡片必须属于所选看板")
        expected_key = f"report-images/{owner}/{image_draft_id}/{card_id}.png"
        if object_key != expected_key or ".." in object_key:
            raise HTTPException(403, "图片对象不属于本次报告图片草稿")

    # Invalid cards/images must not consume the high-cost-operation quota.
    _check_report_rate(owner)
    if image_draft_id and not STORE.mark_report_image_draft_used(image_draft_id, owner):
        raise HTTPException(409, "报告图片草稿已被使用，请重新上传")

    for card_id, object_key in request.image_keys.items():
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=SETTINGS.data_dir, suffix=".png", delete=False) as tmp:
                temp_path = Path(tmp.name)
            get_storage().download_file(object_key, temp_path)
            raw = temp_path.read_bytes()
            temp_path.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            raise HTTPException(422, f"报告图片读取失败：{type(exc).__name__}") from exc
        finally:
            try:
                get_storage().delete(object_key)
            except Exception:  # noqa: BLE001 - lifecycle rule is the fallback
                LOG.warning("failed to delete temporary report image %s", object_key)
        if validate_png_data_url(PNG_PREFIX + base64.b64encode(raw).decode("ascii")) is None:
            raise HTTPException(422, "TOS 中的图表截图不是有效 PNG")
        validated_images.append((card_id, raw))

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
                    "owner_id": owner,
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
                STORE.get_report_by_request_id(request.client_request_id, owner)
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

    STORE.audit("", "report_queued", f"{report_id} cards={len(ordered_ids)}", owner)
    submit_report_job(report_id, state.llm)
    report = STORE.get_report(report_id, owner)
    return _report_out(report or {"report_id": report_id, "status": "queued"})


@ROUTER.get(
    "/boards/reports/{report_id}",
    response_model=schemas.ReportJobOut,
    responses=schemas.ERROR_RESPONSES,
)
def get_board_report(report_id: str, http_request: Request) -> dict[str, Any]:
    report = STORE.get_report(report_id, _owner(http_request))
    if report is None:
        raise HTTPException(404, "报告不存在")
    return _report_out(report)


@ROUTER.post(
    "/boards/reports/{report_id}/cancel",
    response_model=schemas.ReportJobOut,
    responses=schemas.ERROR_RESPONSES,
)
def cancel_board_report(report_id: str, http_request: Request) -> dict[str, Any]:
    owner = _owner(http_request)
    report = STORE.get_report(report_id, owner)
    if report is None:
        raise HTTPException(404, "报告不存在")
    if STORE.cancel_report(report_id):
        STORE.audit("", "report_cancelled", report_id, owner)
    return _report_out(STORE.get_report(report_id, owner) or report)


@ROUTER.get(
    "/boards/reports/{report_id}/download",
    responses={
        200: {"content": {"text/html": {"schema": {"type": "string"}}}, "description": "HTML 报告"},
        **schemas.ERROR_RESPONSES,
    },
)
def download_board_report(report_id: str, http_request: Request) -> FileResponse:
    owner = _owner(http_request)
    report = STORE.get_report(report_id, owner)
    if report is None:
        raise HTTPException(404, "报告不存在")
    report = _ensure_report_artifact(report, owner) or report
    if report.get("status") != "ok":
        raise HTTPException(409, "报告尚未生成完成或已过期")
    result_path = _report_local_path(report_id)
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
        filename=_report_download_filename(report),
    )


@ROUTER.post(
    "/boards/{card_id}/export",
    responses={
        200: {"content": {"text/html": {"schema": {"type": "string"}}}, "description": "HTML 简报"},
        **schemas.ERROR_RESPONSES,
    },
)
def export_card_html(
    card_id: str, request: schemas.CardExportRequest, http_request: Request
) -> Response:
    card = STORE.get_card(card_id, _owner(http_request))
    if card is None:
        raise HTTPException(404, "卡片不存在")
    html_doc = render_card_brief_html(card, image=request.image)
    STORE.audit("", "export_card_html", card_id, _owner(http_request))
    return Response(
        content=html_doc,
        media_type="text/html; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bi-brief-{card_id}.html"'},
    )


# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------


@ROUTER.get("/monitor/summary", response_model=schemas.MonitorOut, responses=schemas.ERROR_RESPONSES)
def monitor(http_request: Request, days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    return STORE.monitor_summary(days, _owner(http_request))
