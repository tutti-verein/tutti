# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add setlists

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates setlists and their entries with group-bound foreign keys."""
    op.create_table(
        "setlists",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "group_id", sa.Uuid(), sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=True),
        sa.Column("location", sa.String(), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("played_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("played_snapshot", JSONB(), nullable=True),
        sa.Column("share_token", sa.String(), nullable=True),
        sa.Column("share_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("group_id", "id", name="uq_setlists_group_id_id"),
        sa.UniqueConstraint("share_token", name=op.f("uq_setlists_share_token")),
        sa.CheckConstraint(
            "kind IN ('concert', 'rehearsal', 'parade')", name=op.f("ck_setlists_kind")
        ),
        sa.CheckConstraint("status IN ('planned', 'played')", name=op.f("ck_setlists_status")),
    )
    op.create_table(
        "setlist_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("setlist_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("score_set_id", sa.Uuid(), nullable=True),
        sa.Column("text", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["group_id", "setlist_id"],
            ["setlists.group_id", "setlists.id"],
            ondelete="CASCADE",
            name="fk_setlist_entries_setlist",
        ),
        sa.ForeignKeyConstraint(
            ["group_id", "score_set_id"],
            ["score_sets.group_id", "score_sets.id"],
            name="fk_setlist_entries_score_set",
        ),
        sa.CheckConstraint("kind IN ('piece', 'heading')", name=op.f("ck_setlist_entries_kind")),
        sa.CheckConstraint(
            "kind = 'heading' OR score_set_id IS NOT NULL",
            name=op.f("ck_setlist_entries_piece_has_score_set"),
        ),
    )
    op.create_index("ix_setlist_entries_setlist_id", "setlist_entries", ["setlist_id"])
    op.create_index("ix_setlist_entries_score_set_id", "setlist_entries", ["score_set_id"])


def downgrade() -> None:
    """Drops setlist entries and setlists."""
    op.drop_table("setlist_entries")
    op.drop_table("setlists")
