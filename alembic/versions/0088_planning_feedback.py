# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the feedback entries of a project (#620)

Creates ``planning_feedback`` (one text noted during an event, with author, phase, optional
category, importance and links, a status for the evaluation and the merge into another entry),
adds ``planning_attachments.feedback_id`` (photos of an entry) and ``origin`` on
``planning_template_tasks`` and ``planning_template_checklist_items`` (where a template entry
came from when feedback changed it). The table starts empty and the new columns are empty, so
nothing has to move.

Revision ID: 0088
Revises: 0087
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0088"
down_revision: str | None = "0087"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    """Builds a foreign key named by the convention of the models.

    :param table: Table that holds the key.
    :param column: Column of the key.
    :param target: Referenced table, its column is ``id``.
    :param ondelete: ``CASCADE`` or ``SET NULL``.
    :return: The constraint.
    """
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def _enum(name: str, *values: str) -> sa.Enum:
    """Builds the plain-text enum with its CHECK, as the models' ``string_enum`` stores it.

    :param name: Name of the enum (lower-cased class name), part of the CHECK name.
    :param values: Allowed values.
    :return: Column type.
    """
    return sa.Enum(*values, name=name, native_enum=False, length=16, create_constraint=True)


def upgrade() -> None:
    """Creates ``planning_feedback`` and adds the photo link and the two ``origin`` columns."""
    table = "planning_feedback"
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "category",
            _enum(
                "feedbackcategory", "setup", "technology", "catering", "staff", "process", "other"
            ),
            nullable=True,
        ),
        sa.Column(
            "importance", _enum("feedbackimportance", "low", "normal", "high"), nullable=True
        ),
        sa.Column(
            "status",
            _enum("feedbackstatus", "new", "adopt", "later", "rejected", "done"),
            server_default="new",
            nullable=False,
        ),
        sa.Column("phase", _enum("feedbackphase", "before", "during", "after"), nullable=True),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("shift_id", sa.Uuid(), nullable=True),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("author_name", sa.String(length=200), nullable=True),
        sa.Column("noted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applied_template_id", sa.Uuid(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_by_id", sa.Uuid(), nullable=True),
        sa.Column("applied_change", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "merged_into_id <> id", name=op.f("ck_planning_feedback_merged_not_self")
        ),
        _fk(table, "group_id", "groups", "CASCADE"),
        _fk(table, "project_id", "planning_projects", "CASCADE"),
        _fk(table, "package_id", "planning_packages", "SET NULL"),
        _fk(table, "task_id", "planning_tasks", "SET NULL"),
        _fk(table, "shift_id", "planning_shifts", "SET NULL"),
        _fk(table, "merged_into_id", "planning_feedback", "SET NULL"),
        _fk(table, "author_id", "users", "SET NULL"),
        _fk(table, "applied_template_id", "planning_templates", "SET NULL"),
        _fk(table, "applied_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_feedback")),
        sa.UniqueConstraint(
            "group_id", "client_id", name=op.f("uq_planning_feedback_group_id_client_id")
        ),
    )
    op.create_index("ix_planning_feedback_project_id_noted_at", table, ["project_id", "noted_at"])
    op.create_index("ix_planning_feedback_group_id_change_seq", table, ["group_id", "change_seq"])
    op.create_index("ix_planning_feedback_author_id", table, ["author_id"])
    for column in ("package_id", "task_id", "shift_id", "merged_into_id", "applied_template_id"):
        op.create_index(f"ix_planning_feedback_{column}", table, [column])

    op.add_column("planning_attachments", sa.Column("feedback_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_planning_attachments_feedback_id_planning_feedback"),
        "planning_attachments",
        "planning_feedback",
        ["feedback_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_planning_attachments_feedback_id", "planning_attachments", ["feedback_id"])

    op.add_column(
        "planning_template_tasks", sa.Column("origin", sa.String(length=300), nullable=True)
    )
    op.add_column(
        "planning_template_checklist_items",
        sa.Column("origin", sa.String(length=300), nullable=True),
    )


def downgrade() -> None:
    """Drops the feedback table and the new columns; all feedback entries, their links to photos
    and the origin notes of template entries are lost (the photos stay as documents)."""
    op.drop_column("planning_template_checklist_items", "origin")
    op.drop_column("planning_template_tasks", "origin")
    op.drop_index("ix_planning_attachments_feedback_id", table_name="planning_attachments")
    op.drop_constraint(
        "fk_planning_attachments_feedback_id_planning_feedback",
        "planning_attachments",
        type_="foreignkey",
    )
    op.drop_column("planning_attachments", "feedback_id")
    op.drop_table("planning_feedback")
