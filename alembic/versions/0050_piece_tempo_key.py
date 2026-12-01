# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add tempo, time signature and key to pieces (#388)

Revision ID: 0050
Revises: 0049
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the three nullable columns and their check constraints to ``pieces``.

    All columns are optional, so existing rows stay valid and no data has to be migrated.
    """
    op.add_column("pieces", sa.Column("tempo_bpm", sa.Integer(), nullable=True))
    op.add_column("pieces", sa.Column("time_signature", sa.String(length=5), nullable=True))
    op.add_column("pieces", sa.Column("musical_key", sa.String(length=4), nullable=True))
    op.create_check_constraint(
        op.f("ck_pieces_tempo_bpm_range"), "pieces", "tempo_bpm BETWEEN 1 AND 400"
    )
    op.create_check_constraint(
        op.f("ck_pieces_time_signature_format"),
        "pieces",
        "time_signature ~ '^[1-9][0-9]?/[1-9][0-9]?$'",
    )
    op.create_check_constraint(
        op.f("ck_pieces_musical_key_format"), "pieces", "musical_key ~ '^[A-G][b#]?m?$'"
    )


def downgrade() -> None:
    """Drops the constraints and columns again.

    The tempo, time signature and key values of all pieces are lost.
    """
    op.drop_constraint(op.f("ck_pieces_musical_key_format"), "pieces", type_="check")
    op.drop_constraint(op.f("ck_pieces_time_signature_format"), "pieces", type_="check")
    op.drop_constraint(op.f("ck_pieces_tempo_bpm_range"), "pieces", type_="check")
    op.drop_column("pieces", "musical_key")
    op.drop_column("pieces", "time_signature")
    op.drop_column("pieces", "tempo_bpm")
