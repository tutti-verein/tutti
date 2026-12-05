# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the lists of makers, models, locations and shops of a group (#490)

Manufacturer, model, location and shop of inventory items (and the shop of score sets) stop being
free text and are chosen from lists a group maintains. The lists live in ``value_lists``: one row
per group, kind (``manufacturer``, ``model``, ``location``, ``shop``) and scope (empty for the
whole group, the area key for the makers of an area, ``<area>/<maker in lower case>`` for the
models of a maker) with the ordered values as JSON. Existing items keep their values; the lists
start with what the items, counts and score sets of the group already hold, so nobody is locked
out after the upgrade. A list is capped at 200 values (the most used stay), the rest remains on
the items.

Revision ID: 0065
Revises: 0064
"""

import json
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0065"
down_revision: str | None = "0064"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Same limits as tutti.value_lists; the migration does not import app code
MAX_LENGTH = 200
MAX_VALUES = 200


def _ordered(counts: Counter[str]) -> list[str]:
    """Turns counted spellings into one list: each value once whatever the case, most used kept.

    :param counts: Spellings (whitespace collapsed) with how often they occur.
    :return: At most ``MAX_VALUES`` values: per case-insensitive value the commonest spelling,
        the most used values kept, sorted alphabetically.
    """
    by_key: dict[str, Counter[str]] = defaultdict(Counter)
    for spelling, number in counts.items():
        by_key[spelling.casefold()][spelling] = number
    ranked = sorted(by_key.items(), key=lambda pair: (-sum(pair[1].values()), pair[0]))[:MAX_VALUES]
    chosen = [(key, counter.most_common(1)[0][0]) for key, counter in ranked]
    return [spelling for _key, spelling in sorted(chosen)]


def _collect(rows: Iterable[tuple[object, ...]]) -> dict[tuple[object, ...], Counter[str]]:
    """Counts the spellings of values by their key (group, scope).

    :param rows: Tuples ``(*key, value)``; blank values and values over ``MAX_LENGTH`` are left out.
    :return: Spellings with their counts per key.
    """
    found: dict[tuple[object, ...], Counter[str]] = defaultdict(Counter)
    for *key, raw in rows:
        value = " ".join(str(raw or "").split())
        if value and len(value) <= MAX_LENGTH:
            found[tuple(key)][value] += 1
    return found


def _store(kind: str, lists: dict[tuple[object, ...], Counter[str]]) -> None:
    """Writes the lists of one kind.

    :param kind: Kind of the lists.
    :param lists: Counted spellings per ``(group_id, scope)``.
    """
    bind = op.get_bind()
    for (group_id, scope), counts in lists.items():
        values = _ordered(counts)
        if values:
            bind.execute(
                sa.text(
                    "INSERT INTO value_lists (id, group_id, kind, scope, values, updated_at) "
                    "VALUES (:id, :group, :kind, :scope, CAST(:values AS jsonb), now())"
                ),
                {
                    "id": uuid.uuid4(),
                    "group": group_id,
                    "kind": kind,
                    "scope": scope,
                    "values": json.dumps(values),
                },
            )


def _learn_values() -> None:
    """Fills the lists from the values the items, counts and score sets already have."""
    bind = op.get_bind()
    items = bind.execute(
        sa.text(
            "SELECT group_id, area, manufacturer, model, location, purchase_shop "
            "FROM inventory_items"
        )
    ).all()
    makers = _collect((group, area, maker) for group, area, maker, *_ in items)
    _store("manufacturer", makers)
    models = _collect(
        (group, f"{area}/{' '.join(maker.split()).casefold()}", model)
        for group, area, maker, model, *_ in items
        if maker and maker.strip()
    )
    _store("model", models)
    counts = bind.execute(
        sa.text("SELECT group_id, location FROM inventory_counts WHERE location IS NOT NULL")
    ).all()
    _store(
        "location",
        _collect(
            [(group, "", location) for group, _a, _m, _mo, location, _s in items]
            + [(group, "", location) for group, location in counts]
        ),
    )
    sets = bind.execute(
        sa.text("SELECT group_id, purchase_shop FROM score_sets WHERE purchase_shop IS NOT NULL")
    ).all()
    _store(
        "shop",
        _collect(
            [(group, "", shop) for group, _a, _m, _mo, _l, shop in items]
            + [(group, "", shop) for group, shop in sets]
        ),
    )


def upgrade() -> None:
    """Creates ``value_lists`` and fills it from the existing values (``_learn_values``)."""
    op.create_table(
        "value_lists",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("scope", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_value_lists_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_value_lists")),
        sa.UniqueConstraint("group_id", "kind", "scope", name=op.f("uq_value_lists_group_id")),
    )
    _learn_values()


def downgrade() -> None:
    """Drops ``value_lists``; the lists of all groups are lost, the items keep their values."""
    op.drop_table("value_lists")
