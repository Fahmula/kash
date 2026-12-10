"""0024_receivables: money customers owe a business, and the deposits that pay it

Revision ID: c4e8b1d7a925
Revises: a7d4e2c9f150
Create Date: 2026-12-10 18:00:00.000000

Additive: four new tables (ADR-024, docs/BUSINESS_PROFILE.md section 5).

- ``receivables``: an invoice sent and not yet paid, added by hand (``client_id`` NULL)
  or later by a connected app. ``client_id`` gets its foreign key with ``api_clients``
  in 0025.
- ``receivable_matches``: one deposit paying one or more receivables, a suggestion
  until it's applied; it remembers the deposit's category for undo.
- ``receivable_match_items``: which receivables a match pays.
- ``customer_payer_names``: the bank names a customer has paid under, learned from
  applied matches.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4e8b1d7a925"
down_revision: str | Sequence[str] | None = "a7d4e2c9f150"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _timestamps() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    op.create_table(
        "receivable_matches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("reasons", JSON, nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("decided_by", sa.String(length=10), nullable=True),
        sa.Column("previous_category_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["transaction_id"], ["transactions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["previous_category_id"], ["categories.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_receivable_matches_user_status", "receivable_matches", ["user_id", "status"]
    )
    op.create_index("idx_receivable_matches_transaction", "receivable_matches", ["transaction_id"])

    op.create_table(
        "receivables",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(length=200), nullable=True),
        sa.Column("customer_name", sa.String(length=255), nullable=False),
        sa.Column("customer_ref", sa.String(length=200), nullable=True),
        sa.Column("reference", sa.String(length=100), nullable=True),
        sa.Column("source_url", sa.String(length=2048), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("expected_on", sa.Date(), nullable=True),
        sa.Column("payer_hints", JSON, nullable=False),
        sa.Column("status", sa.String(length=20), server_default="open", nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("paid_amount", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("paid_by", sa.String(length=10), nullable=True),
        sa.Column("match_id", sa.Uuid(), nullable=True),
        sa.Column("void_reason", sa.String(length=20), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["match_id"], ["receivable_matches.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", "external_id", name="uq_receivable_external"),
    )
    op.create_index("idx_receivables_user_status", "receivables", ["user_id", "status"])
    op.create_index("idx_receivables_client_updated", "receivables", ["client_id", "updated_at"])

    op.create_table(
        "receivable_match_items",
        sa.Column("match_id", sa.Uuid(), nullable=False),
        sa.Column("receivable_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["match_id"], ["receivable_matches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["receivable_id"], ["receivables.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("match_id", "receivable_id"),
    )

    op.create_table(
        "customer_payer_names",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("customer_key", sa.String(length=255), nullable=False),
        sa.Column("payer_key", sa.String(length=255), nullable=False),
        sa.Column(
            "learned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "customer_key", "payer_key", name="uq_customer_payer"),
    )


def downgrade() -> None:
    op.drop_table("customer_payer_names")
    op.drop_table("receivable_match_items")
    op.drop_index("idx_receivables_client_updated", table_name="receivables")
    op.drop_index("idx_receivables_user_status", table_name="receivables")
    op.drop_table("receivables")
    op.drop_index("idx_receivable_matches_transaction", table_name="receivable_matches")
    op.drop_index("idx_receivable_matches_user_status", table_name="receivable_matches")
    op.drop_table("receivable_matches")
