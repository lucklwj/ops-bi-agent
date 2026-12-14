"""Structured API errors for business-level failure codes and diagnostics."""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """A deliberately coded API failure (not inferred from the HTTP status)."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details

    def __str__(self) -> str:
        return self.message
