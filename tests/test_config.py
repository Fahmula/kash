"""Test application configuration loading."""

from kash.config import Settings, get_settings


def test_default_settings() -> None:
    settings = get_settings()
    assert settings.app_name == "Kash"
    from tests.conftest import POSTGRES_URL

    # tests use a temp SQLite DB, or the disposable Postgres in KASH_TEST_POSTGRES_URL
    assert settings.database_url == POSTGRES_URL or settings.database_url.startswith("sqlite")


def test_custom_settings() -> None:
    settings = Settings(app_name="CustomKash")
    assert settings.app_name == "CustomKash"


def test_database_url_from_postgres_parts(monkeypatch) -> None:
    from kash.config import Settings

    monkeypatch.delenv("DATABASE_URL", raising=False)
    s = Settings(
        _env_file=None,
        postgres_host="192.168.1.10",
        postgres_port=5433,
        postgres_user="kash",
        postgres_password="p@ss:w/rd#1",
        postgres_db="kash",
    )
    assert s.database_url == "postgresql+asyncpg://kash:p%40ss%3Aw%2Frd%231@192.168.1.10:5433/kash"
    explicit = Settings(_env_file=None, database_url="sqlite+aiosqlite:///x.db")
    assert explicit.database_url == "sqlite+aiosqlite:///x.db"  # DATABASE_URL wins
