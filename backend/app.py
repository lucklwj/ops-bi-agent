"""FastAPI application entry point."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import ROUTER, get_state
from .config import SETTINGS
from .report_service import REPORT_EXECUTOR

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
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
    ready = [meta.id for meta in state.registry.list() if meta.ready]
    LOG.info("datasets ready: %s | llm=%s", ", ".join(ready) or "none", state.llm_fallback_reason or type(state.llm).__name__)
    try:
        yield
    finally:
        state.close()
        # Do not leave queued report jobs or non-daemon workers behind on
        # shutdown; in-flight LLM calls are bounded by llm_timeout.
        REPORT_EXECUTOR.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="运营对话式自助 BI 助手", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(ROUTER)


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
    return JSONResponse(status_code=500, content=error_payload("INTERNAL", "服务内部错误，请稍后重试"))


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    """The frontend is a separate Next.js app; keep :8000 as a friendly entry."""
    return RedirectResponse(SETTINGS.frontend_url, status_code=307)
