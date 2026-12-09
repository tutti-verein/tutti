# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add slips for the list to bring of a planning project

Refs #608

Revision ID: 0086
Revises: 0085
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0086"
down_revision: str | None = "0085"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the slip templates, the slip fields of categories and the numbers of pledges.

    Existing categories get no template, place or time and start their numbers at 1; existing
    pledges have no numbers yet, they get them on their first print.
    """
    op.create_table(
        "planning_bring_slip_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=200)),
        sa.Column("body", sa.Text()),
        sa.Column("image_name", sa.String(length=200)),
        sa.Column(
            "ingredients",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_bring_slip_templates_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_bring_slip_templates")),
    )
    op.create_index(
        op.f("ix_planning_bring_slip_templates_group_id"),
        "planning_bring_slip_templates",
        ["group_id"],
    )
    op.add_column("planning_bring_categories", sa.Column("slip_template_id", sa.Uuid()))
    op.add_column("planning_bring_categories", sa.Column("drop_off_place", sa.String(length=200)))
    op.add_column("planning_bring_categories", sa.Column("drop_off_from", sa.Time()))
    op.add_column(
        "planning_bring_categories",
        sa.Column("next_slip_number", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_planning_bring_categories_slip_template_id_planning_bring_slip_templates"),
        "planning_bring_categories",
        "planning_bring_slip_templates",
        ["slip_template_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_planning_bring_categories_slip_template_id"),
        "planning_bring_categories",
        ["slip_template_id"],
    )
    op.create_check_constraint(
        op.f("ck_planning_bring_categories_next_slip_number_positive"),
        "planning_bring_categories",
        "next_slip_number >= 1",
    )
    op.create_check_constraint(
        op.f("ck_planning_bring_categories_drop_off_from_quarter_hour"),
        "planning_bring_categories",
        "drop_off_from IS NULL OR (extract(minute FROM drop_off_from)::int % 15 = 0 "
        "AND extract(second FROM drop_off_from) = 0)",
    )
    op.add_column(
        "planning_bring_pledges",
        sa.Column(
            "slip_numbers",
            postgresql.ARRAY(sa.Integer()),
            server_default=sa.text("'{}'::integer[]"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Drops the numbers, the slip fields and the templates; their pictures stay in the store."""
    op.drop_column("planning_bring_pledges", "slip_numbers")
    op.drop_constraint(
        op.f("ck_planning_bring_categories_drop_off_from_quarter_hour"),
        "planning_bring_categories",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_planning_bring_categories_next_slip_number_positive"),
        "planning_bring_categories",
        type_="check",
    )
    op.drop_index(
        op.f("ix_planning_bring_categories_slip_template_id"),
        table_name="planning_bring_categories",
    )
    op.drop_constraint(
        op.f("fk_planning_bring_categories_slip_template_id_planning_bring_slip_templates"),
        "planning_bring_categories",
        type_="foreignkey",
    )
    op.drop_column("planning_bring_categories", "next_slip_number")
    op.drop_column("planning_bring_categories", "drop_off_from")
    op.drop_column("planning_bring_categories", "drop_off_place")
    op.drop_column("planning_bring_categories", "slip_template_id")
    op.drop_index(
        op.f("ix_planning_bring_slip_templates_group_id"),
        table_name="planning_bring_slip_templates",
    )
    op.drop_table("planning_bring_slip_templates")
