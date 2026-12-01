# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mark import parts whose instrument the vision fallback suggested

Revision ID: 0021
Revises: 0020
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the flag, false for every existing part."""
    op.add_column(
        "import_parts",
        sa.Column("vision_suggested", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("import_parts", "vision_suggested", server_default=None)


def downgrade() -> None:
    """Drops the flag."""
    op.drop_column("import_parts", "vision_suggested")
