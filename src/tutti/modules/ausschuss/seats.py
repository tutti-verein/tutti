# SPDX-License-Identifier: AGPL-3.0-or-later
"""The line-up of the committee (#593): who belongs to it, with function, nickname and period.

A seat is a person (a member of the group or a free-text name), their function ("Kassier"), a
nickname for the minutes and the period they hold it. Stepping down is an end date, the seat
stays so old minutes still read right. The line-up lists people and grants **no rights**: rights
come from roles only (``access.py``); ``seats_without_read`` finds members in the line-up whom
the roles do not let read the minutes, so the setup page can point at it. The nickname ("Toni",
"Anna B.") is unique per group, upper and lower case alike.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.access import all_permission_keys, permissions_of
from tutti.clock import today
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import CommitteeOffice, CommitteeSeat, Group, Membership, SeatKind
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.common import (
    CommitteeError,
    Person,
    changes_of,
    check_period,
    person_label,
    resolve_person,
    text_or_none,
)
from tutti.modules.ausschuss.history import SEAT_KIND
from tutti.modules.ausschuss.loading import seat_in_group
from tutti.shared_state import SharedState

# Longest nickname, as in the column
MAX_SHORT_NAME = 100
# Kinds of seats that run for the term of the office; by-elections and acting seats do not
TERM_KINDS = (SeatKind.ELECTED, SeatKind.APPOINTED)


@dataclass(frozen=True)
class SeatValues:
    """What is entered for a seat.

    :param person: A member of the group or a free-text name.
    :param short_name: Nickname the minutes use ("Toni"), unique per group.
    :param function: Function in the committee ("Kassier").
    :param active_from: First day of the seat.
    :param active_to: Last day of the seat; stepping down sets it.
    :param office_id: Office of the group the seat belongs to (#753).
    :param elected_on: Day of the election or appointment.
    :param elected_until: End of the term; empty is suggested from the term of the office on
        creation.
    :param kind: How the person came to the seat.
    """

    person: Person
    short_name: str | None = None
    function: str | None = None
    active_from: date | None = None
    active_to: date | None = None
    office_id: uuid.UUID | None = None
    elected_on: date | None = None
    elected_until: date | None = None
    kind: SeatKind = SeatKind.ELECTED


def add_years(day: date, years: int) -> date:
    """Moves a day by whole years; 29 February becomes 28 February in other years.

    :param day: The day.
    :param years: Number of years, may be negative.
    :return: The same day in the other year.
    :raises ValueError: when the year leaves the range of ``date`` (1 to 9999).
    """
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def suggested_until(elected_on: date | None, term_years: int) -> date | None:
    """Suggests the end of a term: the day of the election, the term later.

    :param elected_on: Day of the election.
    :param term_years: Term of the office in years.
    :return: The suggestion, ``None`` without an election day or when the end would lie beyond
        the year 9999.
    """
    if elected_on is None:
        return None
    try:
        return add_years(elected_on, term_years)
    except ValueError:
        return None


def seats_of(
    db: Session, group: Group, *, on: date | None = None, current_only: bool = False
) -> list[CommitteeSeat]:
    """Lists the seats of the group in their order.

    :param db: Database session.
    :param group: Group of the committee.
    :param on: Only seats held on this day (``holds_on``), for whoever asks who is in office.
    :param current_only: Leave out seats whose last day has passed; those that start later stay,
        the setup page shows them to be edited.
    :return: The seats by position, then creation.
    """
    statement = select(CommitteeSeat).where(CommitteeSeat.group_id == group.id)
    if on is not None:
        statement = statement.where(
            or_(CommitteeSeat.active_from.is_(None), CommitteeSeat.active_from <= on),
            or_(CommitteeSeat.active_to.is_(None), CommitteeSeat.active_to >= on),
        )
    if current_only:
        statement = statement.where(
            (CommitteeSeat.active_to.is_(None)) | (CommitteeSeat.active_to >= today())
        )
    return list(
        db.scalars(
            statement.order_by(CommitteeSeat.position, CommitteeSeat.created_at, CommitteeSeat.id)
        )
    )


def is_current(seat: CommitteeSeat) -> bool:
    """Tells whether the seat has not ended yet; it may start only later (``holds_on``).

    :param seat: The seat.
    :return: ``False`` once the last day lies in the past.
    """
    return seat.active_to is None or seat.active_to >= today()


def holds_on(seat: CommitteeSeat, day: date) -> bool:
    """Tells whether a seat is held on a day.

    :param seat: The seat.
    :param day: The day, usually today or the day of a meeting.
    :return: ``True`` when the day lies inside its period.
    """
    return (seat.active_from is None or seat.active_from <= day) and (
        seat.active_to is None or seat.active_to >= day
    )


def seat_state(db: Session, seat: CommitteeSeat) -> dict[str, object]:
    """Describes a seat for the history; the person is shown by name.

    :param db: Database session.
    :param seat: The seat.
    :return: Values by field name of ``history.SEAT_FIELDS``.
    """
    return {
        "person": person_label(db, seat.membership_id, seat.name),
        "short_name": seat.short_name,
        "function": seat.function,
        "active_from": seat.active_from,
        "active_to": seat.active_to,
        "office": db.scalar(
            select(CommitteeOffice.name).where(CommitteeOffice.id == seat.office_id)
        )
        if seat.office_id
        else None,
        "kind": seat.kind,
        "elected_on": seat.elected_on,
        "elected_until": seat.elected_until,
    }


def _checked_short_name(
    db: Session, group: Group, short_name: str | None, own_id: uuid.UUID | None
) -> str | None:
    """Trims a nickname and checks that no other seat of the group has it.

    :param db: Database session.
    :param group: Group of the committee.
    :param short_name: Entered nickname.
    :param own_id: The seat that is changed, so it does not clash with itself.
    :return: The nickname, ``None`` when empty.
    :raises CommitteeError: when it is too long or another seat has it.
    """
    clean = text_or_none(short_name, "short_name", _("Der Rufname"), MAX_SHORT_NAME)
    if clean is None:
        return None
    statement = (
        select(func.count())
        .select_from(CommitteeSeat)
        .where(
            CommitteeSeat.group_id == group.id,
            func.lower(CommitteeSeat.short_name) == clean.lower(),
        )
    )
    if own_id is not None:
        statement = statement.where(CommitteeSeat.id != own_id)
    if db.scalar(statement):
        raise coded(
            CommitteeError(_("Dieser Rufname ist in der Besetzung schon vergeben."), "short_name"),
            "already_exists",
        )
    return clean


def _apply_seat(
    db: Session, group: Group, seat: CommitteeSeat, values: SeatValues, *, suggest: bool = False
) -> None:
    """Checks the values of a seat and writes them into it.

    :param db: Database session.
    :param group: Group of the committee.
    :param seat: The seat to fill.
    :param values: Entered values.
    :param suggest: Fill an empty end of the term from the term of the office (creation only).
    :raises CommitteeError: when a value breaks a rule.
    """
    membership_id, name = resolve_person(db, group, values.person)
    if membership_id is None and name is None:
        raise CommitteeError(_("Ein Mitglied oder ein Name fehlt."), "membership_id")
    # Historic: the seats also hold who had an office in the first years of the club
    check_days(
        CommitteeError,
        seat,
        historic=True,
        active_from=values.active_from,
        active_to=values.active_to,
        elected_on=values.elected_on,
        elected_until=values.elected_until,
    )
    check_period(values.active_from, values.active_to, "active_to", _("Das Ende"))
    check_period(
        values.elected_on, values.elected_until, "elected_until", _("Das Ende der Amtszeit")
    )
    office = None
    if values.office_id is not None:
        office = db.get(CommitteeOffice, values.office_id)
        if office is None or office.group_id != group.id:
            raise CommitteeError(_("Dieses Amt gehört nicht zur Gruppe."), "office_id")
    function = text_or_none(values.function, "function", _("Die Funktion"))
    elected_until = values.elected_until
    if office is not None:
        # The office names the function when nobody typed one, so labels and tasks keep working
        function = function or office.name
        if suggest and elected_until is None and values.kind in TERM_KINDS:
            elected_until = suggested_until(values.elected_on, office.term_years)
    seat.membership_id = membership_id
    seat.name = name
    seat.short_name = _checked_short_name(db, group, values.short_name, seat.id)
    seat.function = function
    seat.active_from = values.active_from
    seat.active_to = values.active_to
    seat.office_id = values.office_id
    seat.elected_on = values.elected_on
    seat.elected_until = elected_until
    seat.kind = values.kind


def create_seat(db: Session, group: Group, values: SeatValues) -> CommitteeSeat:
    """Adds a seat at the end of the line-up.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :return: The new seat, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    last = db.scalar(
        select(func.max(CommitteeSeat.position)).where(CommitteeSeat.group_id == group.id)
    )
    seat = CommitteeSeat(
        id=uuid.uuid4(), group_id=group.id, position=0 if last is None else last + 1
    )
    _apply_seat(db, group, seat, values, suggest=True)
    db.add(seat)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=SEAT_KIND,
        object_id=seat.id,
        event="created",
        data=seat_state(db, seat),
    )
    return seat


def update_seat(
    db: Session, group: Group, seat: CommitteeSeat, values: SeatValues
) -> CommitteeSeat:
    """Changes a seat and records what changed.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param seat: The seat, loaded with ``loading.seat_in_group``.
    :param values: Entered values.
    :return: The seat, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    before = seat_state(db, seat)
    _apply_seat(db, group, seat, values)
    db.flush()
    changes = changes_of(before, seat_state(db, seat))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=SEAT_KIND,
            object_id=seat.id,
            event="ended" if set(changes) == {"active_to"} and seat.active_to else "updated",
            data={"changes": changes},
        )
    return seat


def end_seat(db: Session, group: Group, seat: CommitteeSeat, last_day: date) -> CommitteeSeat:
    """Lets somebody step down: sets the last day of the seat, nothing else changes.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param seat: The seat.
    :param last_day: Last day they hold the seat.
    :return: The seat, flushed.
    :raises CommitteeError: when the day lies before the first day of the seat.
    """
    return update_seat(
        db,
        group,
        seat,
        SeatValues(
            person=Person(seat.membership_id, seat.name),
            short_name=seat.short_name,
            function=seat.function,
            active_from=seat.active_from,
            active_to=last_day,
            office_id=seat.office_id,
            elected_on=seat.elected_on,
            elected_until=seat.elected_until,
            kind=seat.kind,
        ),
    )


def order_seats(db: Session, group: Group, ids: Sequence[uuid.UUID]) -> list[CommitteeSeat]:
    """Sorts the seats: the listed ones come first in the given order, the rest follows.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param ids: Seat ids in the wanted order.
    :return: All seats of the group in the new order.
    :raises CommitteeError: when an id occurs twice.
    :raises LookupError: when an id is not a seat of the group.
    """
    if len(set(ids)) != len(ids):
        raise CommitteeError(_("Ein Platz kommt mehrfach in der Reihenfolge vor."), "ids")
    chosen = [seat_in_group(db, group, seat_id) for seat_id in ids]
    rest = [seat for seat in seats_of(db, group) if seat.id not in set(ids)]
    ordered = [*chosen, *rest]
    for position, seat in enumerate(ordered):
        if seat.position != position:
            seat.position = position
    db.flush()
    return ordered


def delete_seat(db: Session, seat: CommitteeSeat) -> None:
    """Deletes a seat; old minutes keep the names they show.

    :param db: Database session, the caller commits.
    :param seat: The seat.
    """
    record_event(
        db,
        group_id=seat.group_id,
        kind=SEAT_KIND,
        object_id=seat.id,
        event="deleted",
        data=seat_state(db, seat),
    )
    db.delete(seat)
    db.flush()


def seats_without_read(
    db: Session, group: Group, shared: SharedState | None = None
) -> list[CommitteeSeat]:
    """Finds seats of members who may not read the minutes with their roles.

    The line-up grants no rights; this only tells the setup page who is listed but cannot open
    the minutes (no role with ``ausschuss.lesen``). Seats that start later count, so the role can
    be given in time. Ended seats and free-text names do not count;
    the app admin holds every permission.

    :param db: Database session.
    :param group: Group of the committee.
    :param shared: Shared state for the cache of permissions, ``None`` for none.
    :return: The seats in line-up order.
    """
    seats = [seat for seat in seats_of(db, group, current_only=True) if seat.membership_id]
    found = []
    for seat in seats:
        membership = db.get(Membership, seat.membership_id)
        if membership is None:
            continue
        if membership.user.is_admin:
            granted = all_permission_keys()
        else:
            granted = permissions_of(db, group, membership, shared)
        if READ not in granted:
            found.append(seat)
    return found
