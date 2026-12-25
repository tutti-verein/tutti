# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reservations of objects that can be lent (#453): the check before an object goes out.

A module that plans (the organisation) reserves objects of another module (inventory items) for
a period through ``ModuleSpec.reservations``; the lending module marks its kinds as reservable
(``LoanKind.reservable``). Neither imports the other, the core brings both together here.

Decision of 05.12.2026: a reservation is a real one. Within its period no object goes out to
anybody else, on every way that issues (page, API, scan, several at once), because all of them
end in ``service.issue_loan``, which calls ``check_issue``. A loan touches a reservation when its
period (issue day to planned return, an open end for a loan without return date) meets the
reserved days. A stock (#483) keeps its reserved units: only the rest goes out.

Only who may change the reserving plan (``ReservationSource.override_permission``) or the object
itself (``LoanKind.override_permission``) in the group that made the reservation may override it
on purpose (``override=True``, the forms ask for a confirmation) or cancel it. The loan records the
overridden reservations in its history event. Reservations of a group that has switched the
reserving module off do not count, nobody could see or cancel them.

The messages on issuing name project and period for everybody who may issue, also without the
read permission of the reserving module: the decision asks for it, because whoever stands at the
shelf must know whom to ask before taking the item; the name of an own project is no secret in
the group. The page of the object names the project and links it only for readers of the module
(``object_lines``). A project reserves only its own group's items (``module_links``); a partner
group that issues such a shared item sees only "eine andere Gruppe" and the period.

A loan that goes out to the reserving project itself needs the override as well: the check does
not know who the recipient is for.

Deliberate exception: ``service.record_loan`` (loans taken over from old lists by the import)
does not check reservations. It records what happened before Tutti knew of the item, not a new
issue.

Extending a loan (``service.extend_loan``) checks the new period like an issue: the planned return
may not move into a reservation without the override.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.anonymous import shown_recipient
from tutti.i18n import N_, _, format_day
from tutti.loans.kinds import LoanKind, Reservation, ReservationSource
from tutti.loans.service import LoanError
from tutti.models import Group, Loan

# Who made a reservation of another group, which stays unnamed
OTHER_GROUP = N_("eine andere Gruppe")
OVERRIDE_DENIED = N_(
    "Eine Vormerkung übergehen darf nur, wer das Projekt oder den Gegenstand bearbeiten darf."
)
CANCEL_DENIED = N_(
    "Eine Vormerkung aufheben darf nur, wer das Projekt oder den Gegenstand bearbeiten darf."
)


@dataclass(frozen=True)
class HeldReservation:
    """A reservation with the source that keeps it.

    :param reservation: The reservation.
    :param source: What the reserving module offers.
    :param module: Key of the reserving module.
    """

    reservation: Reservation
    source: ReservationSource
    module: str


class ReservedError(LoanError):
    """An object is reserved in the period of a loan (#453).

    A ``LoanError``, so every way that issues reports it like any other
    refusal; the API answers 409.

    :param message: German message naming project and period.
    :param reservations: The reservations in the way.
    :param may_override: Whether the user may issue anyway with ``override``.
    """

    api_code = "reserved"

    def __init__(
        self, message: str, reservations: Sequence[HeldReservation], may_override: bool
    ) -> None:
        super().__init__(message)
        self.reservations = list(reservations)
        self.may_override = may_override


def _day(value: date) -> str:
    """Writes a day in the language of the request.

    :param value: The day.
    :return: ``01.07.2027``, or ``Jul 1, 2027`` in English.
    """
    return format_day(value)


def period_text(starts_on: date, ends_on: date) -> str:
    """Writes the period of a reservation.

    :param starts_on: First day.
    :param ends_on: Last day.
    :return: ``am 01.07.2027`` for one day, ``vom 01.07.2027 bis 03.07.2027`` otherwise (German).
    """
    if starts_on == ends_on:
        return _("am {day}").format(day=_day(starts_on))
    return _("vom {start} bis {end}").format(start=_day(starts_on), end=_day(ends_on))


def describe(held: HeldReservation, group_id: uuid.UUID, named: bool = True) -> str:
    """Names a reservation for a message.

    :param held: The reservation.
    :param group_id: The group reading the message; another group's project stays unnamed.
    :param named: Whether the reader may see the name of the project (reads the reserving
        module); otherwise only "Projekt" and the period.
    :return: ``Projekt „Sommerfest“ vom 01.07.2027 bis 03.07.2027``.
    """
    item = held.reservation
    if item.group_id != group_id:
        owner = _(OTHER_GROUP)
    elif named:
        owner = _("{label} „{title}“").format(label=held.source.label, title=item.title)
    else:
        owner = held.source.label
    units = f"{item.quantity} × " if item.quantity > 1 else ""
    return f"{units}{owner} {period_text(item.starts_on, item.ends_on)}"


def _sources() -> list[tuple[str, ReservationSource]]:
    """Lists the modules that reserve objects.

    :return: Module key and source, in registry order.
    """
    from tutti.modules import MODULES

    return [(module.key, module.reservations) for module in MODULES if module.reservations]


def find(
    db: Session,
    kind: str,
    object_ids: Collection[uuid.UUID],
    starts_on: date,
    ends_on: date | None,
) -> list[HeldReservation]:
    """Collects the reservations of some objects that touch a period, of every group.

    :param db: Database session.
    :param kind: Loan kind of the objects.
    :param object_ids: Ids of the objects.
    :param starts_on: First day of the period.
    :param ends_on: Last day, ``None`` for an open end.
    :return: Reservations of groups that have the reserving module on, by first day.
    """
    from tutti.modules import module_enabled

    if not object_ids:
        return []
    found: list[HeldReservation] = []
    for key, source in _sources():
        found.extend(
            HeldReservation(item, source, key)
            for item in source.find(db, kind, object_ids, starts_on, ends_on)
        )
    groups = {held.reservation.group_id for held in found}
    by_id = (
        {group.id: group for group in db.scalars(select(Group).where(Group.id.in_(groups)))}
        if groups
        else {}
    )
    kept = [
        held
        for held in found
        if held.reservation.group_id in by_id
        and module_enabled(by_id[held.reservation.group_id], held.module)
    ]
    return sorted(kept, key=lambda held: (held.reservation.starts_on, held.reservation.title))


def may_override(ctx: GroupContext, kind: LoanKind, held: HeldReservation) -> bool:
    """Tells whether the user may issue despite a reservation or cancel it.

    :param ctx: Group context of the request.
    :param kind: Loan kind of the object.
    :param held: The reservation.
    :return: ``True`` in the group that made it, with the permission of the reserving module or
        ``LoanKind.override_permission``; never for a reservation of another group.
    """
    if held.reservation.group_id != ctx.group.id:
        return False
    if ctx.can(held.source.override_permission):
        return True
    return kind.override_permission is not None and ctx.can(kind.override_permission)


def most_reserved(found: Sequence[HeldReservation], from_day: date) -> int:
    """Adds up the units reserved at the same time, on the day with the most.

    Two reservations one after the other need the same units, not twice as many (#1077).

    :param found: Reservations that touch the period.
    :param from_day: First day of the period; earlier days do not count.
    :return: The highest sum of a day.
    """
    # The sum only rises on a day a reservation starts
    days = {max(held.reservation.starts_on, from_day) for held in found}
    return max(
        (
            sum(
                held.reservation.quantity
                for held in found
                if held.reservation.starts_on <= day <= held.reservation.ends_on
            )
            for day in days
        ),
        default=0,
    )


def check_issue(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    object_id: uuid.UUID,
    *,
    issued_on: date,
    due_on: date | None,
    quantity: int,
    free: int | None,
    override: bool,
) -> list[HeldReservation]:
    """Refuses a loan that would take a reserved object (or reserved units of a stock).

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param kind: Loan kind of the object.
    :param object_id: The object.
    :param issued_on: Day of issue.
    :param due_on: Planned return, ``None`` for an open end (touches every later reservation).
    :param quantity: Units to issue.
    :param free: Free units of a stock before this loan, ``None`` for a single object.
    :param override: Issue anyway; allowed only when the user may override every reservation
        in the way.
    :return: The reservations overridden, empty when none was in the way.
    :raises ReservedError: When a reservation is in the way and not overridden, or the user may
        not override it.
    """
    if not kind.reservable:
        return []
    found = find(db, kind.key, [object_id], issued_on, due_on)
    if not found:
        return []
    if free is not None:
        left = max(free - most_reserved(found, issued_on), 0)
        if quantity <= left:
            return []
    allowed = all(may_override(ctx, kind, held) for held in found)
    if override and allowed:
        return found
    names = "; ".join(describe(held, ctx.group.id) for held in found)
    if free is not None:
        message = _(
            "Vorgemerkt: {names}. In diesem Zeitraum sind nur {left} Einheiten frei."
        ).format(names=names, left=left)
    else:
        message = _("Vorgemerkt: {names}. In diesem Zeitraum geht es nicht an andere.").format(
            names=names
        )
    if override:
        message += f" {_(OVERRIDE_DENIED)}"
    elif allowed:
        message += " " + _("Du kannst die Vormerkung bewusst übergehen.")
    raise ReservedError(message, found, allowed)


def overridden_data(found: Sequence[HeldReservation]) -> list[dict[str, object]]:
    """Writes overridden reservations for the history event of the loan.

    :param found: Reservations overridden.
    :return: Title and period of each, JSON-ready.
    """
    return [
        {
            "title": held.reservation.title,
            "starts_on": held.reservation.starts_on.isoformat(),
            "ends_on": held.reservation.ends_on.isoformat(),
        }
        for held in found
    ]


def upcoming(
    db: Session, ctx: GroupContext, kind: LoanKind, object_id: uuid.UUID, from_day: date
) -> list[HeldReservation]:
    """Lists the reservations of an object that are not over yet, for its page.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Loan kind of the object.
    :param object_id: The object, loaded by the caller restricted to the group.
    :param from_day: Today; reservations that ended before are left out.
    :return: Reservations by first day; empty for a kind that is not reservable.
    """
    if not kind.reservable:
        return []
    return find(db, kind.key, [object_id], from_day, None)


def cancel(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    object_id: uuid.UUID,
    reservation_id: uuid.UUID,
    from_day: date,
) -> HeldReservation:
    """Cancels a reservation of an object from the side of the object (#453).

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param kind: Loan kind of the object.
    :param object_id: The object, loaded by the caller restricted to the group.
    :param reservation_id: The reservation.
    :param from_day: Today; only reservations not over yet can be cancelled here.
    :return: The cancelled reservation.
    :raises LookupError: When the object has no such reservation of the group.
    :raises PermissionError: When the user may not cancel it.
    """
    for held in upcoming(db, ctx, kind, object_id, from_day):
        if held.reservation.id != reservation_id or held.reservation.group_id != ctx.group.id:
            continue
        if not may_override(ctx, kind, held):
            raise PermissionError(_(CANCEL_DENIED))
        held.source.cancel(db, ctx.group.id, reservation_id)
        return held
    raise LookupError(reservation_id)


@dataclass(frozen=True)
class ObjectHint:
    """Why an object may not be there in a reserved period.

    :param text: German hint (``ausgegeben bis 05.07.2027``, ``in Reparatur``).
    :param serious: Whether the object is surely missing (out, in repair) rather than a hint.
    """

    text: str
    serious: bool = True


def hints(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    periods: Sequence[tuple[uuid.UUID, uuid.UUID, date, date]],
) -> dict[uuid.UUID, list[ObjectHint]]:
    """Tells for reservations whether their object is out, unusable or reserved twice then.

    :param db: Database session.
    :param ctx: Group context of the request; recipients are named only to those who may lend
        the kind, and only for loans of the own group.
    :param kind: Loan kind of the objects.
    :param periods: Reservation id, object id, first and last day of each reservation.
    :return: Hints by reservation id, only for reservations with any.
    """
    if not periods:
        return {}
    ids = {object_id for _rid, object_id, _start, _end in periods}
    first = min(start for _rid, _oid, start, _end in periods)
    loans = list(
        db.scalars(
            select(Loan).where(
                Loan.kind == kind.key,
                Loan.object_id.in_(ids),
                Loan.returned_on.is_(None),
            )
        )
    )
    unusable = dict(kind.unavailable(db, ctx.group.id, ids)) if kind.unavailable else {}
    others = find(db, kind.key, ids, first, None)
    named = ctx.can(kind.permission)
    found: dict[uuid.UUID, list[ObjectHint]] = {}
    for reservation_id, object_id, start, end in periods:
        notes: list[ObjectHint] = []
        for loan in loans:
            if loan.object_id != object_id or loan.issued_on > end:
                continue
            if loan.due_on is not None and loan.due_on < start:
                continue
            who = (
                " " + _("an {name}").format(name=shown_recipient(loan.recipient_name))
                if named and loan.group_id == ctx.group.id
                else ""
            )
            units = f"{loan.quantity} × " if loan.stock else ""
            until = (
                " " + _("bis {day}").format(day=_day(loan.due_on))
                if loan.due_on
                else " " + _("ohne Rückgabedatum")
            )
            notes.append(ObjectHint(f"{units}{kind.done}{who}{until}"))
        if object_id in unusable:
            notes.append(ObjectHint(unusable[object_id]))
        for held in others:
            item = held.reservation
            if item.id == reservation_id or item.object_id != object_id:
                continue
            if item.starts_on > end or item.ends_on < start:
                continue
            notes.append(
                ObjectHint(
                    _("auch vorgemerkt: {what}").format(what=describe(held, ctx.group.id)), False
                )
            )
        if notes:
            found[reservation_id] = notes
    return found


@dataclass(frozen=True)
class IssueNotice:
    """The reservations an issue form names before anything is sent (#453).

    :param texts: One German line per reservation not over yet (``describe``).
    :param may_override: Whether the user may override every one of them; the form then offers
        the confirmation to issue anyway.
    :param by_object: The same lines by object, for the rows of an issue of several objects.
    """

    texts: list[str]
    may_override: bool
    by_object: dict[uuid.UUID, list[str]] = field(default_factory=dict)


def issue_notice(
    db: Session, ctx: GroupContext, kind: LoanKind, object_ids: Collection[uuid.UUID], day: date
) -> IssueNotice:
    """Collects the reservations of objects about to go out, for the forms that issue.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param kind: Loan kind of the objects.
    :param object_ids: The objects, loaded by the caller restricted to the group.
    :param day: Today; reservations that ended before are left out.
    :return: Lines and whether the user may override all; no lines for a kind that is not
        reservable.
    """
    if not kind.reservable or not object_ids:
        return IssueNotice([], False)
    found = find(db, kind.key, object_ids, day, None)
    by_object: dict[uuid.UUID, list[str]] = {}
    for held in found:
        by_object.setdefault(held.reservation.object_id, []).append(describe(held, ctx.group.id))
    return IssueNotice(
        [describe(held, ctx.group.id) for held in found],
        bool(found) and all(may_override(ctx, kind, held) for held in found),
        by_object,
    )


@dataclass(frozen=True)
class ReservationLine:
    """A reservation as the page of the object shows it (#453).

    :param held: The reservation.
    :param text: German line (``describe``), the project named only for who may read it.
    :param url: Full path of the project page, ``None`` for who may not open it.
    :param may_cancel: Whether the user may cancel it here.
    """

    held: HeldReservation
    text: str
    url: str | None
    may_cancel: bool


def object_lines(
    db: Session, ctx: GroupContext, kind: LoanKind, object_id: uuid.UUID, day: date
) -> list[ReservationLine]:
    """Lists the reservations of an object that are not over yet, for its page and the API.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Loan kind of the object.
    :param object_id: The object, loaded by the caller restricted to the group.
    :param day: Today.
    :return: Lines by first day.
    """
    from tutti.modules import module_readable

    lines = []
    for held in upcoming(db, ctx, kind, object_id, day):
        readable = held.reservation.group_id == ctx.group.id and module_readable(ctx, held.module)
        lines.append(
            ReservationLine(
                held,
                describe(held, ctx.group.id, named=readable),
                f"/g/{ctx.group.slug}{held.reservation.path}" if readable else None,
                may_override(ctx, kind, held),
            )
        )
    return lines
