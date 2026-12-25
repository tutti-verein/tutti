# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep what the association calls a function

An association lists the officers of a club under its own names. The club keeps its name of the
function and notes the other one beside it.

Refs #722

Revision ID: 0163
Revises: 0168
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0163"
down_revision: str | None = "0168"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the column, empty for every value that exists."""
    op.add_column(
        "register_values",
        sa.Column("association_name", sa.String(120), nullable=False, server_default=""),
    )


def downgrade() -> None:
    """Drops the column with the names in it."""
    op.drop_column("register_values", "association_name")
