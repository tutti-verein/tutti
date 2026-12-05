# SPDX-License-Identifier: AGPL-3.0-or-later
"""Units become a list per inventory category (#527)

The unit of an item (``inventory_items.unit``) was free text. It is now chosen from the list of
its category in ``inventory_categories.value_options["unit"]``; "Stück" is always allowed and
never listed. The upgrade fills each list with the units its items already use (without "Stück",
each once whatever the case, the most common first, at most ``MAX_OPTIONS``). Items without a
category may only have "Stück" now and get it (decision of 05.12.2026 in #527: they lose
their own unit). No column changes, so the models stay as they are.

Revision ID: 0068
Revises: 0067
"""

import json
from collections import Counter
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0068"
down_revision: str | None = "0067"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Most values one category lists per field, as field_values.MAX_OPTIONS at the time of writing
MAX_OPTIONS = 60
# The unit every category allows without listing it
DEFAULT_UNIT = "Stück"


def _used_units() -> dict[object, list[str]]:
    """Collects the units the items of each category use, besides "Stück".

    :return: Per category id its units, the most common first; a unit written in several ways
        takes its most common spelling. At most ``MAX_OPTIONS`` per category.
    """
    rows = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT category_id, unit FROM inventory_items "
                "WHERE category_id IS NOT NULL AND coalesce(trim(unit), '') <> ''"
            )
        )
        .all()
    )
    counts: dict[object, Counter[str]] = {}
    for category_id, raw in rows:
        unit = raw.strip()
        if unit.casefold() != DEFAULT_UNIT.casefold():
            counts.setdefault(category_id, Counter())[unit] += 1
    found: dict[object, list[str]] = {}
    for category_id, spellings in counts.items():
        totals: Counter[str] = Counter()
        spelling: dict[str, str] = {}
        # most_common keeps the first spelling of a tie, so the order is stable
        for unit, count in spellings.most_common():
            key = unit.casefold()
            totals[key] += count
            spelling.setdefault(key, unit)
        ranked = sorted(totals, key=lambda key: (-totals[key], key))
        found[category_id] = [spelling[key] for key in ranked[:MAX_OPTIONS]]
    return found


def upgrade() -> None:
    """Fills ``value_options["unit"]`` of each category and sets items without one to "Stück"."""
    bind = op.get_bind()
    for category_id, units in _used_units().items():
        bind.execute(
            sa.text(
                "UPDATE inventory_categories SET value_options = "
                "coalesce(value_options, '{}'::jsonb) || jsonb_build_object('unit', "
                "CAST(:units AS jsonb)) WHERE id = :id"
            ),
            {"id": category_id, "units": json.dumps(units)},
        )
    bind.execute(
        sa.text(
            "UPDATE inventory_items SET unit = :unit "
            "WHERE category_id IS NULL AND unit IS DISTINCT FROM :unit"
        ),
        {"unit": DEFAULT_UNIT},
    )


def downgrade() -> None:
    """Removes the lists of units and the switch "Andere Einheiten erlauben".

    The units of the items stay; those set to "Stück" by the upgrade do not come back.
    """
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE inventory_categories SET value_options = value_options - 'unit' "
            "WHERE value_options ? 'unit'"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE inventory_categories SET free_fields = free_fields - 'unit' "
            "WHERE free_fields ? 'unit'"
        )
    )
