# SPDX-License-Identifier: AGPL-3.0-or-later
"""Store the order of the modules per group

Refs #738

Revision ID: 0094
Revises: 0093
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0094"
down_revision: str | None = "0093"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the nullable column ``groups.module_order``; ``NULL`` keeps the default order."""
    op.add_column("groups", sa.Column("module_order", postgresql.ARRAY(sa.String()), nullable=True))


def downgrade() -> None:
    """Drops ``groups.module_order``; a custom order of the modules is lost."""
    op.drop_column("groups", "module_order")
