# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the layout of the start page "Für mich" to the memberships

The start page of a group shows blocks with the member's own things instead of the tiles of all
modules, and each member orders and hides these blocks. The layout of the tiles stays for the API.
Two hidden tiles showed what is a block now ("Meine Mappe" and the minutes to sign): whoever hid
one of them does not get it back as a block.

Refs #1365

Revision ID: 0175
Revises: 0174
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0175"
down_revision: str | None = "0174"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``memberships.home_prefs`` (JSONB, nullable) and takes the two hidden tiles over."""
    op.add_column(
        "memberships",
        sa.Column("home_prefs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.execute(
        """
        UPDATE memberships AS m
        SET home_prefs = jsonb_build_object('order', '[]'::jsonb, 'hidden', taken.keys)
        FROM (
            SELECT membership.id, jsonb_agg(pair.block ORDER BY pair.block) AS keys
            FROM memberships AS membership
            JOIN (VALUES ('folder', 'folder'), ('ausschuss-sign', 'signatures'))
                AS pair (tile, block)
                ON membership.overview_prefs -> 'hidden' @> to_jsonb(pair.tile)
            GROUP BY membership.id
        ) AS taken
        WHERE taken.id = m.id
        """
    )


def downgrade() -> None:
    """Drops ``memberships.home_prefs``; the layouts of the start page saved since are lost."""
    op.drop_column("memberships", "home_prefs")
