# SPDX-License-Identifier: AGPL-3.0-or-later
"""Number the versions of the regulations for the offline sync

Refs #800

Adds ``change_seq`` to ``committee_bylaw_versions`` and an index on ``(group_id, change_seq)``,
like the other objects the app syncs. The mapper events of ``tutti.modules.ausschuss.events`` fill
it from now on; the deletion records (``committee_sync_deletions``) take the new kind
``bylaw_version`` without a change of the table.

The versions in force or superseded that exist already get numbers from the counter of their
group (``groups.change_seq``), which is raised by their count. Without it an app that holds a
cursor from before this revision would never receive them (a delta lists numbers after the
cursor); with it the next delta of every app brings them. Drafts and adopted versions never travel
and keep the number 0. The downgrade drops the column and leaves the raised counters, which only
ever have to grow; it also deletes the deletion records of the kind ``bylaw_version``, which an
older revision of the sync does not know.

Revision ID: 0112
Revises: 0111
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0112"
down_revision: str | None = "0111"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the change number and its index and numbers the readable versions."""
    op.add_column(
        "committee_bylaw_versions",
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        "ix_committee_bylaw_versions_group_id_change_seq",
        "committee_bylaw_versions",
        ["group_id", "change_seq"],
        unique=False,
    )
    # One number per readable version, after the current counter of its group, then raise it
    op.execute(
        """
        UPDATE committee_bylaw_versions AS version
        SET change_seq = numbered.seq
        FROM (
            SELECT v.id,
                   g.change_seq + row_number() OVER (
                       PARTITION BY v.group_id ORDER BY v.created_at, v.id
                   ) AS seq
            FROM committee_bylaw_versions AS v
            JOIN groups AS g ON g.id = v.group_id
            WHERE v.status IN ('in_force', 'superseded')
        ) AS numbered
        WHERE version.id = numbered.id
        """
    )
    op.execute(
        """
        UPDATE groups AS g
        SET change_seq = g.change_seq + counted.versions
        FROM (
            SELECT group_id, count(*) AS versions
            FROM committee_bylaw_versions
            WHERE status IN ('in_force', 'superseded')
            GROUP BY group_id
        ) AS counted
        WHERE g.id = counted.group_id
        """
    )


def downgrade() -> None:
    """Drops the deletion records of the versions, the index and the column."""
    op.execute("DELETE FROM committee_sync_deletions WHERE kind = 'bylaw_version'")
    op.drop_index(
        "ix_committee_bylaw_versions_group_id_change_seq", table_name="committee_bylaw_versions"
    )
    op.drop_column("committee_bylaw_versions", "change_seq")
