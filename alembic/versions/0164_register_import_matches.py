# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember the choices of a member import

The same lists of another program are imported again. What a column holds, which value a name
stands for and who a doubtful row is are kept for the next time. A person is known by a digest of
the row only.

Refs #722

Revision ID: 0164
Revises: 0163
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0164"
down_revision: str | None = "0163"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table, empty."""
    op.create_table(
        "register_import_matches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("source", sa.String(300), nullable=False),
        sa.Column("target", sa.String(64), server_default="", nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("value_id", sa.Uuid(), nullable=True),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_id"], ["register_people.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["value_id"], ["register_values.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "account_id", "kind", "source", name="uq_register_import_matches_source"
        ),
    )
    for column in ("person_id", "value_id", "instrument_id"):
        op.create_index(f"ix_register_import_matches_{column}", "register_import_matches", [column])


def downgrade() -> None:
    """Drops the table; the next import asks again."""
    op.drop_table("register_import_matches")
