# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let milestones wait for tasks and milestones (#445)

``planning_dependencies`` gets a second waiting end, ``milestone_id``: a dependency belongs to a
task or to a milestone. ``task_id`` becomes nullable, the CHECK ``one_successor`` keeps exactly
one of both filled, ``milestone_not_self`` forbids a milestone waiting for itself, and two partial
unique indexes keep the same dependency of a milestone from being stored twice. Existing rows all
belong to a task and stay as they are.

Revision ID: 0074
Revises: 0073
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0074"
down_revision: str | None = "0073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``milestone_id`` with its key, index, CHECKs and unique indexes."""
    op.add_column("planning_dependencies", sa.Column("milestone_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_planning_dependencies_milestone_id_planning_milestones"),
        "planning_dependencies",
        "planning_milestones",
        ["milestone_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column("planning_dependencies", "task_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        op.f("ck_planning_dependencies_one_successor"),
        "planning_dependencies",
        "(task_id IS NULL) <> (milestone_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_planning_dependencies_milestone_not_self"),
        "planning_dependencies",
        "predecessor_milestone_id <> milestone_id",
    )
    op.create_index(
        "ix_planning_dependencies_milestone_id", "planning_dependencies", ["milestone_id"]
    )
    op.create_index(
        "uq_planning_dependencies_milestone_id_predecessor_task_id",
        "planning_dependencies",
        ["milestone_id", "predecessor_task_id"],
        unique=True,
        postgresql_where=sa.text("predecessor_task_id IS NOT NULL"),
    )
    op.create_index(
        "uq_planning_dependencies_milestone_id_predecessor_milestone_id",
        "planning_dependencies",
        ["milestone_id", "predecessor_milestone_id"],
        unique=True,
        postgresql_where=sa.text("predecessor_milestone_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drops the dependencies of milestones, then the column and its rules.

    What milestones waited for is lost; dependencies of tasks stay.
    """
    op.execute("DELETE FROM planning_dependencies WHERE milestone_id IS NOT NULL")
    op.drop_index(
        "uq_planning_dependencies_milestone_id_predecessor_milestone_id",
        table_name="planning_dependencies",
    )
    op.drop_index(
        "uq_planning_dependencies_milestone_id_predecessor_task_id",
        table_name="planning_dependencies",
    )
    op.drop_index("ix_planning_dependencies_milestone_id", table_name="planning_dependencies")
    op.drop_constraint(
        op.f("ck_planning_dependencies_milestone_not_self"),
        "planning_dependencies",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_planning_dependencies_one_successor"), "planning_dependencies", type_="check"
    )
    op.alter_column("planning_dependencies", "task_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_constraint(
        op.f("fk_planning_dependencies_milestone_id_planning_milestones"),
        "planning_dependencies",
        type_="foreignkey",
    )
    op.drop_column("planning_dependencies", "milestone_id")
