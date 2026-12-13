# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mark taken-over minutes and confidential documents of the committee

Refs #603

Adds ``imported`` to ``committee_meetings`` (minutes of a meeting from before Tutti, closed in one
step without signatures, mails or open tasks) and ``confidential`` to ``committee_documents`` (a
document of the meeting itself that needs ``ausschuss.vertraulich``, so the original of a
taken-over minute can be kept back). Existing rows get ``false``: nothing changes for them.

Revision ID: 0102
Revises: 0101
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0102"
down_revision: str | None = "0101"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the two flags."""
    op.add_column(
        "committee_meetings",
        sa.Column("imported", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "committee_documents",
        sa.Column("confidential", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Removes the two flags."""
    op.drop_column("committee_documents", "confidential")
    op.drop_column("committee_meetings", "imported")
