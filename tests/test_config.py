"""Test application configuration loading."""

from kash.config import Settings, get_settings


def test_default_settings() -> None:
    settings = get_settings()
    assert settings.app_name == "Kash"
    assert settings.database_url.startswith("sqlite")  # tests always use a temp SQLite DB


def test_custom_settings() -> None:
    settings = Settings(app_name="CustomKash", owner_name="Sam")
    assert settings.app_name == "CustomKash"
    assert settings.owner_name == "Sam"
