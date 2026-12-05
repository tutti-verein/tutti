# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add free_fields and value_options to inventory categories (#485)

Sizes and colours of a category become closed lists unless the category allows other values for
the field (``free_fields``, e.g. ``["size"]``, none by default). The size keeps its list in
``size_options``, other listed extra fields such as the colour keep theirs in ``value_options``
(``{"colour": ["Schwarz", ...]}``). Existing items keep their values, also those outside a list.
A category without a list gets the values its items already have, so nobody is locked out after
the upgrade.

Revision ID: 0059
Revises: 0058
"""

import json
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0059"
down_revision: str | None = "0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_DIGITS = re.compile(r"(\d+)")
# Same limit as field_values.MAX_OPTIONS; the migration does not import app code
MAX_OPTIONS = 60
# Listed extra fields at the time of this migration (types.py): only uniforms have them, so
# only categories of that area learn values
_LISTED = ("size", "colour")


def _natural_key(value: str) -> tuple:
    """Sort key that compares the numbers inside a value as numbers, like ``sizes.natural_key``.

    :param value: A size or colour.
    :return: Key for ``sorted``.
    """
    parts = _DIGITS.split(value.lower())
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in parts if part)


def _used_values(key: str) -> dict[object, list[str]]:
    """Collects the values of one extra field the items of each category have.

    :param key: Key of the field in ``inventory_items.details``.
    :return: Values per category id, each once whatever the case (first spelling wins), in
        natural order.
    """
    rows = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT i.category_id, i.details->>:key FROM inventory_items i "
                "JOIN inventory_categories c ON c.id = i.category_id "
                "WHERE c.area = 'uniform' AND coalesce(i.details->>:key, '') <> ''"
            ),
            {"key": key},
        )
        .all()
    )
    found: dict[object, dict[str, str]] = {}
    for category_id, raw in rows:
        value = raw.strip()
        if value:
            found.setdefault(category_id, {}).setdefault(value.casefold(), value)
    return {cid: sorted(values.values(), key=_natural_key) for cid, values in found.items()}


def _learn_values() -> None:
    """Fills the empty lists of each category with the values its items already have.

    Without this a category that never listed sizes or colours would refuse every new value
    after the upgrade. A category whose items have more than ``MAX_OPTIONS`` values of a field
    keeps that list empty and allows other values for the field instead.
    """
    bind = op.get_bind()
    lists = {
        cid: (size_options or [], value_options or {})
        for cid, size_options, value_options in bind.execute(
            sa.text("SELECT id, size_options, value_options FROM inventory_categories")
        ).all()
    }
    free: dict[object, list[str]] = {}
    for key in _LISTED:
        for category_id, values in _used_values(key).items():
            size_options, value_options = lists[category_id]
            current = size_options if key == "size" else value_options.get(key) or []
            if current:
                continue
            if len(values) > MAX_OPTIONS:
                free.setdefault(category_id, []).append(key)
            elif key == "size":
                lists[category_id] = (values, value_options)
            else:
                lists[category_id] = (size_options, {**value_options, key: values})
    for category_id, (size_options, value_options) in lists.items():
        bind.execute(
            sa.text(
                "UPDATE inventory_categories SET size_options = CAST(:sizes AS jsonb), "
                "value_options = CAST(:values AS jsonb), free_fields = CAST(:free AS jsonb) "
                "WHERE id = :id"
            ),
            {
                "id": category_id,
                "sizes": json.dumps(size_options),
                "values": json.dumps(value_options),
                "free": json.dumps(free.get(category_id, [])),
            },
        )


def upgrade() -> None:
    """Adds ``inventory_categories.free_fields`` (empty list) and ``value_options`` (empty object).

    Values already in use become the lists of a category without them (``_learn_values``).
    """
    op.add_column(
        "inventory_categories",
        sa.Column(
            "free_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "inventory_categories",
        sa.Column(
            "value_options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    _learn_values()


def downgrade() -> None:
    """Drops both columns; the switches and the lists of values are lost."""
    op.drop_column("inventory_categories", "value_options")
    op.drop_column("inventory_categories", "free_fields")
