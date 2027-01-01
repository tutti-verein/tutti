# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add requests for printed parts

The music librarian keeps a list of the parts single musicians need on paper, and members ask for
theirs. A pending request is unique per member and part.

Refs #1467

Revision ID: 0188
Revises: 0187
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0188"
down_revision: str | None = "0187"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "part_requests"
PENDING = "status IN ('open', 'ready') AND membership_id IS NOT NULL AND score_set_id IS NOT NULL"


def upgrade() -> None:
    """Adds the table."""
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("person_name", sa.String(length=200), nullable=False),
        sa.Column("score_set_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("tuning", sa.String(length=20), nullable=True),
        sa.Column("part", sa.String(length=20), nullable=True),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("answer", sa.String(length=500), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reason IN ('lost', 'no_printer', 'never_received', 'other')",
            name=op.f("ck_part_requests_reason"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'ready', 'handed_over', 'declined')",
            name=op.f("ck_part_requests_status"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_part_requests_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_part_requests_membership_id_memberships"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["score_set_id"],
            ["score_sets.id"],
            name=op.f("fk_part_requests_score_set_id_score_sets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_part_requests_instrument_id_instruments"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_part_requests_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_part_requests")),
    )
    op.create_index("ix_part_requests_group_id_status", TABLE, ["group_id", "status"])
    op.create_index(op.f("ix_part_requests_membership_id"), TABLE, ["membership_id"])
    op.create_index(op.f("ix_part_requests_score_set_id"), TABLE, ["score_set_id"])
    op.create_index(
        "uq_part_requests_pending",
        TABLE,
        ["membership_id", "score_set_id", "instrument_id", "tuning", "part"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text(PENDING),
    )


def downgrade() -> None:
    """Drops the table; the requests are lost."""
    op.drop_table(TABLE)
