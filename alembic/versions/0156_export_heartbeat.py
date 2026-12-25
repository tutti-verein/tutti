# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add a sign of life to the exports of accounts

Refs #1044

Revision ID: 0156
Revises: 0155
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0156"
down_revision: str | None = "0155"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``account_exports.heartbeat_at``, when the job last showed that it is at work."""
    op.add_column(
        "account_exports", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Drops the column; an interrupted export is then only noticed at the next start."""
    op.drop_column("account_exports", "heartbeat_at")
