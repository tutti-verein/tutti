# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sizes of uniform parts and the stock per part and size (#211).

The size of an item is its extra field ``size`` (``types.ItemField``, area "Uniformen"). A
category says what its sizes measure (``size_label``, e.g. "Konfektionsgröße" or "Kopfumfang")
and lists the sizes its items come in (``size_options``). The list orders sizes and is offered
while typing, it is no closed list: a size outside it is kept as entered, because clubs own
parts in sizes nobody planned for.

The overview counts the items in use the group sees (``visible_items``), its own and shared ones,
per category, name and size. Free is what is available to hand out: neither issued nor in
repair, and its own or shared with it at the level "issue" or "write". A stock (ten ties) counts
with its quantity: it is free in the store, although Tutti issues only single items.
Measurements of members are not stored: the Zeugwart picks the size when issuing (decision in
#211, personal data).
"""

import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from tutti.models import Group, InventoryCategory, InventoryItem
from tutti.modules.inventar.loans import ISSUING_LEVELS, open_item_loans
from tutti.modules.inventar.maintenance import repair_items
from tutti.modules.inventar.service import InventoryError
from tutti.modules.inventar.sharing import VisibleItem, visible_items
from tutti.modules.inventar.types import TYPES_BY_KEY

# Key of the size in ``InventoryItem.details``
SIZE_KEY = "size"
# Longest label of what a size measures
MAX_LABEL_LENGTH = 50
# Most sizes one category lists; more is a typing accident, not a uniform
MAX_OPTIONS = 60
# Separators between sizes in the text field of the category form
_SEPARATORS = re.compile(r"[,;\n]+")
# Runs of digits, compared as numbers so that "9" comes before "10"
_DIGITS = re.compile(r"(\d+)")


def _issuable(visible: VisibleItem) -> bool:
    """Tells whether the group looking may issue the item as far as the grant goes.

    :param visible: The item as the group sees it.
    :return: ``True`` for an own item or one shared at the level "issue" or "write".
    """
    return visible.level is None or visible.level in ISSUING_LEVELS


def has_sizes(area: str) -> bool:
    """Tells whether the items of an area carry a size.

    :param area: Key of the area.
    :return: ``True`` when the area has the extra field ``size``.
    """
    item_type = TYPES_BY_KEY.get(area)
    return item_type is not None and any(f.key == SIZE_KEY for f in item_type.fields)


def size_length(area: str) -> int:
    """Returns the longest size the area accepts, as its extra field says.

    :param area: Key of an area with sizes.
    :return: Maximum length of one size.
    """
    return next(f.max_length for f in TYPES_BY_KEY[area].fields if f.key == SIZE_KEY)


def size_areas() -> list[str]:
    """Lists the areas whose items carry a size, in the order of the areas.

    :return: Keys of the areas.
    """
    return [key for key in TYPES_BY_KEY if has_sizes(key)]


def parse_options(text: str) -> list[str]:
    """Splits the sizes typed into the category form, separated by commas, semicolons or lines.

    :param text: Text of the form field.
    :return: The sizes in their order, without empty ones; checked by ``check_options``.
    """
    return [part for part in (piece.strip() for piece in _SEPARATORS.split(text)) if part]


def check_label(value: str | None) -> str | None:
    """Checks what the sizes of a category measure.

    :param value: Entered label, e.g. "Konfektionsgröße".
    :return: The label without surrounding spaces, ``None`` when empty.
    :raises InventoryError: when it is too long.
    """
    value = (value or "").strip()
    if len(value) > MAX_LABEL_LENGTH:
        raise InventoryError(
            f"Die Bezeichnung der Größe darf höchstens {MAX_LABEL_LENGTH} Zeichen lang sein.",
            field="size_label",
        )
    return value or None


def check_options(area: str, values: Iterable[str]) -> list[str]:
    """Checks the sizes of a category: each at most as long as the size field, each once.

    :param area: Key of the area of the category.
    :param values: Sizes in the wanted order.
    :return: The sizes without surrounding spaces and without empty ones; a repeated size
        (whatever the case) keeps its first place.
    :raises InventoryError: for a size that is too long or too many sizes.
    """
    limit = size_length(area)
    found: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = raw.strip()
        if not value or value.lower() in seen:
            continue
        if len(value) > limit:
            raise InventoryError(
                f"Die Größe „{value[:30]}“ ist länger als {limit} Zeichen.", field="size_options"
            )
        seen.add(value.lower())
        found.append(value)
    if len(found) > MAX_OPTIONS:
        raise InventoryError(
            f"Eine Kategorie kann höchstens {MAX_OPTIONS} Größen haben.", field="size_options"
        )
    return found


def set_sizes(
    category: InventoryCategory, label: str | None, options: Iterable[str]
) -> InventoryCategory:
    """Sets what the sizes of a category measure and which sizes its items come in.

    Items keep their sizes, also those no longer listed.

    :param category: The category, loaded with ``category_in_group``.
    :param label: What the sizes measure, empty for none.
    :param options: Sizes in their order, empty for none.
    :return: The category; the caller flushes or commits.
    :raises InventoryError: for an area without sizes when something is given, a label that is
        too long, a size that is too long or too many sizes.
    """
    label = check_label(label)
    options = list(options)
    if not has_sizes(category.area):
        if label or any(o.strip() for o in options):
            raise InventoryError("In diesem Bereich haben Gegenstände keine Größe.", field="size")
        return category
    category.size_label = label
    category.size_options = check_options(category.area, options)
    return category


def size_of(item: InventoryItem) -> str | None:
    """Returns the size of an item.

    :param item: The item.
    :return: Its size, ``None`` without one.
    """
    value = (item.details or {}).get(SIZE_KEY)
    return value if isinstance(value, str) and value.strip() else None


def natural_key(value: str) -> tuple:
    """Sort key that compares the numbers inside a size as numbers ("S", "M", "48", "50", "102").

    :param value: A size.
    :return: Key for ``sorted``.
    """
    parts = _DIGITS.split(value.lower())
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in parts if part)


def size_order(options: Iterable[str]) -> Callable[[str | None], tuple]:
    """Builds the sort key for the sizes of one category: listed sizes first, in their order.

    Sizes the category does not list follow in natural order, items without size come last.

    :param options: Sizes of the category in their order.
    :return: Key for ``sorted`` over sizes.
    """
    rank = {value.lower(): index for index, value in enumerate(options)}

    def key(size: str | None) -> tuple:
        """Places one size.

        :param size: The size, ``None`` for none.
        :return: The key.
        """
        if size is None:
            return (2, 0, ())
        position = rank.get(size.lower())
        if position is not None:
            return (0, position, ())
        return (1, 0, natural_key(size))

    return key


@dataclass
class SizeRow:
    """Stock of one part (name) in one size.

    :param name: Name of the items, e.g. "Uniformjacke".
    :param size: The size, ``None`` for items without one.
    :param total: Pieces in use, a stock counts with its quantity.
    :param free: Pieces available: neither issued nor in repair, not shared with the group only
        for reading; a stock with its quantity.
    :param issued: Single items with an open loan, whichever group issued them.
    :param in_repair: Pieces with an open repair.
    """

    name: str
    size: str | None
    total: int = 0
    free: int = 0
    issued: int = 0
    in_repair: int = 0


@dataclass
class SizeGroup:
    """Stock of one category of an area, per part and size.

    :param category_id: The category, ``None`` for items without one.
    :param name: Name of the category, ``None`` for items without one.
    :param size_label: What its sizes measure, ``None`` when not said.
    :param shared: Whether the category belongs to another group (shared items).
    :param rows: Parts and sizes, by name and then in the order of the sizes.
    """

    category_id: uuid.UUID | None
    name: str | None
    size_label: str | None
    shared: bool
    rows: list[SizeRow] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Pieces in use in the category."""
        return sum(row.total for row in self.rows)

    @property
    def free(self) -> int:
        """Free pieces in the category."""
        return sum(row.free for row in self.rows)

    @property
    def parts(self) -> list[list[SizeRow]]:
        """Splits the rows into parts: rows of the same name, whatever the case and spaces.

        :return: Per part its rows in the order of the sizes; ``rows`` are sorted by name already.
        """
        found: list[list[SizeRow]] = []
        for row in self.rows:
            if found and part_key(found[-1][0].name) == part_key(row.name):
                found[-1].append(row)
            else:
                found.append([row])
        return found


def part_key(name: str) -> str:
    """Normalises the name of an item, so that spellings differing in case and spaces are one part.

    :param name: Name of an item.
    :return: The name in lower case with single spaces.
    """
    return " ".join(name.lower().split())


def size_overview(db: Session, group: Group, area: str) -> list[SizeGroup]:
    """Counts the items in use the group sees per category, part and size.

    :param db: Database session.
    :param group: The group looking.
    :param area: Key of an area with sizes.
    :return: One entry per category with items, by name, items without category last.
    """
    seen = visible_items(db, group, area)
    ids = [visible.item.id for visible in seen]
    loans = open_item_loans(db, ids)
    repairs = repair_items(db, ids)
    groups: dict[uuid.UUID | None, SizeGroup] = {}
    rows: dict[tuple[uuid.UUID | None, str, str | None], SizeRow] = {}
    options: dict[uuid.UUID | None, list[str]] = defaultdict(list)
    for visible in seen:
        item = visible.item
        category = item.category
        key = category.id if category is not None else None
        if key not in groups:
            groups[key] = SizeGroup(
                category_id=key,
                name=category.name if category is not None else None,
                size_label=category.size_label if category is not None else None,
                shared=category is not None and category.group_id != group.id,
            )
            options[key] = list(category.size_options or []) if category is not None else []
        size = size_of(item)
        # Equal names whatever the case and spaces are one part; the first spelling is shown
        row_key = (key, part_key(item.name), size.lower() if size else None)
        row = rows.get(row_key)
        if row is None:
            row = rows[row_key] = SizeRow(name=item.name, size=size)
            groups[key].rows.append(row)
        row.total += item.quantity
        if item.id in loans:
            row.issued += item.quantity
        elif item.id in repairs:
            row.in_repair += item.quantity
        elif _issuable(visible):
            row.free += item.quantity
    for key, size_group in groups.items():
        order = size_order(options[key])
        size_group.rows.sort(key=lambda row: (part_key(row.name), order(row.size)))
    return sorted(
        groups.values(),
        key=lambda g: (g.name is None, (g.name or "").lower(), g.shared),
    )


def free_parts(
    db: Session,
    group: Group,
    shared: bool | None = False,
    *,
    items: Iterable[VisibleItem] | None = None,
) -> int:
    """Counts the free pieces among the items with sizes, for statistics and start page.

    :param db: Database session.
    :param group: The group.
    :param shared: ``False`` for its own items (statistics), ``None`` for all it sees.
    :param items: Everything the group sees (``visible_items`` with retired ones or without),
        when the caller has loaded it already; ``None`` loads the items with sizes here.
    :return: Pieces in use in areas with sizes that are available: neither issued nor in repair,
        not shared with the group only for reading; a stock with its quantity.
    """
    areas = set(size_areas())
    if items is None:
        seen = [
            visible for area in areas for visible in visible_items(db, group, area, shared=shared)
        ]
    else:
        seen = [
            visible
            for visible in items
            if visible.item.area in areas
            and visible.item.retired_on is None
            and (shared is None or visible.shared is shared)
        ]
    ids = [visible.item.id for visible in seen]
    loans = open_item_loans(db, ids)
    repairs = repair_items(db, ids)
    return sum(
        visible.item.quantity
        for visible in seen
        if visible.item.id not in loans and visible.item.id not in repairs and _issuable(visible)
    )
