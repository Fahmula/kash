"""Shared pytest fixtures.

Tests never touch your real database: the app is pointed at a throwaway SQLite
file created fresh for each test that uses the ``client`` fixture.

To run the same tests on PostgreSQL, set ``KASH_TEST_POSTGRES_URL`` to an empty,
disposable database (e.g. ``postgresql+asyncpg://postgres:pw@localhost/kash_test``);
its ``public`` schema is wiped before every test. CI does this with postgres:16.
"""

import os
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher

_TMP_DIR = Path(tempfile.mkdtemp(prefix="kash-tests-"))
POSTGRES_URL = os.environ.get("KASH_TEST_POSTGRES_URL", "")
os.environ["DATABASE_URL"] = POSTGRES_URL or f"sqlite+aiosqlite:///{_TMP_DIR / 'app.db'}"
os.environ.setdefault("DATA_ENCRYPTION_KEY", "")

from fastapi.testclient import TestClient  # noqa: E402

from kash.db import session as db_session  # noqa: E402
from kash.main import app  # noqa: E402
from kash.services import auth, connected_apps, formatting  # noqa: E402
from kash.web.deps import get_bank_providers, get_data_provider  # noqa: E402
from tests.fakes import MockBankProvider  # noqa: E402

# Argon2's real cost is deliberately slow; tests only need it to work.
auth._hasher = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)

# Login used by the ``client`` fixture (test database only).
TEST_NAME = "Sam"
TEST_EMAIL = "owner@example.test"
TEST_PASSWORD = "test-password-123"


def _reset_postgres() -> None:
    """Empty the test database (the whole public schema) before a test."""
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine

    async def wipe() -> None:
        engine = create_async_engine(POSTGRES_URL)
        async with engine.begin() as conn:
            await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            await conn.exec_driver_sql("CREATE SCHEMA public")
        await engine.dispose()

    asyncio.run(wipe())


def _app_client(logged_in: bool) -> Iterator[TestClient]:
    if POSTGRES_URL:
        _reset_postgres()
    else:
        db_file = _TMP_DIR / "app.db"
        if db_file.exists():
            db_file.unlink()
    db_session._engine = None
    db_session._session_factory = None
    get_data_provider.cache_clear()
    auth.throttle = auth.LoginThrottle()
    connected_apps.reset_limits()
    app.dependency_overrides[get_bank_providers] = lambda: {"mock": MockBankProvider()}

    with TestClient(app) as test_client:
        if logged_in:
            test_client.post(
                "/setup",
                data={
                    "name": TEST_NAME,
                    "email": TEST_EMAIL,
                    "password": TEST_PASSWORD,
                    "confirm": TEST_PASSWORD,
                },
            )
        yield test_client

    app.dependency_overrides.clear()
    get_data_provider.cache_clear()


@pytest.fixture
def client() -> Iterator[TestClient]:
    """Logged-in app client backed by a brand-new SQLite database (seeded with default
    categories/rules). Bank sync uses the in-test fake provider instead of SimpleFIN.
    """
    yield from _app_client(logged_in=True)


@pytest.fixture
def fresh_client() -> Iterator[TestClient]:
    """Like ``client`` but on an instance where no account has been created yet."""
    yield from _app_client(logged_in=False)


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
