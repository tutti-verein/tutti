# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the switches for signature lines on the loan slip of a group (#420)

Revision ID: 0055
Revises: 0054
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``slip_signatures`` and ``slip_guardian_line`` to ``groups``, both off.

    Existing groups keep their slip as it was: the server default fills every row with false.
    """
    op.add_column(
        "groups",
        sa.Column("slip_signatures", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "groups",
        sa.Column(
            "slip_guardian_line", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )


def downgrade() -> None:
    """Drops both columns; the slips of every group lose their signature lines."""
    op.drop_column("groups", "slip_guardian_line")
    op.drop_column("groups", "slip_signatures")
