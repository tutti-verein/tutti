# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mark the entries of a stocktaking that were on the list from the start

A target of 0 meant "found, was not on the list". A stock whose units were all out at the start
has the target 0 too, and was shown as not on the list. The entry now says it itself.

Entries with a target were on the list. For those with target 0 the data only gives hints:

* A single item always has the target 1 when it is on the list, so it was added.
* An item created after the start, or deleted since, was added.
* A count without area and location took every item in use, so an item that existed already was on
  the list.
* In a count of an area or a location the stock was on the list when its loans of the day of the
  start cover its quantity.

Limits: loans know days, not times, so a stock issued or returned completely on the day of the
start can be judged wrongly. The same goes for a stock whose quantity grew since, for a stock that
was out completely and has been deleted since (stays "not on the list", as shown before), and for
an item that was retired or belonged to another group at the start. Only the marking and the target
shown depend on it, quantities of items are not touched.

Refs #1148

Revision ID: 0167
Revises: 0166
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0167"
down_revision: str | None = "0166"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ``created_at`` of a loan does not help: units that come back later become a new row of their own
MARK_ADDED = """
UPDATE inventory_count_entries AS entry
SET listed = false
WHERE entry.expected_quantity = 0
  AND (
    entry.single
    OR NOT EXISTS (
      SELECT 1
      FROM inventory_counts AS stocktaking, inventory_items AS item
      WHERE stocktaking.id = entry.count_id
        AND item.id = entry.item_id
        AND item.created_at <= stocktaking.started_at
        AND (
          (stocktaking.area IS NULL AND stocktaking.location IS NULL)
          OR (
            SELECT coalesce(sum(loan.quantity), 0)
            FROM loans AS loan
            WHERE loan.kind = 'inventar.item'
              AND loan.object_id = item.id
              AND loan.issued_on <= (stocktaking.started_at AT TIME ZONE 'UTC')::date
              AND (
                loan.returned_on IS NULL
                OR loan.returned_on >= (stocktaking.started_at AT TIME ZONE 'UTC')::date
              )
          ) >= greatest(item.quantity, 1)
        )
    )
  )
"""


def upgrade() -> None:
    """Adds the column, true for all, and takes it from the entries added later."""
    op.add_column(
        "inventory_count_entries",
        sa.Column("listed", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.execute(MARK_ADDED)
    # New entries always say it themselves
    op.alter_column("inventory_count_entries", "listed", server_default=None)


def downgrade() -> None:
    """Drops the column; a target of 0 means "not on the list" again."""
    op.drop_column("inventory_count_entries", "listed")
