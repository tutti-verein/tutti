# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add templates for recurring events (#448)

Creates ``planning_templates`` with its packages, tasks, milestones, dependencies, checklists and
checklist items, all with days as offsets to the anchor day. Projects get the template they were
made from (``origin_template_id``) and the function of the lead (``lead_role``); packages, tasks
and checklist items the function of their responsible person (``assignee_role``), so the next
project can suggest the same person again. All new columns stay empty for existing rows, nothing
has to move.

Revision ID: 0077
Revises: 0076
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0077"
down_revision: str | None = "0076"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Offsets of a template entry: the last not before the first
OFFSET_PERIOD = "ends_offset IS NULL OR starts_offset IS NULL OR ends_offset >= starts_offset"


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


def _group_and_template(table: str) -> list[sa.Column[object] | sa.Constraint]:
    """Builds the columns and keys every table of a template shares.

    :param table: Name of the table, part of the key names.
    :return: ``id``, ``group_id``, ``template_id`` with their keys.
    """
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f(f"fk_{table}_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["planning_templates.id"],
            name=op.f(f"fk_{table}_template_id_planning_templates"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]


def _package_key(table: str) -> sa.ForeignKeyConstraint:
    """Builds the key from an entry to the work package of its template.

    :param table: Name of the table, part of the key name.
    :return: Foreign key on ``package_id``, emptied when the package goes.
    """
    return sa.ForeignKeyConstraint(
        ["package_id"],
        ["planning_template_packages.id"],
        name=op.f(f"fk_{table}_package_id_planning_template_packages"),
        ondelete="SET NULL",
    )


def upgrade() -> None:
    """Creates the seven template tables and the new columns of projects and their entries."""
    op.create_table(
        "planning_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", _enum("projectkind", "event", "project"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("event_days", sa.Integer(), nullable=True),
        sa.Column("starts_offset", sa.Integer(), nullable=True),
        sa.Column("ends_offset", sa.Integer(), nullable=True),
        sa.Column("lead_role", sa.String(length=200), nullable=True),
        sa.Column("source_project_id", sa.Uuid(), nullable=True),
        sa.Column(
            "extras",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(OFFSET_PERIOD, name=op.f("ck_planning_templates_offset_period")),
        sa.CheckConstraint(
            "event_days IS NULL OR event_days >= 1",
            name=op.f("ck_planning_templates_event_days_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_templates_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_project_id"],
            ["planning_projects.id"],
            name=op.f("fk_planning_templates_source_project_id_planning_projects"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_templates")),
    )
    op.create_index(
        "ix_planning_templates_group_id_name", "planning_templates", ["group_id", "name"]
    )

    op.create_table(
        "planning_template_packages",
        *_group_and_template("planning_template_packages"),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("assignee_role", sa.String(length=200), nullable=True),
        sa.Column("starts_offset", sa.Integer(), nullable=True),
        sa.Column("ends_offset", sa.Integer(), nullable=True),
        sa.CheckConstraint(OFFSET_PERIOD, name=op.f("ck_planning_template_packages_offset_period")),
    )
    op.create_index(
        "ix_planning_template_packages_template_id_position",
        "planning_template_packages",
        ["template_id", "position"],
    )

    op.create_table(
        "planning_template_tasks",
        *_group_and_template("planning_template_tasks"),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("assignee_role", sa.String(length=200), nullable=True),
        sa.Column("starts_offset", sa.Integer(), nullable=True),
        sa.Column("start_time", sa.Time(), nullable=True),
        sa.Column("ends_offset", sa.Integer(), nullable=True),
        sa.Column("due_time", sa.Time(), nullable=True),
        sa.Column(
            "priority",
            _enum("taskpriority", "low", "normal", "high"),
            server_default="normal",
            nullable=False,
        ),
        _package_key("planning_template_tasks"),
        sa.CheckConstraint(OFFSET_PERIOD, name=op.f("ck_planning_template_tasks_offset_period")),
        sa.CheckConstraint(
            "start_time IS NULL OR starts_offset IS NOT NULL",
            name=op.f("ck_planning_template_tasks_start_time_needs_day"),
        ),
        sa.CheckConstraint(
            "due_time IS NULL OR ends_offset IS NOT NULL",
            name=op.f("ck_planning_template_tasks_due_time_needs_day"),
        ),
        sa.CheckConstraint(
            _quarter_hour("start_time"),
            name=op.f("ck_planning_template_tasks_start_time_quarter_hour"),
        ),
        sa.CheckConstraint(
            _quarter_hour("due_time"),
            name=op.f("ck_planning_template_tasks_due_time_quarter_hour"),
        ),
    )
    op.create_index(
        "ix_planning_template_tasks_template_id_position",
        "planning_template_tasks",
        ["template_id", "position"],
    )
    op.create_index(
        "ix_planning_template_tasks_package_id", "planning_template_tasks", ["package_id"]
    )

    op.create_table(
        "planning_template_milestones",
        *_group_and_template("planning_template_milestones"),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("due_offset", sa.Integer(), nullable=False),
        sa.Column("due_time", sa.Time(), nullable=True),
        _package_key("planning_template_milestones"),
        sa.CheckConstraint(
            _quarter_hour("due_time"),
            name=op.f("ck_planning_template_milestones_due_time_quarter_hour"),
        ),
    )
    op.create_index(
        "ix_planning_template_milestones_template_id",
        "planning_template_milestones",
        ["template_id"],
    )
    op.create_index(
        "ix_planning_template_milestones_package_id",
        "planning_template_milestones",
        ["package_id"],
    )

    op.create_table(
        "planning_template_dependencies",
        *_group_and_template("planning_template_dependencies"),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("milestone_id", sa.Uuid(), nullable=True),
        sa.Column("predecessor_task_id", sa.Uuid(), nullable=True),
        sa.Column("predecessor_milestone_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "(predecessor_task_id IS NULL) <> (predecessor_milestone_id IS NULL)",
            name=op.f("ck_planning_template_dependencies_one_predecessor"),
        ),
        sa.CheckConstraint(
            "(task_id IS NULL) <> (milestone_id IS NULL)",
            name=op.f("ck_planning_template_dependencies_one_successor"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["planning_template_tasks.id"],
            name=op.f("fk_planning_template_dependencies_task_id_planning_template_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["milestone_id"],
            ["planning_template_milestones.id"],
            name=op.f(
                "fk_planning_template_dependencies_milestone_id_planning_template_milestones"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["predecessor_task_id"],
            ["planning_template_tasks.id"],
            name=op.f(
                "fk_planning_template_dependencies_predecessor_task_id_planning_template_tasks"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["predecessor_milestone_id"],
            ["planning_template_milestones.id"],
            name=op.f(
                "fk_planning_template_dependencies_predecessor_milestone_id_"
                "planning_template_milestones"
            ),
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_planning_template_dependencies_template_id",
        "planning_template_dependencies",
        ["template_id"],
    )

    op.create_table(
        "planning_template_checklists",
        *_group_and_template("planning_template_checklists"),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _package_key("planning_template_checklists"),
    )
    op.create_index(
        "ix_planning_template_checklists_template_id_position",
        "planning_template_checklists",
        ["template_id", "position"],
    )
    op.create_index(
        "ix_planning_template_checklists_package_id",
        "planning_template_checklists",
        ["package_id"],
    )

    op.create_table(
        "planning_template_checklist_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("checklist_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("assignee_role", sa.String(length=200), nullable=True),
        sa.Column("at_time", sa.Time(), nullable=True),
        sa.CheckConstraint(
            _quarter_hour("at_time"),
            name=op.f("ck_planning_template_checklist_items_at_time_quarter_hour"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_template_checklist_items_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["checklist_id"],
            ["planning_template_checklists.id"],
            name=op.f(
                "fk_planning_template_checklist_items_checklist_id_planning_template_checklists"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_template_checklist_items")),
    )
    op.create_index(
        "ix_planning_template_checklist_items_checklist_id_position",
        "planning_template_checklist_items",
        ["checklist_id", "position"],
    )

    op.add_column("planning_projects", sa.Column("lead_role", sa.String(200), nullable=True))
    op.add_column("planning_projects", sa.Column("origin_template_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_planning_projects_origin_template_id_planning_templates"),
        "planning_projects",
        "planning_templates",
        ["origin_template_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_planning_projects_origin_template_id", "planning_projects", ["origin_template_id"]
    )
    for table in ("planning_packages", "planning_tasks", "planning_checklist_items"):
        op.add_column(table, sa.Column("assignee_role", sa.String(200), nullable=True))


def downgrade() -> None:
    """Drops the templates and the new columns; functions and origins of projects are lost."""
    for table in ("planning_packages", "planning_tasks", "planning_checklist_items"):
        op.drop_column(table, "assignee_role")
    op.drop_index("ix_planning_projects_origin_template_id", table_name="planning_projects")
    op.drop_constraint(
        op.f("fk_planning_projects_origin_template_id_planning_templates"),
        "planning_projects",
        type_="foreignkey",
    )
    op.drop_column("planning_projects", "origin_template_id")
    op.drop_column("planning_projects", "lead_role")
    op.drop_table("planning_template_checklist_items")
    op.drop_table("planning_template_checklists")
    op.drop_table("planning_template_dependencies")
    op.drop_table("planning_template_milestones")
    op.drop_table("planning_template_tasks")
    op.drop_table("planning_template_packages")
    op.drop_table("planning_templates")
