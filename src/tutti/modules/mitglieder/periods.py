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
- A status that means a leaving or a death ends everything else, also the fees of the person and
  those they pay for others (#1224); the result names these. They stay ended when the leaving is
  moved or deleted, and what was assigned after it stays when its days change. One that turns into
  a death, or back, counts as a new one: it ends those, too.
- A function that points at a role gives that role, so only who may give the role by hand gives or
  extends the function (``_check_role``, #1047); an assistant does not touch it at all (#1048).

A change that decides on memberships locks the groups of the people first, before it reads what it
checks or changes a row (``_hold_groups``, #1213); a bulk action those of all its people in one go.
A leaving locks the fees it may end right after them.

Every change writes an event to the history of the person (``history.py``): the name of the value
and the days, never the remark, which is only marked as changed. Nothing here commits; the caller
owns the transaction. Texts of the refusals are German and meant for the user.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext, refuse_assistant
from tutti.clock import today
from tutti.date_limits import check_days
from tutti.error_codes import coded, passed_on
from tutti.groups.account_lock import stay_in_account
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.models import (
    GroupRole,
    Instrument,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder.access import account_scope, can_link_role
from tutti.modules.mitglieder.access_links import revoke_link
from tutti.modules.mitglieder.active_years import ActiveYears, active_years
from tutti.modules.mitglieder.fees import (
    EndedFee,
    Leaving,
    end_fees,
    fees_ended_with,
    lock_fees_of_people,
)
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.membership_sync import lock_groups_of_people, sync_person
from tutti.modules.mitglieder.people import RegisterPersonError, display_name, field_error
from tutti.modules.mitglieder.register import LEFT, NON_MEMBER, running_on, validate_period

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
    :param valid_from: Start day, ``None`` when it is not known ("from the beginning").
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
    :param ended_fees: Only for a leaving: the fees that ended with it (#1224).
    :param kept_ended_fees: Only for a leaving that was moved or is none any more: how many fees
        ended with it before and stay ended.
    """

    period: PeriodItem
    ended: PeriodItem | None = None
    warnings: list[str] = field(default_factory=list)
    ended_fees: list[EndedFee] = field(default_factory=list)
    kept_ended_fees: int = 0


@dataclass(frozen=True)
class BulkResult:
    """Outcome of a bulk action for one person.

    :param person_id: The id that was asked for.
    :param name: Name of the person, ``None`` for an unknown id.
    :param ok: The change was made (or would be, in a dry run).
    :param reason: German text why the person was skipped, ``None`` when ``ok``.
    :param warnings: Overlap warnings of an assigned period.
    :param ended_fees: The fees that ended with a leaving (#1224).
    """

    person_id: uuid.UUID
    name: str | None
    ok: bool
    reason: str | None = None
    warnings: list[str] = field(default_factory=list)
    ended_fees: list[EndedFee] = field(default_factory=list)


def _spec(kind: str) -> _Spec:
    """Looks up one history.

    :param kind: One of ``KINDS``.
    :return: Its description.
    :raises RegisterPersonError: 422 for an unknown kind.
    """
    spec = _SPECS.get(kind)
    if spec is None:
        raise RegisterPersonError(_("Unbekannter Verlauf."), 422, field="period_kind")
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
        raise coded(
            RegisterPersonError(_("Dieser Wert ist archiviert."), 422, field="value_id"), "archived"
        )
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


def _check_days(valid_from: date | None, valid_to: date | None, row: Any = None) -> None:
    """Checks the two days of a period.

    :param valid_from: Start day, ``None`` when it is not known.
    :param valid_to: End day.
    :param row: The period being changed, ``None`` for a new one.
    :raises RegisterPersonError: 422 for an end before the start or a day of a year that cannot
        be meant.
    """
    # Historic: a club notes who joined long ago
    check_days(field_error, row, historic=True, valid_from=valid_from, valid_to=valid_to)
    try:
        validate_period(valid_from, valid_to)
    except ValueError as error:
        raise passed_on(RegisterPersonError(str(error), 422, field="valid_to"), error) from error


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

    A missing start counts as "from the beginning", a missing end as "no end".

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


def _check_role(
    db: Session,
    ctx: GroupContext,
    kind: str,
    ref_id: uuid.UUID | None,
    valid_to: date | None,
    *,
    gives: bool = True,
) -> None:
    """Checks who may touch a function that points at a role (#1047, #1048).

    Such a function hands its holder the role, so giving it needs the same right as giving the
    role by hand; otherwise a keeper of the card index could make anybody, also themselves, a
    member of the board. Ending one early only takes rights away and stays with the keeper. An
    assistant changes no roles at all, neither way. A period that is over gives nothing, so
    everybody who keeps the card index may enter and correct the offices of the past.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: One of ``KINDS``; only functions can point at a role.
    :param ref_id: The function.
    :param valid_to: End day of the period, ``None`` while it runs on.
    :param gives: Whether the change gives the function to the person for more days than before.
    :raises RegisterPersonError: 403 without ``gruppe.rollen`` in the group of the role.
    :raises HTTPException: 403 for a call through the MCP server.
    """
    if kind != "functions" or ref_id is None or (valid_to is not None and valid_to < today()):
        return
    value = db.get(RegisterValue, ref_id)
    role = db.get(GroupRole, value.role_id) if value is not None and value.role_id else None
    if role is None:
        return
    refuse_assistant(ctx, _("Das Ändern einer Funktion mit Rolle"))
    if gives and not can_link_role(db, ctx, role):
        raise RegisterPersonError(
            _(
                "Mit dieser Funktion ist die Rolle „{role}“ verbunden. Vergeben darf sie nur, wer "
                "in der Gruppe der Rolle Rollen und Rechte verwalten darf."
            ).format(role=role.name),
            403,
            field="value_id",
        )


def _hold_groups(
    db: Session,
    ctx: GroupContext,
    person_ids: Sequence[uuid.UUID],
    kind: str,
    *,
    leaves: bool = False,
    value_id: uuid.UUID | None = None,
    period_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """Locks the groups whose memberships a change of a history decides on (#1213).

    For a leaving the fees of the people and those they pay for follow (#1224). They need no more
    groups: a fee belongs to none.

    :param db: Database session, the locks hold until the commit.
    :param ctx: Group context of the request.
    :param person_ids: The people about to change.
    :param kind: One of ``KINDS``; only areas and functions decide on memberships.
    :param leaves: Whether the change is a leaving, which ends the areas and functions.
    :param value_id: The new value, for the group of an area.
    :param period_id: The period about to change.
    :return: The groups for ``_resync``. When there are any, somebody may have changed the people
        during the wait: what was loaded before has to be read again.
    """
    if not leaves and kind not in ("areas", "functions"):
        return set()
    held = lock_groups_of_people(
        db,
        account_scope(ctx),
        person_ids,
        value_ids=[value_id] if value_id is not None else [],
        period_id=period_id,
    )
    if leaves:
        lock_fees_of_people(db, account_scope(ctx), person_ids)
    return held


def _resync(db: Session, person: RegisterPerson, kind: str, held: set[uuid.UUID]) -> None:
    """Brings the memberships and roles of a linked person up to date after a change (#713, #714).

    The area history decides which groups a person belongs to and the function history which
    roles they hold there; the other histories and people without a login change nothing.

    :param db: Database session; flushed, not committed.
    :param person: The person whose history changed.
    :param kind: One of ``KINDS``.
    :param held: The groups locked before the change (``_hold_groups``).
    """
    if kind in ("areas", "functions") and person.user_id is not None:
        sync_person(db, person, held=held)


def _meaning(db: Session, kind: str, ref_id: uuid.UUID | None) -> StatusMeaning | None:
    """Reads what the status of a period means (#1066).

    :param db: Database session.
    :param kind: One of ``KINDS``; only a status has a meaning.
    :param ref_id: Id of the value.
    :return: The meaning, ``None`` for another history or a status without one.
    """
    value = db.get(RegisterValue, ref_id) if kind == "status" and ref_id is not None else None
    return value.meaning if value is not None else None


def _blocks_exit(
    db: Session,
    person: RegisterPerson,
    day: date,
    last_day: date | None,
    exclude_id: uuid.UUID | None = None,
) -> tuple[str, Any] | None:
    """Finds what a leaving in the past would take away although it is no plan (#1049).

    ``_apply_exit`` deletes what begins later and ends what runs. For a plan that is right; what
    runs or is over is history nobody wants to lose to a leaving entered late or to a wrong year.

    :param db: Database session.
    :param person: The person.
    :param day: First day of the leaving status.
    :param last_day: Last day of the leaving status, ``None`` while it runs.
    :param exclude_id: Id of the leaving period itself when it changes.
    :return: Name and row of the earliest status, area or function that began on the day or later,
        or that runs on beyond the end of a leaving that is over; ``None`` when there is none.
    """
    if day >= today():
        return None
    over = last_day is not None and last_day < today()
    until = last_day if over else today()
    found: list[tuple[str, Any]] = []
    for kind in ("status", "areas", "functions"):
        spec = _SPECS[kind]
        model = spec.model
        began = (model.valid_from >= day) & (model.valid_from <= until)
        before = model.valid_from.is_(None) | (model.valid_from < day)
        runs_on = before & (model.valid_to.is_(None) | (model.valid_to > until))
        for row in db.scalars(
            select(model).where(
                model.person_id == person.id,
                model.id != exclude_id,
                began | runs_on if over else began,
            )
        ):
            if _meaning(db, kind, _ref_of(row)) not in LEFT:
                found.append((_name_of(db, spec, _ref_of(row)), row))
    return min(found, key=lambda each: each[1].valid_from or date.min, default=None)


def _check_exit(
    db: Session,
    person: RegisterPerson,
    day: date | None,
    last_day: date | None,
    exclude_id: uuid.UUID | None = None,
    *,
    field: str = "valid_to",
) -> None:
    """Refuses a leaving that would take away more than plans and what ends with it (#1049).

    A leaving on a day nobody knows (#722) is only for somebody with nothing that runs: on which
    day should it end?

    :param db: Database session.
    :param person: The person.
    :param day: First day of the leaving status, ``None`` when it is not known.
    :param last_day: Last day of the leaving status, ``None`` while it runs.
    :param exclude_id: Id of the leaving period itself when it changes.
    :param field: Name of the field the message belongs to.
    :raises RegisterPersonError: 409 with the entry in the way and what to do.
    """
    if day is None:
        _check_nothing_runs(db, person, last_day, exclude_id)
        return
    blocking = _blocks_exit(db, person, day, last_day, exclude_id)
    if blocking is None:
        return
    name, row = blocking
    before = timedelta(days=1)
    if row.valid_from is None or row.valid_from < day:
        assert last_day is not None
        text = _(
            "„%(name)s“ läuft über das Ende des Austritts hinaus weiter. Beende den Eintrag zuerst "
            "am %(end)s und trage ihn ab %(again)s neu ein."
        ) % {
            "name": name,
            "end": format_day(day - before),
            "again": format_day(last_day + before),
        }
    elif row.valid_from == day:
        text = _(
            "„%(name)s“ beginnt am selben Tag. Prüfe das Datum oder lösche diesen Eintrag zuerst."
        ) % {"name": name}
    else:
        text = _(
            "Ab %(day)s ist die Person wieder eingetragen („%(name)s“). Prüfe das Datum. Einen "
            "früheren Austritt trägst du über „Hinzufügen“ mit „Bis“ %(end)s ein."
        ) % {
            "name": name,
            "day": format_day(row.valid_from),
            "end": format_day(row.valid_from - before),
        }
    raise RegisterPersonError(text, 409, field=field)


def _check_nothing_runs(
    db: Session,
    person: RegisterPerson,
    last_day: date | None,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Refuses a leaving without a day while something of the person runs or is planned.

    What began after the end of the leaving is a re-entry and no obstacle.

    :param db: Database session.
    :param person: The person.
    :param last_day: Last day of the leaving status, ``None`` while it runs.
    :param exclude_id: Id of the leaving period itself when it changes.
    :raises RegisterPersonError: 409 with the entry in the way.
    """
    for kind in ("status", "areas", "functions"):
        spec = _SPECS[kind]
        for row in db.scalars(
            select(spec.model).where(
                spec.model.person_id == person.id,
                spec.model.id != exclude_id,
                spec.model.valid_to.is_(None) | (spec.model.valid_to >= today()),
            )
        ):
            if last_day is not None and row.valid_from is not None and row.valid_from > last_day:
                continue
            if _meaning(db, kind, _ref_of(row)) not in LEFT:
                raise RegisterPersonError(
                    _(
                        "„%(name)s“ läuft noch. Trage ein, seit wann die Person nicht mehr dabei "
                        "ist, oder beende den Eintrag zuerst."
                    )
                    % {"name": _name_of(db, spec, _ref_of(row))},
                    409,
                    field="valid_from",
                )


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
    (#713, #714) end with it. ``_check_exit`` has refused a leaving before that would delete what
    began already (#1049). The open access links are revoked while the leaving runs (one in the
    future or one that is over changes nothing about them). Periods of a leaving status itself and
    the instruments stay. Every change goes to the history.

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
            if _meaning(db, kind, _ref_of(row)) in LEFT:
                continue
            name = _name_of(db, spec, _ref_of(row))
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
    _close_access(db, ctx, person, day, last_day)
    db.flush()


def _close_access(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    day: date | None,
    last_day: date | None,
) -> None:
    """Revokes the open access links of a person while a leaving runs.

    One in the future or one that is over changes nothing about them.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param day: First day of the leaving status, ``None`` when it is not known.
    :param last_day: Last day of the leaving status, ``None`` while it runs.
    """
    if (day is None or day <= today()) and (last_day is None or last_day >= today()):
        revoke_link(db, ctx, person)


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
    held: set[uuid.UUID] | None = None,
) -> PeriodResult:
    """Adds a period to one history of a person.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request (its group owns the history event).
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param ref_id: The status, area or function value, or the catalog instrument.
    :param valid_from: Start day, ``None`` when it is not known ("from the beginning").
    :param valid_to: End day, ``None`` for a period that runs on.
    :param remark: Free text.
    :param counts_for_honours: Only for a status: whether the time counts for the honours; by
        default it does, except for the statuses of people who are no members (``Aushilfe``,
        ``Gast``, #713).
    :param rank: Only for an instrument: 1 is the main instrument, the next free rank by default.
    :param held: The groups locked already (``_hold_groups``) when this is a part of a larger
        change; left out, they are locked here.
    :return: The period, the overlap warnings and the fees that ended with a leaving.
    :raises RegisterPersonError: 403 for a function with a role the user may not give, 404 for a
        value of another club or of the wrong kind, 409 for a leaving that would delete periods
        that began already or that has no day while something runs, 422 for an archived value or
        an end before the start.
    :raises HTTPException: 403 for a function with a role changed by an assistant.
    """
    spec = _spec(kind)
    name = _check_ref(db, account_scope(ctx), spec, ref_id, fresh=True)
    assert ref_id is not None
    instrument = spec.value_kind is None
    _check_days(valid_from, valid_to)
    _check_rank(rank)
    leaves = _meaning(db, kind, ref_id) in LEFT
    if held is None:
        held = _hold_groups(db, ctx, [person.id], kind, leaves=leaves, value_id=ref_id)
        if held:
            db.expire(person)
    _check_role(db, ctx, kind, ref_id, valid_to)
    if leaves:
        _check_exit(db, person, valid_from, valid_to)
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
            _meaning(db, kind, ref_id) not in NON_MEMBER
            if counts_for_honours is None
            else counts_for_honours
        )
    warnings = _overlap_warnings(db, spec, person, ref_id, valid_from, valid_to)
    db.add(row)
    db.flush()
    extra = {"period_remark": [None, None]} if text else None
    _log(db, ctx, person, spec, None, _describe(name, valid_from, valid_to), extra)
    db.flush()
    if leaves and valid_from is not None:
        _apply_exit(db, ctx, person, valid_from, valid_to, row.id)
    elif leaves:
        # Nothing runs that could end (_check_nothing_runs)
        _close_access(db, ctx, person, None, valid_to)
    ended_fees = end_fees(db, ctx, person, Leaving(valid_from, valid_to)) if leaves else []
    _resync(db, person, "areas" if leaves else kind, held)
    return PeriodResult(_to_item(db, kind, row, name), warnings=warnings, ended_fees=ended_fees)


def update_period(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    kind: str,
    row: Any,
    changes: dict[str, Any],
    *,
    held: set[uuid.UUID] | None = None,
) -> PeriodResult:
    """Changes a period; only the keys of ``changes`` are touched.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param row: The period, loaded with ``find_period``.
    :param changes: Any of ``ref_id``, ``valid_from``, ``valid_to`` (``None`` reopens the period),
        ``remark``, ``counts_for_honours`` (status) and ``rank`` (instrument).
    :param held: The groups locked already when this is a part of a larger change, as for
        ``add_period``.
    :return: The period, the overlap warnings, the fees that ended with a leaving and how many
        stay ended although it changed. Fees assigned after the leaving stay as they are, unless it
        turns into a death or back.
    :raises RegisterPersonError: 403 when a function with a role is given or runs longer and the
        user may not give the role, 404 for a value of another club or of the wrong kind, 409 for
        a leaving that would delete periods that began already or that has no day while something
        runs, 422 for a new archived value, an end before the start or a bad rank.
    :raises HTTPException: 403 for a function with a role changed by an assistant.
    """
    spec = _spec(kind)
    instrument = spec.value_kind is None
    leaves = _meaning(db, kind, changes.get("ref_id", _ref_of(row))) in LEFT
    if held is None:
        held = _hold_groups(
            db,
            ctx,
            [person.id],
            kind,
            leaves=leaves,
            value_id=changes.get("ref_id"),
            period_id=row.id,
        )
        if held or leaves:
            db.expire(person)
            db.expire(row)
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
    _check_days(valid_from, valid_to, row)
    # Every check runs before the first attribute is set, so a refusal leaves the row untouched
    text = _clean_remark(changes["remark"]) if "remark" in changes else None
    if instrument and changes.get("rank") is not None:
        _check_rank(changes["rank"])
    longer = (valid_from or date.min) < (row.valid_from or date.min) or (valid_to or date.max) > (
        row.valid_to or date.max
    )
    _check_role(db, ctx, kind, old_ref, row.valid_to, gives=False)
    _check_role(db, ctx, kind, new_ref, valid_to, gives=new_ref != old_ref or longer)
    meaning, old_meaning = _meaning(db, kind, new_ref), _meaning(db, kind, old_ref)
    leaves = meaning in LEFT
    former = Leaving(*old_span) if old_meaning in LEFT else None
    newly = former is None or meaning != old_meaning or old_span != (valid_from, valid_to)
    if leaves and newly:
        _check_exit(db, person, valid_from, valid_to, row.id)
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
    if leaves and newly and valid_from is not None:
        _apply_exit(db, ctx, person, valid_from, valid_to, row.id)
    elif leaves and newly:
        _close_access(db, ctx, person, None, valid_to)
    kept: set[uuid.UUID] = set()
    if former is not None and (newly or not leaves):
        kept = fees_ended_with(db, {row.id: (person.id, former)})[row.id]
    ended_fees = []
    if leaves and newly:
        same = former if meaning == old_meaning else None
        ended_fees = end_fees(db, ctx, person, Leaving(valid_from, valid_to), same)
    _resync(db, person, "areas" if leaves else kind, held)
    return PeriodResult(
        _to_item(db, kind, row, name),
        warnings=warnings,
        ended_fees=ended_fees,
        kept_ended_fees=len(kept - {each.fee_id for each in ended_fees}),
    )


def ended_fee_counts(db: Session, person_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Counts the fees that ended with the leavings of people (#1224).

    They stay ended when the leaving is moved or deleted, so whoever does that has to know.

    :param db: Database session.
    :param person_ids: The people.
    :return: The number by id of the status period; only leavings and deaths are in it.
    """
    period = RegisterStatusPeriod
    rows = db.execute(
        select(period.id, period.person_id, period.valid_from, period.valid_to)
        .join(RegisterValue, RegisterValue.id == period.value_id)
        .where(period.person_id.in_(person_ids), RegisterValue.meaning.in_(LEFT))
    ).tuples()
    leavings = {key: (person_id, Leaving(day, last)) for key, person_id, day, last in rows}
    return {key: len(found) for key, found in fees_ended_with(db, leavings).items()}


def delete_period(
    db: Session, ctx: GroupContext, person: RegisterPerson, kind: str, row: Any
) -> int:
    """Deletes a period.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: One of ``KINDS``.
    :param row: The period, loaded with ``find_period``.
    :return: How many fees ended with a deleted leaving and stay ended.
    :raises RegisterPersonError: 422 for an unknown kind.
    :raises HTTPException: 403 for a function with a role deleted by an assistant.
    """
    spec = _spec(kind)
    held = _hold_groups(db, ctx, [person.id], kind, period_id=row.id)
    if held:
        db.expire(person)
        db.expire(row)
    _check_role(db, ctx, kind, _ref_of(row), row.valid_to, gives=False)
    name = _name_of(db, spec, _ref_of(row))
    before = _describe(name, row.valid_from, row.valid_to)
    kept: set[uuid.UUID] = set()
    if _meaning(db, kind, _ref_of(row)) in LEFT:
        left = Leaving(row.valid_from, row.valid_to)
        kept = fees_ended_with(db, {row.id: (person.id, left)})[row.id]
    db.delete(row)
    db.flush()
    _log(db, ctx, person, spec, before, None)
    db.flush()
    _resync(db, person, kind, held)
    return len(kept)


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
    :return: The new period, the ended one, the overlap warnings of the new one and the fees that
        ended with a leaving.
    :raises HTTPException: 403 for a function with a role changed by an assistant.
    :raises RegisterPersonError: 403 for a new function with a role the user may not give, 404 for
        an unknown period or value, 409 for a leaving after which something began already, 422
        when several periods run and none is named, when the named
        one does not run on the cut-off day or starts only on it, when it already has the new value,
        or for the usual checks of ``add_period``.
    """
    spec = _spec(kind)
    check_days(field_error, historic=True, on=on)
    day = on or today()
    _check_ref(db, account_scope(ctx), spec, ref_id, fresh=True)
    leaves = _meaning(db, kind, ref_id) in LEFT
    held = _hold_groups(db, ctx, [person.id], kind, leaves=leaves, value_id=ref_id)
    if held:
        db.expire(person)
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
            raise coded(
                RegisterPersonError(
                    _("Der laufende Zeitraum hat schon diesen Wert."), 422, field="value_id"
                ),
                "already_done",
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
    _check_days(day, valid_to)
    _check_role(db, ctx, kind, ref_id, valid_to)
    if target is not None:
        _check_role(db, ctx, kind, _ref_of(target), target.valid_to, gives=False)
    if leaves:
        _check_exit(db, person, day, valid_to, field="on")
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
        held=held,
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
        raise RegisterPersonError(
            _("Sammelaktionen gibt es nur für Status und Bereiche."), 422, field="kind"
        )
    return _check_ref(db, account_scope(ctx), _spec(kind), value_id, fresh=fresh)


def _bulk_people(
    db: Session, ctx: GroupContext, person_ids: Sequence[uuid.UUID]
) -> list[tuple[uuid.UUID, RegisterPerson | None]]:
    """Loads and locks the people of a bulk action; ids of other clubs read like unknown ones.

    All of them are locked before the first one changes, by id (#1227).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person_ids: Ids asked for, repeated ones count once.
    :return: Pairs of the id and the person, ``None`` when the club has no such person.
    :raises RegisterPersonError: 422 for more than ``MAX_BULK`` ids.
    """
    unique = list(dict.fromkeys(person_ids))
    if len(unique) > MAX_BULK:
        raise RegisterPersonError(
            _("Höchstens %(max)d Personen auf einmal.") % {"max": MAX_BULK},
            422,
            field="person_ids",
        )
    account_id = account_scope(ctx)
    # A status alone locks no group, so the move of a group has not been waited for yet
    stay_in_account(db, account_id)
    found = {
        person.id: person
        for person in db.scalars(
            select(RegisterPerson)
            .where(RegisterPerson.id.in_(unique), RegisterPerson.account_id == account_id)
            .order_by(RegisterPerson.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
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
    So are people with periods that began after a leaving (#1049): the day they came back differs
    from person to person.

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
    leaves = _meaning(db, kind, value_id) in LEFT
    spec = _spec(kind)
    check_days(field_error, historic=True, valid_from=valid_from)
    day = valid_from or today()
    held = _hold_groups(db, ctx, person_ids, kind, leaves=leaves, value_id=value_id)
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
        if leaves and _blocks_exit(db, person, day, None) is not None:
            reason = _("Ist danach wieder eingetragen, bitte einzeln mit „Bis“ erfassen.")
            results.append(BulkResult(person_id, display_name(person), False, reason))
            continue
        added = add_period(db, ctx, person, kind, ref_id=value_id, valid_from=day, held=held)
        results.append(
            BulkResult(
                person_id, display_name(person), True, None, added.warnings, added.ended_fees
            )
        )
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
    check_days(field_error, historic=True, valid_to=valid_to)
    day = valid_to or today()
    held = _hold_groups(db, ctx, person_ids, kind, value_id=value_id)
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
        _resync(db, person, kind, held)
        results.append(BulkResult(person_id, display_name(person), True))
    return results
