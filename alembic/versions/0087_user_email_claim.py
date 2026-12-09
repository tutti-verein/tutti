# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember the claim the email address of a user came from

Refs #612

Revision ID: 0087
Revises: 0086
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0087"
down_revision: str | None = "0086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``users.email_claim``; existing users stay empty until their next login."""
    op.add_column("users", sa.Column("email_claim", sa.String(length=32), nullable=True))


def downgrade() -> None:
    """Drops ``users.email_claim``; the profile no longer names the source of the address."""
    op.drop_column("users", "email_claim")
