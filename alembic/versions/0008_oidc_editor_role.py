# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mark editor roles granted by an OIDC editor group

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the marker; existing roles were set in the app and stay as they are."""
    op.add_column(
        "memberships",
        sa.Column("role_from_oidc", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("memberships", "role_from_oidc", server_default=None)


def downgrade() -> None:
    """Removes the marker, granted editor roles stay as if set in the app."""
    op.drop_column("memberships", "role_from_oidc")
