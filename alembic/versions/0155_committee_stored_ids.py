# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember which object an imported id in stored minutes means

Refs #1118

Stored minutes name their items, topics, decisions and tasks by id, and their checksum covers
those ids. The import of an account gives every object a new id and leaves the minutes as they
are. This table keeps the pairs, so that what is confidential today is also hidden in imported
minutes. It starts empty: for accounts imported before, the pairs are lost.

Revision ID: 0155
Revises: 0154
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0155"
down_revision: str | None = "0154"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the empty table."""
    op.create_table(
        "committee_stored_ids",
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("stored_id", sa.Uuid(), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_stored_ids_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", "stored_id", name=op.f("pk_committee_stored_ids")),
    )
    op.create_index("ix_committee_stored_ids_object_id", "committee_stored_ids", ["object_id"])


def downgrade() -> None:
    """Drops the table; imported minutes are filtered by their own flags only."""
    op.drop_index("ix_committee_stored_ids_object_id", table_name="committee_stored_ids")
    op.drop_table("committee_stored_ids")
