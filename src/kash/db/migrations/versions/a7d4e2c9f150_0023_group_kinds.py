"""0023_group_kinds: what a category group's money counts as

Revision ID: a7d4e2c9f150
Revises: f3c5a9d2e817
Create Date: 2026-12-10 15:00:00.000000

Adds ``category_groups.kind``: ``income``, ``cost_of_sales`` or ``expense``. Until now a
category counted as income when its group was named "Income"; that group becomes kind
``income`` and every other group ``expense``, so nothing counts differently
(ADR-023, docs/BUSINESS_PROFILE.md). A business profile's settings live in
``profiles.settings`` (0022), so no other column is needed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d4e2c9f150"
down_revision: str | Sequence[str] | None = "f3c5a9d2e817"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A plain ADD COLUMN: no table rebuild on SQLite.
    op.add_column(
        "category_groups",
        sa.Column("kind", sa.String(length=20), server_default="expense", nullable=False),
    )
    op.execute("UPDATE category_groups SET kind = 'income' WHERE LOWER(TRIM(name)) = 'income'")


def downgrade() -> None:
    # category_groups has one foreign key, a table-level constraint, which batch mode keeps.
    with op.batch_alter_table("category_groups", schema=None) as batch_op:
        batch_op.drop_column("kind")
