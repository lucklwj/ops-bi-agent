"""FastAPI application entry point."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import ROUTER, get_state
from .auth import current_owner
from .config import SETTINGS
from .errors import ApiError
from .inspection_service import INSPECTION_EXECUTOR
from .observability import TRACE_ID
from .persistence import start_backup, stop_backup
from .report_service import REPORT_EXECUTOR
from .startup import initialize_process
from .upload_service import UPLOAD_EXECUTOR

initialize_process()
LOG = logging.getLogger("bi")

STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "NOT_READY",
    410: "GONE",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL",
}


def error_payload(code: str, message: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details}}


@asynccontextmanager
async def lifespan(_: FastAPI):
    state = get_state()
    backup = start_backup()
    ready = [meta.id for meta in state.registry.list() if meta.ready]
    LOG.info(
        "datasets ready: %s | llm=%s",
        ", ".join(ready) or "none",
        state.llm_fallback_reason
        or getattr(state.llm, "name", type(state.llm).__name__),
    )
    try:
        yield
    finally:
        # Wait for running report/upload jobs so their final DB state is
        # included in the last backup. In-flight model calls are bounded by
        # LLM_TIMEOUT_SECONDS.
        REPORT_EXECUTOR.shutdown(wait=True, cancel_futures=True)
        UPLOAD_EXECUTOR.shutdown(wait=True, cancel_futures=True)
        INSPECTION_EXECUTOR.shutdown(wait=True, cancel_futures=True)
        stop_backup()
        state.close()
        _ = backup


app = FastAPI(
    title="运营对话式自助 BI 助手",
    version="0.3.0",
    lifespan=lifespan,
    docs_url=None if SETTINGS.is_prod else "/docs",
    redoc_url=None if SETTINGS.is_prod else "/redoc",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=SETTINGS.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(ROUTER)


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    trace_id = uuid4().hex[:16]
    TRACE_ID.set(trace_id)
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Trace-ID"] = trace_id
    return response


PUBLIC_API_PATHS = {"/api/health", "/api/auth/login", "/api/auth/logout"}


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and path not in PUBLIC_API_PATHS and request.method != "OPTIONS":
        owner = current_owner(request.headers)
        if owner is None:
            trace_id = getattr(request.state, "trace_id", None) or uuid4().hex[:16]
            return JSONResponse(
                status_code=401,
                content=error_payload("UNAUTHORIZED", "请先登录"),
                headers={"X-Trace-ID": trace_id},
            )
        request.state.user_id = owner
    else:
        request.state.user_id = "local"
    return await call_next(request)


@app.exception_handler(ApiError)
async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content=error_payload(exc.code, exc.message, exc.details),
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    message = exc.detail if isinstance(exc.detail, str) else "请求失败"
    code = STATUS_CODES.get(exc.status_code, "HTTP_ERROR")
    return JSONResponse(status_code=exc.status_code, content=error_payload(code, message))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors() or [{}]
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", []) if part != "body")
    message = f"参数校验失败：{location} {first.get('msg', '')}".strip()
    return JSONResponse(status_code=422, content=error_payload("VALIDATION_ERROR", message))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    # The stack goes to the server log only; the client gets a stable envelope.
    LOG.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content=error_payload(
            "INTERNAL",
            "服务内部错误，请稍后重试",
            {"trace_id": getattr(request.state, "trace_id", "-")},
        ),
    )


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    """The frontend is a separate Next.js app; keep :8000 as a friendly entry."""
    return RedirectResponse(SETTINGS.frontend_url, status_code=307)
