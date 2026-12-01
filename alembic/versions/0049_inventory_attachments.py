# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add inventory_attachments for photos and documents of inventory items (#203)

Revision ID: 0049
Revises: 0048
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table with its indexes and check constraints.

    The table starts empty, so there is nothing to migrate. The partial unique indexes allow at
    most one cover and one purchase receipt per item.
    """
    op.create_table(
        "inventory_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("maintenance_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("stored_name", sa.String(length=64), nullable=False),
        sa.Column("preview_stored_name", sa.String(length=64), nullable=True),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "preview_size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_cover", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "purchase_receipt", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "NOT is_cover OR kind = 'photo'", name=op.f("ck_inventory_attachments_cover_is_photo")
        ),
        sa.CheckConstraint(
            "NOT purchase_receipt OR kind = 'document'",
            name=op.f("ck_inventory_attachments_receipt_is_document"),
        ),
        sa.CheckConstraint(
            "size_bytes >= 0", name=op.f("ck_inventory_attachments_size_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_inventory_attachments_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["inventory_items.id"],
            name=op.f("fk_inventory_attachments_item_id_inventory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["maintenance_id"],
            ["inventory_maintenance.id"],
            name=op.f("fk_inventory_attachments_maintenance_id_inventory_maintenance"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_inventory_attachments_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_attachments")),
    )
    op.create_index(
        "ix_inventory_attachments_item_id_position",
        "inventory_attachments",
        ["item_id", "position"],
    )
    op.create_index("ix_inventory_attachments_group_id", "inventory_attachments", ["group_id"])
    op.create_index(
        "ix_inventory_attachments_maintenance_id", "inventory_attachments", ["maintenance_id"]
    )
    op.create_index(
        "uq_inventory_attachments_item_id_cover",
        "inventory_attachments",
        ["item_id"],
        unique=True,
        postgresql_where=sa.text("is_cover"),
    )
    op.create_index(
        "uq_inventory_attachments_item_id_purchase_receipt",
        "inventory_attachments",
        ["item_id"],
        unique=True,
        postgresql_where=sa.text("purchase_receipt"),
    )


def downgrade() -> None:
    """Drops the table with its indexes; the attachment records are lost.

    The files stay in the file store and are no longer referenced.
    """
    op.drop_index(
        "uq_inventory_attachments_item_id_purchase_receipt", table_name="inventory_attachments"
    )
    op.drop_index("uq_inventory_attachments_item_id_cover", table_name="inventory_attachments")
    op.drop_index("ix_inventory_attachments_maintenance_id", table_name="inventory_attachments")
    op.drop_index("ix_inventory_attachments_group_id", table_name="inventory_attachments")
    op.drop_index("ix_inventory_attachments_item_id_position", table_name="inventory_attachments")
    op.drop_table("inventory_attachments")
