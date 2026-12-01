# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add score files

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the table for the PDF files of score sets."""
    op.create_table(
        "score_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "score_set_id",
            sa.Uuid(),
            sa.ForeignKey("score_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), sa.ForeignKey("instruments.id"), nullable=True),
        sa.Column("part_number", sa.Integer(), nullable=True),
        sa.Column("stored_name", sa.String(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column(
            "uploaded_by_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("score_set_id", "sha256", name=op.f("uq_score_files_score_set_id")),
        sa.CheckConstraint("role IN ('score', 'part', 'other')", name=op.f("ck_score_files_role")),
        sa.CheckConstraint(
            "role = 'other' OR instrument_id IS NOT NULL",
            name=op.f("ck_score_files_instrument_required"),
        ),
    )


def downgrade() -> None:
    """Drops the score files table."""
    op.drop_table("score_files")
