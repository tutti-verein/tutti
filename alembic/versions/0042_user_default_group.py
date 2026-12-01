# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the default group a user's start page opens right away (#255)

Revision ID: 0042
Revises: 0041
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the nullable ``users.default_group_id`` with a foreign key to ``groups`` (SET NULL)."""
    op.add_column("users", sa.Column("default_group_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_users_default_group_id_groups"),
        "users",
        "groups",
        ["default_group_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drops the foreign key and ``users.default_group_id``; the chosen default groups are lost."""
    op.drop_constraint(op.f("fk_users_default_group_id_groups"), "users", type_="foreignkey")
    op.drop_column("users", "default_group_id")
