# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the column ``since`` of folder exports in its own revision (#508)

#414 added ``folder_exports.since`` by editing revision 0053. Databases that were already on 0053
(the test stack, every instance that updated before #414) never got the column, so the export job
failed on every poll. The column moves here; ``IF NOT EXISTS`` keeps databases that ran the edited
0053 working, ``IF EXISTS`` on the way down does the same for the downgrade.

Revision ID: 0066
Revises: 0065
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0066"
down_revision: str | None = "0065"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``since`` (first day of new pieces of an export) unless the edited 0053 already did."""
    op.execute("ALTER TABLE folder_exports ADD COLUMN IF NOT EXISTS since DATE")


def downgrade() -> None:
    """Drops ``since`` again."""
    op.execute("ALTER TABLE folder_exports DROP COLUMN IF EXISTS since")
