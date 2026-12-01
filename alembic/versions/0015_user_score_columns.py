# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the chosen columns of the score list to users

Revision ID: 0015
Revises: 0014
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the list of field keys, empty for the default columns."""
    op.add_column("users", sa.Column("score_columns", postgresql.ARRAY(sa.String()), nullable=True))


def downgrade() -> None:
    """Drops the column."""
    op.drop_column("users", "score_columns")
