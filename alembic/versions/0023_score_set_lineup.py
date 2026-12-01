# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the lineup of a score set (instruments and number of parts)

Revision ID: 0023
Revises: 0022
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates the lineup table; score sets without entries keep their manual status."""
    op.create_table(
        "score_set_lineup",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("score_set_id", sa.Uuid(), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=False),
        sa.Column("part_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["score_set_id"],
            ["score_sets.id"],
            name=op.f("fk_score_set_lineup_score_set_id_score_sets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_score_set_lineup_instrument_id_instruments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_score_set_lineup")),
        sa.UniqueConstraint(
            "score_set_id",
            "instrument_id",
            name=op.f("uq_score_set_lineup_score_set_id"),
        ),
        sa.CheckConstraint(
            "part_count BETWEEN 1 AND 99", name=op.f("ck_score_set_lineup_part_count_range")
        ),
    )


def downgrade() -> None:
    """Drops the lineup table."""
    op.drop_table("score_set_lineup")
