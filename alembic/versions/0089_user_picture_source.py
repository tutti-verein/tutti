# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember where the profile picture of a user comes from

Refs #611

Revision ID: 0089
Revises: 0088
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0089"
down_revision: str | None = "0088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``users.picture_source`` (``manual``, ``idp``, ``gravatar`` or empty).

    Existing pictures stay without a source: before this revision nothing recorded whether the
    identity provider or Gravatar delivered them, and the data cannot tell (same files, same
    columns). The next login of the user sets the source; an empty source is treated like
    ``idp`` or ``gravatar``, so it may be replaced, never like ``manual``.
    """
    op.add_column("users", sa.Column("picture_source", sa.String(length=16), nullable=True))


def downgrade() -> None:
    """Drops ``users.picture_source``; the pictures themselves stay."""
    op.drop_column("users", "picture_source")
