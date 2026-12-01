# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add forScore metadata and draft setlist to import jobs (#390)

Revision ID: 0051
Revises: 0050
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds three nullable columns and the foreign key to ``setlists`` on ``import_jobs``.

    All columns are optional, so existing rows stay valid and no data has to be migrated.
    """
    op.add_column(
        "import_jobs",
        sa.Column("source_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("import_jobs", sa.Column("setlist_id", sa.Uuid(), nullable=True))
    op.add_column(
        "import_jobs", sa.Column("setlist_placeholder", sa.String(length=600), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_import_jobs_setlist_id_setlists"),
        "import_jobs",
        "setlists",
        ["setlist_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Drops the foreign key and the three columns again.

    The forScore metadata and the link to the draft setlist of existing jobs are lost.
    """
    op.drop_constraint(
        op.f("fk_import_jobs_setlist_id_setlists"), "import_jobs", type_="foreignkey"
    )
    op.drop_column("import_jobs", "setlist_placeholder")
    op.drop_column("import_jobs", "setlist_id")
    op.drop_column("import_jobs", "source_metadata")
