# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the suggestion for title, composer and arranger to import jobs

Revision ID: 0020
Revises: 0019
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the suggestion columns, all empty until the job has read the first page."""
    op.add_column("import_jobs", sa.Column("suggested_title", sa.String(), nullable=True))
    op.add_column("import_jobs", sa.Column("suggested_composer", sa.String(), nullable=True))
    op.add_column("import_jobs", sa.Column("suggested_arranger", sa.String(), nullable=True))
    op.add_column("import_jobs", sa.Column("suggestion_confidence", sa.Float(), nullable=True))
    op.add_column("import_jobs", sa.Column("suggested_piece_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_import_jobs_suggested_piece_id_pieces"),
        "import_jobs",
        "pieces",
        ["suggested_piece_id"],
        ["id"],
    )


def downgrade() -> None:
    """Drops the suggestion columns."""
    op.drop_constraint(
        op.f("fk_import_jobs_suggested_piece_id_pieces"), "import_jobs", type_="foreignkey"
    )
    for column in (
        "suggested_piece_id",
        "suggestion_confidence",
        "suggested_arranger",
        "suggested_composer",
        "suggested_title",
    ):
        op.drop_column("import_jobs", column)
