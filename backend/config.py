"""Runtime configuration, loaded once from `.env` + environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    data_dir: Path = ROOT / "data"
    raw_dir: Path = ROOT / "data" / "raw"
    prepared_dir: Path = ROOT / "data" / "prepared"
    sessions_dir: Path = ROOT / "data" / "sessions"
    trajectories_dir: Path = ROOT / "data" / "trajectories"
    reports_dir: Path = ROOT / "data" / "reports"
    db_path: Path = field(
        default_factory=lambda: ROOT / "data" / os.getenv("BI_DB_FILE", "app.sqlite3")
    )
    frontend_url: str = field(
        default_factory=lambda: os.getenv("FRONTEND_URL", "http://127.0.0.1:3000").strip()
    )
    knowledge_dir: Path = ROOT / "knowledge"

    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "auto").strip().lower())
    llm_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", "").strip())
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.deepseek.com").strip())
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "deepseek-flash").strip())
    llm_temperature: float = field(default_factory=lambda: _float("LLM_TEMPERATURE", 0.0))
    llm_max_tokens: int = field(default_factory=lambda: _int("LLM_MAX_TOKENS", 2000))
    llm_timeout: float = field(default_factory=lambda: _float("LLM_TIMEOUT_SECONDS", 45.0))
    llm_thinking_disabled: bool = field(default_factory=lambda: _bool("LLM_THINKING_DISABLED", True))

    max_upload_mb: int = field(default_factory=lambda: _int("MAX_UPLOAD_MB", 50))
    max_upload_rows: int = field(default_factory=lambda: _int("MAX_UPLOAD_ROWS", 2_000_000))
    max_result_rows: int = field(default_factory=lambda: _int("MAX_RESULT_ROWS", 2000))
    sql_timeout_seconds: float = field(default_factory=lambda: _float("SQL_TIMEOUT_SECONDS", 10.0))
    duck_memory_limit: str = field(default_factory=lambda: os.getenv("DUCK_MEMORY_LIMIT", "512MB"))
    duck_threads: int = field(default_factory=lambda: _int("DUCK_THREADS", 2))
    max_repairs: int = field(default_factory=lambda: _int("MAX_REPAIRS", 3))
    data_egress: str = field(default_factory=lambda: os.getenv("DATA_EGRESS", "relaxed").strip().lower())
    session_ttl_seconds: int = field(default_factory=lambda: _int("SESSION_TTL_SECONDS", 1800))
    session_max: int = field(default_factory=lambda: _int("SESSION_MAX", 32))
    multi_step_enabled: bool = field(default_factory=lambda: _bool("MULTI_STEP_ENABLED", True))

    @property
    def resolved_provider(self) -> str:
        """`auto` resolves to deepseek when a key exists, otherwise the offline rule engine."""
        if self.llm_provider in {"deepseek", "openai", "mock"}:
            return "mock" if self.llm_provider == "mock" else "deepseek"
        return "deepseek" if self.llm_api_key else "mock"


def get_settings() -> Settings:
    settings = Settings()
    for path in (
        settings.data_dir,
        settings.prepared_dir,
        settings.sessions_dir,
        settings.trajectories_dir,
        settings.reports_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    return settings


SETTINGS = get_settings()
