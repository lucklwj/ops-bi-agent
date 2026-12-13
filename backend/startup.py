"""Process initialization that must happen before data/TOS bootstrap."""

from __future__ import annotations

from .config import SETTINGS, Settings
from .observability import configure_logging, init_sentry

_INITIALIZED = False


def initialize_process(settings: Settings = SETTINGS) -> None:
    global _INITIALIZED
    if _INITIALIZED:
        return
    configure_logging(settings)
    init_sentry(settings)
    _INITIALIZED = True


def reset_process_initialization() -> None:
    """Test hook."""
    global _INITIALIZED
    _INITIALIZED = False
