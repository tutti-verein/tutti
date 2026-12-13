# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recordings of a setlist and whether the share link shows them (#778)

``setlists.recordings`` holds a short list of ``{"label", "url"}``, the own recording of an event
such as the concert video. ``setlists.share_show_recordings`` tells whether the public share link
shows them. Both are new, nothing to take over.

Revision ID: 0105
Revises: 0104
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0105"
down_revision: str | None = "0104"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the recordings list and the share option to the setlists."""
    op.add_column(
        "setlists",
        sa.Column(
            "recordings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "setlists",
        sa.Column("share_show_recordings", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    """Drops both columns again; stored recordings are lost."""
    op.drop_column("setlists", "share_show_recordings")
    op.drop_column("setlists", "recordings")
