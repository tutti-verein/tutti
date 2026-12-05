# SPDX-License-Identifier: AGPL-3.0-or-later
"""Publisher page and recording of a score set, recordings in the own folder (#530)

``score_sets.publisher_url`` and ``score_sets.recording_url`` hold web addresses so musicians can
listen to the pieces of a new programme. ``users.show_recordings`` stores whether "Meine Mappe"
shows the recording links, for the user on every device. All new, nothing to take over.

Revision ID: 0069
Revises: 0068
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0069"
down_revision: str | None = "0068"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the two links of a score set and the folder setting of a user."""
    op.add_column("score_sets", sa.Column("publisher_url", sa.String(2000), nullable=True))
    op.add_column("score_sets", sa.Column("recording_url", sa.String(2000), nullable=True))
    op.add_column(
        "users",
        sa.Column("show_recordings", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Drops the columns again; stored links are lost."""
    op.drop_column("users", "show_recordings")
    op.drop_column("score_sets", "recording_url")
    op.drop_column("score_sets", "publisher_url")
