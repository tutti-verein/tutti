# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add inventory_items.parent_id for sets of a main item and its parts (#211)

Revision ID: 0047
Revises: 0046
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the nullable ``parent_id`` with its foreign key, index and self-reference check.

    Existing items belong to no set, so no data has to be moved.
    """
    op.add_column("inventory_items", sa.Column("parent_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_inventory_items_parent_id_inventory_items"),
        "inventory_items",
        "inventory_items",
        ["parent_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_inventory_items_parent_id", "inventory_items", ["parent_id"])
    op.create_check_constraint(
        op.f("ck_inventory_items_parent_not_self"), "inventory_items", "parent_id <> id"
    )


def downgrade() -> None:
    """Drops the check, index, foreign key and column again; set memberships are lost."""
    op.drop_constraint(op.f("ck_inventory_items_parent_not_self"), "inventory_items", type_="check")
    op.drop_index("ix_inventory_items_parent_id", table_name="inventory_items")
    op.drop_constraint(
        op.f("fk_inventory_items_parent_id_inventory_items"), "inventory_items", type_="foreignkey"
    )
    op.drop_column("inventory_items", "parent_id")
