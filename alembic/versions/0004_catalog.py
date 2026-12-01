# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add pieces, score sets and comments

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PIECE_SEARCH_EXPRESSION = (
    "f_unaccent(lower(title || ' ' || coalesce(composer, '') || ' ' || coalesce(arranger, '')))"
)


def upgrade() -> None:
    """Creates pieces with the trigram search index, score sets and comments."""
    op.create_table(
        "pieces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("composer", sa.String(), nullable=True),
        sa.Column("arranger", sa.String(), nullable=True),
        sa.Column("publisher", sa.String(), nullable=True),
        sa.Column("genre", sa.String(), nullable=True),
        sa.Column("gema_work_number", sa.String(), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("difficulty", sa.String(), nullable=True),
        sa.Column("tags", ARRAY(sa.String()), nullable=False),
        sa.Column(
            "search_text",
            sa.String(),
            sa.Computed(PIECE_SEARCH_EXPRESSION, persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_pieces_search_text",
        "pieces",
        ["search_text"],
        postgresql_using="gin",
        postgresql_ops={"search_text": "gin_trgm_ops"},
    )
    op.create_table(
        "score_sets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "group_id", sa.Uuid(), sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("piece_id", sa.Uuid(), sa.ForeignKey("pieces.id"), nullable=False),
        sa.Column("archive_number", sa.String(), nullable=True),
        sa.Column("storage_location", sa.String(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("group_id", "archive_number", name=op.f("uq_score_sets_group_id")),
        sa.UniqueConstraint("group_id", "id", name="uq_score_sets_group_id_id"),
        sa.CheckConstraint(
            "status IN ('complete', 'incomplete', 'missing')", name=op.f("ck_score_sets_status")
        ),
    )
    op.create_index("ix_score_sets_piece_id", "score_sets", ["piece_id"])
    op.create_table(
        "score_set_comments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "score_set_id",
            sa.Uuid(),
            sa.ForeignKey("score_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade() -> None:
    """Drops comments, score sets and pieces."""
    op.drop_table("score_set_comments")
    op.drop_table("score_sets")
    op.drop_table("pieces")
