# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the profile picture of the identity provider to users

Revision ID: 0013
Revises: 0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds checksum, file type and fetch time of the picture, all empty without a picture."""
    op.add_column("users", sa.Column("picture_sha256", sa.String(), nullable=True))
    op.add_column("users", sa.Column("picture_type", sa.String(), nullable=True))
    op.add_column(
        "users", sa.Column("picture_fetched_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Drops the columns; the picture files stay in the data directory."""
    op.drop_column("users", "picture_fetched_at")
    op.drop_column("users", "picture_type")
    op.drop_column("users", "picture_sha256")
