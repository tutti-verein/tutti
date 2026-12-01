# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the inventory tables: categories and items

Revision ID: 0040
Revises: 0039
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONDITION_CHECK = "condition IN ('new', 'very_good', 'good', 'used', 'needs_repair', 'defective')"


def upgrade() -> None:
    """Creates ``inventory_categories`` and ``inventory_items`` with their indexes."""
    op.create_table(
        "inventory_categories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("area", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("number_prefix", sa.String(length=10), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_categories_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_categories")),
    )
    op.create_index(
        "uq_inventory_categories_group_id_area_name",
        "inventory_categories",
        ["group_id", "area", sa.text("lower(name)")],
        unique=True,
    )
    op.create_index(
        "ix_inventory_categories_group_id_area", "inventory_categories", ["group_id", "area"]
    )
    op.create_table(
        "inventory_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("area", sa.String(length=32), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("number", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("manufacturer", sa.String(length=200), nullable=True),
        sa.Column("model", sa.String(length=200), nullable=True),
        sa.Column("serial_number", sa.String(length=100), nullable=True),
        sa.Column("quantity", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("unit", sa.String(length=20), server_default="Stück", nullable=False),
        sa.Column("condition", sa.String(length=16), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("last_checked_on", sa.Date(), nullable=True),
        sa.Column("replacement_value", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("retired_on", sa.Date(), nullable=True),
        sa.Column("retired_reason", sa.String(length=200), nullable=True),
        sa.Column("purchase_date", sa.Date(), nullable=True),
        sa.Column("purchase_shop", sa.String(), nullable=True),
        sa.Column("invoice_number", sa.String(), nullable=True),
        sa.Column("purchase_cost", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("receipt_stored_name", sa.String(), nullable=True),
        sa.Column("receipt_filename", sa.String(), nullable=True),
        sa.Column("receipt_content_type", sa.String(), nullable=True),
        sa.Column("receipt_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(CONDITION_CHECK, name=op.f("ck_inventory_items_condition")),
        sa.CheckConstraint("quantity >= 1", name=op.f("ck_inventory_items_quantity_positive")),
        sa.CheckConstraint(
            "purchase_cost >= 0", name=op.f("ck_inventory_items_purchase_cost_not_negative")
        ),
        sa.CheckConstraint(
            "replacement_value >= 0",
            name=op.f("ck_inventory_items_replacement_value_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_items_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["inventory_categories.id"],
            name=op.f("fk_inventory_items_category_id_inventory_categories"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_inventory_items_instrument_id_instruments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_items")),
    )
    op.create_index("ix_inventory_items_category_id", "inventory_items", ["category_id"])
    op.create_index("ix_inventory_items_group_id_area", "inventory_items", ["group_id", "area"])
    op.create_index(
        "ix_inventory_items_group_id_change_seq", "inventory_items", ["group_id", "change_seq"]
    )
    op.create_index(
        "uq_inventory_items_group_id_number",
        "inventory_items",
        ["group_id", sa.text("lower(number)")],
        unique=True,
    )


def downgrade() -> None:
    """Drops both inventory tables, all inventory data is lost."""
    op.drop_index("uq_inventory_items_group_id_number", table_name="inventory_items")
    op.drop_index("ix_inventory_items_group_id_change_seq", table_name="inventory_items")
    op.drop_index("ix_inventory_items_group_id_area", table_name="inventory_items")
    op.drop_index("ix_inventory_items_category_id", table_name="inventory_items")
    op.drop_table("inventory_items")
    op.drop_index("ix_inventory_categories_group_id_area", table_name="inventory_categories")
    op.drop_index("uq_inventory_categories_group_id_area_name", table_name="inventory_categories")
    op.drop_table("inventory_categories")
