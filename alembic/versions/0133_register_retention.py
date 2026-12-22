# SPDX-License-Identifier: AGPL-3.0-or-later
"""Retention and erasure of the member records

Refs #724

Adds ``register_people.erased_on`` (the day the personal data were erased) and the retention
settings of a club to ``register_settings``: months after leaving (default 24), months after
death (empty keeps the dead for the chronicle) and whether the chronicle stays after an erasure.

Revision ID: 0133
Revises: 0132
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0133"
down_revision: str | None = "0132"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the columns."""
    op.add_column("register_people", sa.Column("erased_on", sa.Date(), nullable=True))
    op.add_column(
        "register_settings",
        sa.Column("retention_left_months", sa.Integer(), server_default="24", nullable=False),
    )
    op.add_column(
        "register_settings", sa.Column("retention_deceased_months", sa.Integer(), nullable=True)
    )
    op.add_column(
        "register_settings",
        sa.Column("keep_chronicle", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )


def downgrade() -> None:
    """Drops the columns."""
    op.drop_column("register_settings", "keep_chronicle")
    op.drop_column("register_settings", "retention_deceased_months")
    op.drop_column("register_settings", "retention_left_months")
    op.drop_column("register_people", "erased_on")
