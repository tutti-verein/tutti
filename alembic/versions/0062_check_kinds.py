# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add kinds and intervals of inspection per inventory category (#488)

A category says whether and how its items are inspected: ``check_kinds`` lists the kinds of
inspection (e.g. "Elektroprüfung (DGUV V3)"), ``check_intervals`` the intervals in whole months
its items may choose. Both empty means its items are not inspected at all. The column
``check_interval_months`` of the category stays as its default interval. Items get the kind they
are inspected by (``inventory_items.check_kind``), inspection records the kind they did
(``inventory_maintenance.check_kind``).

Intervals in use become the list of each category: its own default and the intervals of its
items, so nothing that was due before stops being due. Kinds are new, so the lists start empty.
Items without a category keep their own interval in the column, but no list allows it, so they
are no longer inspected; the column is not cleared.

Revision ID: 0062
Revises: 0061
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0062"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Same limit as service.MAX_CHECK_INTERVAL; the migration does not import app code
MAX_CHECK_INTERVAL = 120


def _learn_intervals() -> None:
    """Fills ``check_intervals`` of each category with its default and the intervals of its items.

    Only intervals the service accepts (1 to ``MAX_CHECK_INTERVAL`` months) are listed; an item
    with another one keeps it as an old value.
    """
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, check_interval_months FROM inventory_categories "
            "UNION ALL SELECT category_id, check_interval_months FROM inventory_items "
            "WHERE category_id IS NOT NULL AND check_interval_months IS NOT NULL"
        )
    ).all()
    found: dict[object, set[int]] = {}
    for category_id, months in rows:
        if months is not None and 1 <= months <= MAX_CHECK_INTERVAL:
            found.setdefault(category_id, set()).add(months)
    for category_id, intervals in found.items():
        bind.execute(
            sa.text(
                "UPDATE inventory_categories SET check_intervals = CAST(:intervals AS jsonb) "
                "WHERE id = :id"
            ),
            {"id": category_id, "intervals": json.dumps(sorted(intervals))},
        )


def upgrade() -> None:
    """Adds the lists to the categories and the kind to items and records, then learns intervals."""
    for name in ("check_kinds", "check_intervals"):
        op.add_column(
            "inventory_categories",
            sa.Column(
                name,
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'[]'::jsonb"),
                nullable=False,
            ),
        )
    op.add_column("inventory_items", sa.Column("check_kind", sa.String(length=100), nullable=True))
    op.add_column(
        "inventory_maintenance", sa.Column("check_kind", sa.String(length=100), nullable=True)
    )
    _learn_intervals()


def downgrade() -> None:
    """Drops the new columns; kinds and lists are lost, the intervals of items stay."""
    op.drop_column("inventory_maintenance", "check_kind")
    op.drop_column("inventory_items", "check_kind")
    op.drop_column("inventory_categories", "check_intervals")
    op.drop_column("inventory_categories", "check_kinds")
