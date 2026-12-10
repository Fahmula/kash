"""0025_api_clients: apps connected to a business through the API

Revision ID: e7a1c3f5b208
Revises: c4e8b1d7a925
Create Date: 2026-12-10 22:00:00.000000

ADR-025, docs/BUSINESS_PROFILE.md section 6, docs/API.md.

- ``api_clients``: an app connected to a business profile, with its token's SHA-256
  hash (never the token), its scopes and the revenue category for its paid receivables.
- ``receivables.client_id`` gets its foreign key to ``api_clients`` (ON DELETE SET
  NULL: removing an app keeps its receivables, as if added by hand).
- ``receivables.voided_at``: when a receivable was voided, which the API returns.

SQLite can't add a foreign key in place, so ``receivables`` is rebuilt from its own
stored CREATE TABLE text with the constraint added, as 0022 does: copy the rows, drop
the old table, rename, recreate its indexes. That needs foreign keys off, as they are on
Alembic's own connection: dropping a table with them on deletes its rows first, which
would cascade to ``receivable_match_items``.
"""

import re
from collections import Counter
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e7a1c3f5b208"
down_revision: str | Sequence[str] | None = "c4e8b1d7a925"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
FK_NAME = "receivables_client_id_fkey"
FK_SQL = (
    f"CONSTRAINT {FK_NAME} FOREIGN KEY(client_id) REFERENCES api_clients (id) ON DELETE SET NULL"
)


def _check_sqlite_foreign_keys_off() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite" and bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
        raise RuntimeError(
            "0025 rebuilds receivables and must run with SQLite foreign keys off,"
            " or dropping it would delete the rows that point at it"
        )


def _broken_links() -> Counter[str]:
    return Counter(row[0] for row in op.get_bind().exec_driver_sql("PRAGMA foreign_key_check"))


def _sqlite_rebuild_receivables(add_fk: bool) -> None:
    """Rebuild ``receivables`` from its stored CREATE TABLE text, with the client_id
    foreign key added (``add_fk``) or taken out."""
    bind = op.get_bind()
    _check_sqlite_foreign_keys_off()
    broken = _broken_links()
    ddl: str = bind.execute(
        sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'receivables'")
    ).scalar_one()
    if add_fk:
        new_ddl, found = re.subn(r"\)\s*$", f",\n\t{FK_SQL}\n)", ddl)
    else:
        new_ddl, found = re.subn(rf",\s*{re.escape(FK_SQL)}", "", ddl)
    if found != 1:
        raise RuntimeError(f"0025: unexpected CREATE TABLE for receivables: {ddl}")
    tmp = "_kash_0025_receivables"
    new_ddl, renamed = re.subn(
        r'^\s*CREATE TABLE\s+(?:"receivables"|receivables)(?=\s*\()',
        f'CREATE TABLE "{tmp}"',
        new_ddl,
        flags=re.I,
    )
    if renamed != 1:
        raise RuntimeError(f"0025: unexpected CREATE TABLE for receivables: {ddl}")
    indexes = (
        bind.execute(
            sa.text(
                "SELECT sql FROM sqlite_master WHERE type = 'index'"
                " AND tbl_name = 'receivables' AND sql IS NOT NULL"
            )
        )
        .scalars()
        .all()
    )
    before = bind.exec_driver_sql("SELECT COUNT(*) FROM receivables").scalar()
    bind.exec_driver_sql(new_ddl)
    bind.exec_driver_sql(f'INSERT INTO "{tmp}" SELECT * FROM receivables')
    bind.exec_driver_sql("DROP TABLE receivables")
    bind.exec_driver_sql(f'ALTER TABLE "{tmp}" RENAME TO receivables')
    for index in indexes:
        bind.exec_driver_sql(index)
    after = bind.exec_driver_sql("SELECT COUNT(*) FROM receivables").scalar()
    if after != before:
        raise RuntimeError(f"0025: receivables had {before} rows and now has {after}")
    worse = {t: n for t, n in _broken_links().items() if n > broken[t]}
    if worse:
        raise RuntimeError(f"0025: rows now point at missing rows: {worse}")


def upgrade() -> None:
    op.create_table(
        "api_clients",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("scopes", JSON, nullable=False),
        sa.Column("revenue_category_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_hint", sa.String(length=16), nullable=False),
        sa.Column("token_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["revenue_category_id"], ["categories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_api_clients_user", "api_clients", ["user_id"], unique=False)
    op.create_index(op.f("ix_api_clients_token_hash"), "api_clients", ["token_hash"], unique=True)
    op.add_column("receivables", sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_rebuild_receivables(add_fk=True)
    else:
        op.create_foreign_key(
            FK_NAME, "receivables", "api_clients", ["client_id"], ["id"], ondelete="SET NULL"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_rebuild_receivables(add_fk=False)
    else:
        op.drop_constraint(FK_NAME, "receivables", type_="foreignkey")
    op.drop_column("receivables", "voided_at")
    op.drop_index(op.f("ix_api_clients_token_hash"), table_name="api_clients")
    op.drop_index("idx_api_clients_user", table_name="api_clients")
    op.drop_table("api_clients")
