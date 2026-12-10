"""0022_profiles: the books belong to profiles, not logins

Revision ID: f3c5a9d2e817
Revises: e2b8f4a60c17
Create Date: 2026-12-10 12:00:00.000000

No row changes. Adds ``profiles`` with a personal profile for every login that owns
data (in practice the owner, OWNER_USER_ID), whose id is that login's id, so every row
already points at it. Then the data tables' ``user_id`` foreign keys point at
``profiles`` instead of ``users`` (ADR-022, docs/BUSINESS_PROFILE.md).

SQLite can't change a foreign key in place, so each of those tables is rebuilt the way
SQLite's docs describe: create a copy from the table's own CREATE TABLE text with only the
``user_id`` reference changed, copy the rows, drop the old table, rename, recreate its
indexes. Working from the stored text keeps every column, default and other foreign key
exactly as it was (batch mode's reflection loses ON DELETE on inline REFERENCES, which
ALTER TABLE ADD COLUMN leaves). It needs foreign keys off, as they are on Alembic's own
connection: dropping a table with them on deletes its rows first, cascading elsewhere.
"""

import re
from collections import Counter
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3c5a9d2e817"
down_revision: str | Sequence[str] | None = "e2b8f4a60c17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_USER_ID = "00000000-0000-0000-0000-000000000001"

# Tables whose rows are a profile's books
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


def _check_sqlite_foreign_keys_off() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
        raise RuntimeError(
            "0022 rebuilds tables and must run with SQLite foreign keys off,"
            " or dropping a table would delete rows in the tables that point at it"
        )


def _sqlite_broken_links() -> Counter[str]:
    """Rows pointing at rows that don't exist, per table (SQLite only; PostgreSQL always
    enforces its foreign keys)."""
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return Counter()
    return Counter(row[0] for row in bind.exec_driver_sql("PRAGMA foreign_key_check"))


def _check_sqlite_integrity(before: Counter[str]) -> None:
    """The rebuild broke no links (SQLite checked nothing while foreign keys were off).
    Links that were already broken are left as they were: they aren't this migration's
    to fix, and refusing to start over them would lock the owner out."""
    after = _sqlite_broken_links()
    worse = {table: n for table, n in after.items() if n > before[table]}
    if worse:
        raise RuntimeError(f"0022: rows now point at missing rows: {worse}")


def _sqlite_rebuild(table: str, old: str, new: str) -> None:
    """Rebuild ``table`` from its stored CREATE TABLE text with ``user_id`` pointing at ``new``."""
    bind = op.get_bind()
    ddl: str = bind.execute(
        sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"), {"t": table}
    ).scalar_one()
    fk = re.compile(rf'(FOREIGN KEY\s*\(\s*"?user_id"?\s*\)\s*REFERENCES\s+)"?{old}"?(\s*\()', re.I)
    new_ddl, found = fk.subn(rf"\g<1>{new}\g<2>", ddl)
    if found != 1:
        raise RuntimeError(f"0022: expected one user_id foreign key to {old} in {table}: {ddl}")
    tmp = f"_kash_0022_{table}"
    head = re.compile(rf'^\s*CREATE TABLE\s+(?:"{table}"|{table})(?=\s*\()', re.I)
    new_ddl, renamed = head.subn(f'CREATE TABLE "{tmp}"', new_ddl)
    if renamed != 1:
        raise RuntimeError(f"0022: unexpected CREATE TABLE for {table}: {ddl}")
    indexes: list[str] = list(
        bind.execute(
            sa.text(
                "SELECT sql FROM sqlite_master"
                " WHERE type = 'index' AND tbl_name = :t AND sql IS NOT NULL"
            ),
            {"t": table},
        )
        .scalars()
        .all()
    )
    before = bind.exec_driver_sql(f'SELECT COUNT(*) FROM "{table}"').scalar()
    bind.exec_driver_sql(new_ddl)
    bind.exec_driver_sql(f'INSERT INTO "{tmp}" SELECT * FROM "{table}"')
    bind.exec_driver_sql(f'DROP TABLE "{table}"')
    bind.exec_driver_sql(f'ALTER TABLE "{tmp}" RENAME TO "{table}"')
    for index in indexes:
        bind.exec_driver_sql(index)
    after = bind.exec_driver_sql(f'SELECT COUNT(*) FROM "{table}"').scalar()
    if after != before:
        raise RuntimeError(f"0022: {table} had {before} rows and now has {after}")


def _repoint(table: str, old: str, new: str) -> None:
    """Make ``table.user_id`` reference ``new.id`` instead of ``old.id``."""
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        _sqlite_rebuild(table, old, new)
        return
    for fk in sa.inspect(bind).get_foreign_keys(table):
        if fk["constrained_columns"] == ["user_id"] and fk["referred_table"] == old:
            if not fk["name"]:
                raise RuntimeError(f"0022: unnamed user_id foreign key on {table}")
            op.drop_constraint(fk["name"], table, type_="foreignkey")
    op.create_foreign_key(
        f"{table}_user_id_fkey", table, new, ["user_id"], ["id"], ondelete="CASCADE"
    )


def _personal_profiles() -> list[dict[str, object]]:
    """A personal profile for the owner and for any other login that has data."""
    import uuid

    bind = op.get_bind()
    user_id = sa.column("user_id", sa.Uuid())
    owners: set[uuid.UUID] = set()
    for table in BOOKS:
        owners.update(
            bind.execute(sa.select(user_id).select_from(sa.table(table)).distinct()).scalars()
        )
    logins = set(
        bind.execute(sa.select(sa.column("id", sa.Uuid())).select_from(sa.table("users"))).scalars()
    )
    owner = uuid.UUID(OWNER_USER_ID)
    if owner in logins:
        owners.add(owner)
    return [
        {"id": uid, "kind": "personal", "name": "Personal", "owner_user_id": uid}
        for uid in sorted(owners & logins)
    ]


def upgrade() -> None:
    _check_sqlite_foreign_keys_off()
    broken = _sqlite_broken_links()
    profiles = op.create_table(
        "profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "settings", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True
        ),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_profiles_owner", "profiles", ["owner_user_id"], unique=False)
    rows = _personal_profiles()
    if rows:
        op.bulk_insert(profiles, rows)
    for table in BOOKS:
        _repoint(table, "users", "profiles")
    _check_sqlite_integrity(broken)


def downgrade() -> None:
    _check_sqlite_foreign_keys_off()
    broken = _sqlite_broken_links()
    for table in BOOKS:
        _repoint(table, "profiles", "users")
    _check_sqlite_integrity(broken)
    op.drop_index("idx_profiles_owner", table_name="profiles")
    op.drop_table("profiles")
