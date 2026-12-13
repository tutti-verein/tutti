# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stocktaking ("Inventur") of the own items of a group (#241).

A count covers one area and/or one location, or the whole inventory. Starting it copies the items in
use of the primary group into entries, their quantity becomes the target ("Soll-Bestand"); of a
stock only what should be in the store, its quantity minus the units out (#483, ``issued_out`` shows
those with their recipients beside the entry). Shared items of other groups are never counted here,
their primary group counts them. While the count is open its entries are checked off: single items
are found or missing, stocks get the counted quantity ("Ist-Bestand"), each with a condition and a
remark. Scanning or typing an inventory number checks the entry off, an own item that was not on the
list is added with target 0. Finishing closes the list and writes to every checked item that was
found: "zuletzt geprüft" moves forward to the day of finishing, a condition seen replaces the stored
one, and on request the counted quantity (plus the units out at that time) replaces the stored one.
Every checked item gets the event ``counted`` in its history. Missing items can be retired
afterwards, one by one or all at once.

Web pages and API write only through the functions here, with ``inventar.schreiben``.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.clock import to_local, today
from tutti.history.service import record_event
from tutti.i18n import _, _l
from tutti.loans.service import issued_quantities
from tutti.models import (
    Group,
    InventoryCount,
    InventoryCountEntry,
    InventoryItem,
    ItemCondition,
)
from tutti.models.base import utc_now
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
    retire_item,
)
from tutti.modules.inventar.sharing import visible_items
from tutti.modules.inventar.types import TYPES_BY_KEY

# Longest location, the same as the column of the items
MAX_LOCATION_LENGTH = 200
# Answers of ``scan``
SCAN_FOUND = "found"
SCAN_ADDED = "added"
SCAN_ALREADY = "already"
SCAN_QUANTITY = "quantity"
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
    """

    counted_quantity: int | None
    condition: ItemCondition | None = None
    note: str | None = None
    keep_condition: bool = False
    keep_note: bool = False


@dataclass(frozen=True)
class CountSummary:
    """How far a count is.

    :param total: Entries on the list.
    :param checked: Entries checked off.
    :param found: Checked entries with something found.
    :param missing: Checked entries with nothing found.
    :param deviations: Checked entries whose quantity differs from the target.
    :param added: Entries found that were not on the list at the start.
    """

    total: int
    checked: int
    found: int
    missing: int
    deviations: int
    added: int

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


def deviation(entry: InventoryCountEntry) -> int | None:
    """Works out how far the counted quantity is off the target.

    :param entry: The entry.
    :return: Counted minus target, ``None`` while unchecked.
    """
    if entry.counted_quantity is None:
        return None
    return entry.counted_quantity - entry.expected_quantity


def entry_state(entry: InventoryCountEntry) -> str:
    """Names the state of an entry for lists and filters.

    :param entry: The entry.
    :return: ``open``, ``missing``, ``deviation`` (found, but not the target) or ``found``.
    """
    if entry.counted_quantity is None:
        return "open"
    if entry.counted_quantity == 0:
        return "missing"
    if entry.counted_quantity != entry.expected_quantity:
        return "deviation"
    return "found"


def matches(entry: InventoryCountEntry, shown: str) -> bool:
    """Tells whether an entry belongs to a filter of the list.

    :param entry: The entry.
    :param shown: Key of ``ENTRY_FILTERS``.
    :return: ``True`` when the entry is shown; deviations include missing entries.
    """
    state = entry_state(entry)
    if shown == "deviation":
        return state in {"missing", "deviation"}
    if shown == "found":
        return state in {"found", "deviation"}
    return shown == "all" or state == shown


def summary(count: InventoryCount) -> CountSummary:
    """Counts the entries of a count by state.

    :param count: The count with its entries.
    :return: The figures.
    """
    entries = count.entries
    states = [entry_state(entry) for entry in entries]
    return CountSummary(
        total=len(entries),
        checked=sum(1 for state in states if state != "open"),
        found=sum(1 for state in states if state in {"found", "deviation"}),
        missing=states.count("missing"),
        deviations=sum(1 for state in states if state in {"missing", "deviation"}),
        added=sum(1 for entry in entries if entry.expected_quantity == 0),
    )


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


def entry_in_count(count: InventoryCount, entry_id: uuid.UUID) -> InventoryCountEntry:
    """Finds an entry of a count.

    :param count: The count, already checked against the group.
    :param entry_id: Id of the entry.
    :return: The entry.
    :raises LookupError: for an entry of another count.
    """
    for entry in count.entries:
        if entry.id == entry_id:
            return entry
    raise LookupError(entry_id)


def _new_entry(item: InventoryItem, expected: int) -> InventoryCountEntry:
    """Builds the entry of an item.

    :param item: An own item of the group.
    :param expected: Target quantity, 0 for an item found that was not on the list.
    :return: The entry, not yet added.
    """
    return InventoryCountEntry(
        id=uuid.uuid4(),
        item_id=item.id,
        number=item.number,
        name=item.name,
        unit=item.unit,
        single=item.quantity == 1,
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
        _new_entry(item, max(item.quantity - out.get(item.id, 0), 0)) for item in items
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
        raise InventoryConflict(
            _("Die Inventur ist abgeschlossen und lässt sich nicht mehr ändern.")
        )


def lock_count(db: Session, count: InventoryCount) -> None:
    """Locks the row of a count until the transaction ends and reloads it.

    Two people finishing, scanning or checking off at the same time then wait for each other
    instead of writing history events twice or adding an item twice. Callers lock before they
    read the entries.

    :param db: Database session.
    :param count: The count.
    """
    # Pending changes go out first, the reload would discard them otherwise
    db.flush()
    db.refresh(count, with_for_update=True)
    db.expire(count, ["entries"])


def check_entry(
    entry: InventoryCountEntry, values: EntryValues, user_id: uuid.UUID | None
) -> InventoryCountEntry:
    """Writes the result of one entry, or undoes it.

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
    for entry in count.entries:
        if entry.number.casefold() == wanted.casefold():
            # Marked missing before and found after all: checked off again
            if entry.counted_quantity:
                return entry, SCAN_ALREADY
            if not entry.single:
                return entry, SCAN_QUANTITY
            check_entry(entry, EntryValues(1, keep_note=True), user_id)
            return entry, SCAN_FOUND
    item = db.scalar(
        select(InventoryItem).where(
            InventoryItem.group_id == count.group_id,
            func.lower(InventoryItem.number) == wanted.lower(),
            InventoryItem.retired_on.is_(None),
        )
    )
    on_list = {entry.item_id for entry in count.entries}
    if item is None or item.id in on_list:
        # Shared items, retired ones and other groups' numbers all look the same: unknown
        raise InventoryError(
            _("Kein Gegenstand mit der Nummer „{number}“ im Bestand.").format(number=wanted),
            field="number",
        )
    entry = _new_entry(item, 0)
    count.entries.append(entry)
    if entry.single:
        check_entry(entry, EntryValues(1), user_id)
    db.flush()
    return entry, SCAN_ADDED


def finish_count(
    db: Session, count: InventoryCount, user_id: uuid.UUID | None, adopt_quantities: bool = False
) -> InventoryCount:
    """Closes a count and writes its results to the items.

    Unchecked entries change nothing. Items that left the group or were retired meanwhile are
    skipped. A found item takes the condition seen and moves "zuletzt geprüft" forward to today,
    unless it has an inspection interval (#212): a count is no inspection. With
    ``adopt_quantities`` a stock also takes the counted quantity plus its units out now (#483).
    Every checked item gets the event ``counted`` in its history.

    :param db: Database session, the caller commits.
    :param count: An open count.
    :param user_id: Who finishes it.
    :param adopt_quantities: Whether counted quantities of stocks replace the stored ones.
    :return: The count.
    :raises InventoryError: when it is finished already.
    """
    lock_count(db, count)
    _ensure_open(count)
    day = today()
    item_ids = [entry.item_id for entry in count.entries if entry.item_id]
    if adopt_quantities:
        # Locks the groups and items like issue_loan does, so no unit goes out between reading
        # the units out and writing the new quantity (#483)
        item_stocks(db, item_ids, True)
    out = issued_quantities(db, ITEM_LOAN_KIND, item_ids)
    for entry in count.entries:
        if entry.counted_quantity is None or entry.item_id is None:
            continue
        item = db.get(InventoryItem, entry.item_id)
        if item is None or item.group_id != count.group_id or item.retired_on is not None:
            continue
        if entry.counted_quantity > 0:
            # An item whose category inspects it keeps its last inspection, with or without
            # an interval: seeing it in a count is no safety check and must not count as one
            # (#212, #488)
            if not checks_enabled(item.category) and (
                item.last_checked_on is None or item.last_checked_on < day
            ):
                item.last_checked_on = day
            if entry.condition is not None:
                item.condition = entry.condition
            if adopt_quantities and not entry.single:
                # Counted is what lies in the store; units out still belong to the stock
                item.quantity = entry.counted_quantity + out.get(item.id, 0)
        # Raw values, no text (#581): history_text writes scope and result in the language of
        # the reader, older events hold them as German text
        data: dict[str, object] = {
            "area": count.area,
            "location": count.location,
            "counted": entry.counted_quantity,
            "expected": entry.expected_quantity,
            "unit": entry.unit,
            "single": entry.single,
        }
        if entry.condition is not None:
            data["condition"] = entry.condition.value
        if entry.note:
            data["note"] = entry.note
        record_event(
            db,
            group_id=count.group_id,
            kind=ITEM_LOAN_KIND,
            object_id=item.id,
            event="counted",
            data=data,
        )
    count.finished_at = utc_now()
    count.finished_by_id = user_id
    db.flush()
    return count


def missing_entries(db: Session, count: InventoryCount) -> list[InventoryCountEntry]:
    """Lists the entries whose item was not found and is still in use in the group.

    :param db: Database session.
    :param count: The count.
    :return: Missing entries whose item is neither deleted, moved nor retired, by number.
    """
    missing = [
        entry
        for entry in count.entries
        if entry.counted_quantity == 0 and entry.item_id is not None
    ]
    if not missing:
        return []
    in_use = set(
        db.scalars(
            select(InventoryItem.id).where(
                InventoryItem.id.in_([entry.item_id for entry in missing]),
                InventoryItem.group_id == count.group_id,
                InventoryItem.retired_on.is_(None),
            )
        )
    )
    return [entry for entry in missing if entry.item_id in in_use]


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
        raise InventoryConflict(
            _("Fehlende Gegenstände lassen sich erst nach dem Abschluss aussondern.")
        )
    missing = missing_entries(db, count)
    if entry_ids is not None:
        unknown = entry_ids - {entry.id for entry in missing}
        if unknown:
            raise InventoryError(_("Nur fehlende Gegenstände lassen sich aussondern."))
        missing = [entry for entry in missing if entry.id in entry_ids]
    day = finished_on(count) or today()
    # A key with the day, the page writes the sentence in the language of the reader (#586)
    reason = missing_reason(day)
    retired: list[InventoryCountEntry] = []
    problems: list[RetireProblem] = []
    for entry in missing:
        item = db.get(InventoryItem, entry.item_id) if entry.item_id is not None else None
        if item is None or item.group_id != count.group_id:
            problems.append(RetireProblem(entry, _("Der Gegenstand gehört nicht mehr zur Gruppe.")))
            continue
        try:
            retire_item(db, item, min(day, today()), reason)
        except InventoryError as error:
            problems.append(RetireProblem(entry, str(error)))
            continue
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
    results: dict[uuid.UUID, list[tuple[uuid.UUID, int]]] = defaultdict(list)
    if finished:
        rows = db.execute(
            select(
                InventoryCountEntry.count_id,
                InventoryCountEntry.item_id,
                InventoryCountEntry.counted_quantity,
            ).where(
                InventoryCountEntry.count_id.in_([count.id for count in finished]),
                InventoryCountEntry.item_id.is_not(None),
                InventoryCountEntry.counted_quantity.is_not(None),
            )
        )
        for count_id, item_id, quantity in rows:
            results[count_id].append((item_id, quantity))
    # The latest result per item wins: a later count that found it clears it
    last_missed: dict[uuid.UUID, bool] = {}
    for count in finished:
        in_year = (finished_on(count) or date.min).year == year
        for item_id, quantity in results[count.id]:
            last_missed[item_id] = in_year and quantity == 0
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
