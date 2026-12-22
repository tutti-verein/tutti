# SPDX-License-Identifier: AGPL-3.0-or-later
"""Change numbers of the card index for the offline sync of the app

Refs #726

Adds the counter and the floor of the card index to ``accounts``, an index on the change number of
the people and the table ``register_sync_deletions`` for deleted people. Existing people keep
change number 0: the first sync of an app is always a full one.

Revision ID: 0135
Revises: 0134
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0135"
down_revision: str | None = "0134"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the counters, the index and the table."""
    op.add_column(
        "accounts",
        sa.Column("register_change_seq", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "accounts",
        sa.Column("register_change_floor", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.create_index(
        "ix_register_people_account_id_change_seq",
        "register_people",
        ["account_id", "change_seq"],
    )
    op.create_table(
        "register_sync_deletions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_sync_deletions_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_sync_deletions")),
    )
    op.create_index(
        "ix_register_sync_deletions_account_id_change_seq",
        "register_sync_deletions",
        ["account_id", "change_seq"],
    )
    op.create_index(
        op.f("ix_register_sync_deletions_deleted_at"), "register_sync_deletions", ["deleted_at"]
    )


def downgrade() -> None:
    """Drops what ``upgrade`` created."""
    op.drop_table("register_sync_deletions")
    op.drop_index("ix_register_people_account_id_change_seq", table_name="register_people")
    op.drop_column("accounts", "register_change_floor")
    op.drop_column("accounts", "register_change_seq")
