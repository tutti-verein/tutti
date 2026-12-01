# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the heading font of the print design to groups

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the file name of the uploaded heading font, empty when the group has none."""
    op.add_column("groups", sa.Column("print_heading_font_path", sa.String(), nullable=True))


def downgrade() -> None:
    """Drops the column; the font files stay in the data directory of the group."""
    op.drop_column("groups", "print_heading_font_path")
