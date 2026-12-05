# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turn the inventory area "uniform" into "clothing" (#494)

The area "Uniformen" becomes "Bekleidung", because polos, shirts, trousers and helmets join it
(decided 03.12.2026): the key changes from ``uniform`` to ``clothing``. Unlike 0058 the fields
stay the same (size, colour, cut), so this is a pure rename of a plain string key wherever it
is stored: items, categories, counts, loan terms (``inventar.uniform``) and the usage figures
per area (``inventar.items_uniform``, ``inventar.value_uniform``). Category names such as
"Uniform" are data of the groups and stay. Extra fields, their value lists and suggestions are
keyed by field, not by area, and need nothing.

Revision ID: 0064
Revises: 0063
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0064"
down_revision: str | None = "0063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables with a plain ``area`` column
AREA_TABLES = ("inventory_items", "inventory_categories", "inventory_counts")
# Usage figures that carry the area key, ``inventar.<metric>_<area>`` (stats.py)
AREA_METRICS = ("items", "value")


def _force_full_sync() -> None:
    """Lets every group with synced inventory objects sync in full on its next request.

    Offline apps cache the area key. The floor goes to a fresh change number, like
    ``force_full_sync`` in the inventory events and migration 0058 do, so every cursor handed
    out before expires.
    """
    op.execute(
        """
        UPDATE groups
        SET change_seq = change_seq + 1, change_floor = change_seq + 1
        WHERE id IN (SELECT DISTINCT group_id FROM inventory_sync_entries)
        """
    )


def _rename_area(old: str, new: str) -> None:
    """Renames the area key in items, categories, counts, loan terms and usage figures.

    :param old: The key (without the ``inventar.`` prefix) that is replaced.
    :param new: The key that takes its place.
    """
    for table in AREA_TABLES:
        op.execute(f"UPDATE {table} SET area = '{new}' WHERE area = '{old}'")
    op.execute(f"UPDATE loan_terms SET scope = 'inventar.{new}' WHERE scope = 'inventar.{old}'")
    for metric in AREA_METRICS:
        op.execute(
            f"UPDATE usage_daily SET metric = 'inventar.{metric}_{new}' "
            f"WHERE metric = 'inventar.{metric}_{old}'"
        )


def upgrade() -> None:
    """Moves everything stored under the area ``uniform`` to ``clothing``.

    Afterwards every group with synced objects gets a sync floor, so offline apps load the new
    area key.
    """
    _rename_area("uniform", "clothing")
    _force_full_sync()


def downgrade() -> None:
    """Moves everything back to the area ``uniform``, with a sync floor as on upgrade."""
    _rename_area("clothing", "uniform")
    _force_full_sync()
