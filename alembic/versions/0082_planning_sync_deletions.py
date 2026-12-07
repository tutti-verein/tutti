# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add deletion records for the offline sync of the organisation module (#451)

Creates ``planning_sync_deletions``: a deleted project, work package, task, milestone, checklist,
checklist item, note or document leaves a row with the change number of its deletion, so the app
learns that it is gone. The rows of the planning carry their change numbers since #442 already.
The table starts empty, nothing has to move.

Revision ID: 0082
Revises: 0081
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0082"
down_revision: str | None = "0081"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table of deletion records with its indexes."""
    op.create_table(
        "planning_sync_deletions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_planning_sync_deletions_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_sync_deletions")),
    )
    op.create_index(
        "ix_planning_sync_deletions_group_id_change_seq",
        "planning_sync_deletions",
        ["group_id", "change_seq"],
    )
    op.create_index(
        op.f("ix_planning_sync_deletions_deleted_at"), "planning_sync_deletions", ["deleted_at"]
    )


def downgrade() -> None:
    """Drops the deletion records; an app then needs a full sync after the next upgrade."""
    op.drop_table("planning_sync_deletions")
