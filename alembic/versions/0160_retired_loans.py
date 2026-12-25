# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unlink anonymised loans of retired items from the card index

Retiring an item removed the name of a borrower from the card index and kept the id of the
person, which still told who it was.

Refs #1077

Revision ID: 0160
Revises: 0159
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0160"
down_revision: str | None = "0159"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Clears the person of loans whose recipient is already anonymised.

    Both spellings, see ``ANONYMOUS_NAMES`` in ``tutti.history.anonymous``.
    """
    op.execute(
        sa.text(
            "UPDATE loans SET recipient_register_person_id = NULL "
            "WHERE recipient_kind = 'register' AND recipient_register_person_id IS NOT NULL "
            "AND recipient_name IN ('anonymised', 'Anonymisiert')"
        )
    )


def downgrade() -> None:
    """Does nothing: who it was is gone for good, as retiring an item promises."""
