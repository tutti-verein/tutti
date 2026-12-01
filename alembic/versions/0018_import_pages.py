# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the recognized header text of the pages of an import job

Revision ID: 0018
Revises: 0017
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Creates ``import_pages``, one row per page and job."""
    op.create_table(
        "import_pages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("header_text", sa.String(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "text",
                "ocr",
                "none",
                name="pagetextsource",
                native_enum=False,
                length=16,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("rotation", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["import_jobs.id"],
            name=op.f("fk_import_pages_job_id_import_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_pages")),
        sa.UniqueConstraint("job_id", "page_number", name=op.f("uq_import_pages_job_id")),
    )
    op.create_index(op.f("ix_import_pages_job_id"), "import_pages", ["job_id"])


def downgrade() -> None:
    """Drops the table."""
    op.drop_index(op.f("ix_import_pages_job_id"), table_name="import_pages")
    op.drop_table("import_pages")
