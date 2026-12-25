# SPDX-License-Identifier: AGPL-3.0-or-later
"""Decisions about proposals for entries

Refs #697

A proposal keeps the number of the invoice, why it was rejected and who decided about it when.

Revision ID: 0141
Revises: 0140
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0141"
down_revision: str | None = "0140"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the columns."""
    op.add_column(
        "accounting_proposals",
        sa.Column("external_reference", sa.String(length=100), server_default="", nullable=False),
    )
    op.add_column(
        "accounting_proposals",
        sa.Column("reason", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "accounting_proposals",
        sa.Column("withdrawn", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "accounting_proposals", sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("accounting_proposals", sa.Column("decided_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_accounting_proposals_decided_by_id_users"),
        "accounting_proposals",
        "users",
        ["decided_by_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drops the columns with what they hold."""
    for column in ("decided_by_id", "decided_at", "withdrawn", "reason", "external_reference"):
        op.drop_column("accounting_proposals", column)
