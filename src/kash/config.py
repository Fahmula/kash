"""Application configuration settings using Pydantic Settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for Kash."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="Kash", description="Application name")
    environment: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = True
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    secret_key: str = Field(
        default="kash-dev-insecure-secret-key-change-in-production-min32chars",
        description="Secret key for signing sessions and tokens",
    )

    # Data Provider mode: 'database' uses SQLite/PostgreSQL; 'demo' uses in-memory demo data
    data_provider: Literal["demo", "database"] = "database"

    # Database
    postgres_user: str = "kash_user"
    postgres_password: str = "kash_secure_password"
    postgres_db: str = "kash_db"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    database_url: str = "postgresql+asyncpg://kash_user:kash_secure_password@localhost:5432/kash_db"

    # Security & Encryption
    data_encryption_key: str = Field(
        default="",
        description="Fernet/AES-GCM 32-byte urlsafe base64 key for encrypting provider credentials",
    )
    session_cookie_name: str = "kash_session"
    session_expire_seconds: int = 604800  # 7 days
    secure_cookies: bool = False

    # Bank Synchronization
    simplefin_max_requests_per_day: int = 24
    sync_interval_hours: int = 12

    # AI Feature Flags (Phase 8)
    ai_enabled: bool = False
    ai_api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
