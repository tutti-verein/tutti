# SPDX-License-Identifier: AGPL-3.0-or-later
"""Short links of inventory items: the kind the module announces to the links of the core (#217).

Whoever scans the label on an instrument case or a box of tent gear lands on the item with its
condition, recipient and maintenance. A code belongs to the primary group of the item, so one
physical label serves everyone: partner groups do not get codes of their own for shared items,
and moving an item to another group takes its code along (``history.py``). A label shows the
inventory number large, then name, category and size, the group at the bottom.

Scanning in a stocktaking or when issuing takes a scanned address or a bare code as well as an
inventory number (``scanned_item``), so a hand scanner can read the QR code.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from tutti.i18n import N_, _
from tutti.links.kinds import LinkKind, LinkTarget
from tutti.links.service import LINK_PATH, normalise_code
from tutti.models import Group, InventoryItem, ObjectLink
from tutti.modules.inventar.access import READ
from tutti.modules.inventar.events import items_got_codes
from tutti.modules.inventar.loans import path_of
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import VisibleItem, items_by_id

# Kind of items in short links, the same key as in loans and history
ITEM_LINK_KIND = ITEM_LOAN_KIND


def resolve_items(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, LinkTarget]:
    """Finds the items of a group for their short links and labels, retired ones included.

    Only items of the group itself: a code is stored with the primary group, shared items of
    other groups are not found here.

    :param db: Database session.
    :param group_id: The group; items of other groups are left out.
    :param ids: Ids of the items.
    :return: Page, API path and label lines by id.
    """
    if not ids:
        return {}
    items = db.scalars(
        select(InventoryItem)
        .where(InventoryItem.group_id == group_id, InventoryItem.id.in_(list(ids)))
        .options(selectinload(InventoryItem.category))
    )
    return {item.id: item_target(item) for item in items}


def item_target(item: InventoryItem) -> LinkTarget:
    """Describes one item for its short link and its label.

    :param item: Item with its category loaded.
    :return: Page, API path and label lines (category, size).
    """
    size = str((item.details or {}).get("size") or "").strip()
    lines = (
        item.category.name if item.category is not None else "",
        _("Größe {size}").format(size=size) if size else "",
    )
    return LinkTarget(
        path=path_of(item),
        api_path=f"/inventory/items/{item.id}",
        label=item.name,
        number=item.number,
        lines=tuple(line for line in lines if line),
    )


def code_of_scan(text: str) -> str | None:
    """Reads a short link code from a scanned address or a typed code.

    :param text: What the scanner typed: ``https://…/l/ABCDE23456``, the code alone (case and
        dashes do not matter) or anything else.
    :return: The code in stored form, ``None`` when the text is none.
    """
    cleaned = text.strip()
    if LINK_PATH in cleaned:
        # The code is the path segment after /l/; a query or fragment does not belong to it
        tail = cleaned.rsplit(LINK_PATH, 1)[1]
        for separator in ("/", "?", "#"):
            tail = tail.split(separator, 1)[0]
        return normalise_code(tail)
    return normalise_code(cleaned)


def scanned_item(db: Session, group: Group, text: str) -> VisibleItem | None:
    """Finds the item a scanned short link leads to, as the group sees it.

    An address with ``/l/`` is always read as a short link. A bare code is read as one only when
    no item of the group has that text as inventory number, numbers come first.

    :param db: Database session.
    :param group: The group scanning.
    :param text: Scanned or typed text.
    :return: The item, own or shared with the group; ``None`` when the text is no short link of
        an item the group sees.
    """
    code = code_of_scan(text)
    if code is None:
        return None
    if LINK_PATH not in text:
        taken = db.scalar(
            select(InventoryItem.id).where(
                InventoryItem.group_id == group.id,
                func.lower(InventoryItem.number) == text.strip().lower(),
            )
        )
        if taken is not None:
            return None
    item_id = db.scalar(
        select(ObjectLink.object_id).where(
            ObjectLink.code == code, ObjectLink.kind == ITEM_LINK_KIND
        )
    )
    if item_id is None:
        return None
    return items_by_id(db, group, [item_id]).get(item_id)


LINK_KIND = LinkKind(
    key=ITEM_LINK_KIND,
    label=N_("Gegenstand"),
    permission=READ,
    resolve=resolve_items,
    # New codes renumber the items, short_code reaches the offline sync (#208)
    created=items_got_codes,
)
