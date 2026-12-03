# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing inventory items: the kind the module announces to the loans of the core (#209).

The core does the issuing, extending and taking back (``tutti.loans``); this file only tells it
which items a group may issue and how they are named. Only single items are issued (quantity 1),
retired ones never. A group may issue its own items and those another group shares with it at the
level "issue" or "write" (#227); the loan belongs to the issuing group, the events go into the
history of the primary group of the item, so its page shows every loan. A new or changed loan gives
the item the next change number for the offline sync. The parts of a set (#211, ``sets.py``) are
the companions of its main item: the forms of the core offer to issue and take them back with it.
The printed slip shows below each label what identifies the piece (#422, ``slip_details``): maker,
model and serial number, for uniform parts the size; master data every group that sees the item
sees anyway (``items_api.item_out``), never purchase data. Each area of ``types.py`` has its own
text of loan terms (#419, scope ``inventar.<area>``), kept by those who write in the module; the
slip prints the texts of the areas its items come from (``terms_scope_of``). The issue
of several items at once (#435) finds them with the search of the item lists (``find_items``).
"""

import uuid
from collections.abc import Collection

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.loans.kinds import LoanKind, LoanObject, TermsScope
from tutti.models import Group, InventoryItem, Loan, ShareLevel
from tutti.modules.inventar.access import ISSUE, OWN, WRITE
from tutti.modules.inventar.events import mark_item_changed
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sets import parts_of
from tutti.modules.inventar.sharing import (
    ItemFilters,
    VisibleItem,
    allowed_permissions,
    item_for_group,
    items_by_id,
    search_items,
)
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY

# Levels of a grant that allow issuing a shared item
ISSUING_LEVELS = {ShareLevel.ISSUE, ShareLevel.WRITE}

NOT_SINGLE = "Nur Einzelstücke lassen sich ausgeben, dieser Eintrag hat eine Menge."
RETIRED = "Der Gegenstand ist ausgesondert."
NO_ISSUE_GRANT = "Die Freigabe erlaubt deiner Gruppe nicht, diesen Gegenstand auszugeben."
# Joins the facts of the line below an item on the slip
DETAIL_SEPARATOR = " · "
# Word before the size when the category does not say what its sizes measure
SIZE_WORD = "Größe"
# Prefix of the scopes of loan terms, one per area (#419): inventar.instrument, inventar.uniform …
TERMS_PREFIX = "inventar."
# One scope of loan terms per area, in the order of the areas; those who write keep the texts
TERMS_SCOPES = tuple(
    TermsScope(
        f"{TERMS_PREFIX}{item_type.key}",
        item_type.label,
        WRITE,
        former_keys=tuple(f"{TERMS_PREFIX}{key}" for key in item_type.former_keys),
    )
    for item_type in ITEM_TYPES
)


def label_of(item: InventoryItem) -> str:
    """Names an item in lists of loans.

    :param item: The item.
    :return: Inventory number and name (``IN-0012 Tenorhorn``).
    """
    return " ".join(part for part in (item.number, item.name) if part)


def path_of(item: InventoryItem) -> str:
    """Builds the path of the page of an item below ``/g/{slug}``.

    :param item: The item.
    :return: ``/inventory/{type_path}/{item_id}``.
    """
    return f"/inventory/{TYPES_BY_KEY[item.area].path}/{item.id}"


def describe_items(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, LoanObject]:
    """Names the items a group sees, own and shared, for the lists of loans.

    :param db: Database session.
    :param group_id: The group looking; items it does not see are left out.
    :param ids: Ids of the items.
    :return: Label and path by id.
    """
    group = db.get(Group, group_id)
    if group is None:
        return {}
    return {
        item_id: LoanObject(label=label_of(visible.item), path=path_of(visible.item))
        for item_id, visible in items_by_id(db, group, ids).items()
    }


def details_of(item: InventoryItem, size: str | None) -> str:
    """Puts together the facts that identify an item on the slip, empty ones left out.

    :param item: The item.
    :param size: Its size, ``None`` for none or in an area without sizes.
    :return: ``Musterklang TH-300 · Seriennr. MK-48213``, for a uniform part ``Größe 50`` (or
        what the sizes of its category measure, ``Kopfumfang 58``); empty when nothing is known.
    """
    names = (item.manufacturer, item.model)
    facts = [" ".join(text.strip() for text in names if text and text.strip())]
    if item.serial_number and item.serial_number.strip():
        facts.append(f"Seriennr. {item.serial_number.strip()}")
    if size is not None:
        label = item.category.size_label if item.category is not None else None
        facts.append(f"{label or SIZE_WORD} {size.strip()}")
    return DETAIL_SEPARATOR.join(fact for fact in facts if fact)


def slip_details(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Gives the line below each item on the slip, for the items the group sees.

    :param db: Database session.
    :param group_id: The lending group; items it does not see are left out.
    :param ids: Ids of the items on the slip, parts of a set included.
    :return: Text by id, only for items with at least one fact.
    """
    # Imported here: sizes imports this module for the issuing levels and open loans
    from tutti.modules.inventar.sizes import has_sizes, size_of

    group = db.get(Group, group_id)
    if group is None:
        return {}
    found = {
        item_id: details_of(
            visible.item, size_of(visible.item) if has_sizes(visible.item.area) else None
        )
        for item_id, visible in items_by_id(db, group, ids).items()
    }
    return {item_id: text for item_id, text in found.items() if text}


def terms_scope_of(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Tells the scope of loan terms of each item on a slip: the one of its area.

    :param db: Database session.
    :param group_id: The lending group; items it does not see are left out.
    :param ids: Ids of the items on the slip, parts of a set included.
    :return: Scope key (``inventar.uniform``) by id.
    """
    group = db.get(Group, group_id)
    if group is None:
        return {}
    return {
        item_id: f"{TERMS_PREFIX}{visible.item.area}"
        for item_id, visible in items_by_id(db, group, ids).items()
    }


def check_item(db: Session, group_id: uuid.UUID, item_id: uuid.UUID) -> str | None:
    """Tells why a group cannot issue an item right now.

    :param db: Database session.
    :param group_id: The issuing group.
    :param item_id: Id of the item.
    :return: A German message, ``None`` when it may be issued.
    """
    group = db.get(Group, group_id)
    if group is None:
        return NO_ISSUE_GRANT
    try:
        visible = item_for_group(db, group, item_id)
    except LookupError:
        return NO_ISSUE_GRANT
    if visible.level is not None and visible.level not in ISSUING_LEVELS:
        return NO_ISSUE_GRANT
    if visible.item.retired_on is not None:
        return RETIRED
    if visible.item.quantity != 1:
        return NOT_SINGLE
    return None


def owner_of(db: Session, item_id: uuid.UUID) -> uuid.UUID | None:
    """Returns the primary group of an item, whose history gets the events of its loans.

    :param db: Database session.
    :param item_id: Id of the item.
    :return: The group id, ``None`` for an unknown item.
    """
    return db.scalar(select(InventoryItem.group_id).where(InventoryItem.id == item_id))


def open_item_loans(db: Session, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Loan]:
    """Returns the open loans of items, whichever group issued them, for badges and pages.

    The caller loaded the items through ``visible_items`` or ``item_for_group``, so every id is
    one the group sees; the primary group sees that a partner group issued its item.

    :param db: Database session.
    :param item_ids: Ids of the items.
    :return: Open loan by item id; items that are not issued are missing.
    """
    if not item_ids:
        return {}
    loans = db.scalars(
        select(Loan).where(
            Loan.kind == ITEM_LOAN_KIND,
            Loan.object_id.in_(list(item_ids)),
            Loan.returned_on.is_(None),
        )
    )
    return {loan.object_id: loan for loan in loans}


def set_parts(db: Session, group_id: uuid.UUID, item_id: uuid.UUID) -> dict[uuid.UUID, LoanObject]:
    """Names the parts of a set that the lending group sees, the companions of its main item.

    :param db: Database session.
    :param group_id: The lending group; parts it does not see are left out, retired ones too.
    :param item_id: Id of the main item.
    :return: Label and path by id, by inventory number; empty for an item without parts.
    """
    group = db.get(Group, group_id)
    item = db.get(InventoryItem, item_id)
    if group is None or item is None:
        return {}
    parts = [part for part in parts_of(db, item) if part.retired_on is None]
    visible = items_by_id(db, group, [part.id for part in parts])
    return {
        part.id: LoanObject(label=label_of(part), path=path_of(part))
        for part in parts
        if part.id in visible
    }


def find_items(
    db: Session, group_id: uuid.UUID, text: str, limit: int
) -> dict[uuid.UUID, LoanObject]:
    """Finds items the group sees by number, name, serial number or maker, to add them to an issue.

    Used by the issue of several items at once (#435), the same search as the item lists; items
    in use only, retired ones never go out. Shared items only with a grant that lets the group
    issue them, so the page names nothing the lists would not show to someone who issues.

    :param db: Database session.
    :param group_id: The issuing group; items it does not see are never found.
    :param text: Typed text.
    :param limit: Most results.
    :return: Label and path by id, by inventory number.
    """
    group = db.get(Group, group_id)
    if group is None:
        return {}
    found, _total = search_items(db, group, None, ItemFilters(query=text, per_page=limit))
    return {
        visible.item.id: LoanObject(label=label_of(visible.item), path=path_of(visible.item))
        for visible in found
        if visible.level is None or visible.level in ISSUING_LEVELS
    }


def may_issue(db: Session, ctx: GroupContext, visible: VisibleItem) -> bool:
    """Tells whether the user may issue an item now: permission, level of a grant and state.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :return: ``True`` when the button to issue makes sense.
    """
    if ISSUE not in allowed_permissions(visible, ctx.permissions):
        return False
    return check_item(db, ctx.group.id, visible.item.id) is None


LOAN_KIND = LoanKind(
    key=ITEM_LOAN_KIND,
    label="Gegenstand",
    plural="Gegenstände",
    # The group decides with "Meine Ausrüstung" whether members see their own items (#424)
    own_permission=OWN,
    permission=ISSUE,
    describe=describe_items,
    status_note=(
        "Ein ausgegebener Gegenstand ist in Listen markiert und lässt sich erst nach der Rückgabe"
        " aussondern."
    ),
    verb="ausgeben",
    done="ausgegeben",
    note_placeholder="z. B. mit Koffer und Mundstück",
    check=check_item,
    owner_of=owner_of,
    companions=set_parts,
    # The printed slip (#340) of an issue, not of a loan
    slip_title="Ausgabeschein",
    slip_details=slip_details,
    terms_scopes=TERMS_SCOPES,
    terms_scope_of=terms_scope_of,
    # Members confirm receipt and terms under "Meine Ausrüstung" (#421, mine.py)
    confirmable=True,
    search=find_items,
)


@event.listens_for(Loan, "after_insert")
@event.listens_for(Loan, "after_update")
def loan_changes_item(mapper, connection, target: Loan) -> None:  # noqa: ANN001
    """Numbers the item of a new or changed loan for the offline sync.

    :param mapper: Mapper of ``Loan``.
    :param connection: Connection of the flush.
    :param target: The loan.
    """
    if target.kind == ITEM_LOAN_KIND:
        mark_item_changed(connection, target.object_id)
