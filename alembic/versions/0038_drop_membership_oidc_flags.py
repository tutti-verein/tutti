# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drop the OIDC flags from memberships, the identity provider no longer grants memberships or roles

Revision ID: 0038
Revises: 0037
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drops ``memberships.from_oidc`` and ``memberships.role_from_oidc``.

    Existing memberships stay as ordinary app memberships, no data is moved.
    """
    op.drop_column("memberships", "role_from_oidc")
    op.drop_column("memberships", "from_oidc")


def downgrade() -> None:
    """Re-adds both columns with every row set to false.

    The original values are not recoverable, but upgrade() never kept them
    meaningful: all memberships count as app memberships afterwards.
    """
    op.add_column(
        "memberships",
        sa.Column("from_oidc", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "memberships",
        sa.Column("role_from_oidc", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # The models set the default in Python, so the schema keeps no server default (as in 0007/0008).
    op.alter_column("memberships", "from_oidc", server_default=None)
    op.alter_column("memberships", "role_from_oidc", server_default=None)
