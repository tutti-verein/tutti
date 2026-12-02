# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the confirmation of receipt and loan terms by the recipient member to loans (#421)

Revision ID: 0056
Revises: 0055
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``confirmed_at`` and ``confirmed_terms`` to ``loans``, both empty.

    Existing loans count as not confirmed; nothing is filled in afterwards, a member confirms
    the loans that are still open in the app.
    """
    op.add_column("loans", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("loans", sa.Column("confirmed_terms", sa.Text(), nullable=True))


def downgrade() -> None:
    """Drops both columns; every confirmation and its copy of the terms is lost."""
    op.drop_column("loans", "confirmed_terms")
    op.drop_column("loans", "confirmed_at")
