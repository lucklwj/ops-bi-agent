"""Invite-code authentication with short-lived HMAC tokens.

The token is carried in an HttpOnly cookie for the browser and may also be sent
as ``Authorization: Bearer <token>`` for API automation. Production always
requires authentication; local development keeps the legacy anonymous mode.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from .config import SETTINGS, Settings

COOKIE_NAME = "bi_session"


class AuthError(ValueError):
    pass


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def invite_codes(settings: Settings = SETTINGS) -> list[str]:
    return [item.strip() for item in settings.invite_codes.split(",") if item.strip()]


def owner_for_code(code: str, settings: Settings = SETTINGS) -> str | None:
    normalized = (code or "").strip()
    if not normalized:
        return None
    for candidate in invite_codes(settings):
        if hmac.compare_digest(normalized, candidate):
            return "u_" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return None


def issue_token(owner_id: str, settings: Settings = SETTINGS, now: int | None = None) -> tuple[str, int]:
    if not settings.auth_secret:
        raise AuthError("AUTH_SECRET 未配置")
    issued = int(now if now is not None else time.time())
    expires = issued + max(300, settings.auth_ttl_seconds)
    payload = {"sub": owner_id, "iat": issued, "exp": expires}
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = _b64encode(
        hmac.new(settings.auth_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}", expires


def verify_token(token: str, settings: Settings = SETTINGS, now: int | None = None) -> str | None:
    if not token or "." not in token or not settings.auth_secret:
        return None
    body, signature = token.rsplit(".", 1)
    expected = _b64encode(
        hmac.new(settings.auth_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload: dict[str, Any] = json.loads(_b64decode(body))
        expires = int(payload.get("exp") or 0)
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
    if expires <= int(now if now is not None else time.time()):
        return None
    owner = str(payload.get("sub") or "")
    return owner if owner.startswith("u_") else None


def token_from_headers(headers: Any, settings: Settings = SETTINGS) -> str:
    header = headers.get("authorization") if hasattr(headers, "get") else None
    if header and header.lower().startswith("bearer "):
        return header[7:].strip()
    cookie = headers.get("cookie") if hasattr(headers, "get") else None
    if cookie:
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == settings.auth_cookie_name:
                return value
    return ""


def current_owner(headers: Any, settings: Settings = SETTINGS) -> str | None:
    if not settings.auth_required:
        return "local"
    return verify_token(token_from_headers(headers, settings), settings)


def auth_cookie(token: str, expires: int, settings: Settings = SETTINGS) -> str:
    parts = [
        f"{settings.auth_cookie_name}={token}",
        "Path=/",
        "HttpOnly",
        "SameSite=Lax",
        f"Max-Age={max(60, expires - int(time.time()))}",
    ]
    if settings.auth_cookie_secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_cookie(settings: Settings = SETTINGS) -> str:
    parts = [f"{settings.auth_cookie_name}=", "Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=0"]
    if settings.auth_cookie_secure:
        parts.append("Secure")
    return "; ".join(parts)
