"""Application settings (environment variables, prefix AP_). Secrets never have defaults usable in production."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AP_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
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

    storage_root: str = "var/objects"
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

    # AI provider: anthropic | openai | openai_compatible | demo. "demo" is deterministic and clearly labelled.
    ai_provider: Literal["anthropic", "openai", "openai_compatible", "demo"] = "demo"
    ai_model: str | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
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
    worker_sweep_seconds: float = 30.0
    worker_lease_seconds: int = 120
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @model_validator(mode="after")
    def _guard_production(self) -> "Settings":
        if self.environment == "production":
            if self.scan_unavailable_policy == "allow_dev":
                raise ValueError("AP_SCAN_UNAVAILABLE_POLICY=allow_dev is a development-only bypass")
            if "dev-only" in self.jwt_secret.get_secret_value():
                raise ValueError("AP_JWT_SECRET must be set in production")
            if not self.encryption_keys.get_secret_value():
                raise ValueError("AP_ENCRYPTION_KEYS must be set in production")
        return self

    @property
    def is_dev(self) -> bool:
        return self.environment != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
