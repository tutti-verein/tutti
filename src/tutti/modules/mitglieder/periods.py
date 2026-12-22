# SPDX-License-Identifier: AGPL-3.0-or-later
"""Services for the histories of a person (#712): status, areas, functions and instruments.

Each history is a list of periods with a start day and an optional end day (open = still running).
This module adds, changes and deletes one period, switches from one value to the next ("Wechsel"),
and assigns or ends a status or area for many people at once. The rules:

- The end day does not lie before the start day (``register.validate_period``).
- The value belongs to the club of the person and has the right kind (a status for a status
  period, ...); when a period is added or its value changed the value must not be archived. An
  instrument comes from the shared catalog.
- Two periods of the same value that overlap are allowed (a person may be re-entered), but the
  answer carries a warning so that a typing error does not go unseen.
- A switch ends the running period the day before the cut-off day and starts the new one on the
  cut-off day, so there is neither a gap nor an overlap between them.

Every change writes an event to the history of the person (``history.py``): the name of the value
and the days, never the remark, which is only marked as changed. Nothing here commits; the caller
owns the transaction. Texts of the refusals are German and meant for the user.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.models import (
    Instrument,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.access_links import revoke_link
from tutti.modules.mitglieder.active_years import ActiveYears, active_years
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.membership_sync import sync_person
from tutti.modules.mitglieder.people import RegisterPersonError, display_name
from tutti.modules.mitglieder.register import NON_MEMBER_STATUSES, running_on, validate_period

__all__ = [
    "BULK_KINDS",
    "KINDS",
    "MAX_BULK",
    "ActiveYears",
    "BulkResult",
    "PeriodItem",
    "PeriodResult",
    "active_years",
    "add_period",
    "bulk_assign",
    "bulk_end",
    "delete_period",
    "find_instrument_by_name",
    "find_period",
    "period_item",
    "switch_period",
    "update_period",
]

# The four histories of a person, as the API and the pages name them
KINDS = ("status", "areas", "functions", "instruments")
# Histories a bulk action may change (statuses and areas; functions and instruments are single)
BULK_KINDS = ("status", "areas")
# People one bulk action takes at most
MAX_BULK = 500
MAX_REMARK = 255
MAX_RANK = 99


@dataclass(frozen=True)
class _Spec:
    """What differs between the four histories.

    :param model: Period model.
    :param value_kind: Kind of value list the periods point at, ``None`` for the instrument catalog.
    :param event_key: Key of the history entry in the event of the person.
    """

    model: type
    value_kind: ValueKind | None
    event_key: str


_SPECS = {
    "status": _Spec(RegisterStatusPeriod, ValueKind.STATUS, "statuses"),
    "areas": _Spec(RegisterAreaPeriod, ValueKind.AREA, "areas"),
    "functions": _Spec(RegisterFunctionPeriod, ValueKind.FUNCTION, "functions"),
    "instruments": _Spec(RegisterInstrument, None, "instruments"),
}


@dataclass(frozen=True)
class PeriodItem:
    """A period of one of the four histories as the API and the pages show it.

    :param id: Id of the period.
    :param kind: One of ``KINDS``.
    :param value_id: The status, area or function value; ``None`` for an instrument.
    :param instrument_id: The catalog instrument; ``None`` for the other histories.
    :param name: Name of the value or instrument.
    :param valid_from: Start day, ``None`` only for an instrument ("from the beginning").
    :param valid_to: End day, ``None`` while it runs.
    :param remark: Free text, empty for none.
    :param current: Holds today.
    :param counts_for_honours: Only for a status.
    :param rank: Only for an instrument, 1 is the main instrument.
    """

    id: uuid.UUID
    kind: str
    value_id: uuid.UUID | None
    instrument_id: uuid.UUID | None
    name: str
    valid_from: date | None
    valid_to: date | None
    remark: str
    current: bool
    counts_for_honours: bool | None = None
    rank: int | None = None


@dataclass
class PeriodResult:
    """Outcome of adding, changing or switching a period.

    :param period: The period as it is now.
    :param ended: Only for a switch: the period that was ended, ``None`` when none ran.
    :param warnings: German texts about overlaps with a period of the same value.
    """

    period: PeriodItem
    ended: PeriodItem | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BulkResult:
    """Outcome of a bulk action for one person.

    :param person_id: The id that was asked for.
    :param name: Name of the person, ``None`` for an unknown id.
    :param ok: The change was made (or would be, in a dry run).
    :param reason: German text why the person was skipped, ``None`` when ``ok``.
    :param warnings: Overlap warnings of an assigned period.
    """

    person_id: uuid.UUID
    name: str | None
    ok: bool
    reason: str | None = None
    warnings: list[str] = field(default_factory=list)


def _spec(kind: str) -> _Spec:
    """Looks up one history.

    :param kind: One of ``KINDS``.
    :return: Its description.
    :raises RegisterPersonError: 422 for an unknown kind.
    """
    spec = _SPECS.get(kind)
    if spec is None:
        raise RegisterPersonError(_("Unbekannter Verlauf."), 422)
    return spec


def _ref_column(spec: _Spec) -> Any:
    """Names the column that holds the value of a period.

    :param spec: The history.
    :return: ``instrument_id`` for instruments, else ``value_id``.
    """
    return spec.model.instrument_id if spec.value_kind is None else spec.model.value_id


def _ref_of(row: Any) -> uuid.UUID:
    """Reads the value (or instrument) a period points at.

    :param row: A period row.
    :return: The id of the value or catalog instrument.
    """
    return row.instrument_id if isinstance(row, RegisterInstrument) else row.value_id


def find_instrument_by_name(db: Session, name: str) -> Instrument:
    """Finds an instrument of the catalog by its name, ignoring case.

    :param db: Database session.
    :param name: Name as the catalog shows it.
    :return: The instrument.
    :raises RegisterPersonError: 404 when the catalog has no such instrument.
    """
    found = db.scalar(select(Instrument).where(func.lower(Instrument.name) == name.strip().lower()))
    if found is None:
        raise RegisterPersonError("", 404)
    return found


def _check_ref(
    db: Session, account_id: uuid.UUID, spec: _Spec, ref_id: uuid.UUID | None, *, fresh: bool
) -> str:
    """Checks the value or instrument of a period and names it.

    :param db: Database session.
    :param account_id: The club.
    :param spec: The history.
    :param ref_id: Id of the value or catalog instrument.
    :param fresh: The value is new on the period (added or changed); an archived value is
        refused then, but stays on a period that keeps it.
    :return: The name of the value or instrument.
    :raises RegisterPersonError: 422 without a value, 404 for a value of another club, of
        another kind or an unknown instrument, 422 for an archived value.
    """
    if ref_id is None:
        raise RegisterPersonError(
            _("Es fehlt der Wert."),
            422,
            field="instrument_id" if spec.value_kind is None else "value_id",
        )
    if spec.value_kind is None:
        instrument = db.get(Instrument, ref_id)
        if instrument is None:
            raise RegisterPersonError("", 404)
        return instrument.name
    value = db.get(RegisterValue, ref_id)
    if value is None or value.account_id != account_id or value.kind != spec.value_kind:
        raise RegisterPersonError("", 404)
    if fresh and value.archived:
        raise RegisterPersonError(_("Dieser Wert ist archiviert."), 422, field="value_id")
    return value.name


def _name_of(db: Session, spec: _Spec, ref_id: uuid.UUID) -> str:
    """Reads the name of the value or instrument a stored period points at.

    :param db: Database session.
    :param spec: The history.
    :param ref_id: Id of the value or catalog instrument.
    :return: Its name.
    """
    model = Instrument if spec.value_kind is None else RegisterValue
    return db.scalar(select(model.name).where(model.id == ref_id)) or ""


def _clean_remark(remark: str | None) -> str:
    """Trims a remark and checks its length.

    :param remark: Text or ``None``.
    :return: The trimmed text, empty for ``None``.
    :raises RegisterPersonError: 422 for a text over 255 characters.
    """
    text = (remark or "").strip()
    if len(text) > MAX_REMARK:
        raise RegisterPersonError(
            _("Die Bemerkung ist zu lang (höchstens %(max)d Zeichen).") % {"max": MAX_REMARK},
            422,
            field="remark",
        )
    return text


def _check_rank(rank: int | None) -> None:
    """Checks the rank of an instrument.

    :param rank: Rank or ``None``.
    :raises RegisterPersonError: 422 outside 1 to 99.
    """
    if rank is not None and not 1 <= rank <= MAX_RANK:
        raise RegisterPersonError(
            _("Der Rang muss zwischen 1 und %(max)d liegen.") % {"max": MAX_RANK}, 422, field="rank"
        )


def _check_days(valid_from: date | None, valid_to: date | None, *, needs_start: bool) -> None:
    """Checks the two days of a period.

    :param valid_from: Start day.
    :param valid_to: End day.
    :param needs_start: Whether a start day is required (all but instruments).
    :raises RegisterPersonError: 422 for a missing start or an end before the start.
    """
    if needs_start and valid_from is None:
        raise RegisterPersonError(_("Es fehlt das Startdatum."), 422, field="valid_from")
    try:
        validate_period(valid_from, valid_to)
    except ValueError as error:
        raise RegisterPersonError(str(error), 422, field="valid_to") from error


def _to_item(db: Session, kind: str, row: Any, name: str | None = None) -> PeriodItem:
    """Describes a stored period.

    :param db: Database session.
    :param kind: One of ``KINDS``.
    :param row: The period row.
    :param name: Name of the value when the caller knows it, else it is read.
    :return: The item.
    """
    spec = _SPECS[kind]
    day = today()
    instrument = spec.value_kind is None
    return PeriodItem(
        id=row.id,
        kind=kind,
        value_id=None if instrument else row.value_id,
        instrument_id=row.instrument_id if instrument else None,
        name=name if name is not None else _name_of(db, spec, _ref_of(row)),
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        remark=row.remark,
        current=(row.valid_from is None or row.valid_from <= day)
        and (row.valid_to is None or row.valid_to >= day),
        counts_for_honours=row.counts_for_honours if kind == "status" else None,
        rank=row.rank if instrument else None,
    )


def period_item(db: Session, kind: str, row: Any) -> PeriodItem:
    """Describes a stored period for the API and the pages.

    :param db: Database session.
    :param kind: One of ``KINDS``.
    :param row: The period row.
    :return: The item with the name of its value.
    :raises RegisterPersonError: 422 for an unknown kind.
    """
    _spec(kind)
    return _to_item(db, kind, row)


def find_period(db: Session, person: RegisterPerson, kind: str, period_id: uuid.UUID) -> Any:
    """Loads a period of a person.

    :param db: Database session.
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param period_id: Id of the period.
    :return: The period row.
    :raises RegisterPersonError: 404 when the person has no such period, 422 for an unknown kind.
    """
    row = db.get(_spec(kind).model, period_id)
    if row is None or row.person_id != person.id:
        raise RegisterPersonError("", 404)
    return row


def _overlap_warnings(
    db: Session,
    spec: _Spec,
    person: RegisterPerson,
    ref_id: uuid.UUID,
    valid_from: date | None,
    valid_to: date | None,
    exclude_id: uuid.UUID | None = None,
) -> list[str]:
    """Finds periods of the same value that overlap the given days and words a warning for each.

    A missing start (instruments) counts as "from the beginning", a missing end as "no end".

    :param db: Database session.
    :param spec: The history.
    :param person: The person.
    :param ref_id: The value or instrument.
    :param valid_from: Start day.
    :param valid_to: End day.
    :param exclude_id: The period being changed.
    :return: German warnings, oldest overlapping period first.
    """
    model = spec.model
    query = select(model).where(model.person_id == person.id, _ref_column(spec) == ref_id)
    if valid_to is not None:
        query = query.where(model.valid_from.is_(None) | (model.valid_from <= valid_to))
    if valid_from is not None:
        query = query.where(model.valid_to.is_(None) | (model.valid_to >= valid_from))
    if exclude_id is not None:
        query = query.where(model.id != exclude_id)
    return [
        _("Überschneidet sich mit einem Zeitraum desselben Werts (%(span)s).")
        % {"span": _warning_span(other.valid_from, other.valid_to)}
        for other in db.scalars(query.order_by(model.valid_from.asc().nulls_first()))
    ]


def _warning_span(valid_from: date | None, valid_to: date | None) -> str:
    """Words the days of an overlapping period for a warning, in the date format of the language.

    :param valid_from: Start day, ``None`` for "from the beginning".
    :param valid_to: End day, ``None`` for an open end.
    :return: ``01.01.2020 bis 31.12.2020``, ``seit 01.01.2020 (offen)`` or ``bis 31.12.2020``.
    """
    if valid_to is None:
        if valid_from is None:
            return _("offen")
        return _("seit %(start)s (offen)") % {"start": format_day(valid_from)}
    if valid_from is None:
        return _("bis %(end)s") % {"end": format_day(valid_to)}
    return _("%(start)s bis %(end)s") % {
        "start": format_day(valid_from),
        "end": format_day(valid_to),
    }


def _span(valid_from: date | None, valid_to: date | None) -> str:
    """Words the days of a period for the history.

    :param valid_from: Start day.
    :param valid_to: End day.
    :return: ``2024-01-01 – 2025-03-01``, an open end stays empty, ``""`` without any day.
    """
    if valid_from is None and valid_to is None:
        return ""
    start = valid_from.isoformat() if valid_from else ""
    end = valid_to.isoformat() if valid_to else ""
    return f"{start} – {end}".strip()


def _describe(name: str, valid_from: date | None, valid_to: date | None) -> str:
    """Words one period for the history: the name of the value and its days, never the remark.

    :param name: Name of the value or instrument.
    :param valid_from: Start day.
    :param valid_to: End day.
    :return: ``Aktiv (2024-01-01 –)``.
    """
    span = _span(valid_from, valid_to)
    return f"{name} ({span})" if span else name


def _log(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    spec: _Spec,
    before: str | None,
    after: str | None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Writes the change of a history to the history of the person.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param spec: The history.
    :param before: Description of the period before, ``None`` when it is new.
    :param after: Description of the period after, ``None`` when it is gone.
    :param extra: More changed fields (``period_remark``, ``counts_for_honours``, ...).
    """
    data: dict[str, Any] = dict(extra or {})
    if before != after:
        data[spec.event_key] = [before, after]
    if not data:
        return
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data=data,
    )


def _next_rank(db: Session, person: RegisterPerson) -> int:
    """Proposes the rank of a new instrument: one behind the lowest-ranking one.

    :param db: Database session.
    :param person: The person.
    :return: ``1`` for a person without instruments, else the largest rank plus one.
    """
    largest = db.scalar(
        select(func.max(RegisterInstrument.rank)).where(RegisterInstrument.person_id == person.id)
    )
    return 1 if largest is None else min(largest + 1, MAX_RANK)


def _resync(db: Session, person: RegisterPerson, kind: str) -> None:
    """Brings the memberships and roles of a linked person up to date after a change (#713, #714).

    The area history decides which groups a person belongs to and the function history which
    roles they hold there; the other histories and people without a login change nothing.

    :param db: Database session; flushed, not committed.
    :param person: The person whose history changed.
    :param kind: One of ``KINDS``.
    """
    if kind in ("areas", "functions") and person.user_id is not None:
        sync_person(db, person)


# Statuses that end the membership: everything else of the person ends with them (#724)
LEAVING_STATUSES = frozenset({"ausgetreten", "verstorben"})


def _apply_exit(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    day: date,
    last_day: date | None,
    keep: uuid.UUID,
) -> None:
    """Ends everything of a person who leaves the club or dies (#724).

    Every other status, area and function that runs on the day gets the day before as its end,
    one that would only begin on or after the day (and not after the end of the leaving status,
    so a re-entry stays) is deleted, so the memberships and roles that follow the card index
    (#713, #714) end with it. The open access links are revoked once the day has come (a leaving
    in the future changes nothing before). Periods of a leaving status itself and the instruments
    stay. Every change goes to the history.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param day: First day of the leaving status.
    :param last_day: Last day of the leaving status, ``None`` while it runs.
    :param keep: Id of the leaving period itself.
    """
    end = day - timedelta(days=1)
    for kind in ("status", "areas", "functions"):
        spec = _SPECS[kind]
        for row in db.scalars(
            select(spec.model).where(spec.model.person_id == person.id, spec.model.id != keep)
        ).all():
            name = _name_of(db, spec, _ref_of(row))
            if kind == "status" and name.casefold() in LEAVING_STATUSES:
                continue
            before = _describe(name, row.valid_from, row.valid_to)
            if last_day is not None and row.valid_from is not None and row.valid_from > last_day:
                continue
            if row.valid_from is not None and row.valid_from >= day:
                db.delete(row)
                db.flush()
                _log(db, ctx, person, spec, before, None)
            elif row.valid_to is None or row.valid_to > end:
                row.valid_to = end
                db.flush()
                _log(db, ctx, person, spec, before, _describe(name, row.valid_from, end))
    if day <= today():
        revoke_link(db, ctx, person)
    db.flush()


def add_period(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    kind: str,
    *,
    ref_id: uuid.UUID | None,
    valid_from: date | None = None,
    valid_to: date | None = None,
    remark: str | None = None,
    counts_for_honours: bool | None = None,
    rank: int | None = None,
) -> PeriodResult:
    """Adds a period to one history of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request (its group owns the history event).
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param ref_id: The status, area or function value, or the catalog instrument.
    :param valid_from: Start day; today for all but instruments, where ``None`` means "from the
        beginning".
    :param valid_to: End day, ``None`` for a period that runs on.
    :param remark: Free text.
    :param counts_for_honours: Only for a status: whether the time counts for the honours; by
        default it does, except for the statuses of people who are no members (``Aushilfe``,
        ``Gast``, #713).
    :param rank: Only for an instrument: 1 is the main instrument, the next free rank by default.
    :return: The period and the overlap warnings.
    :raises RegisterPersonError: 404 for a value of another club or of the wrong kind, 422 for an
        archived value, a missing day or an end before the start.
    """
    spec = _spec(kind)
    name = _check_ref(db, account_scope(ctx), spec, ref_id, fresh=True)
    assert ref_id is not None
    instrument = spec.value_kind is None
    if valid_from is None and not instrument:
        valid_from = today()
    _check_days(valid_from, valid_to, needs_start=not instrument)
    _check_rank(rank)
    text = _clean_remark(remark)
    row = spec.model(
        id=uuid.uuid4(),
        person_id=person.id,
        valid_from=valid_from,
        valid_to=valid_to,
        remark=text,
    )
    if instrument:
        row.instrument_id = ref_id
        row.rank = rank if rank is not None else _next_rank(db, person)
    else:
        row.value_id = ref_id
    if kind == "status":
        row.counts_for_honours = (
            name.casefold() not in {entry.casefold() for entry in NON_MEMBER_STATUSES}
            if counts_for_honours is None
            else counts_for_honours
        )
    warnings = _overlap_warnings(db, spec, person, ref_id, valid_from, valid_to)
    db.add(row)
    db.flush()
    extra = {"period_remark": [None, None]} if text else None
    _log(db, ctx, person, spec, None, _describe(name, valid_from, valid_to), extra)
    db.flush()
    if kind == "status" and name.casefold() in LEAVING_STATUSES and valid_from is not None:
        _apply_exit(db, ctx, person, valid_from, valid_to, row.id)
    _resync(
        db, person, "areas" if kind == "status" and name.casefold() in LEAVING_STATUSES else kind
    )
    return PeriodResult(_to_item(db, kind, row, name), warnings=warnings)


def update_period(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    kind: str,
    row: Any,
    changes: dict[str, Any],
) -> PeriodResult:
    """Changes a period; only the keys of ``changes`` are touched.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param row: The period, loaded with ``find_period``.
    :param changes: Any of ``ref_id``, ``valid_from``, ``valid_to`` (``None`` reopens the period),
        ``remark``, ``counts_for_honours`` (status) and ``rank`` (instrument).
    :return: The period and the overlap warnings.
    :raises RegisterPersonError: 404 for a value of another club or of the wrong kind, 422 for a
        new archived value, a missing start day, an end before the start or a bad rank.
    """
    spec = _spec(kind)
    instrument = spec.value_kind is None
    old_ref = _ref_of(row)
    old_name = _name_of(db, spec, old_ref)
    before = _describe(old_name, row.valid_from, row.valid_to)
    old_span = (row.valid_from, row.valid_to)
    new_ref = changes.get("ref_id", old_ref)
    name = old_name
    if new_ref != old_ref:
        name = _check_ref(db, account_scope(ctx), spec, new_ref, fresh=True)
    valid_from = changes.get("valid_from", row.valid_from)
    valid_to = changes.get("valid_to", row.valid_to)
    _check_days(valid_from, valid_to, needs_start=not instrument)
    # Every check runs before the first attribute is set, so a refusal leaves the row untouched
    text = _clean_remark(changes["remark"]) if "remark" in changes else None
    if instrument and changes.get("rank") is not None:
        _check_rank(changes["rank"])
    extra: dict[str, Any] = {}
    if text is not None and text != row.remark:
        row.remark = text
        extra["period_remark"] = [None, None]
    if kind == "status" and changes.get("counts_for_honours") is not None:
        flag = bool(changes["counts_for_honours"])
        if flag != row.counts_for_honours:
            extra["counts_for_honours"] = [row.counts_for_honours, flag]
            row.counts_for_honours = flag
    if instrument and changes.get("rank") is not None and changes["rank"] != row.rank:
        extra["instrument_rank"] = [row.rank, changes["rank"]]
        row.rank = changes["rank"]
    row.valid_from, row.valid_to = valid_from, valid_to
    if new_ref != old_ref:
        if instrument:
            row.instrument_id = new_ref
        else:
            row.value_id = new_ref
    db.flush()
    warnings = _overlap_warnings(db, spec, person, new_ref, valid_from, valid_to, row.id)
    _log(db, ctx, person, spec, before, _describe(name, valid_from, valid_to), extra)
    db.flush()
    newly = old_name.casefold() not in LEAVING_STATUSES or old_span != (valid_from, valid_to)
    if (
        kind == "status"
        and name.casefold() in LEAVING_STATUSES
        and valid_from is not None
        and newly
    ):
        _apply_exit(db, ctx, person, valid_from, valid_to, row.id)
    _resync(
        db, person, "areas" if kind == "status" and name.casefold() in LEAVING_STATUSES else kind
    )
    return PeriodResult(_to_item(db, kind, row, name), warnings=warnings)


def delete_period(
    db: Session, ctx: GroupContext, person: RegisterPerson, kind: str, row: Any
) -> None:
    """Deletes a period.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param row: The period, loaded with ``find_period``.
    :raises RegisterPersonError: 422 for an unknown kind.
    """
    spec = _spec(kind)
    name = _name_of(db, spec, _ref_of(row))
    before = _describe(name, row.valid_from, row.valid_to)
    db.delete(row)
    db.flush()
    _log(db, ctx, person, spec, before, None)
    db.flush()
    _resync(db, person, kind)


def switch_period(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    kind: str,
    *,
    ref_id: uuid.UUID | None,
    on: date | None = None,
    period_id: uuid.UUID | None = None,
    valid_to: date | None = None,
    remark: str | None = None,
    counts_for_honours: bool | None = None,
    rank: int | None = None,
) -> PeriodResult:
    """Switches to a new value: ends the running period and starts the new one the next day.

    The running period gets the day before the cut-off day as its end, the new period starts on the
    cut-off day, so the two touch without a gap or an overlap. Without a running period it only
    adds the new one. The new period keeps the rank of the ended instrument unless one is given.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param ref_id: The new value or catalog instrument.
    :param on: Cut-off day, today when left out.
    :param period_id: The period to end; needed when several run on the cut-off day, else the one
        that runs is taken.
    :param valid_to: End day of the new period, ``None`` for one that runs on.
    :param remark: Remark of the new period.
    :param counts_for_honours: Only for a status, see ``add_period`` for the default.
    :param rank: Only for an instrument.
    :return: The new period, the ended one and the overlap warnings of the new one.
    :raises RegisterPersonError: 404 for an unknown period or value, 422 when several periods run
        and none is named, when the named one does not run on the cut-off day or starts only on
        it, when it already has the new value, or for the usual checks of ``add_period``.
    """
    spec = _spec(kind)
    day = on or today()
    _check_ref(db, account_scope(ctx), spec, ref_id, fresh=True)
    running = list(
        db.scalars(
            select(spec.model)
            .where(spec.model.person_id == person.id, running_on(spec.model, day))
            .order_by(spec.model.valid_from.asc().nulls_first(), spec.model.id)
        )
    )
    target = None
    if period_id is not None:
        target = find_period(db, person, kind, period_id)
        if target not in running:
            raise RegisterPersonError(
                _("Dieser Zeitraum läuft am Stichtag nicht."), 422, field="period_id"
            )
    elif len(running) == 1:
        target = running[0]
    elif len(running) > 1:
        raise RegisterPersonError(
            _("Am Stichtag laufen mehrere Zeiträume, nenne den, der enden soll."),
            422,
            field="period_id",
        )
    if target is not None:
        if _ref_of(target) == ref_id:
            raise RegisterPersonError(
                _("Der laufende Zeitraum hat schon diesen Wert."), 422, field="value_id"
            )
        end = day - timedelta(days=1)
        if target.valid_from is not None and end < target.valid_from:
            raise RegisterPersonError(
                _(
                    "Der laufende Zeitraum beginnt erst am Stichtag. Ändere ihn stattdessen "
                    "oder wähle einen späteren Stichtag."
                ),
                422,
                field="on",
            )
    new_rank = rank
    if kind == "instruments" and rank is None and target is not None:
        new_rank = target.rank
    # Check the new period before the old one is touched, so a refusal changes nothing
    _check_days(day, valid_to, needs_start=True)
    ended = None
    if target is not None:
        ended_name = _name_of(db, spec, _ref_of(target))
        before = _describe(ended_name, target.valid_from, target.valid_to)
        target.valid_to = end
        db.flush()
        _log(db, ctx, person, spec, before, _describe(ended_name, target.valid_from, end))
        ended = _to_item(db, kind, target, ended_name)
    result = add_period(
        db,
        ctx,
        person,
        kind,
        ref_id=ref_id,
        valid_from=day,
        valid_to=valid_to,
        remark=remark,
        counts_for_honours=counts_for_honours,
        rank=new_rank,
    )
    result.ended = ended
    return result


def _bulk_value(
    db: Session, ctx: GroupContext, kind: str, value_id: uuid.UUID, *, fresh: bool
) -> str:
    """Checks the kind and the value of a bulk action.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Must be one of ``BULK_KINDS``.
    :param value_id: The status or area.
    :param fresh: Refuse an archived value (assigning), ending accepts it.
    :return: The name of the value.
    :raises RegisterPersonError: 422 for a kind that is not bulk, 404 for a value of another club.
    """
    if kind not in BULK_KINDS:
        raise RegisterPersonError(_("Sammelaktionen gibt es nur für Status und Bereiche."), 422)
    return _check_ref(db, account_scope(ctx), _spec(kind), value_id, fresh=fresh)


def _bulk_people(
    db: Session, ctx: GroupContext, person_ids: Sequence[uuid.UUID]
) -> list[tuple[uuid.UUID, RegisterPerson | None]]:
    """Loads the people of a bulk action; ids of other clubs read like unknown ones.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person_ids: Ids asked for, repeated ones count once.
    :return: Pairs of the id and the person, ``None`` when the club has no such person.
    :raises RegisterPersonError: 422 for more than ``MAX_BULK`` ids.
    """
    unique = list(dict.fromkeys(person_ids))
    if len(unique) > MAX_BULK:
        raise RegisterPersonError(
            _("Höchstens %(max)d Personen auf einmal.") % {"max": MAX_BULK}, 422
        )
    account_id = account_scope(ctx)
    found = {
        person.id: person
        for person in db.scalars(
            select(RegisterPerson).where(
                RegisterPerson.id.in_(unique), RegisterPerson.account_id == account_id
            )
        )
    }
    return [(person_id, found.get(person_id)) for person_id in unique]


def bulk_assign(
    db: Session,
    ctx: GroupContext,
    person_ids: Sequence[uuid.UUID],
    kind: str,
    value_id: uuid.UUID,
    valid_from: date | None = None,
) -> list[BulkResult]:
    """Gives many people a status or an area from a day on.

    People who hold the value on that day already are skipped, so a repeated action adds nothing.

    :param db: Database session; flushed, not committed (the caller commits or rolls back for a
        dry run).
    :param ctx: Group context of the request.
    :param person_ids: People to change; ids of other clubs are skipped like unknown ones.
    :param kind: ``status`` or ``areas``.
    :param value_id: The status or area, not archived.
    :param valid_from: Start day, today when left out.
    :return: One result per person in the order asked.
    :raises RegisterPersonError: 422 for another kind, an archived value or too many people, 404
        for a value of another club.
    """
    _bulk_value(db, ctx, kind, value_id, fresh=True)
    spec = _spec(kind)
    day = valid_from or today()
    results = []
    for person_id, person in _bulk_people(db, ctx, person_ids):
        if person is None:
            results.append(BulkResult(person_id, None, False, _("Person nicht gefunden.")))
            continue
        holds = db.scalar(
            select(spec.model.id)
            .where(
                spec.model.person_id == person.id,
                spec.model.value_id == value_id,
                running_on(spec.model, day),
            )
            .limit(1)
        )
        if holds is not None:
            results.append(
                BulkResult(person_id, display_name(person), False, _("Hat den Wert schon."))
            )
            continue
        added = add_period(db, ctx, person, kind, ref_id=value_id, valid_from=day)
        results.append(BulkResult(person_id, display_name(person), True, None, added.warnings))
    return results


def bulk_end(
    db: Session,
    ctx: GroupContext,
    person_ids: Sequence[uuid.UUID],
    kind: str,
    value_id: uuid.UUID,
    valid_to: date | None = None,
) -> list[BulkResult]:
    """Ends a status or an area of many people on a day.

    Every period of the value that runs on the day and goes on beyond it gets that day as its end.
    People without such a period are skipped.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person_ids: People to change; ids of other clubs are skipped like unknown ones.
    :param kind: ``status`` or ``areas``.
    :param value_id: The status or area; an archived one may be ended.
    :param valid_to: Last day, today when left out.
    :return: One result per person in the order asked.
    :raises RegisterPersonError: 422 for another kind or too many people, 404 for a value of
        another club.
    """
    name = _bulk_value(db, ctx, kind, value_id, fresh=False)
    spec = _spec(kind)
    day = valid_to or today()
    results = []
    for person_id, person in _bulk_people(db, ctx, person_ids):
        if person is None:
            results.append(BulkResult(person_id, None, False, _("Person nicht gefunden.")))
            continue
        rows = list(
            db.scalars(
                select(spec.model).where(
                    spec.model.person_id == person.id,
                    spec.model.value_id == value_id,
                    running_on(spec.model, day),
                    spec.model.valid_to.is_(None) | (spec.model.valid_to > day),
                )
            )
        )
        if not rows:
            results.append(
                BulkResult(
                    person_id,
                    display_name(person),
                    False,
                    _("Der Wert läuft an diesem Tag nicht oder endet schon."),
                )
            )
            continue
        for row in rows:
            before = _describe(name, row.valid_from, row.valid_to)
            row.valid_to = day
            _log(db, ctx, person, spec, before, _describe(name, row.valid_from, day))
        db.flush()
        _resync(db, person, kind)
        results.append(BulkResult(person_id, display_name(person), True))
    return results
