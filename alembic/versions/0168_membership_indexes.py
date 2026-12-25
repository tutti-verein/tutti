# SPDX-License-Identifier: AGPL-3.0-or-later
"""Index every reference to a membership that had none

Refs #1262

When a membership ends, the database looks up every row that names it to empty the reference, and
the app looks up its loans in all groups to lock them first. For six columns that read the whole
table so far. The unique constraint of ``planning_people`` does not help, it leads with the group.

Creating the indexes blocks writing to the six tables for a moment.

Revision ID: 0168
Revises: 0167
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0168"
down_revision: str | None = "0167"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Table and column, the name of the index follows from both
REFERENCES = (
    ("loans", "recipient_membership_id"),
    ("planning_people", "membership_id"),
    ("planning_projects", "lead_membership_id"),
    ("planning_packages", "assignee_membership_id"),
    ("planning_requests", "requested_by_membership_id"),
    ("planning_shift_roles", "membership_id"),
)


def upgrade() -> None:
    """Creates the indexes."""
    for table, column in REFERENCES:
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade() -> None:
    """Drops the indexes."""
    for table, column in reversed(REFERENCES):
        op.drop_index(f"ix_{table}_{column}", table_name=table)
