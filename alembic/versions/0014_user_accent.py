# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the accent of the interface to users

Revision ID: 0014
Revises: 0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the key of the chosen accent, empty for the default of the installation."""
    op.add_column("users", sa.Column("accent", sa.String(), nullable=True))


def downgrade() -> None:
    """Drops the column."""
    op.drop_column("users", "accent")
