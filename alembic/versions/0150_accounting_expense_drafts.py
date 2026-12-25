# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drafts of expense claims

Refs #707

A member can keep an expense claim they have not handed in yet, with or without its receipt. Nobody
else sees it, so it is no row of ``accounting_expense_claims``: it has no number, no state and is no
part of the books.

Revision ID: 0150
Revises: 0149
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0150"
down_revision: str | None = "0149"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table."""
    op.create_table(
        "accounting_expense_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("spent_on", sa.Date(), nullable=True),
        sa.Column("purpose", sa.String(length=200), server_default="", nullable=False),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column("donate", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("storage_key", sa.String(length=300), nullable=True),
        sa.Column("filename", sa.String(length=255), server_default="", nullable=False),
        sa.Column("content_type", sa.String(length=100), server_default="", nullable=False),
        sa.Column("size", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_accounting_expense_drafts_amount_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_accounting_expense_drafts_account_id_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_accounting_expense_drafts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["accounting_cost_centers.id"],
            name=op.f("fk_accounting_expense_drafts_cost_center_id_accounting_cost_centers"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_expense_drafts")),
    )
    op.create_index(
        "ix_accounting_expense_drafts_account_id_user_id",
        "accounting_expense_drafts",
        ["account_id", "user_id"],
    )
    for column in ("user_id", "cost_center_id"):
        op.create_index(
            op.f(f"ix_accounting_expense_drafts_{column}"), "accounting_expense_drafts", [column]
        )


def downgrade() -> None:
    """Drops the table; the files of the receipts stay for the cleanup of the store."""
    op.drop_table("accounting_expense_drafts")
