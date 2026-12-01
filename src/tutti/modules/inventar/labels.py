# SPDX-License-Identifier: AGPL-3.0-or-later
"""Labels for inventory items (#217): which items, in which order, with which lines.

The same selection serves the page, the PDF and the API: chosen ids, or the filters of an item
list (area optional), narrowed to a range of inventory numbers if given. Only own items get a
label: the code of an item belongs to its primary group (``links.py``), a partner group prints
none for shared items. Labels come in the order of the inventory numbers, compared like a person
would ("IN-9" before "IN-10"). Codes are created here on the first print, the import creates
none (#204).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.labels.render import MAX_LABELS, Label
from tutti.links.service import link_url, links_for
from tutti.models import Group, InventoryItem
from tutti.modules.inventar.links import ITEM_LINK_KIND, item_target
from tutti.modules.inventar.sharing import ItemFilters, items_by_id, search_items
from tutti.modules.inventar.sizes import natural_key

# The filters of a list find every item of the selection at once, not one page; the range of
# numbers is checked afterwards, so a selection beyond this size would lose items at its end,
# far more than a club owns
ALL_AT_ONCE = 10_000


@dataclass(frozen=True)
class LabelSelection:
    """Which items get a label.

    :param ids: Chosen items; when given, area, filters and range are ignored.
    :param area: Key of the area whose list is filtered, ``None`` for all areas.
    :param filters: Filters of the item list; origin, sort and page do not matter.
    :param number_from: First inventory number of a range, inclusive; empty for no lower bound.
    :param number_to: Last inventory number of a range, inclusive; empty for no upper bound.
    """

    ids: tuple[uuid.UUID, ...] = ()
    area: str | None = None
    filters: ItemFilters = field(default_factory=ItemFilters)
    number_from: str = ""
    number_to: str = ""


def selected_items(db: Session, group: Group, selection: LabelSelection) -> list[InventoryItem]:
    """Finds the own items of a selection, in the order of their inventory numbers.

    :param db: Database session.
    :param group: The group printing; shared items of other groups are never selected.
    :param selection: Ids or area, filters and range.
    :return: At most ``MAX_LABELS + 1`` items, so the caller can tell that there were too many.
    """
    if selection.ids:
        seen = items_by_id(db, group, selection.ids)
        found = [visible.item for visible in seen.values() if not visible.shared]
    else:
        filters = replace(
            selection.filters, origin="own", sort="number", page=1, per_page=ALL_AT_ONCE
        )
        found = [visible.item for visible in search_items(db, group, selection.area, filters)[0]]
    # The range narrows filters only; chosen items are printed as chosen
    lower_text = "" if selection.ids else selection.number_from.strip()
    upper_text = "" if selection.ids else selection.number_to.strip()
    lower = natural_key(lower_text) if lower_text else None
    upper = natural_key(upper_text) if upper_text else None
    chosen = [
        item
        for item in found
        if (lower is None or natural_key(item.number) >= lower)
        and (upper is None or natural_key(item.number) <= upper)
    ]
    chosen.sort(key=lambda item: (natural_key(item.number), item.name.casefold()))
    return chosen[: MAX_LABELS + 1]


def item_labels(
    db: Session, settings: Settings, group: Group, items: Sequence[InventoryItem]
) -> list[Label]:
    """Fills one label per item; creates missing short links.

    :param db: Database session; new links are flushed, the caller commits.
    :param settings: Settings naming the public address for the QR codes.
    :param group: Group of the items, its name goes to the bottom of each label.
    :param items: Own items of the group.
    :return: Labels in the given order.
    """
    codes = links_for(db, group.id, ITEM_LINK_KIND, [item.id for item in items])
    labels = []
    for item in items:
        target = item_target(item)
        labels.append(
            Label(
                url=link_url(settings, codes[item.id]),
                title=target.label,
                number=target.number,
                lines=target.lines,
                footer=group.name,
            )
        )
    return labels
