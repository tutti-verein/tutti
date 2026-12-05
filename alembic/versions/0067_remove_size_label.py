# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drop the size label of inventory categories (#512)

The category no longer says what its sizes measure (``size_label``, e.g. "Konfektionsgröße"):
the field is always shown as "Größe". The existing values are discarded.

Revision ID: 0067
Revises: 0066
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0067"
down_revision: str | None = "0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drops ``inventory_categories.size_label``; its values are lost."""
    op.drop_column("inventory_categories", "size_label")


def downgrade() -> None:
    """Adds ``size_label`` back as an empty nullable column; the dropped values do not return."""
    op.add_column(
        "inventory_categories", sa.Column("size_label", sa.String(length=50), nullable=True)
    )
