# SPDX-License-Identifier: AGPL-3.0-or-later
"""Source of the roles of a membership

Refs #714

Adds ``membership_roles.source`` (``manual`` or ``register``): a function of the card index that
points at a role gives it to the linked member while the function runs, and the sync only ever
removes the rows it made itself. Every existing row is ``manual``. The triggers of migration 0033
fire on the table as before, so ``groups.rights_version`` rises with every change.

Revision ID: 0124
Revises: 0123
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0124"
down_revision: str | None = "0123"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the column ``membership_roles.source`` with its check constraint."""
    op.add_column(
        "membership_roles",
        sa.Column("source", sa.String(length=16), server_default="manual", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_membership_roles_source"), "membership_roles", "source IN ('manual', 'register')"
    )


def downgrade() -> None:
    """Drops the column; roles the card index gave stay as manual roles."""
    op.drop_constraint(op.f("ck_membership_roles_source"), "membership_roles", type_="check")
    op.drop_column("membership_roles", "source")
