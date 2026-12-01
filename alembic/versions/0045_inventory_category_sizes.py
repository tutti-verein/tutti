# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add size label and size options to inventory categories

Revision ID: 0045
Revises: 0044
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``inventory_categories.size_label`` and ``size_options`` (default empty list)."""
    op.add_column(
        "inventory_categories",
        sa.Column("size_label", sa.String(length=50), nullable=True),
    )
    op.add_column(
        "inventory_categories",
        sa.Column(
            "size_options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Drops both columns; the configured size labels and options are lost."""
    op.drop_column("inventory_categories", "size_options")
    op.drop_column("inventory_categories", "size_label")
