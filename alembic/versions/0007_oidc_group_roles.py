# SPDX-License-Identifier: AGPL-3.0-or-later
"""Take admin rights and memberships from OIDC groups

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Renames the admin flag, revokes stored admin rights and marks OIDC memberships."""
    op.alter_column("users", "is_superadmin", new_column_name="is_admin")
    # Earlier grants came from an address or from the app. Only the next login may grant it now.
    op.execute("UPDATE users SET is_admin = false")
    op.execute("UPDATE memberships SET role = 'member' WHERE role = 'admin'")
    op.execute("UPDATE invitations SET role = 'member' WHERE role = 'admin'")

    op.add_column(
        "memberships",
        sa.Column("from_oidc", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("memberships", "from_oidc", server_default=None)


def downgrade() -> None:
    """Removes the OIDC marker and restores the old column name; rights stay revoked."""
    op.drop_column("memberships", "from_oidc")
    op.alter_column("users", "is_admin", new_column_name="is_superadmin")
