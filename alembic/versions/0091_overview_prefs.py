# SPDX-License-Identifier: AGPL-3.0-or-later
"""Store the personal layout of the overview page on the membership

Refs #672

Revision ID: 0091
Revises: 0090
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0091"
down_revision: str | None = "0090"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``memberships.overview_prefs`` (JSONB, nullable).

    Every existing membership keeps ``NULL``, which means the default order of the registry. No
    data is moved. Adding a nullable column without default only changes the catalog, so the
    table is locked for a moment at most.
    """
    op.add_column(
        "memberships",
        sa.Column("overview_prefs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Drops ``memberships.overview_prefs``; the personal layouts saved since are lost."""
    op.drop_column("memberships", "overview_prefs")
