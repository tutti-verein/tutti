# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give uniform categories a list of cuts (#493)

Uniforms get the listed extra field ``cut`` ("Schnitt"), a closed list per category like size
and colour (#485). Every existing category of the area ``uniform`` gets the default cuts
Herren, Damen, Unisex and Kinder in ``value_options.cut`` unless it has a list already; cuts its
items already carry in ``details.cut`` are added at the end, up to ``MAX_OPTIONS`` values per
list; an item whose cut does not fit any more keeps it as an old value until someone changes it.
The schema does not change.

Revision ID: 0063
Revises: 0062
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0063"
down_revision: str | None = "0062"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Same values as types.CUT_OPTIONS; the migration does not import app code
DEFAULT_CUTS = ("Herren", "Damen", "Unisex", "Kinder")
# Same limit as field_values.MAX_OPTIONS
MAX_OPTIONS = 60
KEY = "cut"


def _used_cuts() -> dict[object, list[str]]:
    """Collects the cuts the items of each uniform category carry.

    :return: Cuts per category id, each once whatever the case (first spelling in alphabetical
        order wins), sorted alphabetically.
    """
    rows = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT i.category_id, i.details->>:key FROM inventory_items i "
                "JOIN inventory_categories c ON c.id = i.category_id "
                "WHERE c.area = 'uniform' AND coalesce(i.details->>:key, '') <> ''"
            ),
            {"key": KEY},
        )
        .all()
    )
    found: dict[object, dict[str, str]] = {}
    for category_id, raw in sorted(rows, key=lambda row: row[1].strip()):
        value = raw.strip()
        if value:
            found.setdefault(category_id, {}).setdefault(value.casefold(), value)
    return {cid: sorted(values.values(), key=str.casefold) for cid, values in found.items()}


def upgrade() -> None:
    """Fills ``value_options.cut`` of every uniform category: its list or the defaults, plus the
    cuts of its items that are not listed yet (at most ``MAX_OPTIONS`` values).
    """
    bind = op.get_bind()
    used = _used_cuts()
    categories = bind.execute(
        sa.text("SELECT id, value_options FROM inventory_categories WHERE area = 'uniform'")
    ).all()
    for category_id, value_options in categories:
        lists = dict(value_options or {})
        current = [value for value in lists.get(KEY) or [] if isinstance(value, str)]
        values = current or list(DEFAULT_CUTS)
        known = {value.casefold() for value in values}
        for value in used.get(category_id, []):
            if len(values) >= MAX_OPTIONS:
                break
            if value.casefold() not in known:
                known.add(value.casefold())
                values.append(value)
        lists[KEY] = values
        bind.execute(
            sa.text(
                "UPDATE inventory_categories SET value_options = CAST(:values AS jsonb) "
                "WHERE id = :id"
            ),
            {"id": category_id, "values": json.dumps(lists)},
        )


def downgrade() -> None:
    """Removes the list of cuts and the switch "Andere Schnitte erlauben" from every category.

    Items keep ``details.cut``; without the field the app no longer shows it.
    """
    op.execute(
        "UPDATE inventory_categories SET value_options = value_options - 'cut', "
        "free_fields = free_fields - 'cut' "
        "WHERE value_options ? 'cut' OR free_fields ? 'cut'"
    )
