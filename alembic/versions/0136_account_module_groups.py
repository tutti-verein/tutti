# SPDX-License-Identifier: AGPL-3.0-or-later
"""The leading group of modules that run in one group of an account only

Refs #691

Creates ``account_module_groups``: which group of an account leads a module whose data belongs to
the account (the bookkeeping). Empty at first, the first group that switches the module on claims
it.

Revision ID: 0136
Revises: 0135
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0136"
down_revision: str | None = "0135"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table and its index."""
    op.create_table(
        "account_module_groups",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("module_key", sa.String(length=32), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_account_module_groups_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_account_module_groups_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "module_key", name=op.f("pk_account_module_groups")),
    )
    op.create_index(
        op.f("ix_account_module_groups_group_id"), "account_module_groups", ["group_id"]
    )


def downgrade() -> None:
    """Drops what ``upgrade`` created."""
    op.drop_table("account_module_groups")
