# SPDX-License-Identifier: AGPL-3.0-or-later
"""Color mode and language at the user

Refs #922

``users.color_mode`` and ``users.language`` hold the choices that lived in cookies only, so they
hold on every device and can be set through the API. Both are empty until the user chooses (or
until the first login after this change takes over the cookie of the device).

Revision ID: 0120
Revises: 0119
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0120"
down_revision: str | None = "0119"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the two nullable columns."""
    op.add_column("users", sa.Column("color_mode", sa.String(length=8), nullable=True))
    op.add_column("users", sa.Column("language", sa.String(length=8), nullable=True))


def downgrade() -> None:
    """Drops the two columns; the choices stay in the cookies of the devices."""
    op.drop_column("users", "language")
    op.drop_column("users", "color_mode")
