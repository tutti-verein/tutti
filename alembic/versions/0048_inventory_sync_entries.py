# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add inventory_sync_entries for the offline sync of the inventory (#208)

Revision ID: 0048
Revises: 0047
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table with its indexes.

    The table starts empty: the full sync reads the items directly, entries appear with the
    next change.
    """
    op.create_table(
        "inventory_sync_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.Column("deleted", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_sync_entries_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_sync_entries")),
    )
    op.create_index(
        "uq_inventory_sync_entries_group_id_kind_object_id",
        "inventory_sync_entries",
        ["group_id", "kind", "object_id"],
        unique=True,
    )
    op.create_index(
        "ix_inventory_sync_entries_group_id_change_seq",
        "inventory_sync_entries",
        ["group_id", "change_seq"],
    )
    op.create_index(
        op.f("ix_inventory_sync_entries_changed_at"), "inventory_sync_entries", ["changed_at"]
    )


def downgrade() -> None:
    """Drops the table with its indexes; the entries are lost, the app syncs in full again."""
    op.drop_index(op.f("ix_inventory_sync_entries_changed_at"), table_name="inventory_sync_entries")
    op.drop_index(
        "ix_inventory_sync_entries_group_id_change_seq", table_name="inventory_sync_entries"
    )
    op.drop_index(
        "uq_inventory_sync_entries_group_id_kind_object_id", table_name="inventory_sync_entries"
    )
    op.drop_table("inventory_sync_entries")
