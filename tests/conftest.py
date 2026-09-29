"""Shared pytest fixtures.

Tests never touch your real database: the app is pointed at a throwaway SQLite
file created fresh for each test that uses the ``client`` fixture.
"""

import os
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

_TMP_DIR = Path(tempfile.mkdtemp(prefix="kash-tests-"))
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DIR / 'app.db'}"
os.environ.setdefault("DATA_ENCRYPTION_KEY", "")
os.environ["OWNER_NAME"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from kash.db import session as db_session  # noqa: E402
from kash.main import app  # noqa: E402
from kash.services import formatting  # noqa: E402
from kash.web.deps import get_bank_providers, get_data_provider  # noqa: E402
from tests.fakes import MockBankProvider  # noqa: E402


@pytest.fixture
def client() -> Iterator[TestClient]:
    """App client backed by a brand-new SQLite database (seeded with default categories/rules).

    Bank sync uses the in-test fake provider instead of SimpleFIN.
    """
    db_file = _TMP_DIR / "app.db"
    if db_file.exists():
        db_file.unlink()
    db_session._engine = None
    db_session._session_factory = None
    get_data_provider.cache_clear()
    app.dependency_overrides[get_bank_providers] = lambda: {"mock": MockBankProvider()}

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    get_data_provider.cache_clear()


@pytest.fixture
def run(client: TestClient) -> Callable[..., Any]:
    """Run an async call on the app's event loop (needed for direct repository access)."""

    def _run(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        assert client.portal is not None
        return client.portal.call(lambda: fn(*args, **kwargs))

    return _run


@pytest.fixture
def provider(client: TestClient) -> Any:
    """The same data provider the app uses."""
    return get_data_provider()


@pytest.fixture(autouse=True)
def _default_display_settings() -> Iterator[None]:
    """Every test starts (and ends) with USD / en_US / light formatting."""
    formatting.configure(formatting.DisplaySettings())
    yield
    formatting.configure(formatting.DisplaySettings())
