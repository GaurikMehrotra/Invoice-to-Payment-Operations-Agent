"""Application settings (environment variables, prefix AP_). Secrets never have defaults usable in production."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def asyncpg_url(url: str) -> str:
    """Accept provider connection strings as pasted (Neon, Render, Supabase): `postgres://` or `postgresql://` with
    libpq parameters. asyncpg takes `ssl=` instead of `sslmode=` and has no `channel_binding`, so translate them."""
    parts = urlsplit(url)
    scheme = parts.scheme
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    query = []
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        if k == "sslmode":
            query.append(("ssl", v))
        elif k in ("channel_binding", "options") and scheme == "postgresql+asyncpg":
            continue
        else:
            query.append((k, v))
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AP_", env_file=".env", extra="ignore")

    # development / test: local work. demo: a hosted portfolio demo on synthetic data. It needs real secrets like
    # production, but may use the visibly flagged scan bypass (no ClamAV on small hosts). production: no bypasses.
    environment: Literal["development", "test", "demo", "production"] = "development"
    log_level: str = "INFO"

    # Runtime role (no table ownership, subject to RLS) and owner role (migrations only).
    database_url: str = "postgresql+asyncpg://ap_app:ap_app_dev@localhost:5432/ap_agent"
    migration_database_url: str = "postgresql+asyncpg://ap_owner:ap_owner_dev@localhost:5432/ap_agent"
    redis_url: str | None = "redis://localhost:6379/0"

    jwt_secret: SecretStr = SecretStr("dev-only-change-me-0123456789abcdef0123456789")
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    # Fernet keys, newest first, comma-separated. Used for credentials at rest (integration_core FernetEncryptionProvider).
    encryption_keys: SecretStr = SecretStr("")

    # Object storage for original documents and imported CSVs: "local" (filesystem, integration_core LocalObjectStore)
    # or "s3" (any S3-compatible service: Supabase Storage, R2, AWS S3, MinIO). S3 credentials come from env only.
    storage_backend: Literal["local", "s3"] = "local"
    storage_root: str = "var/objects"
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_prefix: str = ""
    mailbox_root: str = "var/mailbox"
    max_upload_bytes: int = 15 * 1024 * 1024

    # Malware scanning: "clamav" (clamd INSTREAM), or "none". With "none" documents are marked scan_unavailable and
    # the unavailable_policy decides what happens. "allow_dev" is refused outside development.
    scanner: Literal["clamav", "none"] = "none"
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    scan_unavailable_policy: Literal["block", "allow_dev"] = "allow_dev"

    # OCR
    ocr_engine: Literal["tesseract", "none"] = "tesseract"
    tesseract_cmd: str | None = None
    ocr_dpi: int = 200

    # AI provider: anthropic | openai | openai_compatible | gemini | demo. "demo" is deterministic and clearly labelled.
    ai_provider: Literal["anthropic", "openai", "openai_compatible", "gemini", "demo"] = "demo"
    ai_model: str | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    gemini_api_key: SecretStr | None = None
    ai_timeout_seconds: float = 90.0
    ai_max_retries: int = 2
    ai_max_requests_per_invoice: int = 6
    ai_monthly_cost_limit_usd: float = 50.0
    ai_price_input_per_mtok: float | None = None
    ai_price_output_per_mtok: float | None = None

    # MCP
    mcp_rate_limit_per_minute: int = 120
    mcp_tool_timeout_seconds: float = 20.0

    worker_poll_seconds: float = 1.0
    # When idle, the worker backs off from worker_poll_seconds up to this interval (fewer database wake-ups, so
    # serverless Postgres such as Neon can scale to zero). Any write request wakes an in-process worker at once.
    worker_idle_poll_seconds: float = 1.0
    worker_sweep_seconds: float = 30.0
    worker_lease_seconds: int = 120
    # Run the queue worker inside the API process (single free-tier web service, no separate worker service).
    run_worker_in_api: bool = False
    # Start-up demo seed for shell-less hosts (python -m ap_agent.bootstrap): none | three | all. Only seeds when the
    # demo organization does not exist yet.
    bootstrap_seed: Literal["none", "three", "all"] = "none"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _normalise_db_url(cls, v: str) -> str:
        return asyncpg_url(v)

    @model_validator(mode="after")
    def _guard_production(self) -> "Settings":
        if self.environment in ("production", "demo"):
            if self.environment == "production" and self.scan_unavailable_policy == "allow_dev":
                raise ValueError("AP_SCAN_UNAVAILABLE_POLICY=allow_dev is not allowed in production")
            if "dev-only" in self.jwt_secret.get_secret_value() or len(self.jwt_secret.get_secret_value()) < 32:
                raise ValueError(f"AP_JWT_SECRET (at least 32 characters) must be set in {self.environment}")
            if not self.encryption_keys.get_secret_value():
                raise ValueError(f"AP_ENCRYPTION_KEYS must be set in {self.environment}")
            if self.storage_backend == "s3" and not (self.s3_bucket and self.s3_access_key_id and self.s3_secret_access_key):
                raise ValueError("AP_S3_BUCKET, AP_S3_ACCESS_KEY_ID and AP_S3_SECRET_ACCESS_KEY are required for s3 storage")
        return self

    @property
    def is_dev(self) -> bool:
        """Local development or tests only. Hosted demo and production are not dev (no reset, no derived keys)."""
        return self.environment in ("development", "test")

    @property
    def scan_bypass_allowed(self) -> bool:
        """The flagged allow_dev scan bypass is honoured locally and on the labelled hosted demo, never in production."""
        return self.environment in ("development", "test", "demo")


@lru_cache
def get_settings() -> Settings:
    return Settings()
