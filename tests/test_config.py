"""Test application configuration loading."""

from kash.config import Settings, get_settings


def test_default_settings() -> None:
    settings = get_settings()
    assert settings.app_name == "Kash"
    assert settings.data_provider in ("demo", "database")
    assert settings.debug is True


def test_custom_settings() -> None:
    settings = Settings(app_name="CustomKash", data_provider="database")
    assert settings.app_name == "CustomKash"
    assert settings.data_provider == "database"
