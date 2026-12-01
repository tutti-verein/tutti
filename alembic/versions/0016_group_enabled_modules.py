# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the modules a group has switched on

Revision ID: 0016
Revises: 0015
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the list of module keys; every existing group keeps using the module "noten"."""
    op.add_column(
        "groups",
        sa.Column(
            "enabled_modules",
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default=sa.text("'{noten}'"),
        ),
    )


def downgrade() -> None:
    """Drops the column."""
    op.drop_column("groups", "enabled_modules")
