# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the planning module: projects, packages, tasks, milestones, dependencies (#442)

Creates the five tables of ``tutti.models.planning``. Nothing exists to move, the module is new.

Revision ID: 0072
Revises: 0071
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0072"
down_revision: str | None = "0071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _quarter_hour(column: str) -> str:
    """Returns the CHECK expression that keeps a time column on a quarter of an hour.

    :param column: Name of the ``time`` column.
    :return: SQL condition; an empty value passes.
    """
    return (
        f"{column} IS NULL OR (extract(minute FROM {column})::int % 15 = 0 "
        f"AND extract(second FROM {column}) = 0)"
    )


def _enum(name: str, *values: str) -> sa.Enum:
    """Builds the plain-text enum with its CHECK, as the models' ``string_enum`` stores it.

    :param name: Name of the enum (lower-cased class name), part of the CHECK name.
    :param values: Allowed values.
    :return: Column type.
    """
    return sa.Enum(*values, name=name, native_enum=False, length=16, create_constraint=True)


def upgrade() -> None:
    """Creates ``planning_projects``, ``planning_packages``, ``planning_tasks``,
    ``planning_milestones`` and ``planning_dependencies`` with indexes and CHECKs."""
    op.create_table(
        "planning_projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", _enum("projectkind", "event", "project"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("event_starts_on", sa.Date(), nullable=True),
        sa.Column("event_ends_on", sa.Date(), nullable=True),
        sa.Column(
            "status",
            _enum("projectstatus", "draft", "planning", "running", "done", "cancelled"),
            server_default="draft",
            nullable=False,
        ),
        sa.Column("lead_membership_id", sa.Uuid(), nullable=True),
        sa.Column("lead_name", sa.String(length=200), nullable=True),
        sa.Column("origin_project_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on",
            name=op.f("ck_planning_projects_period"),
        ),
        sa.CheckConstraint(
            "event_ends_on IS NULL OR event_starts_on IS NULL OR event_ends_on >= event_starts_on",
            name=op.f("ck_planning_projects_event_period"),
        ),
        sa.CheckConstraint(
            "origin_project_id <> id", name=op.f("ck_planning_projects_origin_not_self")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_projects_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["lead_membership_id"],
            ["memberships.id"],
            name=op.f("fk_planning_projects_lead_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["origin_project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_projects_origin_project_id_planning_projects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_projects")),
    )
    op.create_index(
        "ix_planning_projects_group_id_status", "planning_projects", ["group_id", "status"]
    )
    op.create_index(
        "ix_planning_projects_group_id_change_seq",
        "planning_projects",
        ["group_id", "change_seq"],
    )

    op.create_table(
        "planning_packages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("assignee_membership_id", sa.Uuid(), nullable=True),
        sa.Column("assignee_name", sa.String(length=200), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on",
            name=op.f("ck_planning_packages_period"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_packages_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_packages_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assignee_membership_id"],
            ["memberships.id"],
            name=op.f("fk_planning_packages_assignee_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_packages")),
    )
    op.create_index(
        "ix_planning_packages_project_id_position",
        "planning_packages",
        ["project_id", "position"],
    )
    op.create_index(
        "ix_planning_packages_group_id_change_seq",
        "planning_packages",
        ["group_id", "change_seq"],
    )

    op.create_table(
        "planning_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("assignee_membership_id", sa.Uuid(), nullable=True),
        sa.Column("assignee_name", sa.String(length=200), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("start_time", sa.Time(), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("due_time", sa.Time(), nullable=True),
        sa.Column(
            "status",
            _enum("taskstatus", "open", "in_progress", "done", "dropped"),
            server_default="open",
            nullable=False,
        ),
        sa.Column(
            "priority",
            _enum("taskpriority", "low", "normal", "high"),
            server_default="normal",
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "due_on IS NULL OR starts_on IS NULL OR due_on >= starts_on",
            name=op.f("ck_planning_tasks_period"),
        ),
        sa.CheckConstraint(
            "start_time IS NULL OR starts_on IS NOT NULL",
            name=op.f("ck_planning_tasks_start_time_needs_day"),
        ),
        sa.CheckConstraint(
            "due_time IS NULL OR due_on IS NOT NULL",
            name=op.f("ck_planning_tasks_due_time_needs_day"),
        ),
        sa.CheckConstraint(
            _quarter_hour("start_time"), name=op.f("ck_planning_tasks_start_time_quarter_hour")
        ),
        sa.CheckConstraint(
            _quarter_hour("due_time"), name=op.f("ck_planning_tasks_due_time_quarter_hour")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_tasks_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_tasks_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["package_id"],
            ["planning_packages.id"],
            name=op.f("fk_planning_tasks_package_id_planning_packages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["assignee_membership_id"],
            ["memberships.id"],
            name=op.f("fk_planning_tasks_assignee_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["completed_by_id"],
            ["users.id"],
            name=op.f("fk_planning_tasks_completed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_tasks")),
    )
    op.create_index("ix_planning_tasks_project_id", "planning_tasks", ["project_id"])
    op.create_index("ix_planning_tasks_group_id_due_on", "planning_tasks", ["group_id", "due_on"])
    op.create_index(
        "ix_planning_tasks_assignee_membership_id", "planning_tasks", ["assignee_membership_id"]
    )
    op.create_index(
        "ix_planning_tasks_group_id_change_seq", "planning_tasks", ["group_id", "change_seq"]
    )
    op.create_index("ix_planning_tasks_package_id", "planning_tasks", ["package_id"])

    op.create_table(
        "planning_milestones",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("due_time", sa.Time(), nullable=True),
        sa.Column("reached_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            _quarter_hour("due_time"), name=op.f("ck_planning_milestones_due_time_quarter_hour")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_milestones_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_milestones_project_id_planning_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["package_id"],
            ["planning_packages.id"],
            name=op.f("fk_planning_milestones_package_id_planning_packages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_milestones")),
    )
    op.create_index(
        "ix_planning_milestones_project_id_due_on",
        "planning_milestones",
        ["project_id", "due_on"],
    )
    op.create_index(
        "ix_planning_milestones_group_id_change_seq",
        "planning_milestones",
        ["group_id", "change_seq"],
    )
    op.create_index("ix_planning_milestones_package_id", "planning_milestones", ["package_id"])

    op.create_table(
        "planning_dependencies",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("predecessor_task_id", sa.Uuid(), nullable=True),
        sa.Column("predecessor_milestone_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(predecessor_task_id IS NULL) <> (predecessor_milestone_id IS NULL)",
            name=op.f("ck_planning_dependencies_one_predecessor"),
        ),
        sa.CheckConstraint(
            "predecessor_task_id <> task_id", name=op.f("ck_planning_dependencies_not_self")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_dependencies_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["planning_tasks.id"],
            name=op.f("fk_planning_dependencies_task_id_planning_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["predecessor_task_id"],
            ["planning_tasks.id"],
            name=op.f("fk_planning_dependencies_predecessor_task_id_planning_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["predecessor_milestone_id"],
            ["planning_milestones.id"],
            name=op.f("fk_planning_dependencies_predecessor_milestone_id_planning_milestones"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_dependencies")),
    )
    op.create_index("ix_planning_dependencies_task_id", "planning_dependencies", ["task_id"])
    op.create_index(
        "ix_planning_dependencies_predecessor_task_id",
        "planning_dependencies",
        ["predecessor_task_id"],
    )
    op.create_index(
        "ix_planning_dependencies_predecessor_milestone_id",
        "planning_dependencies",
        ["predecessor_milestone_id"],
    )
    op.create_index(
        "uq_planning_dependencies_task_id_predecessor_task_id",
        "planning_dependencies",
        ["task_id", "predecessor_task_id"],
        unique=True,
        postgresql_where=sa.text("predecessor_task_id IS NOT NULL"),
    )
    op.create_index(
        "uq_planning_dependencies_task_id_predecessor_milestone_id",
        "planning_dependencies",
        ["task_id", "predecessor_milestone_id"],
        unique=True,
        postgresql_where=sa.text("predecessor_milestone_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drops the five planning tables, in reverse order of their references.

    All projects, packages, tasks, milestones and dependencies are lost.
    """
    op.drop_table("planning_dependencies")
    op.drop_table("planning_milestones")
    op.drop_table("planning_tasks")
    op.drop_table("planning_packages")
    op.drop_table("planning_projects")
