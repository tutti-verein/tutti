# SPDX-License-Identifier: AGPL-3.0-or-later
"""Items issued to the member asking ("Meine Ausrüstung", #210), and nothing else.

A member with ``inventar.eigene`` sees the open loans of the group whose recipient is their own
membership, with the fields a member may see of an item: number, name, area, category, maker,
model, serial number and the extra fields of its area. Purchase data, replacement value, notes
and location stay with those who look after the inventory, and so does every other item.

The items come through the loans, not through ``sharing.visible_items``: what decides here is
the loan of this group to this member, also for an item another group shared at the level
"issue". Such an item stays listed after its owner withdraws the grant, on purpose: it is still
with the member until the group takes it back. Issuing and taking back stay with
``tutti.loans``; what a member does here is to confirm receipt and loan terms of new items (#421,
``confirm_items``) and to report damage or loss (#425, ``damage.py``). Each item carries the
terms of its area that apply now, so the page and the app show them before the click, and the
member's own reports of it with their status.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, selectinload

from tutti.access import GroupContext
from tutti.clock import today
from tutti.home_blocks.kinds import LIMIT, BlockContent, HomeBlock, HomeEntry
from tutti.i18n import _, _l
from tutti.loans.service import confirm_loan
from tutti.loans.terms import terms_by_object, terms_digest
from tutti.models import InventoryItem, Loan
from tutti.models.loan import RecipientKind
from tutti.modules import OverviewTile
from tutti.modules.inventar.access import OWN
from tutti.modules.inventar.damage import MyReport, reports_by_item
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.types import TYPES_BY_KEY

# Path of the page below ``/g/{slug}``
MINE_PATH = "/inventory/mine"
# Most items confirmed in one step; more than a member ever has
MAX_CONFIRM = 200


@dataclass(frozen=True)
class MyItem:
    """One item issued to the member, with the loan that issued it.

    Units of a stock that went to the member in several handovers (#483) are one entry: ``loan``
    is the one due first, ``others`` holds the rest.

    :param item: The item.
    :param loan: The open loan to the member, the first due of several.
    :param terms: Label and text of the loan terms of its area that apply now, ``None`` without.
    :param reports: Damage and loss the member reported about it (#425), the newest first.
    :param others: Further open loans of the same stock to the member.
    """

    item: InventoryItem
    loan: Loan
    terms: tuple[str, str] | None = None
    reports: tuple[MyReport, ...] = ()
    others: tuple[Loan, ...] = ()

    @property
    def loans(self) -> tuple[Loan, ...]:
        """Lists every open loan of the item to the member.

        :return: ``loan`` first, then ``others``.
        """
        return (self.loan, *self.others)

    @property
    def quantity(self) -> int:
        """Counts the units the member has of the item (#483).

        :return: The sum over the open loans, 1 for a single item.
        """
        return sum(loan.quantity for loan in self.loans)

    @property
    def open_report(self) -> MyReport | None:
        """Finds the newest report that is not dealt with yet.

        :return: The report while it is open or in progress, otherwise ``None``.
        """
        return next((entry for entry in self.reports if entry.is_open), None)

    @property
    def confirmed(self) -> bool:
        """Tells whether the member confirmed receipt and loan terms (#421).

        :return: ``True`` once every open loan of the item is confirmed.
        """
        return all(loan.confirmed_at is not None for loan in self.loans)

    @property
    def terms_digest(self) -> str:
        """Fingerprints the terms that apply now, sent back with the confirmation.

        :return: ``terms_digest`` of the current text, the one of an empty text without terms.
        """
        return terms_digest(self.terms[1] if self.terms else None)

    @property
    def area_label(self) -> str:
        """Names the area of the item.

        :return: German name of the area, the key when it is unknown.
        """
        area = TYPES_BY_KEY.get(self.item.area)
        return str(area.label) if area is not None else self.item.area

    @property
    def details(self) -> list[tuple[str, str]]:
        """Lists the filled extra fields of the item's area with their labels.

        :return: Pairs of German label and value, in the order of the area.
        """
        area = TYPES_BY_KEY.get(self.item.area)
        fields = area.fields if area is not None else ()
        values: dict[str, Any] = self.item.details or {}
        return [
            (str(field.label), str(values[field.key])) for field in fields if values.get(field.key)
        ]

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
    ).all()
    ids = list(dict.fromkeys(item.id for _loan, item in rows))
    terms = terms_by_object(db, ctx.group, LOAN_KIND, ids)
    reports = reports_by_item(db, ctx.membership.id, ids)
    # Several loans of one stock to the member are one entry, the loan due first leads (#483)
    by_item: dict[uuid.UUID, tuple[InventoryItem, list[Loan]]] = {}
    for loan, item in rows:
        by_item.setdefault(item.id, (item, []))[1].append(loan)
    entries = []
    for item, loans in by_item.values():
        loans.sort(key=lambda loan: (loan.due_on or date.max, loan.issued_on, loan.created_at))
        entries.append(
            MyItem(
                item,
                loans[0],
                terms.get(item.id),
                tuple(reports.get(item.id, ())),
                tuple(loans[1:]),
            )
        )
    return sorted(entries, key=_sort_key)


def unconfirmed_terms(entries: Sequence[MyItem]) -> list[tuple[str, str]]:
    """Collects the loan terms the unconfirmed items carry, each scope once, for the page.

    :param entries: Items issued to the member.
    :return: Label and text per scope, in the order of first appearance.
    """
    found: dict[str, str] = {}
    for entry in entries:
        if not entry.confirmed and entry.terms is not None:
            found.setdefault(*entry.terms)
    return list(found.items())


def confirm_items(
    db: Session, ctx: GroupContext, choices: Sequence[tuple[uuid.UUID, str]]
) -> list[MyItem]:
    """Confirms receipt and loan terms of items issued to the member asking (#421).

    Either every item is confirmed or none: on an error the caller rolls back. Items confirmed
    before stay as they are.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the member.
    :param choices: Item id and the ``terms_digest`` of the terms shown for it.
    :return: The items as they are now, in the order given.
    :raises LookupError: For an item not issued to the member by this group (also for an app
        admin without membership), so it answers like an unknown one.
    :raises TermsChangedError: When the terms of an item changed after they were shown.
    """
    entries = {entry.item.id: entry for entry in my_items(db, ctx)}
    confirmed = []
    for item_id, digest in choices:
        entry = entries.get(item_id)
        if entry is None:
            raise LookupError(item_id)
        # The terms come from my_items, loaded once for all items of the request; every loan
        # of a stock the member got in several handovers is confirmed with it (#483)
        for loan in entry.loans:
            confirm_loan(db, ctx, LOAN_KIND, loan, digest=digest, terms=entry.terms)
        confirmed.append(entry)
    return confirmed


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


def _receipt_entries(db: Session, ctx: GroupContext) -> BlockContent:
    """Lists the items whose receipt the member has not confirmed yet, for the start page (#1365).

    :param db: Database session.
    :param ctx: Group context of a member.
    :return: The items, the latest handover first, and their number.
    """
    waiting = sorted(
        (entry for entry in my_items(db, ctx) if not entry.confirmed),
        key=lambda entry: max(loan.issued_on for loan in entry.loans),
        reverse=True,
    )
    return [
        HomeEntry(
            label=(
                f"{entry.quantity} × {entry.item.name}" if entry.quantity > 1 else entry.item.name
            ),
            path=MINE_PATH,
            module="inventar",
            id=entry.item.id,
            detail=entry.area_label,
            on=max(loan.issued_on for loan in entry.loans),
            on_label=_("ausgegeben am"),
        )
        for entry in waiting[:LIMIT]
    ], len(waiting)


HOME_BLOCKS = (
    HomeBlock(
        key="receipts",
        label=_l("Empfang bestätigen"),
        icon="box-seam",
        position=50,
        more_path=MINE_PATH,
        build=_receipt_entries,
        permission=OWN,
    ),
)


def personal_tiles(db: Session, ctx: GroupContext) -> list[OverviewTile]:
    """Offers the tile "Meine Ausrüstung" on the overview while something is issued to the member.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tile with the number of items, empty without the permission or without items.
    """
    if not ctx.can(OWN) or not ctx.is_member:
        return []
    # Only counted: the start page is opened often, also by those who look after the inventory;
    # items, not loans, so a stock the member got twice counts once (#483)
    count = db.scalar(
        select(func.count(func.distinct(Loan.object_id))).where(*_open_loans_to_member(ctx))
    )
    if not count:
        return []
    return [
        OverviewTile(
            _("Meine Ausrüstung ({count})").format(count=count),
            MINE_PATH,
            permission=OWN,
            icon="person-badge",
            description=_("Was dir die Gruppe ausgegeben hat."),
            key="inventory-mine",
        )
    ]
