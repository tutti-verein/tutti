# SPDX-License-Identifier: AGPL-3.0-or-later
"""Show the general meetings in the calendar links that exist already

Every member gets them, and a link made before could not have chosen them.

Refs #1223

Revision ID: 0165
Revises: 0164
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0165"
down_revision: str | None = "0164"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the kind to every link that shows something and lacks it.

    An empty choice was made on purpose and stays empty.
    """
    op.execute(
        "UPDATE calendar_feeds SET kinds = array_append(kinds, 'ausschuss.assemblies') "
        "WHERE cardinality(kinds) > 0 AND NOT 'ausschuss.assemblies' = ANY (kinds)"
    )


def downgrade() -> None:
    """Takes the kind out of every link, also where a member chose it themselves.

    The app before does not know it; the rest of the choice stays.
    """
    op.execute(
        "UPDATE calendar_feeds SET kinds = array_remove(kinds, 'ausschuss.assemblies') "
        "WHERE 'ausschuss.assemblies' = ANY (kinds)"
    )
