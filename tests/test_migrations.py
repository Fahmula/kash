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


# --- 0022: the books belong to profiles (ADR-022) ---

BEFORE_PROFILES = "e2b8f4a60c17"
PROFILES = "f3c5a9d2e817"
OWNER_HEX = "00000000000000000000000000000001"
BOOKS = (
    "accounts",
    "ai_runs",
    "ai_suggestions",
    "bill_detection_candidates",
    "bill_dismissals",
    "bills",
    "budgets",
    "categories",
    "category_groups",
    "goals",
    "recurring_transactions",
    "rules",
    "transactions",
)


def _foreign_keys(con: sqlite3.Connection, table: str) -> set[tuple[str, str, str]]:
    """(column, referenced table, on delete) for each of ``table``'s foreign keys."""
    return {(r[3], r[2], r[6]) for r in con.execute(f"PRAGMA foreign_key_list({table})")}


def _seed_books(con: sqlite3.Connection) -> None:
    con.execute(
        "INSERT INTO users (id, email, hashed_password, is_active) VALUES (?, 'me@x.test', '!', 1)",
        (OWNER_HEX,),
    )
    con.execute(
        "INSERT INTO category_groups (id, user_id, name, sort_order) VALUES ('g1', ?, 'Food', 0)",
        (OWNER_HEX,),
    )
    con.execute(
        "INSERT INTO categories (id, user_id, group_id, name, icon, color, is_system, is_hidden,"
        " sort_order) VALUES ('c1', ?, 'g1', 'Groceries', 'tag', '#000', 0, 0, 0)",
        (OWNER_HEX,),
    )
    con.execute(
        "INSERT INTO accounts (id, user_id, name, account_type, currency, current_balance,"
        " is_active, include_in_net_worth) VALUES ('a1', ?, 'Checking', 'checking', 'USD', 10,"
        " 1, 1)",
        (OWNER_HEX,),
    )
    for tx_id, account in (("t1", "a1"), ("t2", "gone")):  # t2: a link broken long ago
        con.execute(
            "INSERT INTO transactions (id, user_id, account_id, category_id, date, amount, type,"
            " original_description, clean_description, is_pending, is_transfer, is_ignored,"
            " source) VALUES (?, ?, ?, 'c1', '2026-12-01', -5, 'debit', 'Shop', 'Shop', 0, 0, 0,"
            " 'manual')",
            (tx_id, OWNER_HEX, account),
        )
    con.commit()


def test_0022_gives_the_books_to_a_personal_profile(tmp_path) -> None:
    """Every row stays where it was; user_id now points at the owner's personal profile,
    whose id is the owner's; every other foreign key keeps its ON DELETE."""
    db = tmp_path / "profiles.db"
    config = alembic_config(f"sqlite+aiosqlite:///{db}")
    command.upgrade(config, BEFORE_PROFILES)
    con = sqlite3.connect(db)
    _seed_books(con)
    keys_before = {t: _foreign_keys(con, t) for t in BOOKS}
    rows_before = {t: con.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in BOOKS}
    indexes_before = set(con.execute("SELECT name FROM sqlite_master WHERE type = 'index'"))
    con.close()

    command.upgrade(config, PROFILES)

    con = sqlite3.connect(db)
    assert con.execute("SELECT id, kind, name, owner_user_id FROM profiles").fetchall() == [
        (OWNER_HEX, "personal", "Personal", OWNER_HEX)
    ]
    for table in BOOKS:
        expected = {
            (col, "profiles" if col == "user_id" else ref, on_delete)
            for col, ref, on_delete in keys_before[table]
        }
        assert _foreign_keys(con, table) == expected, table
        assert con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() == rows_before[table]
    assert indexes_before <= set(con.execute("SELECT name FROM sqlite_master WHERE type='index'"))
    # Only the link that was already broken is still broken.
    broken = con.execute("PRAGMA foreign_key_check").fetchall()
    assert [(table, parent) for table, _, parent, _ in broken] == [("transactions", "accounts")]
    con.close()

    command.downgrade(config, BEFORE_PROFILES)

    con = sqlite3.connect(db)
    assert "profiles" not in {
        r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table in BOOKS:
        assert _foreign_keys(con, table) == keys_before[table], table
        assert con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() == rows_before[table]
    con.close()


def test_0022_on_a_new_install_has_no_profile_until_setup(tmp_path) -> None:
    """No login yet: no profile either; first-run setup makes both (seed_initial_defaults)."""
    db = tmp_path / "new.db"
    command.upgrade(alembic_config(f"sqlite+aiosqlite:///{db}"), PROFILES)
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (0,)
    con.close()


GROUP_KINDS = "a7d4e2c9f150"


def test_0023_gives_category_groups_a_kind(tmp_path) -> None:
    """A group named Income (any case or spacing) counts as income; the rest are spending.
    Downgrading drops the column and keeps the groups."""
    db = tmp_path / "kinds.db"
    config = alembic_config(f"sqlite+aiosqlite:///{db}")
    command.upgrade(config, PROFILES)
    con = sqlite3.connect(db)
    _seed_books(con)
    con.execute(
        "INSERT INTO category_groups (id, user_id, name, sort_order)"
        " VALUES ('g2', ?, ' income ', 1)",
        (OWNER_HEX,),
    )
    con.commit()
    con.close()

    command.upgrade(config, GROUP_KINDS)

    con = sqlite3.connect(db)
    assert con.execute("SELECT id, kind FROM category_groups ORDER BY id").fetchall() == [
        ("g1", "expense"),
        ("g2", "income"),
    ]
    con.close()

    command.downgrade(config, PROFILES)

    con = sqlite3.connect(db)
    columns = {r[1] for r in con.execute("PRAGMA table_info(category_groups)")}
    assert "kind" not in columns
    assert con.execute("SELECT COUNT(*) FROM category_groups").fetchone() == (2,)
    con.close()


RECEIVABLES = "c4e8b1d7a925"
RECEIVABLE_TABLES = {
    "receivables",
    "receivable_matches",
    "receivable_match_items",
    "customer_payer_names",
}


def test_0024_adds_receivables_and_takes_them_away(tmp_path) -> None:
    """Four new tables, each owned by a profile; downgrading drops them and nothing else."""
    db = tmp_path / "receivables.db"
    config = alembic_config(f"sqlite+aiosqlite:///{db}")
    command.upgrade(config, GROUP_KINDS)
    con = sqlite3.connect(db)
    _seed_books(con)
    tables_before = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()

    command.upgrade(config, RECEIVABLES)

    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables - tables_before == RECEIVABLE_TABLES
    for table in ("receivables", "receivable_matches", "customer_payer_names"):
        assert ("user_id", "profiles", "CASCADE") in _foreign_keys(con, table), table
    assert ("transaction_id", "transactions", "CASCADE") in _foreign_keys(con, "receivable_matches")
    con.close()

    command.downgrade(config, GROUP_KINDS)

    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == tables_before
    con.close()


API_CLIENTS = "e7a1c3f5b208"


def test_0025_adds_api_clients_and_keeps_every_receivable(tmp_path) -> None:
    """api_clients is new; receivables gets voided_at and a client_id foreign key
    (SET NULL), keeping its rows, indexes and the match items that point at it."""
    db = tmp_path / "apps.db"
    config = alembic_config(f"sqlite+aiosqlite:///{db}")
    command.upgrade(config, RECEIVABLES)
    con = sqlite3.connect(db)
    _seed_books(con)
    con.execute(
        "INSERT INTO receivable_matches (id, user_id, transaction_id, score, reasons, status)"
        " VALUES ('m1', ?, 't1', 90, '[]', 'applied')",
        (OWNER_HEX,),
    )
    con.execute(
        "INSERT INTO receivables (id, user_id, customer_name, amount, issued_on, due_on,"
        " payer_hints, status, match_id) VALUES ('r1', ?, 'Northwind', 3350, '2026-12-01',"
        " '2026-12-31', '[]', 'paid', 'm1')",
        (OWNER_HEX,),
    )
    con.execute("INSERT INTO receivable_match_items (match_id, receivable_id) VALUES ('m1', 'r1')")
    con.commit()
    keys_before = _foreign_keys(con, "receivables")
    rows_before = con.execute("SELECT * FROM receivables").fetchall()
    indexes_before = set(con.execute("SELECT name, sql FROM sqlite_master WHERE type='index'"))
    con.close()

    command.upgrade(config, API_CLIENTS)

    con = sqlite3.connect(db)
    assert ("user_id", "profiles", "CASCADE") in _foreign_keys(con, "api_clients")
    assert _foreign_keys(con, "receivables") == keys_before | {
        ("client_id", "api_clients", "SET NULL")
    }
    assert [row[:-1] for row in con.execute("SELECT * FROM receivables")] == rows_before
    assert con.execute("SELECT voided_at FROM receivables").fetchall() == [(None,)]
    assert con.execute("SELECT * FROM receivable_match_items").fetchall() == [("m1", "r1")]
    assert indexes_before <= set(
        con.execute("SELECT name, sql FROM sqlite_master WHERE type='index'")
    )
    con.close()

    command.downgrade(config, RECEIVABLES)

    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "api_clients" not in tables
    assert _foreign_keys(con, "receivables") == keys_before
    assert con.execute("SELECT * FROM receivables").fetchall() == rows_before
    assert con.execute("SELECT * FROM receivable_match_items").fetchall() == [("m1", "r1")]
    con.close()
