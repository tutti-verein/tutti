# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add ``users.sessions_valid_from`` to end every session of a user (#531)

Sessions are signed cookies without a server-side store. The factory reset that keeps the users
ends their sessions by setting this time: a session whose login is older counts as logged out.

Revision ID: 0070
Revises: 0069
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0070"
down_revision: str | None = "0069"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the empty column; no user has an ended session yet."""
    op.add_column("users", sa.Column("sessions_valid_from", sa.DateTime(timezone=True)))


def downgrade() -> None:
    """Drops the column again."""
    op.drop_column("users", "sessions_valid_from")
