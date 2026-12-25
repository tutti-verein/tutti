# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drop the suggested piece of an import job together with the piece

A score set could not be deleted while an import suggested its piece.

Refs #1084

Revision ID: 0161
Revises: 0160
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0161"
down_revision: str | None = "0160"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "fk_import_jobs_suggested_piece_id_pieces"


def upgrade() -> None:
    """Empties the suggestion when its piece is deleted."""
    op.drop_constraint(NAME, "import_jobs", type_="foreignkey")
    op.create_foreign_key(
        NAME, "import_jobs", "pieces", ["suggested_piece_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    """Refuses to delete a suggested piece again."""
    op.drop_constraint(NAME, "import_jobs", type_="foreignkey")
    op.create_foreign_key(NAME, "import_jobs", "pieces", ["suggested_piece_id"], ["id"])
