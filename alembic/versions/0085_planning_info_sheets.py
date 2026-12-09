# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the info sheets of a planning project

Refs #607

Revision ID: 0085
Revises: 0084
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0085"
down_revision: str | None = "0084"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds place and hint to shift areas, default print texts to the settings, two tables.

    Existing areas get no place or hint, existing settings get ``{}`` from the server default.
    """
    op.add_column("planning_shift_areas", sa.Column("location", sa.String(length=200)))
    op.add_column("planning_shift_areas", sa.Column("hint", sa.String(length=500)))
    op.add_column(
        "planning_settings",
        sa.Column(
            "print_texts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "planning_info_sheets",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("intro", sa.Text()),
        sa.Column("plan_note", sa.Text()),
        sa.Column("work_note", sa.Text()),
        sa.Column("closing", sa.Text()),
        sa.Column("contact_name", sa.String(length=200)),
        sa.Column("contact_phone", sa.String(length=50)),
        sa.Column("image_id", sa.Uuid()),
        sa.Column("show_setup_days", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("show_team", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("show_pledges", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("show_tentative", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_info_sheets_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_info_sheets_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["image_id"],
            ["planning_attachments.id"],
            name=op.f("fk_planning_info_sheets_image_id_planning_attachments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("project_id", name=op.f("pk_planning_info_sheets")),
    )
    op.create_index(op.f("ix_planning_info_sheets_group_id"), "planning_info_sheets", ["group_id"])
    op.create_table(
        "planning_info_sheet_prints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("person_key", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("printed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_info_sheet_prints_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_info_sheet_prints_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_info_sheet_prints")),
        sa.UniqueConstraint(
            "project_id", "person_key", name=op.f("uq_planning_info_sheet_prints_project_id")
        ),
    )
    op.create_index(
        op.f("ix_planning_info_sheet_prints_group_id"),
        "planning_info_sheet_prints",
        ["group_id"],
    )


def downgrade() -> None:
    """Drops the two tables and the new columns; all info sheets and print marks are lost."""
    op.drop_index(
        op.f("ix_planning_info_sheet_prints_group_id"), table_name="planning_info_sheet_prints"
    )
    op.drop_table("planning_info_sheet_prints")
    op.drop_index(op.f("ix_planning_info_sheets_group_id"), table_name="planning_info_sheets")
    op.drop_table("planning_info_sheets")
    op.drop_column("planning_settings", "print_texts")
    op.drop_column("planning_shift_areas", "hint")
    op.drop_column("planning_shift_areas", "location")
