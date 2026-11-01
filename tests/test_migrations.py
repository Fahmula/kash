"""Tests for Alembic migration execution."""

import asyncio
import sqlite3
import tempfile
from pathlib import Path

import pytest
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


def _legacy_db(path: Path, revision: str) -> None:
    """A database exactly as an older release made it: that revision's schema, some
    data, and no Alembic history (those releases used create_all)."""
    config = alembic_config(f"sqlite+aiosqlite:///{path}")
    command.upgrade(config, revision)
    con = sqlite3.connect(path)
    con.execute("DROP TABLE alembic_version")
    con.execute(
        "INSERT INTO users (id, email, hashed_password, is_active, created_at, updated_at)"
        " VALUES ('00000000000000000000000000000001', 'me@x.test', '!', 1,"
        " CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    )
    con.commit()
    con.close()


def _columns(path: Path, table: str) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    finally:
        con.close()


@pytest.mark.parametrize("revision", ["c36adc0a21cb", "b4e8c2d17a90"])
def test_older_install_is_stamped_and_upgraded(tmp_path, revision) -> None:
    """Installs from before startup migrations: every newer migration still applies."""
    db = tmp_path / "old.db"
    _legacy_db(db, revision)

    assert _init(db) == "stamped"
    assert _version(db) == HEAD
    assert "balance_snapshots" in _tables(db)
    assert {"sync_enabled", "sync_interval_hours", "sync_timezone"} <= _columns(db, "user_settings")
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


def test_no_sqlite_only_boolean_defaults_in_migrations() -> None:
    """Alembic autogenerate on SQLite writes booleans' defaults as text('0'), which
    PostgreSQL rejects (it broke fresh Unraid installs once). Use sa.false()/sa.true()."""
    import re

    bad = re.compile(r"server_default=sa\.text\(\s*['\"][01]['\"]\s*\)")
    offenders = [
        p.name for p in (MIGRATIONS_DIR / "versions").glob("*.py") if bad.search(p.read_text())
    ]
    assert offenders == [], f"use sa.false()/sa.true(): {offenders}"


def test_empty_descriptions_are_filled(tmp_path) -> None:
    """Rows the bank sent empty take their payee; rows with any text are left alone."""
    db = tmp_path / "empty.db"
    config = alembic_config(f"sqlite+aiosqlite:///{db}")
    command.upgrade(config, "9f4c7b2e5a81")
    con = sqlite3.connect(db)
    rows = [
        ("1", "", "", "Dunkin'"),
        ("2", "", "", "(Enter transaction description here.)"),
        ("3", " ", "", None),
        ("4", "Rent", "POS 123", "Landlord"),
    ]
    for row in rows:
        con.execute(
            "INSERT INTO transactions (id, user_id, account_id, date, amount, type,"
            " clean_description, original_description, merchant_name, is_pending, is_transfer,"
            " is_ignored, source) VALUES (?, 'u', 'a', '2026-10-20', -1, 'debit', ?, ?, ?,"
            " 0, 0, 0, 'sync')",
            row,
        )
    con.commit()
    con.close()

    command.upgrade(config, "a1f6d3c8e245")

    con = sqlite3.connect(db)
    saved = con.execute(
        "SELECT clean_description, original_description, merchant_name FROM transactions"
        " ORDER BY id"
    ).fetchall()
    con.close()
    assert saved == [
        ("Dunkin'", "Dunkin'", "Dunkin'"),
        ("No description from bank", "No description from bank", None),
        ("No description from bank", "No description from bank", None),
        ("Rent", "POS 123", "Landlord"),
    ]
