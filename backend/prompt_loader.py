"""Load versioned prompt files.

Prompts live in ``backend/prompts/<name>.<version>.md`` so a change is visible in
review and traceable in telemetry. A missing prompt fails loudly at import time
instead of silently degrading behaviour.
"""

from __future__ import annotations

from pathlib import Path

PROMPT_VERSIONS = {"planner": "v13", "insight": "v8", "report": "v3", "router": "v1"}
DEFAULT_VERSION = "v1"
PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def load_prompt(name: str, version: str | None = None) -> str:
    resolved = version or PROMPT_VERSIONS.get(name, DEFAULT_VERSION)
    path = PROMPT_DIR / f"{name}.{resolved}.md"
    if not path.exists():
        raise FileNotFoundError(f"prompt not found: {path}")
    return path.read_text(encoding="utf-8").strip()
