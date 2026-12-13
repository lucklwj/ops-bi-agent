"""Structured logging, trace ids and optional Sentry integration."""

from __future__ import annotations

import contextvars
import json
import logging
import sys
import time
from typing import Any

from .config import SETTINGS, Settings

TRACE_ID: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="-")


class TraceFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = TRACE_ID.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", "-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(settings: Settings = SETTINGS) -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(TraceFilter())
    if settings.log_json:
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(trace_id)s] %(message)s")
        )
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def init_sentry(settings: Settings = SETTINGS) -> None:
    if not settings.sentry_dsn:
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            integrations=[FastApiIntegration()],
            traces_sample_rate=0.05,
            send_default_pii=False,
            environment=settings.env,
        )
    except Exception:  # noqa: BLE001 - observability must not block startup
        logging.getLogger("bi.observability").exception("Sentry init failed")
