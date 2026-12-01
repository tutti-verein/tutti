# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add inventory counts and their entries (#241)

Revision ID: 0044
Revises: 0043
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONDITION_CHECK = "condition IN ('new', 'very_good', 'good', 'used', 'needs_repair', 'defective')"


def upgrade() -> None:
    """Creates ``inventory_counts`` and ``inventory_count_entries``."""
    op.create_table(
        "inventory_counts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("area", sa.String(length=32), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_by_id", sa.Uuid(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_by_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_counts_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["started_by_id"],
            ["users.id"],
            name=op.f("fk_inventory_counts_started_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["finished_by_id"],
            ["users.id"],
            name=op.f("fk_inventory_counts_finished_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_counts")),
    )
    op.create_index(
        "ix_inventory_counts_group_id_finished_at", "inventory_counts", ["group_id", "finished_at"]
    )

    op.create_table(
        "inventory_count_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("count_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column("number", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("single", sa.Boolean(), nullable=False),
        sa.Column("expected_quantity", sa.Integer(), nullable=False),
        sa.Column("counted_quantity", sa.Integer(), nullable=True),
        sa.Column("condition", sa.String(length=16), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_by_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "expected_quantity >= 0", name=op.f("ck_inventory_count_entries_expected_not_negative")
        ),
        sa.CheckConstraint(
            "counted_quantity >= 0", name=op.f("ck_inventory_count_entries_counted_not_negative")
        ),
        sa.CheckConstraint(CONDITION_CHECK, name=op.f("ck_inventory_count_entries_condition")),
        sa.ForeignKeyConstraint(
            ["count_id"],
            ["inventory_counts.id"],
            name=op.f("fk_inventory_count_entries_count_id_inventory_counts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["inventory_items.id"],
            name=op.f("fk_inventory_count_entries_item_id_inventory_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["checked_by_id"],
            ["users.id"],
            name=op.f("fk_inventory_count_entries_checked_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_count_entries")),
    )
    op.create_index("ix_inventory_count_entries_item_id", "inventory_count_entries", ["item_id"])
    op.create_index(
        "uq_inventory_count_entries_count_id_item_id",
        "inventory_count_entries",
        ["count_id", "item_id"],
        unique=True,
    )


def downgrade() -> None:
    """Drops both tables, all stocktakings and their entries are lost."""
    op.drop_index(
        "uq_inventory_count_entries_count_id_item_id", table_name="inventory_count_entries"
    )
    op.drop_index("ix_inventory_count_entries_item_id", table_name="inventory_count_entries")
    op.drop_table("inventory_count_entries")
    op.drop_index("ix_inventory_counts_group_id_finished_at", table_name="inventory_counts")
    op.drop_table("inventory_counts")
