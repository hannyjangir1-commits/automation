"""Application configuration using Pydantic v2 Settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "Venturelume"
    app_base_url: str = "http://127.0.0.1:8000"

    # Security
    session_secret_key: SecretStr = Field(
        default=SecretStr("dev-insecure-change-me-32bytes-minimum")
    )
    csrf_secret_key: SecretStr = Field(default=SecretStr("dev-csrf-change-me-32bytes-minimum"))
    cookie_secure: bool = False
    allowed_origins: str = "http://127.0.0.1:8000,http://localhost:8000"
    max_request_bytes: int = 1_048_576  # 1 MiB
    session_ttl_hours: int = 168  # 7 days

    # Database / Supabase
    database_url: str = "sqlite+aiosqlite:///./venturelume_dev.db"
    supabase_url: str = "https://wnicnuoxbykanfkbmbhv.supabase.co"
    supabase_anon_key: SecretStr = Field(default=SecretStr(""))
    supabase_postgres_url: SecretStr = Field(default=SecretStr(""))

    # AI (Free-tier primary + optional free fallback)
    gemini_api_key: SecretStr = Field(default=SecretStr(""))
    gemini_model: str = "gemini-2.5-flash"
    ai_fallback_provider: str = ""  # "", "huggingface", "deepseek"
    hf_api_key: SecretStr = Field(default=SecretStr(""))
    hf_model: str = "meta-llama/Llama-3.3-70B-Instruct"
    deepseek_api_key: SecretStr = Field(default=SecretStr(""))
    deepseek_model: str = "deepseek-chat"
    ai_user_hourly_quota: int = 30
    ai_global_daily_quota: int = 400
    ai_provider_cooldown_seconds: int = 60

    # Google OAuth (Authlib + PKCE)
    google_oauth_client_id: str = ""
    google_oauth_client_secret: SecretStr = Field(default=SecretStr(""))
    google_oauth_redirect_uri: str = "http://127.0.0.1:8000/auth/google/callback"

    # Transactional Email
    email_provider: Literal["console", "brevo", "supabase_auth", "smtp"] = "console"
    brevo_api_key: SecretStr = Field(default=SecretStr(""))
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = Field(default=SecretStr(""))
    email_from: str = "noreply@venturelume.local"

    @field_validator("database_url")
    @classmethod
    def normalize_async_db_url(cls, v: str) -> str:
        """Ensure postgres URLs use asyncpg driver for SQLAlchemy async engine."""
        if v.startswith("postgres://"):
            return v.replace("postgres://", "postgresql+asyncpg://", 1)
        if v.startswith("postgresql://") and "+asyncpg" not in v:
            return v.replace("postgresql://", "postgresql+asyncpg://", 1)
        return v

    @property
    def cors_origins(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def google_oauth_enabled(self) -> bool:
        return bool(
            self.google_oauth_client_id.strip()
            and self.google_oauth_client_secret.get_secret_value().strip()
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
