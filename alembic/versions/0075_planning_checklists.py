# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add checklists of projects and work packages (#447)

Creates ``planning_checklists`` (a list at a project, optionally at one of its work packages) and
``planning_checklist_items`` (items with an optional responsible person, a time of day on a
quarter of an hour and who ticked them off when). Nothing exists to move, both tables are new.

Revision ID: 0075
Revises: 0074
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0075"
down_revision: str | None = "0074"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates both tables with their keys, indexes and the quarter-hour CHECK."""
    op.create_table(
        "planning_checklists",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_checklists_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_checklists_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["package_id"],
            ["planning_packages.id"],
            name=op.f("fk_planning_checklists_package_id_planning_packages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_checklists")),
    )
    op.create_index(
        "ix_planning_checklists_project_id_position",
        "planning_checklists",
        ["project_id", "position"],
    )
    op.create_index(
        "ix_planning_checklists_group_id_change_seq",
        "planning_checklists",
        ["group_id", "change_seq"],
    )
    op.create_index("ix_planning_checklists_package_id", "planning_checklists", ["package_id"])

    op.create_table(
        "planning_checklist_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("checklist_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("assignee_membership_id", sa.Uuid(), nullable=True),
        sa.Column("assignee_name", sa.String(length=200), nullable=True),
        sa.Column("at_time", sa.Time(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "at_time IS NULL OR (extract(minute FROM at_time)::int % 15 = 0 "
            "AND extract(second FROM at_time) = 0)",
            name=op.f("ck_planning_checklist_items_at_time_quarter_hour"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_checklist_items_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["checklist_id"],
            ["planning_checklists.id"],
            name=op.f("fk_planning_checklist_items_checklist_id_planning_checklists"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assignee_membership_id"],
            ["memberships.id"],
            name=op.f("fk_planning_checklist_items_assignee_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["checked_by_id"],
            ["users.id"],
            name=op.f("fk_planning_checklist_items_checked_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_checklist_items")),
    )
    op.create_index(
        "ix_planning_checklist_items_checklist_id_position",
        "planning_checklist_items",
        ["checklist_id", "position"],
    )
    op.create_index(
        "ix_planning_checklist_items_group_id_change_seq",
        "planning_checklist_items",
        ["group_id", "change_seq"],
    )
    op.create_index(
        "ix_planning_checklist_items_assignee_membership_id",
        "planning_checklist_items",
        ["assignee_membership_id"],
    )


def downgrade() -> None:
    """Drops both tables; every checklist is lost."""
    op.drop_table("planning_checklist_items")
    op.drop_table("planning_checklists")
