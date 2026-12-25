# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stocktaking ("Inventur") of the own items of a group (#241).

A count covers one area and/or one location, or the whole inventory. Starting it copies the items in
use of the primary group into entries, their quantity becomes the target ("Soll-Bestand"); of a
stock only what should be in the store, its quantity minus the units out (#483, ``issued_out`` shows
those with their recipients beside the entry). Shared items of other groups are never counted here,
their primary group counts them. While the count is open its entries are checked off: single items
are found or missing, stocks get the counted quantity ("Ist-Bestand"), each with a condition and a
remark. Scanning or typing an inventory number checks the entry off, an own item that was not on the
list is added with target 0 and marked as such (``listed``). Finishing closes the list and writes to
every checked item that was found: "zuletzt geprüft" moves forward to the day of finishing, a
condition seen replaces the stored one, and on request the stock changes by what was found too many
or too few when it was counted.
Every checked item gets the event ``counted`` in its history. Missing items can be retired
afterwards, one by one or all at once.

Web pages and API write only through the functions here, with ``inventar.schreiben``.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    ColumnElement,
    and_,
    case,
    func,
    literal,
    not_,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.orm import Session, joinedload

from tutti.clock import to_local, today
from tutti.db import lock_row
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _, _l
from tutti.loans.service import issued_quantities
from tutti.models import (
    Group,
    InventoryCount,
    InventoryCountEntry,
    InventoryItem,
    ItemCondition,
    Loan,
)
from tutti.models.base import utc_now
from tutti.modules.inventar.events import numbered_together
from tutti.modules.inventar.links import scanned_item
from tutti.modules.inventar.loans import item_stocks
from tutti.modules.inventar.maintenance import checks_enabled
from tutti.modules.inventar.retire_reason import missing_reason
from tutti.modules.inventar.service import (
    ITEM_LOAN_KIND,
    MAX_NOTE_LENGTH,
    MAX_QUANTITY,
    InventoryConflict,
    InventoryError,
    retire_items,
)
from tutti.modules.inventar.sharing import visible_items
from tutti.modules.inventar.types import TYPES_BY_KEY

# Longest location, the same as the column of the items
MAX_LOCATION_LENGTH = 200
# Most missing entries an app names to retire; "all" needs no list (#1233)
MAX_ENTRY_IDS = 10_000
# Answers of ``scan``
SCAN_FOUND = "found"
SCAN_ADDED = "added"
SCAN_ALREADY = "already"
SCAN_QUANTITY = "quantity"
# Entries on one page of the checklist
ENTRIES_PER_PAGE = 50
# Filters of the entry list: everything, not yet checked, found, missing, different from target
ENTRY_FILTERS = {
    "all": _l("Alle"),
    "open": _l("Offen"),
    "found": _l("Gefunden"),
    "missing": _l("Fehlt"),
    "deviation": _l("Abweichung"),
}


@dataclass(frozen=True)
class EntryValues:
    """Result of checking one entry, as entered.

    Quick buttons only send the quantity: with ``keep_condition`` and ``keep_note`` the condition
    and remark entered before stay as they are.

    :param counted_quantity: Quantity found, 0 for missing, ``None`` to undo the check.
    :param condition: Condition seen, ``None`` for none; only for something found.
    :param note: Remark or measure.
    :param keep_condition: Whether the stored condition stays instead of ``condition``.
    :param keep_note: Whether the stored remark stays instead of ``note``.
    :param recounted: Whether somebody counted; ``False`` when the quantity only comes along with a
        condition or remark, and the units of the moment of counting stay (#1075).
    """

    counted_quantity: int | None
    condition: ItemCondition | None = None
    note: str | None = None
    keep_condition: bool = False
    keep_note: bool = False
    recounted: bool = True


@dataclass(frozen=True)
class CountSummary:
    """How far a count is.

    :param total: Entries on the list.
    :param checked: Entries checked off.
    :param found: Checked entries with something found.
    :param missing: Checked entries with nothing found.
    :param deviations: Checked entries whose quantity differs from the target.
    :param added: Entries found that were not on the list at the start.
    :param stocks: Entries of stocks, which are counted; the others are single items.
    """

    total: int
    checked: int
    found: int
    missing: int
    deviations: int
    added: int
    stocks: int

    @property
    def unchecked(self) -> int:
        """Number of entries not checked yet.

        :return: ``total - checked``.
        """
        return self.total - self.checked


@dataclass(frozen=True)
class RetireProblem:
    """A missing item that could not be retired.

    :param entry: The entry.
    :param message: Why, German.
    """

    entry: InventoryCountEntry
    message: str


def is_open(count: InventoryCount) -> bool:
    """Tells whether a count can still be changed.

    :param count: The count.
    :return: ``True`` until it is finished.
    """
    return count.finished_at is None


def target(entry: InventoryCountEntry) -> int:
    """Gives the quantity that should have been found.

    :param entry: The entry.
    :return: Units in the store when it was counted, before that those at the start of the count;
        0 for an item that was not on the list.
    """
    if not entry.listed:
        return 0
    # A target of 0 at the start says nothing yet: a stock that was out may be back (#1148)
    return entry.expected_quantity if entry.shelf_quantity is None else entry.shelf_quantity


def deviation(entry: InventoryCountEntry) -> int | None:
    """Works out how far the counted quantity is off the target.

    :param entry: The entry.
    :return: Counted minus target, ``None`` while unchecked.
    """
    if entry.counted_quantity is None:
        return None
    return entry.counted_quantity - target(entry)


def entry_state(entry: InventoryCountEntry) -> str:
    """Names the state of an entry for lists and filters.

    :param entry: The entry.
    :return: ``open``, ``missing``, ``deviation`` (found, but not the target) or ``found``. Of a
        stock that is out completely nothing is missing.
    """
    if entry.counted_quantity is None:
        return "open"
    if entry.counted_quantity == 0 and (entry.single or target(entry)):
        return "missing"
    if entry.counted_quantity != target(entry):
        return "deviation"
    return "found"


def _target_column() -> ColumnElement[int]:
    """Gives ``target`` as SQL.

    :return: The expression on the entries.
    """
    return case(
        (not_(InventoryCountEntry.listed), 0),
        else_=func.coalesce(
            InventoryCountEntry.shelf_quantity, InventoryCountEntry.expected_quantity
        ),
    )


def shown_entries(shown: str) -> ColumnElement[bool]:
    """Gives a filter of the list as SQL, the rules are those of ``entry_state``.

    :param shown: Key of ``ENTRY_FILTERS``.
    :return: The condition on the entries; deviations include missing entries.
    """
    counted = InventoryCountEntry.counted_quantity
    missing = and_(counted == 0, or_(InventoryCountEntry.single, _target_column() > 0))
    if shown == "open":
        return counted.is_(None)
    if shown == "missing":
        return missing
    if shown == "found":
        return and_(counted.is_not(None), not_(missing))
    if shown == "deviation":
        # A single item not found is missing even when it was not on the list
        return and_(counted.is_not(None), or_(missing, counted != _target_column()))
    return true()


def summaries(db: Session, counts: Collection[InventoryCount]) -> dict[uuid.UUID, CountSummary]:
    """Counts the entries of some counts by state, in one query.

    :param db: Database session.
    :param counts: The counts.
    :return: The figures by id of the count.
    """
    found = {count.id: CountSummary(0, 0, 0, 0, 0, 0, 0) for count in counts}
    if not found:
        return found

    def number(condition: ColumnElement[bool]) -> ColumnElement[int]:
        """Counts the entries that meet a condition."""
        return func.count().filter(condition)

    rows = db.execute(
        select(
            InventoryCountEntry.count_id,
            func.count(),
            number(InventoryCountEntry.counted_quantity.is_not(None)),
            number(shown_entries("found")),
            number(shown_entries("missing")),
            number(shown_entries("deviation")),
            number(not_(InventoryCountEntry.listed)),
            number(not_(InventoryCountEntry.single)),
        )
        .where(InventoryCountEntry.count_id.in_(found))
        .group_by(InventoryCountEntry.count_id)
    )
    for count_id, *figures in rows:
        found[count_id] = CountSummary(*figures)
    return found


def summary(db: Session, count: InventoryCount) -> CountSummary:
    """Counts the entries of one count by state.

    :param db: Database session.
    :param count: The count.
    :return: The figures.
    """
    return summaries(db, [count])[count.id]


def list_entries(
    db: Session,
    count: InventoryCount,
    shown: str = "all",
    number: str | None = None,
    limit: int = ENTRIES_PER_PAGE,
    offset: int = 0,
) -> tuple[list[InventoryCountEntry], int]:
    """Lists entries of a count by inventory number.

    :param db: Database session.
    :param count: The count.
    :param shown: Key of ``ENTRY_FILTERS``.
    :param number: Only the entry with this inventory number, case does not matter.
    :param limit: Entries at most.
    :param offset: Entries to skip.
    :return: The entries, and how many the filter has altogether.
    """
    wanted = [InventoryCountEntry.count_id == count.id, shown_entries(shown)]
    if number is not None:
        wanted.append(func.lower(InventoryCountEntry.number) == number.strip().lower())
    total = db.scalar(select(func.count()).select_from(InventoryCountEntry).where(*wanted)) or 0
    rows = db.scalars(
        select(InventoryCountEntry)
        .where(*wanted)
        .order_by(InventoryCountEntry.number, InventoryCountEntry.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total


def page_of_entry(db: Session, entry: InventoryCountEntry, shown: str) -> int:
    """Finds the page of the list an entry is on.

    :param db: Database session.
    :param entry: The entry.
    :param shown: Key of ``ENTRY_FILTERS``; an entry that left the filter gives the page it was on.
    :return: Number of the page from 1, with ``ENTRIES_PER_PAGE`` entries each.
    """
    before = db.scalar(
        select(func.count())
        .select_from(InventoryCountEntry)
        .where(
            InventoryCountEntry.count_id == entry.count_id,
            shown_entries(shown),
            tuple_(InventoryCountEntry.number, InventoryCountEntry.id)
            < tuple_(literal(entry.number), literal(entry.id)),
        )
    )
    return (before or 0) // ENTRIES_PER_PAGE + 1


def scope_label(count: InventoryCount) -> str:
    """Describes what a count covers, for titles and lists.

    :param count: The count.
    :return: e.g. "Instrumente · Probenraum", "Gesamtes Inventar".
    """
    parts = []
    if count.area is not None:
        parts.append(str(TYPES_BY_KEY[count.area].label))
    if count.location is not None:
        parts.append(count.location)
    return " · ".join(parts) or _("Gesamtes Inventar")


def _note(value: str | None) -> str | None:
    """Cleans a remark.

    :param value: Text entered.
    :return: The text without surrounding blanks, ``None`` when empty.
    :raises InventoryError: for a text that is too long.
    """
    text = (value or "").strip() or None
    if text is not None and len(text) > MAX_NOTE_LENGTH:
        raise InventoryError(
            _("Die Bemerkung darf höchstens {limit} Zeichen lang sein.").format(
                limit=MAX_NOTE_LENGTH
            ),
            field="note",
        )
    return text


def counts_of(db: Session, group: Group) -> list[InventoryCount]:
    """Lists the counts of a group, open ones first, then the newest.

    :param db: Database session.
    :param group: The group.
    :return: The counts.
    """
    rows = db.scalars(
        select(InventoryCount)
        .where(InventoryCount.group_id == group.id)
        .order_by(InventoryCount.started_at.desc(), InventoryCount.id.desc())
    ).all()
    return sorted(rows, key=lambda count: not is_open(count))


def count_in_group(db: Session, group: Group, count_id: uuid.UUID) -> InventoryCount:
    """Loads a count of the group.

    :param db: Database session.
    :param group: The group.
    :param count_id: Id of the count.
    :return: The count.
    :raises LookupError: for a count of another group or none at all.
    """
    count = db.scalar(
        select(InventoryCount).where(
            InventoryCount.id == count_id, InventoryCount.group_id == group.id
        )
    )
    if count is None:
        raise LookupError(count_id)
    return count


def entry_in_count(db: Session, count: InventoryCount, entry_id: uuid.UUID) -> InventoryCountEntry:
    """Finds an entry of a count.

    :param db: Database session.
    :param count: The count, already checked against the group.
    :param entry_id: Id of the entry.
    :return: The entry.
    :raises LookupError: for an entry of another count.
    """
    # Fresh, the caller holds the lock of the count and the session may know an older result
    entry = db.scalar(
        select(InventoryCountEntry)
        .where(InventoryCountEntry.id == entry_id, InventoryCountEntry.count_id == count.id)
        .execution_options(populate_existing=True)
    )
    if entry is None:
        raise LookupError(entry_id)
    return entry


def _new_entry(item: InventoryItem, expected: int, *, listed: bool) -> InventoryCountEntry:
    """Builds the entry of an item.

    :param item: An own item of the group.
    :param expected: Target quantity, 0 for an item found that was not on the list.
    :param listed: Whether the item is on the list from the start of the count.
    :return: The entry, not yet added.
    """
    return InventoryCountEntry(
        id=uuid.uuid4(),
        item_id=item.id,
        number=item.number,
        name=item.name,
        unit=item.unit,
        single=item.quantity == 1,
        listed=listed,
        expected_quantity=expected,
    )


def start_count(
    db: Session,
    group: Group,
    user_id: uuid.UUID | None,
    area: str | None,
    location: str | None,
    note: str | None = None,
) -> InventoryCount:
    """Starts a count with the own items in use of an area and/or location.

    :param db: Database session, the caller commits.
    :param group: The primary group.
    :param user_id: Who starts it.
    :param area: Key of an area, ``None`` for all.
    :param location: Location as on the items (without case), ``None`` or empty for all.
    :param note: Remark about the count.
    :return: The count with its entries.
    :raises InventoryError: for an unknown area, a location too long, or nothing to count.
    """
    if area is not None and area not in TYPES_BY_KEY:
        raise InventoryError(_("Diesen Bereich gibt es nicht."), field="area")
    place = (location or "").strip() or None
    if place is not None and len(place) > MAX_LOCATION_LENGTH:
        raise InventoryError(
            _("Der Standort darf höchstens {limit} Zeichen lang sein.").format(
                limit=MAX_LOCATION_LENGTH
            ),
            field="location",
        )
    remark = _note(note)
    items = [visible.item for visible in visible_items(db, group, area, shared=False)]
    if place is not None:
        items = [item for item in items if (item.location or "").casefold() == place.casefold()]
    if not items:
        raise InventoryError(_("In dieser Auswahl gibt es keine Gegenstände."), field="location")
    count = InventoryCount(
        id=uuid.uuid4(),
        group_id=group.id,
        area=area,
        location=place,
        note=remark,
        started_by_id=user_id,
    )
    # A stock should hold what is not out (#483); a single item stays found or missing
    out = issued_quantities(db, ITEM_LOAN_KIND, [item.id for item in items if item.quantity != 1])
    count.entries = [
        _new_entry(item, max(item.quantity - out.get(item.id, 0), 0), listed=True) for item in items
    ]
    db.add(count)
    db.flush()
    return count


def _ensure_open(count: InventoryCount) -> None:
    """Stops changes to a finished count.

    :param count: The count.
    :raises InventoryConflict: when it is finished.
    """
    if not is_open(count):
        raise coded(
            InventoryConflict(
                _("Die Inventur ist abgeschlossen und lässt sich nicht mehr ändern.")
            ),
            "closed",
        )


def lock_count(db: Session, count: InventoryCount) -> None:
    """Locks the row of a count until the transaction ends and reloads it.

    Two people finishing, scanning or checking off at the same time then wait for each other
    instead of writing history events twice or adding an item twice. Callers lock before they
    read the entries.

    :param db: Database session.
    :param count: The count.
    :raises ObjectDeletedError: when it was deleted meanwhile (404).
    """
    lock_row(db, count)
    db.expire(count, ["entries"])


def _on_shelf(db: Session, entry: InventoryCountEntry) -> int | None:
    """Works out how many units of a stock should lie in the store right now.

    :param db: Database session.
    :param entry: The entry.
    :return: The stock without its units out, ``None`` for a single or a deleted item.
    """
    if entry.single or entry.item_id is None:
        return None
    # One statement, so an issue or write-off at the same moment is seen in both figures or in none
    out = (
        select(func.coalesce(func.sum(Loan.quantity), 0))
        .where(
            Loan.kind == ITEM_LOAN_KIND,
            Loan.object_id == InventoryItem.id,
            Loan.returned_on.is_(None),
        )
        .scalar_subquery()
    )
    shelf = db.scalar(select(InventoryItem.quantity - out).where(InventoryItem.id == entry.item_id))
    return max(int(shelf), 0) if shelf is not None else None


def check_entry(
    db: Session, entry: InventoryCountEntry, values: EntryValues, user_id: uuid.UUID | None
) -> InventoryCountEntry:
    """Writes the result of one entry, or undoes it.

    :param db: Database session.
    :param entry: The entry, loaded with ``entry_in_count``.
    :param values: Result as entered.
    :param user_id: Who checked it.
    :return: The entry.
    :raises InventoryError: for a finished count, a negative or too large quantity, a single
        item counted more than once, or a condition for something not found.
    """
    _ensure_open(entry.count)
    counted = values.counted_quantity
    if counted is not None:
        if counted < 0 or counted > MAX_QUANTITY:
            raise InventoryError(
                _("Die Menge muss zwischen 0 und {limit} liegen.").format(limit=MAX_QUANTITY),
                field="counted_quantity",
            )
        if entry.single and counted > 1:
            raise InventoryError(
                _("Ein Einzelstück ist da (1) oder fehlt (0)."), field="counted_quantity"
            )
    if not values.keep_condition and values.condition is not None and not counted:
        raise InventoryError(
            _("Einen Zustand gibt es nur für gefundene Gegenstände."), field="condition"
        )
    note = entry.note if values.keep_note else _note(values.note)
    condition = entry.condition if values.keep_condition else values.condition
    if counted is None:
        entry.shelf_quantity = None
    elif values.recounted or counted != entry.counted_quantity:
        entry.shelf_quantity = _on_shelf(db, entry)
    entry.counted_quantity = counted
    # Something missing or unchecked has no condition seen
    entry.condition = condition if counted else None
    entry.note = note
    if counted is None:
        entry.checked_at = None
        entry.checked_by_id = None
    else:
        entry.checked_at = utc_now()
        entry.checked_by_id = user_id
    return entry


def _on_the_list(db: Session, count: InventoryCount, item: InventoryItem) -> bool:
    """Tells whether a count has an entry of an item, maybe under an older number.

    :param db: Database session.
    :param count: The count.
    :param item: The item.
    :return: ``True`` when it has.
    """
    entries = select(InventoryCountEntry.id).where(
        InventoryCountEntry.count_id == count.id, InventoryCountEntry.item_id == item.id
    )
    return db.scalar(entries.limit(1)) is not None


def scan(
    db: Session, count: InventoryCount, number: str, user_id: uuid.UUID | None
) -> tuple[InventoryCountEntry, str]:
    """Checks off an entry by its inventory number, as typed or scanned.

    A scanned QR code (the address of the short link, or its code) counts as the inventory number
    of its item when the item is one of the group (#217). A single item on the list is found at
    once. A stock needs its quantity, the answer says so.
    An own item in use that is not on the list is added with target 0, single items found.

    :param db: Database session, the caller commits.
    :param count: An open count.
    :param number: Inventory number, case does not matter, or a short link of an own item.
    :param user_id: Who scanned.
    :return: The entry and ``found``, ``added``, ``already`` (found before, left as it was) or
        ``quantity`` (a stock, the quantity is still to be entered). An entry marked missing
        before counts as found now.
    :raises InventoryError: for a finished count, an empty number or one that is no own item in use.
    """
    lock_count(db, count)
    _ensure_open(count)
    wanted = number.strip()
    if not wanted:
        raise InventoryError(_("Bitte eine Inventarnummer eingeben."), field="number")
    group = db.get(Group, count.group_id)
    scanned = scanned_item(db, group, wanted) if group is not None else None
    if scanned is not None and not scanned.shared:
        wanted = scanned.item.number
    entry = db.scalar(
        select(InventoryCountEntry)
        .where(
            InventoryCountEntry.count_id == count.id,
            func.lower(InventoryCountEntry.number) == wanted.lower(),
        )
        .order_by(InventoryCountEntry.number, InventoryCountEntry.id)
        .limit(1)
        .execution_options(populate_existing=True)
    )
    if entry is not None:
        # Marked missing before and found after all: checked off again
        if entry.counted_quantity:
            return entry, SCAN_ALREADY
        if not entry.single:
            return entry, SCAN_QUANTITY
        check_entry(db, entry, EntryValues(1, keep_note=True), user_id)
        return entry, SCAN_FOUND
    item = db.scalar(
        select(InventoryItem).where(
            InventoryItem.group_id == count.group_id,
            func.lower(InventoryItem.number) == wanted.lower(),
            InventoryItem.retired_on.is_(None),
        )
    )
    if item is None or _on_the_list(db, count, item):
        # Shared items, retired ones and other groups' numbers all look the same: unknown
        raise InventoryError(
            _("Kein Gegenstand mit der Nummer „{number}“ im Bestand.").format(number=wanted),
            field="number",
        )
    entry = _new_entry(item, 0, listed=False)
    entry.count = count
    db.add(entry)
    if entry.single:
        check_entry(db, entry, EntryValues(1), user_id)
    db.flush()
    return entry, SCAN_ADDED


def _adopted_quantity(item: InventoryItem, entry: InventoryCountEntry, out: int) -> int:
    """Works out the quantity of a stock after what a count found.

    :param item: The item, locked.
    :param entry: Its checked entry.
    :param out: Units out now, which belong to the stock and are never less than it.
    :return: The new quantity.
    """
    counted = entry.counted_quantity or 0
    if entry.shelf_quantity is None:
        # Counted before the units of that moment were stored
        return counted + out
    return max(item.quantity + counted - entry.shelf_quantity, out)


def finish_count(
    db: Session, count: InventoryCount, user_id: uuid.UUID | None, adopt_quantities: bool = False
) -> InventoryCount:
    """Closes a count and writes its results to the items.

    Unchecked entries change nothing. Items that left the group or were retired meanwhile are
    skipped. A found item takes the condition seen and moves "zuletzt geprüft" forward to today,
    unless it has an inspection interval (#212): a count is no inspection. With
    ``adopt_quantities`` a stock also changes by what the count found too many or too few (#483),
    so units issued, returned, bought or lost after counting stay right (#1075).
    Every checked item gets the event ``counted`` in its history.

    :param db: Database session, the caller commits.
    :param count: An open count.
    :param user_id: Who finishes it.
    :param adopt_quantities: Whether stocks take over what was counted.
    :return: The count.
    :raises InventoryError: when it is finished already.
    """
    lock_count(db, count)
    _ensure_open(count)
    checked = select(InventoryCountEntry.item_id).where(
        InventoryCountEntry.count_id == count.id,
        InventoryCountEntry.counted_quantity.is_not(None),
        InventoryCountEntry.item_id.is_not(None),
    )
    # One number for all items in the sync of the app, a round per item took a minute (#1076)
    with numbered_together(db, count.group_id, db.scalars(checked).all()):
        _write_results(db, count, adopt_quantities)
    count.finished_at = utc_now()
    count.finished_by_id = user_id
    db.flush()
    return count


def _write_results(db: Session, count: InventoryCount, adopt_quantities: bool) -> None:
    """Writes the checked entries of a count to their items and into the history.

    :param db: Database session, inside ``numbered_together``.
    :param count: The count, locked.
    :param adopt_quantities: Whether stocks take over what was counted.
    """
    day = today()
    rows = db.execute(
        select(InventoryCountEntry, InventoryItem.id)
        .join(InventoryItem, InventoryItem.id == InventoryCountEntry.item_id)
        .where(
            InventoryCountEntry.count_id == count.id,
            InventoryCountEntry.counted_quantity.is_not(None),
            InventoryItem.group_id == count.group_id,
            InventoryItem.retired_on.is_(None),
        )
        .order_by(InventoryCountEntry.number, InventoryCountEntry.id)
        .execution_options(populate_existing=True)
    ).all()
    item_ids = [item_id for _entry, item_id in rows]
    if adopt_quantities:
        # Locks the groups and items like issue_loan does, so no unit goes out between reading
        # the units out and writing the new quantity (#483)
        item_stocks(db, item_ids, True)
    out = issued_quantities(db, ITEM_LOAN_KIND, item_ids)
    # Fresh under the lock, the session may know older quantities
    items = {
        item.id: item
        for item in db.scalars(
            select(InventoryItem)
            .where(InventoryItem.id.in_(item_ids))
            .options(joinedload(InventoryItem.category))
            .execution_options(populate_existing=True)
        )
    }
    # Items with the same changed columns go out in one statement, mixed ones in one each
    alike: dict[frozenset[str], list[tuple[InventoryItem, dict[str, Any]]]] = defaultdict(list)
    for entry, item_id in rows:
        item = items.get(item_id)
        if item is None or item.group_id != count.group_id or item.retired_on is not None:
            # Deleted, moved or retired between the two queries
            continue
        found: dict[str, Any] = {}
        if entry.counted_quantity > 0:
            # An item whose category inspects it keeps its last inspection, with or without
            # an interval: seeing it in a count is no safety check and must not count as one
            # (#212, #488)
            if not checks_enabled(item.category) and (
                item.last_checked_on is None or item.last_checked_on < day
            ):
                found["last_checked_on"] = day
            if entry.condition is not None:
                found["condition"] = entry.condition
        if adopt_quantities and not entry.single:
            found["quantity"] = _adopted_quantity(item, entry, out.get(item.id, 0))
        changed = {name: value for name, value in found.items() if getattr(item, name) != value}
        if changed:
            alike[frozenset(changed)].append((item, changed))
        record_event(
            db,
            group_id=count.group_id,
            kind=ITEM_LOAN_KIND,
            object_id=item.id,
            event="counted",
            data=_event_data(count, entry),
        )
    for group in alike.values():
        for item, changed in group:
            for name, value in changed.items():
                setattr(item, name, value)
        db.flush()


def _event_data(count: InventoryCount, entry: InventoryCountEntry) -> dict[str, object]:
    """Collects what the history of an item keeps about a count.

    Raw values, no text (#581): ``history_text`` writes scope and result in the language of the
    reader, older events hold them as German text.

    :param count: The count.
    :param entry: The checked entry of the item.
    :return: The data of the event ``counted``.
    """
    data: dict[str, object] = {
        "area": count.area,
        "location": count.location,
        "counted": entry.counted_quantity,
        "expected": target(entry),
        "unit": entry.unit,
        "single": entry.single,
    }
    if entry.condition is not None:
        data["condition"] = entry.condition.value
    if entry.note:
        data["note"] = entry.note
    return data


def missing_entries(db: Session, count: InventoryCount) -> list[InventoryCountEntry]:
    """Lists the entries whose item was not found and is still in use in the group.

    :param db: Database session.
    :param count: The count.
    :return: Missing entries whose item is neither deleted, moved nor retired, by number.
    """
    return list(
        db.scalars(
            select(InventoryCountEntry)
            .join(InventoryItem, InventoryItem.id == InventoryCountEntry.item_id)
            .where(
                InventoryCountEntry.count_id == count.id,
                shown_entries("missing"),
                InventoryItem.group_id == count.group_id,
                InventoryItem.retired_on.is_(None),
            )
            .order_by(InventoryCountEntry.number, InventoryCountEntry.id)
        )
    )


def retire_missing(
    db: Session, count: InventoryCount, entry_ids: set[uuid.UUID] | None = None
) -> tuple[list[InventoryCountEntry], list[RetireProblem]]:
    """Retires items a finished count did not find.

    :param db: Database session, the caller commits.
    :param count: A finished count.
    :param entry_ids: Only these entries, ``None`` for all missing ones.
    :return: Entries whose item was retired, and those that could not be (issued, retired
        already, moved to another group).
    :raises InventoryError: while the count is open, or for an id that is no missing entry.
    """
    lock_count(db, count)
    if is_open(count):
        raise coded(
            InventoryConflict(
                _("Fehlende Gegenstände lassen sich erst nach dem Abschluss aussondern.")
            ),
            "running",
        )
    missing = missing_entries(db, count)
    if entry_ids is not None:
        unknown = entry_ids - {entry.id for entry in missing}
        if unknown:
            raise InventoryError(
                _("Nur fehlende Gegenstände lassen sich aussondern."), field="entry_ids"
            )
        missing = [entry for entry in missing if entry.id in entry_ids]
    day = finished_on(count) or today()
    # A key with the day, the page writes the sentence in the language of the reader (#586)
    reason = missing_reason(day)
    retired: list[InventoryCountEntry] = []
    problems: list[RetireProblem] = []
    item_ids = [entry.item_id for entry in missing if entry.item_id is not None]
    with numbered_together(db, count.group_id, item_ids):
        items = {
            item.id: item
            for item in db.scalars(select(InventoryItem).where(InventoryItem.id.in_(item_ids)))
        }
        refused = retire_items(
            db,
            [item for item in items.values() if item.group_id == count.group_id],
            min(day, today()),
            reason,
        )
        for entry in missing:
            item = items.get(entry.item_id) if entry.item_id is not None else None
            if item is None or item.group_id != count.group_id:
                text = _("Der Gegenstand gehört nicht mehr zur Gruppe.")
                problems.append(RetireProblem(entry, text))
            elif item.id in refused:
                problems.append(RetireProblem(entry, str(refused[item.id])))
            else:
                retired.append(entry)
    return retired, problems


def delete_count(db: Session, count: InventoryCount) -> None:
    """Deletes an open count started by mistake; finished ones stay as a record.

    :param db: Database session, the caller commits.
    :param count: The count.
    :raises InventoryError: for a finished count.
    """
    lock_count(db, count)
    _ensure_open(count)
    db.delete(count)
    db.flush()


def finished_on(count: InventoryCount) -> date | None:
    """Gives the local day a count was finished.

    :param count: The count.
    :return: The day, ``None`` while open.
    """
    finished: datetime | None = count.finished_at
    # The local day like ``today``, so years and days of counts and statistics agree
    return to_local(finished).date() if finished is not None else None


def count_figures(db: Session, group: Group) -> dict[str, int]:
    """Counts open counts, counts finished this year and items they missed.

    An item counts as missed when the last finished count that had it, finished this year, did
    not find it, and it is still in use.

    :param db: Database session.
    :param group: The group.
    :return: ``inventar.counts_open``, ``inventar.counts_finished_year`` and
        ``inventar.count_missing``.
    """
    year = today().year
    counts = counts_of(db, group)
    finished = sorted(
        (count for count in counts if count.finished_at is not None),
        key=lambda count: count.finished_at or utc_now(),
    )
    # One query for the results of every finished count instead of one per count (#376)
    results: dict[uuid.UUID, list[tuple[uuid.UUID, bool]]] = defaultdict(list)
    if finished:
        rows = db.execute(
            select(
                InventoryCountEntry.count_id,
                InventoryCountEntry.item_id,
                shown_entries("missing"),
            ).where(
                InventoryCountEntry.count_id.in_([count.id for count in finished]),
                InventoryCountEntry.item_id.is_not(None),
                InventoryCountEntry.counted_quantity.is_not(None),
            )
        )
        for count_id, item_id, missing in rows:
            results[count_id].append((item_id, missing))
    # The latest result per item wins: a later count that found it clears it
    last_missed: dict[uuid.UUID, bool] = {}
    for count in finished:
        in_year = (finished_on(count) or date.min).year == year
        for item_id, missing in results[count.id]:
            last_missed[item_id] = in_year and missing
    missed = [item_id for item_id, is_missed in last_missed.items() if is_missed]
    still_in_use = 0
    if missed:
        still_in_use = (
            db.scalar(
                select(func.count()).where(
                    InventoryItem.id.in_(missed),
                    InventoryItem.group_id == group.id,
                    InventoryItem.retired_on.is_(None),
                )
            )
            or 0
        )
    return {
        "inventar.counts_open": sum(1 for count in counts if is_open(count)),
        "inventar.counts_finished_year": sum(
            1 for count in finished if (finished_on(count) or date.min).year == year
        ),
        "inventar.count_missing": still_in_use,
    }
