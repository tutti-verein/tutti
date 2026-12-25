# SPDX-License-Identifier: AGPL-3.0-or-later
"""Maintenance, repairs and inspections of inventory items (#212).

A record (``InventoryMaintenance``) belongs to the primary group of its item, like the history:
only that group lists, adds, changes and deletes records, with ``inventar.schreiben``. Groups that
see the item through a grant only see whether it is in repair. Web pages, the API and the import
of the sheet "Reparaturen-Wartung" write through the functions here, so every way adds the same
events to the history of the item and numbers the item for the offline sync.

Two things are derived, never stored: an item is "in Reparatur" while a repair is open or in
progress, and its next inspection is the day of its last one plus the interval of the item, or of
its category. A finished record that names its next inspection ("nächste Wartung") wins over the
interval as long as nobody entered a later inspection by hand. A finished service or inspection
moves ``last_checked_on`` of the item forward, never back.

Only items whose category inspects (``checks_enabled``: the category lists kinds or intervals of
inspection, #488, ``checks.py``) have a next inspection at all; an item without such a category
is never due, never "noch nie geprüft", whatever interval or agreed date it carries. An
inspection record names the kind of inspection from the list of the category (``check_kind``).

A member reports damage or loss of an item issued to them through ``damage.py`` (#425); the
record is an open repair like any other, ``create_record`` stores who reported it (``Report``)
and writes the event ``damage_reported`` instead of ``maintenance_added``. ``reporter_of`` tells
those who look after the item who reported it, without the name of a member of a partner group.
"""

import calendar
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import event, extract, func, select
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy.orm.strategy_options import Load

from tutti.clock import today
from tutti.date_limits import any_day, check_days
from tutti.error_codes import coded
from tutti.history.service import jsonable, record_event
from tutti.i18n import N_, _, _l
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    ReportKind,
)
from tutti.modules.inventar.checks import check_record_kind, kinds_of
from tutti.modules.inventar.events import mark_item_changed
from tutti.modules.inventar.service import ITEM_LOAN_KIND, MAX_NOTE_LENGTH, InventoryError
from tutti.purchase import MAX_COST

# German names, in the order of the forms
KIND_LABELS = {
    MaintenanceKind.MAINTENANCE: _l("Wartung"),
    MaintenanceKind.REPAIR: _l("Reparatur"),
    MaintenanceKind.INSPECTION: _l("Prüfung"),
}
STATUS_LABELS = {
    MaintenanceStatus.OPEN: _l("Offen"),
    MaintenanceStatus.IN_PROGRESS: _l("In Bearbeitung"),
    MaintenanceStatus.DONE: _l("Erledigt"),
    MaintenanceStatus.DEFERRED: _l("Zurückgestellt"),
}
# What a member reported (#425), in German
REPORT_LABELS = {ReportKind.DAMAGE: _l("Schaden"), ReportKind.LOSS: _l("Verlust")}
# A repair in one of these puts its item "in Reparatur"; deferred ones do not
OPEN_STATUSES = frozenset({MaintenanceStatus.OPEN, MaintenanceStatus.IN_PROGRESS})
# Finished records of these kinds count as the last inspection of the item
CHECKING_KINDS = frozenset({MaintenanceKind.MAINTENANCE, MaintenanceKind.INSPECTION})
# The list "Fällig" shows inspections due within this many days, besides the overdue ones
DUE_SOON_DAYS = 30
# Longest texts, the same as the columns
MAX_LENGTHS = {"description": 500, "provider": 200, "invoice_number": 200}
# Fields of a record in the history of the item, ``maintenance.<field>`` in ``changes``
HISTORY_FIELDS = {
    "kind": _l("Art"),
    "check_kind": _l("Prüfart"),
    "status": _l("Status"),
    "description": _l("Arbeit"),
    "reported_on": _l("Gemeldet am"),
    "done_on": _l("Erledigt am"),
    "result": _l("Ergebnis"),
    "provider": _l("Firma"),
    "invoice_number": _l("Rechnungsnummer"),
    "cost": _l("Kosten"),
    "next_due_on": _l("Nächste Prüfung"),
    "note": _l("Notiz"),
}


@dataclass(frozen=True)
class MaintenanceValues:
    """Values of a record as entered, before they are checked.

    :param kind: Service, repair or inspection.
    :param status: Where it stands.
    :param description: Damage or work, required.
    :param reported_on: Day it was reported or planned, today when empty.
    :param done_on: Day it was finished, required for finished records.
    :param result: What came out of it.
    :param provider: Company or person who did the work.
    :param invoice_number: Number of the invoice.
    :param cost: Euros with cents.
    :param next_due_on: Next inspection as agreed, before the interval.
    :param note: Free note.
    :param check_kind: Kind of inspection from the list of the category (#488), only kept for
        inspections.
    """

    kind: MaintenanceKind
    status: MaintenanceStatus
    description: str
    reported_on: date | None = None
    done_on: date | None = None
    result: str | None = None
    provider: str | None = None
    invoice_number: str | None = None
    cost: Decimal | None = None
    next_due_on: date | None = None
    note: str | None = None
    check_kind: str | None = None


@dataclass(frozen=True)
class Report:
    """Who reported a record under "Meine Ausrüstung" and what (#425).

    :param kind: Damage or loss.
    :param membership: Membership of the member, in the group that issued the item.
    """

    kind: ReportKind
    membership: Membership


@dataclass(frozen=True)
class Reporter:
    """Who reported a record, as those who look after the item may see it (#425).

    :param name: Display name of the member; ``None`` for a member of another group, whose name
        stays with that group like the recipient of its loans, and once the member is gone.
    :param group_name: Name of the partner group the member belongs to, ``None`` for the own.
    """

    name: str | None
    group_name: str | None

    @property
    def text(self) -> str:
        """Says who reported it, for pages.

        :return: e.g. ``Erika Muster``, ``ein Mitglied von Jugendkapelle`` or ``ein Mitglied``.
        """
        if self.name is not None:
            return self.name
        if self.group_name is not None:
            return _("ein Mitglied von {group}").format(group=self.group_name)
        return _("ein Mitglied")


def with_reporter() -> Load:
    """Loads the reporting membership with user and group, for ``reporter_of`` on many records.

    :return: Loader option for a query of records; one query each instead of one per record.
    """
    return selectinload(InventoryMaintenance.reported_by).options(
        selectinload(Membership.user), selectinload(Membership.group)
    )


def reporter_of(record: InventoryMaintenance) -> Reporter | None:
    """Tells who reported a record, without the name of a member of another group.

    :param record: The record; its membership and their user load when needed, for many records
        load them with ``with_reporter``.
    :return: The reporter, ``None`` for a record entered by those who look after the item.
    """
    if record.report_kind is None:
        return None
    membership = record.reported_by
    if membership is None:
        return Reporter(None, None)
    if membership.group_id != record.group_id:
        return Reporter(None, membership.group.name)
    return Reporter(membership.user.display_name, None)


@dataclass(frozen=True)
class CheckState:
    """What an item needs, as far as maintenance goes.

    :param next_check_on: Day of the next inspection, ``None`` without an interval or date.
    :param never_checked: Whether it has an interval but no inspection yet.
    :param repair: Status of the repair that keeps the item out, ``None`` without one;
        ``in_progress`` wins over ``open`` when an item has both (#654).
    """

    next_check_on: date | None = None
    never_checked: bool = False
    repair: MaintenanceStatus | None = None

    @property
    def in_repair(self) -> bool:
        """Tells whether a repair is open or in progress (the filter and the API ``in_repair``)."""
        return self.repair is not None

    def due(self, day: date | None = None) -> str | None:
        """Tells how urgent the next inspection is.

        :param day: The day to compare with, today when empty.
        :return: ``overdue``, ``due`` (within ``DUE_SOON_DAYS`` or never checked) or ``None``.
        """
        day = day or today()
        if self.never_checked:
            return "due"
        if self.next_check_on is None:
            return None
        if self.next_check_on < day:
            return "overdue"
        if self.next_check_on <= day + timedelta(days=DUE_SOON_DAYS):
            return "due"
        return None


def add_months(day: date, months: int) -> date:
    """Adds whole months to a day, the end of a shorter month for the 31st.

    :param day: Start day.
    :param months: Months to add.
    :return: The day ``months`` later.
    """
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _text(value: str | None, key: str, label: str) -> str | None:
    """Cleans an optional text of a record.

    :param value: Text entered.
    :param key: Field name, also the key of ``MAX_LENGTHS``.
    :param label: German name for the message.
    :return: The text without surrounding blanks, ``None`` when empty.
    :raises InventoryError: for a text that is too long.
    """
    text = (value or "").strip() or None
    limit = MAX_LENGTHS.get(key, MAX_NOTE_LENGTH)
    if text is not None and len(text) > limit:
        raise InventoryError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field=key,
        )
    return text


def checks_enabled(category: InventoryCategory | None) -> bool:
    """Tells whether the items of a category are inspected at all (#488).

    :param category: The category of an item, ``None`` for none.
    :return: ``True`` when the category lists kinds or intervals of inspection.
    """
    return category is not None and bool(category.check_kinds or category.check_intervals)


def record_kinds(item: InventoryItem) -> list[str]:
    """Lists the kinds of inspection a record of an item may name (#488).

    :param item: The item, its category is loaded when needed.
    :return: The kinds of its category, empty without category or kinds.
    """
    return kinds_of(item.category)


def _apply(
    record: InventoryMaintenance,
    values: MaintenanceValues,
    category: InventoryCategory | None = None,
) -> None:
    """Checks the values and writes them into the record.

    :param record: The record, new or loaded.
    :param values: Entered values.
    :param category: Category of the item, whose kinds of inspection the record may name.
    :raises InventoryError: for any value a record cannot take, naming its field.
    """
    description = _text(values.description, "description", _("Die Beschreibung"))
    if description is None:
        raise InventoryError(_("Bitte beschreiben, worum es geht."), field="description")
    now = today()
    reported_on = values.reported_on or now
    if reported_on > now:
        raise InventoryError(_("Das Meldedatum liegt in der Zukunft."), field="reported_on")
    done_on = values.done_on
    if values.status == MaintenanceStatus.DONE:
        if done_on is None:
            raise InventoryError(_("Bitte angeben, wann es erledigt wurde."), field="done_on")
    elif done_on is not None:
        raise InventoryError(_("Nur erledigte Einträge haben ein Erledigt-Datum."), field="done_on")
    if done_on is not None:
        if done_on > now:
            raise InventoryError(_("Das Erledigt-Datum liegt in der Zukunft."), field="done_on")
        if done_on < reported_on:
            raise InventoryError(_("Erledigt kann nicht vor der Meldung liegen."), field="done_on")
    check_days(
        InventoryError,
        record,
        reported_on=reported_on,
        done_on=done_on,
        next_due_on=values.next_due_on,
    )
    if values.cost is not None and not Decimal(0) <= values.cost <= MAX_COST:
        raise InventoryError(
            _("Die Kosten müssen zwischen 0 und 99.999.999,99 € liegen."), field="cost"
        )
    # Every text is checked before the first value is written, so a rejected entry leaves the
    # record as it was
    result = _text(values.result, "result", _("Das Ergebnis"))
    provider = _text(values.provider, "provider", _("Die Firma"))
    invoice_number = _text(values.invoice_number, "invoice_number", _("Die Rechnungsnummer"))
    note = _text(values.note, "note", _("Die Notiz"))
    # Only an inspection names its kind; another kind of record drops it
    check_kind = check_record_kind(
        category,
        values.check_kind if values.kind == MaintenanceKind.INSPECTION else None,
        record.check_kind,
    )
    record.kind = values.kind
    record.status = values.status
    record.description = description
    record.reported_on = reported_on
    record.done_on = done_on
    record.result = result
    record.provider = provider
    record.invoice_number = invoice_number
    record.cost = values.cost
    record.next_due_on = values.next_due_on
    record.note = note
    record.check_kind = check_kind


@any_day()
def check_values(values: MaintenanceValues) -> None:
    """Checks the values of a record without writing anything, for the dry run of the import.

    :param values: Values as read from a file.
    :raises InventoryError: for any value a record cannot take, like ``create_record``; the
        import names no kind of inspection.
    """
    _apply(InventoryMaintenance(), values)


def _shown(name: str, value: Any) -> Any:
    """Turns a stored value of a record into what the history keeps.

    Kind and status stay keys and costs decimal text (#581); ``history_text`` names them in the
    language of the reader, also the German labels and amounts of older events.

    :param name: Column name.
    :param value: Stored value.
    :return: The value made JSON-compatible (keys, days as ISO text, amounts as decimal text).
    """
    return jsonable(value)


def _summary(record: InventoryMaintenance) -> dict[str, Any]:
    """Collects what the history remembers of a record.

    :param record: The record.
    :return: Kind, work, status and, when set, day finished, company and cost.
    """
    data = {
        "kind": _shown("kind", record.kind),
        "description": record.description,
        "status": _shown("status", record.status),
    }
    for name in ("check_kind", "done_on", "provider", "cost"):
        value = getattr(record, name)
        if value is not None:
            data[name] = _shown(name, value)
    return data


def _snapshot(record: InventoryMaintenance) -> dict[str, Any]:
    """Reads every field of a record shown in the history.

    :param record: The record.
    :return: Shown value by field name.
    """
    return {name: _shown(name, getattr(record, name)) for name in HISTORY_FIELDS}


def _record_history(
    db: Session, item: InventoryItem, record: InventoryMaintenance, event_name: str, **extra: Any
) -> None:
    """Adds an event about a record to the history of its item.

    :param db: Database session.
    :param item: The item.
    :param record: The record.
    :param event_name: ``maintenance_added``, ``maintenance_changed``, ``maintenance_deleted`` or
        ``damage_reported``.
    :param extra: More details, e.g. the changed fields.
    """
    record_event(
        db,
        group_id=item.group_id,
        kind=ITEM_LOAN_KIND,
        object_id=item.id,
        event=event_name,
        data={**_summary(record), **extra},
    )


def _update_last_check(item: InventoryItem, record: InventoryMaintenance) -> None:
    """Moves the last inspection of the item forward to a finished service or inspection.

    :param item: The item.
    :param record: The record just written.
    """
    if record.kind not in CHECKING_KINDS or record.done_on is None:
        return
    if item.last_checked_on is None or item.last_checked_on < record.done_on:
        item.last_checked_on = record.done_on


def records_of(db: Session, item: InventoryItem) -> list[InventoryMaintenance]:
    """Lists the records of an item, open ones first, then the newest.

    :param db: Database session.
    :param item: The item, already checked against the group.
    :return: The records, with their reporting members loaded for ``reporter_of``.
    """
    rows = db.scalars(
        select(InventoryMaintenance)
        .options(with_reporter())
        .where(InventoryMaintenance.item_id == item.id)
        .order_by(
            InventoryMaintenance.reported_on.desc(),
            InventoryMaintenance.created_at.desc(),
            InventoryMaintenance.id.desc(),
        )
    ).all()
    return sorted(rows, key=lambda record: record.status not in OPEN_STATUSES)


def record_in_group(db: Session, group: Group, record_id: uuid.UUID) -> InventoryMaintenance:
    """Loads a record of the group.

    :param db: Database session.
    :param group: The primary group of the item.
    :param record_id: Id of the record.
    :return: The record.
    :raises LookupError: for a record of another group or none at all.
    """
    record = db.scalar(
        select(InventoryMaintenance).where(
            InventoryMaintenance.id == record_id, InventoryMaintenance.group_id == group.id
        )
    )
    if record is None:
        raise LookupError(record_id)
    return record


def create_record(
    db: Session, item: InventoryItem, values: MaintenanceValues, *, report: Report | None = None
) -> InventoryMaintenance:
    """Adds a record to an item of the group.

    :param db: Database session, the caller commits.
    :param item: An own item of the group, not a shared one; for a report the item issued to the
        member, which may be shared with the group that issued it.
    :param values: Entered values.
    :param report: Who reported it under "Meine Ausrüstung" (#425), ``None`` for a record of
        those who look after the item.
    :return: The new record.
    :raises InventoryError: for any value a record cannot take, or a retired item.
    """
    if item.retired_on is not None:
        raise coded(
            InventoryError(_("Ausgesonderte Gegenstände bekommen keine Einträge mehr.")), "closed"
        )
    record = InventoryMaintenance(id=uuid.uuid4(), group_id=item.group_id, item_id=item.id)
    _apply(record, values, item.category)
    if report is not None:
        record.report_kind = report.kind
        record.reported_by_membership_id = report.membership.id
        record.reported_by = report.membership
        # The member's words stay as sent, whatever is added to the work later
        record.report_text = record.description
    db.add(record)
    _update_last_check(item, record)
    if report is None:
        _record_history(db, item, record, "maintenance_added")
    else:
        _record_history(db, item, record, "damage_reported", **_report_data(record, report))
    db.flush()
    return record


def _report_data(record: InventoryMaintenance, report: Report) -> dict[str, Any]:
    """Collects what the history keeps about a report of a member (#425).

    Like a loan of a partner group, the history of the owner names the partner group, not the
    member.

    :param record: The new record.
    :param report: Who reported it.
    :return: Kind of the report and either the member's name or the partner group.
    """
    # The key; the history names it in the language of the reader (#581)
    data: dict[str, Any] = {"report": report.kind.value}
    if report.membership.group_id == record.group_id:
        data["reported_by"] = report.membership.user.display_name
    else:
        data["lending_group"] = report.membership.group.name
    return data


def update_record(
    db: Session, record: InventoryMaintenance, values: MaintenanceValues
) -> InventoryMaintenance:
    """Changes a record; a finished service may move the last inspection forward.

    :param db: Database session, the caller commits.
    :param record: The record, loaded with ``record_in_group``.
    :param values: All values of the record, as in the form.
    :return: The record.
    :raises InventoryError: for any value a record cannot take.
    """
    item = db.get(InventoryItem, record.item_id)
    assert item is not None
    before = _snapshot(record)
    _apply(record, values, item.category)
    after = _snapshot(record)
    changes = {
        f"maintenance.{name}": [before[name], after[name]]
        for name in HISTORY_FIELDS
        if before[name] != after[name]
    }
    if changes:
        _update_last_check(item, record)
        _record_history(db, item, record, "maintenance_changed", changes=changes)
    db.flush()
    return record


def delete_record(db: Session, record: InventoryMaintenance) -> None:
    """Deletes a record made by mistake; the history keeps what it was.

    The last inspection of the item stays as it is, it may have been entered by hand.

    :param db: Database session, the caller commits.
    :param record: The record, loaded with ``record_in_group``.
    """
    item = db.get(InventoryItem, record.item_id)
    assert item is not None
    _record_history(db, item, record, "maintenance_deleted")
    db.delete(record)
    db.flush()


def interval_of(item: InventoryItem) -> int | None:
    """Finds the months between two inspections of an item.

    :param item: The item, its category is loaded when needed.
    :return: The interval of the item, else of its category; ``None`` without one, and always
        for an item whose category does not inspect (#488, ``checks_enabled``).
    """
    category: InventoryCategory | None = item.category
    if not checks_enabled(category):
        return None
    assert category is not None
    if item.check_interval_months is not None:
        return item.check_interval_months
    return category.check_interval_months


def check_states(db: Session, items: Iterable[InventoryItem]) -> dict[uuid.UUID, CheckState]:
    """Works out next inspection and repair state of several items with three queries.

    :param db: Database session.
    :param items: Items already loaded through ``visible_items`` or ``item_for_group``.
    :return: State by item id, for every item given.
    """
    items = list(items)
    ids = [item.id for item in items]
    if not ids:
        return {}
    in_repair = repair_items(db, ids)
    # Held until the loop ends: the session keeps loaded objects only weakly, and ``item.category``
    # finds them there instead of loading each category on its own (#376); every item needs its
    # category, which says whether it is inspected at all (#488)
    categories = _categories_for_intervals(db, items)
    # The latest finished record of each item, for an agreed next inspection. DISTINCT ON keeps
    # only that one per item instead of every inspection of past years (#376); descending, so a
    # record without a day still wins as it did in ascending order with the last one kept
    latest: dict[uuid.UUID, InventoryMaintenance] = {
        record.item_id: record
        for record in db.scalars(
            select(InventoryMaintenance)
            .where(
                InventoryMaintenance.item_id.in_(ids),
                InventoryMaintenance.status == MaintenanceStatus.DONE,
                InventoryMaintenance.kind.in_(CHECKING_KINDS),
            )
            .distinct(InventoryMaintenance.item_id)
            .order_by(
                InventoryMaintenance.item_id,
                InventoryMaintenance.done_on.desc(),
                InventoryMaintenance.created_at.desc(),
                InventoryMaintenance.id.desc(),
            )
        )
    }
    states: dict[uuid.UUID, CheckState] = {}
    for item in items:
        states[item.id] = _state(item, latest.get(item.id), in_repair.get(item.id))
    del categories
    return states


def _categories_for_intervals(db: Session, items: list[InventoryItem]) -> list[InventoryCategory]:
    """Loads in one query the categories of the items: inspection switch and default interval.

    :param db: Database session.
    :param items: The items whose states are worked out.
    :return: The categories; the caller holds them while it reads ``item.category``.
    """
    ids = {item.category_id for item in items if item.category_id is not None}
    if not ids:
        return []
    return list(db.scalars(select(InventoryCategory).where(InventoryCategory.id.in_(ids))))


def _state(
    item: InventoryItem, latest: InventoryMaintenance | None, repair: MaintenanceStatus | None
) -> CheckState:
    """Works out the state of one item.

    :param item: The item.
    :param latest: Its latest finished service or inspection, if any.
    :param repair: Status of its open repair, ``None`` without one.
    :return: The state; only the repair for an item whose category does not inspect (#488).
    """
    if not checks_enabled(item.category):
        return CheckState(repair=repair)
    agreed = None
    # An inspection entered by hand after the record makes the agreed date stale
    if (
        latest is not None
        and latest.next_due_on is not None
        and latest.done_on is not None
        and (item.last_checked_on is None or item.last_checked_on <= latest.done_on)
    ):
        agreed = latest.next_due_on
    if agreed is not None:
        return CheckState(next_check_on=agreed, repair=repair)
    months = interval_of(item)
    if months is None:
        return CheckState(repair=repair)
    if item.last_checked_on is None:
        return CheckState(never_checked=True, repair=repair)
    return CheckState(next_check_on=add_months(item.last_checked_on, months), repair=repair)


def repair_items(
    db: Session, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, MaintenanceStatus]:
    """Tells which of several items are in repair and how far the repair is.

    A dict works like the set of ids it replaces (``in``, iteration), and says on top whether the
    repair is only reported (``open``) or under way (``in_progress``, which wins) (#654).

    :param db: Database session.
    :param item_ids: Ids of items already loaded through ``visible_items``.
    :return: Status by id for the items with an open or running repair.
    """
    if not item_ids:
        return {}
    found: dict[uuid.UUID, MaintenanceStatus] = {}
    rows = db.execute(
        select(InventoryMaintenance.item_id, InventoryMaintenance.status).where(
            InventoryMaintenance.item_id.in_(list(item_ids)),
            InventoryMaintenance.kind == MaintenanceKind.REPAIR,
            InventoryMaintenance.status.in_(OPEN_STATUSES),
        )
    )
    for item_id, status in rows:
        if found.get(item_id) != MaintenanceStatus.IN_PROGRESS:
            found[item_id] = MaintenanceStatus(status)
    return found


@dataclass(frozen=True)
class DueEntry:
    """One item of the list "Fällig".

    :param item: The item.
    :param state: Its state.
    :param urgency: ``overdue`` or ``due``, ``None`` when only in repair.
    """

    item: InventoryItem
    state: CheckState
    urgency: str | None


@dataclass(frozen=True)
class CostRow:
    """Costs of maintenance records in one month or category.

    :param label: Month ("März 2026") or category name.
    :param total: Sum in euros.
    :param count: Number of records with a cost.
    """

    label: str
    total: Decimal
    count: int


MONTH_NAMES = (
    _l("Januar"),
    _l("Februar"),
    _l("März"),
    _l("April"),
    _l("Mai"),
    _l("Juni"),
    _l("Juli"),
    _l("August"),
    _l("September"),
    _l("Oktober"),
    _l("November"),
    _l("Dezember"),
)
# Label of the items without category in the costs
NO_CATEGORY = N_("Ohne Kategorie")


def due_entries(db: Session, items: Iterable[InventoryItem]) -> list[DueEntry]:
    """Picks the items whose inspection is due or overdue, or that are in repair.

    :param db: Database session.
    :param items: Own items in use of the group, loaded through ``visible_items``.
    :return: Overdue first, then due, then only in repair; each by next inspection and number.
    """
    items = list(items)
    states = check_states(db, items)
    now = today()
    picked = []
    for item in items:
        state = states[item.id]
        urgency = state.due(now)
        if urgency is not None or state.in_repair:
            picked.append(DueEntry(item, state, urgency))
    order = {"overdue": 0, "due": 1, None: 2}
    return sorted(
        picked,
        key=lambda entry: (
            order[entry.urgency],
            entry.state.next_check_on or date.min,
            entry.item.number.lower(),
        ),
    )


def costs_of_year(
    db: Session, group: Group, year: int
) -> tuple[list[CostRow], list[CostRow], Decimal]:
    """Sums the costs of the records of a group in one year, by month and by category.

    A record counts in the month it was finished, an open one in the month it was reported.

    :param db: Database session.
    :param group: The primary group.
    :param year: The year.
    :return: Rows per month (only months with costs, in order), rows per category (largest
        first) and the total.
    """
    counted_on = func.coalesce(InventoryMaintenance.done_on, InventoryMaintenance.reported_on)
    rows = db.execute(
        select(InventoryMaintenance, InventoryItem)
        .join(InventoryItem, InventoryItem.id == InventoryMaintenance.item_id)
        .where(
            InventoryMaintenance.group_id == group.id,
            InventoryMaintenance.cost.is_not(None),
            extract("year", counted_on) == year,
        )
        .options(joinedload(InventoryItem.category))
    ).all()
    months: dict[int, list[Decimal]] = defaultdict(list)
    by_category: dict[str, list[Decimal]] = defaultdict(list)
    for record, item in rows:
        day = record.done_on or record.reported_on
        months[day.month].append(record.cost)
        category = item.category
        by_category[category.name if category is not None else _(NO_CATEGORY)].append(record.cost)
    month_rows = [
        CostRow(f"{MONTH_NAMES[month - 1]} {year}", sum(costs, Decimal(0)), len(costs))
        for month, costs in sorted(months.items())
    ]
    category_rows = sorted(
        (CostRow(name, sum(costs, Decimal(0)), len(costs)) for name, costs in by_category.items()),
        key=lambda row: (-row.total, row.label.lower()),
    )
    total = sum((row.total for row in month_rows), Decimal(0))
    return month_rows, category_rows, total


@event.listens_for(InventoryMaintenance, "after_insert")
@event.listens_for(InventoryMaintenance, "after_update")
@event.listens_for(InventoryMaintenance, "after_delete")
def maintenance_changes_item(mapper, connection, target: InventoryMaintenance) -> None:  # noqa: ANN001
    """Gives the item of a changed record the next change number, for the offline sync.

    :param mapper: Mapper of the record (unused).
    :param connection: Connection of the flush.
    :param target: The record.
    """
    mark_item_changed(connection, target.item_id)
