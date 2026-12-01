# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add change numbers and deletion records for the offline sync of the app

Revision ID: 0032
Revises: 0031
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``change_seq`` to groups, score sets and setlists and creates the deletion records.

    Existing rows keep the number 0: a full sync returns them, a later cursor is above them.
    """
    for table in ("groups", "score_sets", "setlists"):
        op.add_column(
            table,
            sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        )
    op.add_column(
        "groups",
        sa.Column("change_floor", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index("ix_score_sets_group_id_change_seq", "score_sets", ["group_id", "change_seq"])
    op.create_index("ix_setlists_group_id_change_seq", "setlists", ["group_id", "change_seq"])
    op.create_table(
        "noten_sync_deletions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_noten_sync_deletions_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_noten_sync_deletions")),
    )
    op.create_index(
        "ix_noten_sync_deletions_group_id_change_seq",
        "noten_sync_deletions",
        ["group_id", "change_seq"],
    )
    op.create_index(
        op.f("ix_noten_sync_deletions_deleted_at"), "noten_sync_deletions", ["deleted_at"]
    )


def downgrade() -> None:
    """Drops the deletion records and the change numbers."""
    op.drop_table("noten_sync_deletions")
    op.drop_index("ix_setlists_group_id_change_seq", table_name="setlists")
    op.drop_index("ix_score_sets_group_id_change_seq", table_name="score_sets")
    op.drop_column("groups", "change_floor")
    for table in ("groups", "score_sets", "setlists"):
        op.drop_column(table, "change_seq")
