# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let a committee task name a seat and number decisions only when the minutes are closed

Refs #597

Adds ``seat_id`` to ``committee_task_assignees``: a seat of the line-up as a person, so the task
follows whoever holds the seat. A CHECK keeps a seat alone (no membership, no name) and a unique
index keeps a seat once per task. ``committee_decisions.number`` becomes nullable: the running
number per year is given when the minutes are closed, not when the decision is noted. Decisions
that already have a number keep it.

Revision ID: 0097
Revises: 0096
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0097"
down_revision: str | None = "0096"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the seat of an assignee and lets the number of a decision stay empty."""
    op.add_column("committee_task_assignees", sa.Column("seat_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_committee_task_assignees_seat_id_committee_seats"),
        "committee_task_assignees",
        "committee_seats",
        ["seat_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_committee_task_assignees_seat_alone"),
        "committee_task_assignees",
        "seat_id IS NULL OR (membership_id IS NULL AND name IS NULL)",
    )
    op.create_index(
        "ix_committee_task_assignees_seat_id", "committee_task_assignees", ["seat_id"], unique=False
    )
    op.create_index(
        "ix_committee_task_assignees_task_id_seat_id",
        "committee_task_assignees",
        ["task_id", "seat_id"],
        unique=True,
    )
    op.alter_column("committee_decisions", "number", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    """Drops the seat of assignees and requires a number again.

    Assignees that name a seat are deleted, decisions without a number are numbered after the
    highest number of their group and year, in the order they were created.
    """
    op.execute(
        "UPDATE committee_decisions AS d SET number = ranked.number FROM ("
        "SELECT id, COALESCE((SELECT MAX(x.number) FROM committee_decisions x "
        "WHERE x.group_id = c.group_id AND x.year = c.year), 0) "
        "+ ROW_NUMBER() OVER (PARTITION BY c.group_id, c.year ORDER BY c.created_at, c.id) "
        "AS number FROM committee_decisions c WHERE c.number IS NULL) AS ranked "
        "WHERE d.id = ranked.id"
    )
    op.alter_column("committee_decisions", "number", existing_type=sa.Integer(), nullable=False)
    op.execute("DELETE FROM committee_task_assignees WHERE seat_id IS NOT NULL")
    op.drop_index("ix_committee_task_assignees_task_id_seat_id", "committee_task_assignees")
    op.drop_index("ix_committee_task_assignees_seat_id", "committee_task_assignees")
    op.drop_constraint(
        op.f("ck_committee_task_assignees_seat_alone"), "committee_task_assignees", type_="check"
    )
    op.drop_constraint(
        op.f("fk_committee_task_assignees_seat_id_committee_seats"),
        "committee_task_assignees",
        type_="foreignkey",
    )
    op.drop_column("committee_task_assignees", "seat_id")
