# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the display name of the heading font to groups

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the name of the uploaded heading font, empty for fonts stored before this change."""
    op.add_column("groups", sa.Column("print_heading_font_name", sa.String(), nullable=True))


def downgrade() -> None:
    """Drops the column."""
    op.drop_column("groups", "print_heading_font_name")
