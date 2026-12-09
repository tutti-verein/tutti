# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing inventory items: the kind the module announces to the loans of the core (#209).

The core does the issuing, extending and taking back (``tutti.loans``); this file only tells it
which items a group may issue and how they are named. Retired items never go out. A stock (an item
with a quantity other than 1, 40 ties, #483; 0 when every unit was written off) goes out in parts:
``item_stocks`` tells the core its units and locks the row while the core counts the free ones,
``write_off_units`` lowers the quantity by units written off as lost. An item has one open loan, a
stock several (``open_item_loans`` lists them all). A group may issue its own items and those
another group shares with it at the level "issue" or "write" (#227); the loan belongs to the issuing
group, the events go into the history of the primary group of the item, so its page shows every
loan. A new or changed loan gives the item the next change number for the offline sync. The parts of
a set (#211, ``sets.py``) are the companions of its main item: the forms of the core offer to issue
and take them back with it. The printed slip shows below each label what identifies the piece (#422,
``slip_details``): maker, model and serial number, for clothing parts the size; master data every
group that sees the item sees anyway (``items_api.item_out``), never purchase data. Each area of
``types.py`` has its own text of loan terms (#419, scope ``inventar.<area>``), kept by those who
write in the module; the slip prints the texts of the areas its items come from
(``terms_scope_of``). The issue of several items at once (#435) finds them with the search of the
item lists (``find_items``). Projects of the organisation reserve items for their days (#453): the
kind is ``reservable``, who may change items (``inventar.schreiben``) may issue despite a
reservation of the own group or cancel it, and ``unavailable_items`` tells the project page which
items are in repair or retired.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import N_, _, _l, lazy_pgettext
from tutti.loans.kinds import LoanKind, LoanObject, Stock, TermsScope
from tutti.models import Group, InventoryItem, Loan, MaintenanceStatus, ShareLevel
from tutti.modules.inventar.access import ISSUE, OWN, WRITE
from tutti.modules.inventar.events import mark_item_changed
from tutti.modules.inventar.german import german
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
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, has_field

# Levels of a grant that allow issuing a shared item
ISSUING_LEVELS = {ShareLevel.ISSUE, ShareLevel.WRITE}

# A write-off may empty a stock (0, decided 03.12.2026), never take more than it has
TOO_FEW_UNITS = N_("So viele Einheiten hat der Bestand nicht.")
RETIRED = N_("Der Gegenstand ist ausgesondert.")
NO_ISSUE_GRANT = N_("Die Freigabe erlaubt deiner Gruppe nicht, diesen Gegenstand auszugeben.")
# Joins the facts of the line below an item on the slip
DETAIL_SEPARATOR = " · "
# Word before the size when the category does not say what its sizes measure
SIZE_WORD = N_("Größe")
# Word before the cut of a clothing part (#493)
CUT_WORD = N_("Schnitt")
# Prefix of the scopes of loan terms, one per area (#419): inventar.instrument, inventar.clothing …
TERMS_PREFIX = "inventar."
# One scope of loan terms per area, in the order of the areas; those who write keep the texts
TERMS_SCOPES = tuple(
    TermsScope(
        f"{TERMS_PREFIX}{item_type.key}",
        # Plain German: the label is stored in the history when terms are confirmed
        german(item_type.label),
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


def details_of(item: InventoryItem, size: str | None, cut: str | None = None) -> str:
    """Puts together the facts that identify an item on the slip, empty ones left out.

    :param item: The item.
    :param size: Its size, ``None`` for none or in an area without sizes.
    :param cut: Its cut (#493), ``None`` for none or in an area without cuts.
    :return: ``Musterklang TH-300 · Seriennr. MK-48213``, for a clothing part ``Größe 50 ·
        Schnitt Herren``; empty
        when nothing is known.
    """
    names = (item.manufacturer, item.model)
    facts = [" ".join(text.strip() for text in names if text and text.strip())]
    if item.serial_number and item.serial_number.strip():
        facts.append(_("Seriennr. {number}").format(number=item.serial_number.strip()))
    if size is not None:
        facts.append(f"{_(SIZE_WORD)} {size.strip()}")
    if cut is not None and cut.strip():
        facts.append(f"{_(CUT_WORD)} {cut.strip()}")
    return DETAIL_SEPARATOR.join(fact for fact in facts if fact)


def cut_of(item: InventoryItem) -> str | None:
    """Returns the cut of an item (#493).

    :param item: The item.
    :return: Its cut, ``None`` without one.
    """
    value = (item.details or {}).get("cut")
    return value if isinstance(value, str) and value.strip() else None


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
            visible.item,
            size_of(visible.item) if has_sizes(visible.item.area) else None,
            cut_of(visible.item) if has_field(visible.item.area, "cut") else None,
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
    :return: Scope key (``inventar.clothing``) by id.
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
        return _(NO_ISSUE_GRANT)
    try:
        visible = item_for_group(db, group, item_id)
    except LookupError:
        return _(NO_ISSUE_GRANT)
    if visible.level is not None and visible.level not in ISSUING_LEVELS:
        return _(NO_ISSUE_GRANT)
    if visible.item.retired_on is not None:
        return _(RETIRED)
    return None


def item_stocks(db: Session, ids: Collection[uuid.UUID], lock: bool) -> dict[uuid.UUID, Stock]:
    """Tells the core which items are stocks, with their quantity and unit (#483).

    :param db: Database session.
    :param ids: Ids of items; the caller checked that the group sees them.
    :param lock: Whether to lock the rows, before the core counts the free units to issue.
    :return: Stock by id, only for items with a quantity other than 1 (0 is an emptied stock).
    """
    if not ids:
        return {}
    query = select(InventoryItem.id, InventoryItem.quantity, InventoryItem.unit).where(
        InventoryItem.id.in_(list(ids))
    )
    if lock:
        lock_owner_groups(db, ids)
        # Locks every row asked for, the stock and a single item alike: few rows, one statement,
        # in the order of the ids, so two handovers of the same items cannot wait on each other
        query = query.order_by(InventoryItem.id).with_for_update()
    return {
        item_id: Stock(quantity, unit)
        for item_id, quantity, unit in db.execute(query)
        # 0 is a stock whose units were all written off (#483): nothing free to issue
        if quantity != 1
    }


def lock_owner_groups(db: Session, ids: Collection[uuid.UUID]) -> None:
    """Locks the primary groups of items, before the items themselves are locked.

    The inventory locks the group first and the item second (sets, attachments, quantities), and
    the flush of any item change raises the group's ``change_seq`` afterwards. Taking the group
    rows first, in the order of their ids, keeps loans and write-offs in that same order, so they
    cannot deadlock with an upload or a change to a set of the same item (#483).

    :param db: Database session.
    :param ids: Ids of items; unknown ids lock nothing.
    """
    group_ids = select(InventoryItem.group_id).where(InventoryItem.id.in_(list(ids)))
    db.execute(select(Group.id).where(Group.id.in_(group_ids)).order_by(Group.id).with_for_update())


def write_off_units(db: Session, item_id: uuid.UUID, units: int) -> None:
    """Lowers the quantity of a stock by units written off as lost (#483).

    Changed through the session, so the history of the item shows the new quantity and the
    offline sync numbers it.

    :param db: Database session.
    :param item_id: Id of the item.
    :param units: Lost units.
    :raises ValueError: With a German message when the item is gone or has fewer units; the
        stock may reach 0 and stays in the list then.
    """
    lock_owner_groups(db, [item_id])
    item = db.scalar(select(InventoryItem).where(InventoryItem.id == item_id).with_for_update())
    if item is None:
        raise ValueError(_("Den Gegenstand gibt es nicht mehr."))
    if item.quantity - units < 0:
        raise ValueError(_(TOO_FEW_UNITS))
    item.quantity -= units


def may_write_off_units(db: Session, ctx: GroupContext, item_id: uuid.UUID) -> bool:
    """Tells whether the user may write units of a stock off, which lowers its quantity (#483).

    Lowering the stock changes the item, so it needs ``inventar.schreiben`` at the item: in the
    group itself, and for an item of another group a grant with the level ``write`` that is
    still in effect. Issuing alone (level ``issue``) only lets the partner take units back.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param item_id: Id of the item.
    :return: ``True`` when the group sees the item and the user may change it.
    """
    try:
        visible = item_for_group(db, ctx.group, item_id)
    except LookupError:
        return False
    return WRITE in allowed_permissions(visible, ctx.permissions)


def owner_of(db: Session, item_id: uuid.UUID) -> uuid.UUID | None:
    """Returns the primary group of an item, whose history gets the events of its loans.

    :param db: Database session.
    :param item_id: Id of the item.
    :return: The group id, ``None`` for an unknown item.
    """
    return db.scalar(select(InventoryItem.group_id).where(InventoryItem.id == item_id))


def open_item_loans(db: Session, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, list[Loan]]:
    """Returns the open loans of items, whichever group issued them, for badges and pages.

    The caller loaded the items through ``visible_items`` or ``item_for_group``, so every id is
    one the group sees; the primary group sees that a partner group issued its item. A single
    item has one open loan, a stock one per recipient and handover (#483).

    :param db: Database session.
    :param item_ids: Ids of the items.
    :return: Open loans by item id, the oldest first; items that are not issued are missing.
    """
    if not item_ids:
        return {}
    loans = db.scalars(
        select(Loan)
        .where(
            Loan.kind == ITEM_LOAN_KIND,
            Loan.object_id.in_(list(item_ids)),
            Loan.returned_on.is_(None),
        )
        .order_by(Loan.issued_on, Loan.created_at, Loan.id)
    )
    found: dict[uuid.UUID, list[Loan]] = {}
    for loan in loans:
        found.setdefault(loan.object_id, []).append(loan)
    return found


def issued_units(loans: Collection[Loan]) -> int:
    """Counts the units out over some open loans of one item.

    :param loans: Open loans from ``open_item_loans``.
    :return: The sum of their quantities.
    """
    return sum(loan.quantity for loan in loans)


def free_of(item: InventoryItem, loans: Collection[Loan]) -> int:
    """Counts the units of an item still free to issue (#483).

    :param item: The item.
    :param loans: Its open loans from ``open_item_loans``.
    :return: Quantity minus units out, never below 0.
    """
    return max(item.quantity - issued_units(loans), 0)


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


IN_REPAIR = N_("in Reparatur")
REPAIR_OPEN = N_("Reparatur offen")
RETIRED_HINT = N_("ausgesondert")


def unavailable_items(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Tells which items cannot be used now, for the hints on reservations (#453).

    :param db: Database session.
    :param group_id: The group looking; items it does not see are left out.
    :param ids: Ids of the items.
    :return: ``in Reparatur`` (running repair, wins), ``Reparatur offen`` (only reported) or
        ``ausgesondert`` by id, only for such items (#654).
    """
    # Imported here: maintenance builds on the service, like this file
    from tutti.modules.inventar.maintenance import repair_items

    group = db.get(Group, group_id)
    if group is None:
        return {}
    visible = items_by_id(db, group, ids)
    found = {item_id: _(RETIRED_HINT) for item_id, seen in visible.items() if seen.item.retired_on}
    for item_id, status in repair_items(db, list(visible)).items():
        found.setdefault(
            item_id, _(IN_REPAIR) if status is MaintenanceStatus.IN_PROGRESS else _(REPAIR_OPEN)
        )
    return found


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
    # Lazy texts: they turn into the language of the request wherever they are shown
    label=_l("Gegenstand"),
    plural=_l("Gegenstände"),
    # The group decides with "Meine Ausrüstung" whether members see their own items (#424)
    own_permission=OWN,
    permission=ISSUE,
    describe=describe_items,
    status_note=_l(
        "Ein ausgegebener Gegenstand ist in Listen markiert und lässt sich erst nach der Rückgabe"
        " aussondern. Von einem Bestand lassen sich einzelne Einheiten ausgeben."
    ),
    verb=_l("ausgeben"),
    done=_l("ausgegeben"),
    note_placeholder=_l("z. B. mit Koffer und Mundstück"),
    check=check_item,
    owner_of=owner_of,
    companions=set_parts,
    # The printed slip (#340) of an issue, not of a loan
    slip_title=_l("Ausgabeschein"),
    slip_details=slip_details,
    terms_scopes=TERMS_SCOPES,
    terms_scope_of=terms_scope_of,
    # Members confirm receipt and terms under "Meine Ausrüstung" (#421, mine.py)
    confirmable=True,
    search=find_items,
    # Stocks go out in parts, lost units are written off (#483)
    stocks=item_stocks,
    write_off=write_off_units,
    may_write_off=may_write_off_units,
    # Projects reserve items for their days (#453); who changes items may override or cancel
    reservable=True,
    override_permission=WRITE,
    unavailable=unavailable_items,
    # Whole phrases, so English can write "Issue item" (#580)
    issue_title=_l("Gegenstand ausgeben"),
    issue_title_plural=_l("Gegenstände ausgeben"),
    label_in_text=lazy_pgettext("in a sentence", "Gegenstand"),
    plural_in_text=lazy_pgettext("in a sentence", "Gegenstände"),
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
