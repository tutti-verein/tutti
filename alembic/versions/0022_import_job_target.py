# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let an import job name the score set its parts go to

Revision ID: 0022
Revises: 0021
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the optional target; existing jobs have none."""
    op.add_column("import_jobs", sa.Column("target_score_set_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_import_jobs_target_score_set_id_score_sets",
        "import_jobs",
        "score_sets",
        ["target_score_set_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drops the target."""
    op.drop_constraint(
        "fk_import_jobs_target_score_set_id_score_sets", "import_jobs", type_="foreignkey"
    )
    op.drop_column("import_jobs", "target_score_set_id")
