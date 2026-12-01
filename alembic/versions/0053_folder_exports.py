# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the table of background folder exports (#408)

Revision ID: 0053
Revises: 0052
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates ``folder_exports`` with its indexes and the partial index of the queue.

    The table is new and empty, so no data has to be moved. ``format`` and ``status`` are text
    columns with a CHECK of their values, like ``import_jobs`` (0017).
    """
    op.create_table(
        "folder_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("setlist_id", sa.Uuid(), nullable=True),
        sa.Column(
            "format",
            sa.Enum(
                "pdf",
                "zip",
                "forscore",
                name="folderexportformat",
                native_enum=False,
                length=16,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("part", sa.String(length=200), nullable=True),
        sa.Column("since", sa.Date(), nullable=True),
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "running",
                "done",
                "failed",
                name="folderexportstatus",
                native_enum=False,
                length=16,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("done_files", sa.Integer(), nullable=False),
        sa.Column("total_files", sa.Integer(), nullable=False),
        sa.Column("message", sa.String(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_folder_exports_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_folder_exports_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["setlist_id"],
            ["setlists.id"],
            name=op.f("fk_folder_exports_setlist_id_setlists"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_folder_exports")),
    )
    op.create_index("ix_folder_exports_group_id", "folder_exports", ["group_id"])
    op.create_index("ix_folder_exports_user_id", "folder_exports", ["user_id"])
    op.create_index("ix_folder_exports_setlist_id", "folder_exports", ["setlist_id"])
    op.create_index("ix_folder_exports_user_setlist", "folder_exports", ["user_id", "setlist_id"])
    op.create_index(
        "ix_folder_exports_queue",
        "folder_exports",
        ["created_at"],
        postgresql_where=sa.text("status = 'queued'"),
    )


def downgrade() -> None:
    """Drops ``folder_exports`` with its indexes; queued and finished jobs are lost."""
    op.drop_index("ix_folder_exports_queue", table_name="folder_exports")
    op.drop_index("ix_folder_exports_user_id", table_name="folder_exports")
    op.drop_index("ix_folder_exports_group_id", table_name="folder_exports")
    op.drop_table("folder_exports")
