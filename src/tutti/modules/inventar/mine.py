# SPDX-License-Identifier: AGPL-3.0-or-later
"""Items issued to the member asking ("Meine Ausrüstung", #210), and nothing else.

A member with ``inventar.eigene`` sees the open loans of the group whose recipient is their own
membership, with the fields a member may see of an item: number, name, area, category, maker,
model, serial number and the extra fields of its area. Purchase data, replacement value, notes
and location stay with those who look after the inventory, and so does every other item.

The items come through the loans, not through ``sharing.visible_items``: what decides here is
the loan of this group to this member, also for an item another group shared at the level
"issue". Such an item stays listed after its owner withdraws the grant, on purpose: it is still
with the member until the group takes it back. Members change nothing here, issuing and taking
back stay with ``tutti.loans``.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, selectinload

from tutti.access import GroupContext
from tutti.clock import today
from tutti.models import InventoryItem, Loan
from tutti.models.loan import RecipientKind
from tutti.modules import OverviewTile
from tutti.modules.inventar.access import OWN
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.types import TYPES_BY_KEY

# Path of the page below ``/g/{slug}``
MINE_PATH = "/inventory/mine"


@dataclass(frozen=True)
class MyItem:
    """One item issued to the member, with the loan that issued it.

    :param item: The item.
    :param loan: The open loan to the member.
    """

    item: InventoryItem
    loan: Loan

    @property
    def area_label(self) -> str:
        """Names the area of the item.

        :return: German name of the area, the key when it is unknown.
        """
        area = TYPES_BY_KEY.get(self.item.area)
        return area.label if area is not None else self.item.area

    @property
    def details(self) -> list[tuple[str, str]]:
        """Lists the filled extra fields of the item's area with their labels.

        :return: Pairs of German label and value, in the order of the area.
        """
        area = TYPES_BY_KEY.get(self.item.area)
        fields = area.fields if area is not None else ()
        values: dict[str, Any] = self.item.details or {}
        return [(field.label, str(values[field.key])) for field in fields if values.get(field.key)]

    @property
    def overdue(self) -> bool:
        """Tells whether the planned return day has passed.

        :return: ``True`` when a return day is set and lies before today.
        """
        return self.loan.due_on is not None and self.loan.due_on < today()


def _sort_key(entry: MyItem) -> tuple[date, str]:
    """Orders the items: the next return first, items without a return day last, then by name.

    :param entry: An issued item.
    :return: Sort key.
    """
    return (entry.loan.due_on or date.max, entry.item.name.casefold())


def _open_loans_to_member(ctx: GroupContext) -> tuple[ColumnElement[bool], ...]:
    """Builds the conditions for the open item loans of this group to the member asking.

    :param ctx: Group context of a member.
    :return: Conditions on ``Loan``.
    """
    return (
        Loan.group_id == ctx.group.id,
        Loan.kind == ITEM_LOAN_KIND,
        Loan.returned_on.is_(None),
        Loan.recipient_kind == RecipientKind.MEMBER,
        Loan.recipient_membership_id == ctx.membership.id,
    )


def my_items(db: Session, ctx: GroupContext) -> list[MyItem]:
    """Lists the items this group issued to the member asking and has not taken back.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Issued items, the next return first; empty for an app admin without membership.
    """
    if not ctx.is_member:
        return []
    rows = db.execute(
        select(Loan, InventoryItem)
        .join(InventoryItem, InventoryItem.id == Loan.object_id)
        .where(*_open_loans_to_member(ctx))
        .options(selectinload(InventoryItem.category))
    )
    return sorted((MyItem(item, loan) for loan, item in rows), key=_sort_key)


def my_item(db: Session, ctx: GroupContext, item_id: uuid.UUID) -> MyItem:
    """Loads one item issued to the member asking.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param item_id: Id of the item.
    :return: The item with its loan.
    :raises LookupError: When the item is not issued to the member by this group, so others'
        items and items already returned answer like unknown ones.
    """
    for entry in my_items(db, ctx):
        if entry.item.id == item_id:
            return entry
    raise LookupError(item_id)


def personal_tiles(db: Session, ctx: GroupContext) -> list[OverviewTile]:
    """Offers the tile "Meine Ausrüstung" on the overview while something is issued to the member.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tile with the number of items, empty without the permission or without items.
    """
    if not ctx.can(OWN) or not ctx.is_member:
        return []
    # Only counted: the start page is opened often, also by those who look after the inventory
    count = db.scalar(select(func.count()).select_from(Loan).where(*_open_loans_to_member(ctx)))
    if not count:
        return []
    return [OverviewTile(f"Meine Ausrüstung ({count})", MINE_PATH, permission=OWN)]
