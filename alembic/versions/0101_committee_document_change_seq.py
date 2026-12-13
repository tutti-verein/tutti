# SPDX-License-Identifier: AGPL-3.0-or-later
"""Number the documents of the committee for the offline sync

Refs #601

Adds ``change_seq`` to ``committee_documents`` and an index on ``(group_id, change_seq)``, like
the other objects the app syncs (meetings, items, topics, decisions, tasks, appointments). The
mapper events of ``tutti.modules.ausschuss.events`` fill it from now on. Existing documents keep
the number 0: the first sync of an app is a full one and lists them, and no cursor can start
below the numbers of existing rows. The deletion records (``committee_sync_deletions``) take the
new kind ``document`` without a change of the table.

Revision ID: 0101
Revises: 0100
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0101"
down_revision: str | None = "0100"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the change number and its index."""
    op.add_column(
        "committee_documents",
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        "ix_committee_documents_group_id_change_seq",
        "committee_documents",
        ["group_id", "change_seq"],
        unique=False,
    )


def downgrade() -> None:
    """Drops the index and the column."""
    op.drop_index("ix_committee_documents_group_id_change_seq", table_name="committee_documents")
    op.drop_column("committee_documents", "change_seq")
