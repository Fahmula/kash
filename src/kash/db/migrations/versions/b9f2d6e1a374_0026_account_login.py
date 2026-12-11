"""0026_account_login: which bank login each account comes through

Revision ID: b9f2d6e1a374
Revises: e7a1c3f5b208
Create Date: 2026-12-11 16:00:00.000000

Additive only: ``accounts.login_id``, SimpleFIN's ``conn_id`` for the bank login the
account was last reported through. SimpleFIN refreshes each login on its own, so a
stalled login is noticed per login, also when another login at the same bank (a
business login next to a personal one) keeps updating. Filled in by the next sync.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b9f2d6e1a374"
down_revision: str | Sequence[str] | None = "e7a1c3f5b208"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.add_column(sa.Column("login_id", sa.String(length=255), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_column("login_id")
