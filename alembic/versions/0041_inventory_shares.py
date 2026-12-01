# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add inventory shares: grants of a primary group to other groups of the account

Revision ID: 0041
Revises: 0040
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEVEL_CHECK = "level IN ('read', 'issue', 'write')"

# Stands for "whole inventory" in the unique index, so NULL categories collide as well
ZERO_UUID = "'00000000-0000-0000-0000-000000000000'::uuid"


def upgrade() -> None:
    """Creates ``inventory_shares`` with its unique scope index and the recipient index."""
    op.create_table(
        "inventory_shares",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("recipient_group_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(LEVEL_CHECK, name=op.f("ck_inventory_shares_level")),
        sa.CheckConstraint(
            "group_id <> recipient_group_id", name=op.f("ck_inventory_shares_not_to_itself")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_shares_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_shares_recipient_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["inventory_categories.id"],
            name=op.f("fk_inventory_shares_category_id_inventory_categories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_shares")),
    )
    op.create_index(
        "uq_inventory_shares_scope",
        "inventory_shares",
        ["group_id", "recipient_group_id", sa.text(f"coalesce(category_id, {ZERO_UUID})")],
        unique=True,
    )
    op.create_index(
        "ix_inventory_shares_recipient_group_id", "inventory_shares", ["recipient_group_id"]
    )


def downgrade() -> None:
    """Drops ``inventory_shares``, all grants between groups are lost."""
    op.drop_index("ix_inventory_shares_recipient_group_id", table_name="inventory_shares")
    op.drop_index("uq_inventory_shares_scope", table_name="inventory_shares")
    op.drop_table("inventory_shares")
