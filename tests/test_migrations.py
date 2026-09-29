"""Tests for Alembic migration execution."""

import asyncio
import sqlite3
import tempfile
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine

import kash.db.models  # noqa: F401
from kash.db.base import Base
from kash.db.session import MIGRATIONS_DIR, alembic_config, init_db


def test_alembic_upgrade_and_downgrade():
    """Verify that Alembic can apply all migrations to head and revert to base cleanly."""
    with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
        db_path = tmp.name
        sqlite_url = f"sqlite+aiosqlite:///{db_path}"

        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option("sqlalchemy.url", sqlite_url)

        # Upgrade to head
        command.upgrade(alembic_cfg, "head")

        # Downgrade to base
        command.downgrade(alembic_cfg, "base")

        # Upgrade again to ensure re-application works
        command.upgrade(alembic_cfg, "head")


# --- Startup migrations (ADR-017) ---

HEAD = ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()


def _init(path: Path) -> str:
    async def run() -> str:
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        try:
            return await init_db(engine)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _version(path: Path) -> str | None:
    con = sqlite3.connect(path)
    try:
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None
    finally:
        con.close()


def _tables(path: Path) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def test_migrations_ship_inside_the_package() -> None:
    assert (MIGRATIONS_DIR / "env.py").exists()
    assert "kash" in MIGRATIONS_DIR.parts and "src" in MIGRATIONS_DIR.parts


def test_new_database_is_created_by_migrations(tmp_path) -> None:
    db = tmp_path / "new.db"
    assert _init(db) == "created"
    assert _version(db) == HEAD and "balance_snapshots" in _tables(db)
    assert _init(db) == "upgraded"  # restarting is a no-op


def test_database_made_by_create_all_is_stamped_once(tmp_path) -> None:
    """Every install before migrations ran at startup: tables, but no Alembic history."""
    db = tmp_path / "old.db"
    engine = create_engine(f"sqlite:///{db}")
    tables = [t for name, t in Base.metadata.tables.items() if name != "balance_snapshots"]
    Base.metadata.create_all(engine, tables=tables)  # an install from before snapshots
    with engine.begin() as con:
        con.exec_driver_sql(
            "INSERT INTO users (id, email, hashed_password, is_active, created_at, updated_at)"
            " VALUES ('00000000000000000000000000000001', 'me@x.test', '!', 1,"
            " CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
    engine.dispose()

    assert _init(db) == "stamped"
    assert _version(db) == HEAD and "balance_snapshots" in _tables(db)
    con = sqlite3.connect(db)
    assert con.execute("SELECT email FROM users").fetchone() == ("me@x.test",)  # data kept
    con.close()
    assert _init(db) == "upgraded"


def test_models_match_the_migrations(tmp_path) -> None:
    """A model change needs a migration: alembic revision --autogenerate -m '...'"""
    db = tmp_path / "head.db"
    _init(db)
    engine = create_engine(f"sqlite:///{db}")
    with engine.connect() as con:
        diffs = compare_metadata(
            MigrationContext.configure(con, opts={"compare_type": True}), Base.metadata
        )
    engine.dispose()
    assert diffs == [], f"models and migrations differ: {diffs}"
