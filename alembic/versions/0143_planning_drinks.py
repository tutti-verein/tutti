# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drinks of events by consumption

Refs #1005

Articles of a project with prices and what was left of them, and the deliveries with their items.

Revision ID: 0143
Revises: 0142
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0143"
down_revision: str | None = "0142"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the tables."""
    op.create_table(
        "planning_drink_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("delivered_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_drink_deliveries_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_drink_deliveries_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_drink_deliveries")),
    )
    op.create_index(
        op.f("ix_planning_drink_deliveries_group_id"),
        "planning_drink_deliveries",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        "ix_planning_drink_deliveries_project_id_delivered_on",
        "planning_drink_deliveries",
        ["project_id", "delivered_on"],
        unique=False,
    )
    op.create_table(
        "planning_drink_articles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "container",
            sa.Enum("keg", "crate", "bottle", name="drinkcontainer", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("portions", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("purchase_price", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("deposit", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("register_id", sa.Uuid(), nullable=True),
        sa.Column("line_id", sa.Uuid(), nullable=True),
        sa.Column("area_id", sa.Uuid(), nullable=True),
        sa.Column("returned", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "leftover",
            sa.Numeric(precision=10, scale=2),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "free", sa.Numeric(precision=10, scale=2), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "broken", sa.Numeric(precision=10, scale=2), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "portions > 0", name=op.f("ck_planning_drink_articles_portions_positive")
        ),
        sa.CheckConstraint(
            "price >= 0 AND purchase_price >= 0 AND deposit >= 0",
            name=op.f("ck_planning_drink_articles_prices_not_negative"),
        ),
        sa.CheckConstraint(
            "register_id IS NULL OR area_id IS NULL",
            name=op.f("ck_planning_drink_articles_one_target"),
        ),
        sa.CheckConstraint(
            "returned >= 0 AND leftover >= 0 AND free >= 0 AND broken >= 0",
            name=op.f("ck_planning_drink_articles_quantities_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["area_id"],
            ["planning_shift_areas.id"],
            name=op.f("fk_planning_drink_articles_area_id_planning_shift_areas"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_drink_articles_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["line_id"],
            ["planning_cash_lines.id"],
            name=op.f("fk_planning_drink_articles_line_id_planning_cash_lines"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_drink_articles_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["planning_cash_registers.id"],
            name=op.f("fk_planning_drink_articles_register_id_planning_cash_registers"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_drink_articles")),
    )
    op.create_index(
        op.f("ix_planning_drink_articles_area_id"),
        "planning_drink_articles",
        ["area_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_drink_articles_group_id"),
        "planning_drink_articles",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_drink_articles_line_id"),
        "planning_drink_articles",
        ["line_id"],
        unique=False,
    )
    op.create_index(
        "ix_planning_drink_articles_project_id_position",
        "planning_drink_articles",
        ["project_id", "position"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_drink_articles_register_id"),
        "planning_drink_articles",
        ["register_id"],
        unique=False,
    )
    op.create_table(
        "planning_drink_delivery_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.Uuid(), nullable=False),
        sa.Column("article_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "quantity > 0", name=op.f("ck_planning_drink_delivery_items_quantity_positive")
        ),
        sa.ForeignKeyConstraint(
            ["article_id"],
            ["planning_drink_articles.id"],
            name=op.f("fk_planning_drink_delivery_items_article_id_planning_drink_articles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["delivery_id"],
            ["planning_drink_deliveries.id"],
            name=op.f("fk_planning_drink_delivery_items_delivery_id_planning_drink_deliveries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_drink_delivery_items_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_drink_delivery_items")),
        sa.UniqueConstraint(
            "delivery_id",
            "article_id",
            name="uq_planning_drink_delivery_items_delivery_id_article_id",
        ),
    )
    op.create_index(
        op.f("ix_planning_drink_delivery_items_article_id"),
        "planning_drink_delivery_items",
        ["article_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_drink_delivery_items_group_id"),
        "planning_drink_delivery_items",
        ["group_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drops the tables."""
    op.drop_index(
        op.f("ix_planning_drink_delivery_items_group_id"),
        table_name="planning_drink_delivery_items",
    )
    op.drop_index(
        op.f("ix_planning_drink_delivery_items_article_id"),
        table_name="planning_drink_delivery_items",
    )
    op.drop_table("planning_drink_delivery_items")
    op.drop_index(
        op.f("ix_planning_drink_articles_register_id"), table_name="planning_drink_articles"
    )
    op.drop_index(
        "ix_planning_drink_articles_project_id_position", table_name="planning_drink_articles"
    )
    op.drop_index(op.f("ix_planning_drink_articles_line_id"), table_name="planning_drink_articles")
    op.drop_index(op.f("ix_planning_drink_articles_group_id"), table_name="planning_drink_articles")
    op.drop_index(op.f("ix_planning_drink_articles_area_id"), table_name="planning_drink_articles")
    op.drop_table("planning_drink_articles")
    op.drop_index(
        "ix_planning_drink_deliveries_project_id_delivered_on",
        table_name="planning_drink_deliveries",
    )
    op.drop_index(
        op.f("ix_planning_drink_deliveries_group_id"), table_name="planning_drink_deliveries"
    )
    op.drop_table("planning_drink_deliveries")
