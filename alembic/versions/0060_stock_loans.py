# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let stocks go out in parts: quantity, stock and write-off on loans (#483)

An item with a quantity above 1 (40 ties) now goes out to several recipients at once, each loan
with its own quantity. The partial unique index that allowed one open loan per object keeps
holding for single objects only (``NOT stock``); for a stock the service counts the open
quantities under a lock of the item. ``written_off`` marks a loan closed because its units were
lost. Existing loans are single loans of one unit.

Revision ID: 0060
Revises: 0059
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0060"
down_revision: str | None = "0059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the three columns, narrows the unique index of open loans to single objects and
    lets the quantity of an item reach 0."""
    op.add_column(
        "loans", sa.Column("quantity", sa.Integer(), server_default=sa.text("1"), nullable=False)
    )
    op.add_column(
        "loans", sa.Column("stock", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column(
        "loans",
        sa.Column("written_off", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_check_constraint(op.f("ck_loans_quantity_positive"), "loans", "quantity >= 1")
    # Writing lost units off may empty a stock (decided 03.12.2026)
    op.drop_constraint(
        op.f("ck_inventory_items_quantity_positive"), "inventory_items", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_inventory_items_quantity_not_negative"), "inventory_items", "quantity >= 0"
    )
    op.drop_index(
        "uq_loans_open_object", table_name="loans", postgresql_where=sa.text("returned_on IS NULL")
    )
    op.create_index(
        "uq_loans_open_object",
        "loans",
        ["kind", "object_id"],
        unique=True,
        postgresql_where=sa.text("returned_on IS NULL AND NOT stock"),
    )


def downgrade() -> None:
    """Drops the columns again; fails while a stock has more than one open loan.

    The old index allows one open loan per object, so open loans of stocks have to be taken
    back first. Quantities of returned loans are lost, and an emptied stock gets the
    quantity 1 again, the least the old check allows.
    """
    op.drop_index(
        "uq_loans_open_object",
        table_name="loans",
        postgresql_where=sa.text("returned_on IS NULL AND NOT stock"),
    )
    op.create_index(
        "uq_loans_open_object",
        "loans",
        ["kind", "object_id"],
        unique=True,
        postgresql_where=sa.text("returned_on IS NULL"),
    )
    op.drop_constraint(op.f("ck_loans_quantity_positive"), "loans", type_="check")
    op.drop_constraint(
        op.f("ck_inventory_items_quantity_not_negative"), "inventory_items", type_="check"
    )
    op.execute("UPDATE inventory_items SET quantity = 1 WHERE quantity = 0")
    op.create_check_constraint(
        op.f("ck_inventory_items_quantity_positive"), "inventory_items", "quantity >= 1"
    )
    op.drop_column("loans", "written_off")
    op.drop_column("loans", "stock")
    op.drop_column("loans", "quantity")
