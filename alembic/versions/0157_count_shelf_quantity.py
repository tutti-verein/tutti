# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember what should lie in the store when a stock is counted

Refs #1075

Revision ID: 0157
Revises: 0156
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0157"
down_revision: str | None = "0156"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``inventory_count_entries.shelf_quantity``.

    Results from before stay without it: they keep the target from the start of the count.
    """
    op.add_column(
        "inventory_count_entries", sa.Column("shelf_quantity", sa.Integer(), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_inventory_count_entries_shelf_not_negative"),
        "inventory_count_entries",
        "shelf_quantity >= 0",
    )


def downgrade() -> None:
    """Drops the column; units that moved during a count then distort its result again."""
    op.drop_column("inventory_count_entries", "shelf_quantity")
