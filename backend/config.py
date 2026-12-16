"""Runtime configuration, loaded once from `.env` + environment variables.

Local development keeps the historical ``data/`` layout. Production (veFaaS)
must point ``DATA_DIR`` at a writable location (``/tmp``) and can use a
``DATABASE_URL`` such as ``sqlite:////tmp/ops-bi/app.sqlite3``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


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


def _data_root() -> Path:
    raw = _env("DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    url = _env("DATABASE_URL")
    if url.startswith("sqlite:///"):
        raw = url[len("sqlite:///") :]
        candidate = Path(raw).expanduser()
        if candidate.is_absolute() or raw.startswith("/"):
            return candidate.parent
    return ROOT / "data"


def _database_path() -> Path:
    url = _env("DATABASE_URL")
    if url:
        prefix = "sqlite:///"
        if not url.startswith(prefix):
            raise ValueError(
                "当前仅支持 SQLite；DATABASE_URL 必须形如 sqlite:////tmp/ops-bi/app.sqlite3"
            )
        raw = url[len(prefix) :]
        path = Path(raw).expanduser()
        if not path.is_absolute() and not raw.startswith("/"):
            raise ValueError("DATABASE_URL 必须使用绝对路径")
        return path
    return _data_root() / _env("BI_DB_FILE", "app.sqlite3")


def _default_env() -> str:
    return _env("ENV", "dev").lower()


def _default_data_egress() -> str:
    return _env("DATA_EGRESS", "strict" if _default_env() == "prod" else "relaxed").lower()


def _default_cookie_secure() -> bool:
    return _bool("AUTH_COOKIE_SECURE", _default_env() == "prod")


def _origin_list() -> list[str]:
    raw = _env("ALLOWED_ORIGINS")
    if raw:
        return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    return [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
    ]


@dataclass(frozen=True)
class Settings:
    env: str = field(default_factory=_default_env)
    root: Path = ROOT
    data_dir: Path = field(default_factory=_data_root)
    raw_dir: Path = field(default_factory=lambda: _data_root() / "raw")
    prepared_dir: Path = field(default_factory=lambda: _data_root() / "prepared")
    sessions_dir: Path = field(default_factory=lambda: _data_root() / "sessions")
    trajectories_dir: Path = field(default_factory=lambda: _data_root() / "trajectories")
    reports_dir: Path = field(default_factory=lambda: _data_root() / "reports")
    uploads_dir: Path = field(default_factory=lambda: _data_root() / "uploads")
    db_path: Path = field(default_factory=_database_path)
    frontend_url: str = field(default_factory=lambda: _env("FRONTEND_URL", "http://127.0.0.1:3000"))
    knowledge_dir: Path = ROOT / "knowledge"

    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "auto").lower())
    llm_api_key: str = field(default_factory=lambda: _env("DEEPSEEK_API_KEY"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "https://api.deepseek.com"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "deepseek-flash"))
    llm_temperature: float = field(default_factory=lambda: _float("LLM_TEMPERATURE", 0.0))
    llm_max_tokens: int = field(default_factory=lambda: _int("LLM_MAX_TOKENS", 2000))
    llm_timeout: float = field(default_factory=lambda: _float("LLM_TIMEOUT_SECONDS", 45.0))
    llm_thinking_disabled: bool = field(default_factory=lambda: _bool("LLM_THINKING_DISABLED", True))
    llm_probe_on_startup: bool = field(default_factory=lambda: _bool("LLM_PROBE_ON_STARTUP", True))
    llm_probe_timeout_seconds: float = field(
        default_factory=lambda: _float("LLM_PROBE_TIMEOUT_SECONDS", 3.0)
    )

    max_upload_mb: int = field(default_factory=lambda: _int("MAX_UPLOAD_MB", 50))
    max_upload_files: int = field(default_factory=lambda: _int("MAX_UPLOAD_FILES", 5))
    max_upload_project_mb: int = field(default_factory=lambda: _int("MAX_UPLOAD_PROJECT_MB", 100))
    max_project_joins: int = field(default_factory=lambda: _int("MAX_PROJECT_JOINS", 2))
    project_view_timeout_seconds: int = field(
        default_factory=lambda: _int("PROJECT_VIEW_TIMEOUT_SECONDS", 30)
    )
    max_upload_rows: int = field(default_factory=lambda: _int("MAX_UPLOAD_ROWS", 2_000_000))
    max_result_rows: int = field(default_factory=lambda: _int("MAX_RESULT_ROWS", 2000))
    max_export_rows: int = field(default_factory=lambda: _int("MAX_EXPORT_ROWS", 100_000))
    max_export_bytes: int = field(default_factory=lambda: _int("MAX_EXPORT_BYTES", 50_000_000))
    export_timeout_seconds: float = field(default_factory=lambda: _float("EXPORT_TIMEOUT_SECONDS", 60.0))
    sql_timeout_seconds: float = field(default_factory=lambda: _float("SQL_TIMEOUT_SECONDS", 10.0))
    duck_memory_limit: str = field(default_factory=lambda: _env("DUCK_MEMORY_LIMIT", "512MB"))
    duck_threads: int = field(default_factory=lambda: _int("DUCK_THREADS", 2))
    max_repairs: int = field(default_factory=lambda: _int("MAX_REPAIRS", 3))
    data_egress: str = field(default_factory=_default_data_egress)
    session_ttl_seconds: int = field(default_factory=lambda: _int("SESSION_TTL_SECONDS", 1800))
    session_max: int = field(default_factory=lambda: _int("SESSION_MAX", 32))
    multi_step_enabled: bool = field(default_factory=lambda: _bool("MULTI_STEP_ENABLED", True))
    adaptive_router_enabled: bool = field(
        default_factory=lambda: _bool("ADAPTIVE_ROUTER_ENABLED", True)
    )
    fewshot_enabled: bool = field(default_factory=lambda: _bool("FEWSHOT_ENABLED", True))
    fewshot_max: int = field(default_factory=lambda: _int("FEWSHOT_MAX_EXAMPLES", 2))
    negative_memory_enabled: bool = field(
        default_factory=lambda: _bool("NEGATIVE_MEMORY_ENABLED", True)
    )
    negative_memory_max: int = field(
        default_factory=lambda: _int("NEGATIVE_MEMORY_MAX", 1)
    )
    retrieval_scorer: str = field(
        default_factory=lambda: _env("RETRIEVAL_SCORER", "lexical")
    )
    embedding_provider: str = field(
        default_factory=lambda: _env("EMBEDDING_PROVIDER", "disabled").lower()
    )
    embedding_api_key: str = field(default_factory=lambda: _env("EMBEDDING_API_KEY"))
    embedding_base_url: str = field(
        default_factory=lambda: _env("EMBEDDING_BASE_URL", "https://api.openai.com/v1")
    )
    embedding_model: str = field(
        default_factory=lambda: _env("EMBEDDING_MODEL", "text-embedding-3-small")
    )
    embedding_timeout_seconds: float = field(
        default_factory=lambda: _float("EMBEDDING_TIMEOUT_SECONDS", 15.0)
    )
    embedding_cache_size: int = field(
        default_factory=lambda: _int("EMBEDDING_CACHE_SIZE", 512)
    )
    embedding_batch_size: int = field(
        default_factory=lambda: _int("EMBEDDING_BATCH_SIZE", 64)
    )
    hybrid_vector_weight: float = field(
        default_factory=lambda: _float("HYBRID_VECTOR_WEIGHT", 0.5)
    )
    clarify_enabled: bool = field(default_factory=lambda: _bool("CLARIFY_ENABLED", True))
    inspection_enabled: bool = field(default_factory=lambda: _bool("INSPECTION_ENABLED", True))

    auth_secret: str = field(default_factory=lambda: _env("AUTH_SECRET"))
    invite_codes: str = field(default_factory=lambda: _env("INVITE_CODES"))
    auth_ttl_seconds: int = field(default_factory=lambda: _int("AUTH_TTL_SECONDS", 43200))
    auth_cookie_secure: bool = field(default_factory=_default_cookie_secure)
    auth_cookie_name: str = field(default_factory=lambda: _env("AUTH_COOKIE_NAME", "bi_session"))
    allowed_origins: list[str] = field(default_factory=_origin_list)

    storage_provider: str = field(default_factory=lambda: _env("STORAGE_PROVIDER", "local").lower())
    s3_endpoint: str = field(default_factory=lambda: _env("S3_ENDPOINT"))
    s3_region: str = field(default_factory=lambda: _env("S3_REGION", "cn-beijing"))
    s3_bucket: str = field(default_factory=lambda: _env("S3_BUCKET"))
    s3_access_key: str = field(default_factory=lambda: _env("S3_ACCESS_KEY"))
    s3_secret_key: str = field(default_factory=lambda: _env("S3_SECRET_KEY"))
    s3_prefix: str = field(default_factory=lambda: _env("S3_PREFIX", "ops-bi").strip("/"))
    allow_local_storage: bool = field(default_factory=lambda: _bool("ALLOW_LOCAL_STORAGE", False))
    backup_interval_seconds: int = field(default_factory=lambda: _int("BACKUP_INTERVAL_SECONDS", 300))
    db_backup_key: str = field(default_factory=lambda: _env("DB_BACKUP_KEY", "db/latest.sqlite3"))
    data_bundle_key: str = field(default_factory=lambda: _env("DATA_BUNDLE_KEY", "bootstrap/prepared-data-v1.tar.gz"))
    data_bundle_sha256: str = field(default_factory=lambda: _env("DATA_BUNDLE_SHA256"))

    sentry_dsn: str = field(default_factory=lambda: _env("SENTRY_DSN"))
    log_json: bool = field(default_factory=lambda: _bool("LOG_JSON", _default_env() == "prod"))

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    @property
    def auth_required(self) -> bool:
        return self.is_prod or _bool("AUTH_REQUIRED", False)

    @property
    def resolved_provider(self) -> str:
        """`auto` resolves to deepseek when a key exists, otherwise the offline rule engine."""
        if self.llm_provider in {"deepseek", "openai", "mock"}:
            return "mock" if self.llm_provider == "mock" else "deepseek"
        return "deepseek" if self.llm_api_key else "mock"

    @property
    def upload_mode(self) -> str:
        return "presigned" if self.storage_provider != "local" else "direct"


def _validate(settings: Settings) -> None:
    if not settings.is_prod:
        return
    if not settings.auth_secret or len(settings.auth_secret) < 16:
        raise RuntimeError("ENV=prod 时必须配置至少 16 字符的 AUTH_SECRET")
    if not settings.invite_codes:
        raise RuntimeError("ENV=prod 时必须配置 INVITE_CODES")
    if settings.storage_provider == "local" and not settings.allow_local_storage:
        raise RuntimeError(
            "ENV=prod 时不能使用 STORAGE_PROVIDER=local；请配置 TOS，或仅本地冒烟时设置 ALLOW_LOCAL_STORAGE=1"
        )
    if settings.storage_provider != "local" and not all(
        (settings.s3_endpoint, settings.s3_bucket, settings.s3_access_key, settings.s3_secret_key)
    ):
        raise RuntimeError("STORAGE_PROVIDER=s3 时必须配置 S3_ENDPOINT/S3_BUCKET/S3_ACCESS_KEY/S3_SECRET_KEY")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    probe = settings.data_dir / ".write-test"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink(missing_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    for path in (
        settings.data_dir,
        settings.prepared_dir,
        settings.sessions_dir,
        settings.trajectories_dir,
        settings.reports_dir,
        settings.uploads_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)
    _validate(settings)
    return settings


SETTINGS = get_settings()
