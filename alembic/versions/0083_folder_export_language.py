# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the language of a folder export

Refs #559

Revision ID: 0083
Revises: 0082
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0083"
down_revision: str | None = "0082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``folder_exports.language``; existing rows get ``de`` from the server default."""
    op.add_column(
        "folder_exports",
        sa.Column("language", sa.String(length=5), server_default="de", nullable=False),
    )


def downgrade() -> None:
    """Drops ``folder_exports.language``; the chosen export languages are lost."""
    op.drop_column("folder_exports", "language")
