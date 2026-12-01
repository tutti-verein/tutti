# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add inventory maintenance records and inspection intervals (#212)

Revision ID: 0043
Revises: 0042
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND_CHECK = "kind IN ('maintenance', 'repair', 'inspection')"
STATUS_CHECK = "status IN ('open', 'in_progress', 'done', 'deferred')"


def upgrade() -> None:
    """Adds ``check_interval_months`` to categories and items, creates ``inventory_maintenance``."""
    op.add_column(
        "inventory_categories", sa.Column("check_interval_months", sa.Integer(), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_inventory_categories_check_interval_positive"),
        "inventory_categories",
        "check_interval_months >= 1",
    )
    op.add_column(
        "inventory_items", sa.Column("check_interval_months", sa.Integer(), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_inventory_items_check_interval_positive"),
        "inventory_items",
        "check_interval_months >= 1",
    )

    op.create_table(
        "inventory_maintenance",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("reported_on", sa.Date(), nullable=False),
        sa.Column("done_on", sa.Date(), nullable=True),
        sa.Column("result", sa.String(), nullable=True),
        sa.Column("provider", sa.String(length=200), nullable=True),
        sa.Column("invoice_number", sa.String(length=200), nullable=True),
        sa.Column("cost", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("next_due_on", sa.Date(), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(KIND_CHECK, name=op.f("ck_inventory_maintenance_kind")),
        sa.CheckConstraint(STATUS_CHECK, name=op.f("ck_inventory_maintenance_status")),
        sa.CheckConstraint("cost >= 0", name=op.f("ck_inventory_maintenance_cost_not_negative")),
        sa.CheckConstraint(
            "done_on IS NULL OR done_on >= reported_on",
            name=op.f("ck_inventory_maintenance_done_after_reported"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_maintenance_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["inventory_items.id"],
            name=op.f("fk_inventory_maintenance_item_id_inventory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_maintenance")),
    )
    op.create_index("ix_inventory_maintenance_item_id", "inventory_maintenance", ["item_id"])
    op.create_index(
        "ix_inventory_maintenance_group_id_status", "inventory_maintenance", ["group_id", "status"]
    )


def downgrade() -> None:
    """Drops ``inventory_maintenance`` and the interval columns, records and intervals are lost."""
    op.drop_index("ix_inventory_maintenance_group_id_status", table_name="inventory_maintenance")
    op.drop_index("ix_inventory_maintenance_item_id", table_name="inventory_maintenance")
    op.drop_table("inventory_maintenance")
    op.drop_constraint(
        op.f("ck_inventory_items_check_interval_positive"), "inventory_items", type_="check"
    )
    op.drop_column("inventory_items", "check_interval_months")
    op.drop_constraint(
        op.f("ck_inventory_categories_check_interval_positive"),
        "inventory_categories",
        type_="check",
    )
    op.drop_column("inventory_categories", "check_interval_months")
