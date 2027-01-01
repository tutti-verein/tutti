# SPDX-License-Identifier: AGPL-3.0-or-later
"""The offices of the committee and their terms (#753): catalogue, elections due, hints, chronicle.

An office ("1. Vorsitz", "Kassier", "Beisitzer") is what the regulations name: how many people hold
it, whether it belongs to the committee, whether the general meeting elects it or the committee
appoints it, and the term in years. A seat of the line-up (``seats.py``) points at an office and
carries the term of one person (``elected_on``, ``elected_until``) and how they came to it
(``kind``). Offices grant **no rights**, as the line-up of #593 does not: the hints only name
people whose roles do not fit.

``elections_due`` lists what the next general meeting has to decide: seats whose term ends by the
cut-off day, by-elections and acting seats (they hold until the next ordinary meeting, whatever
their date says) and places below the minimum. The cut-off is given, else the day of the next
general meeting from the settings (set by hand until #755 delivers it), else a year from today.
``office_history`` is the chronicle: who held which office when, read from the seats; a seat that
ends stays with its last day, so the chronicle needs no table of its own.
"""

import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import N_, SUPPORTED, _, gettext, translations
from tutti.models import (
    CommitteeOffice,
    CommitteeSeat,
    CommitteeSettings,
    Group,
    OfficeAppointment,
    SeatKind,
)
from tutti.modules.ausschuss.common import (
    CommitteeError,
    changes_of,
    membership_names,
    required_text,
    text_or_none,
    values_of,
)
from tutti.modules.ausschuss.history import OFFICE_FIELDS, OFFICE_KIND
from tutti.modules.ausschuss.loading import office_in_group
from tutti.modules.ausschuss.seats import add_years, holds_on, seats_of, seats_without_read
from tutti.shared_state import SharedState

# Most people at one office, as the CHECK of the table
MAX_PLACES = 50
# Longest term in years, as the CHECK of the table
MAX_TERM_YEARS = 10
# Longest reference to the regulations, as in the column
MAX_BYLAW_REF = 100
# More offices than this in one person is worth a hint
MAX_OFFICES_PER_PERSON = 2
# Fewest people the chair offices together should have
MIN_CHAIR_PEOPLE = 2


@dataclass(frozen=True)
class DefaultOffice:
    """A usual office of a club, the way ``create_default_offices`` adds it.

    :param name: German name, marked for translation.
    :param seats_min: Fewest people.
    :param seats_max: Most people.
    :param is_chair: Chair office.
    :param in_committee: Part of the committee.
    :param appointment: Elected by the general meeting or appointed by the committee.
    """

    name: str
    seats_min: int = 1
    seats_max: int = 1
    is_chair: bool = False
    in_committee: bool = True
    appointment: OfficeAppointment = OfficeAppointment.ELECTED


# The offices an ordinary club's regulations name, in order. All with the usual term of two years.
DEFAULT_OFFICES: tuple[DefaultOffice, ...] = (
    DefaultOffice(N_("1. Vorsitz"), is_chair=True),
    DefaultOffice(N_("2. Vorsitz"), is_chair=True),
    DefaultOffice(N_("Kassier")),
    DefaultOffice(N_("Schriftführung")),
    DefaultOffice(N_("Dirigent"), appointment=OfficeAppointment.APPOINTED),
    DefaultOffice(N_("Jugendleitung")),
    DefaultOffice(N_("Beisitzer"), seats_min=0, seats_max=4),
    DefaultOffice(N_("Kassenprüfer"), seats_min=2, seats_max=2, in_committee=False),
)


@dataclass(frozen=True)
class OfficeValues:
    """What is entered for an office.

    :param name: Name, unique per group (upper and lower case alike).
    :param seats_min: Fewest people.
    :param seats_max: Most people, not below ``seats_min``.
    :param in_committee: Part of the committee.
    :param appointment: Elected by the general meeting or appointed by the committee.
    :param term_years: Term in years.
    :param is_chair: Chair office.
    :param bylaw_ref: Place in the regulations as typed ("§ 8 Abs. 2").
    """

    name: str | None
    seats_min: int = 1
    seats_max: int = 1
    in_committee: bool = True
    appointment: OfficeAppointment = OfficeAppointment.ELECTED
    term_years: int = 2
    is_chair: bool = False
    bylaw_ref: str | None = None


def offices_of(db: Session, group: Group) -> list[CommitteeOffice]:
    """Lists the offices of the group in their order.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The offices by position, then name.
    """
    return list(
        db.scalars(
            select(CommitteeOffice)
            .where(CommitteeOffice.group_id == group.id)
            .order_by(CommitteeOffice.position, CommitteeOffice.name)
        )
    )


def office_state(office: CommitteeOffice) -> dict[str, object]:
    """Describes an office for the history.

    :param office: The office.
    :return: Values by field name of ``history.OFFICE_FIELDS``.
    """
    return values_of(office, OFFICE_FIELDS)


def holders_of(db: Session, group: Group) -> dict[uuid.UUID, int]:
    """Counts the seats of each office that are held today.

    :param db: Database session.
    :param group: Group of the committee.
    :return: Number of seats by office id; offices without seats are missing.
    """
    counts: dict[uuid.UUID, int] = defaultdict(int)
    for seat in seats_of(db, group, on=today()):
        if seat.office_id is not None:
            counts[seat.office_id] += 1
    return dict(counts)


def _lock_offices(db: Session, group: Group) -> None:
    """Serializes the changes of the offices of one group until the transaction ends.

    Two requests that create the same name would both pass the check for a free name; the lock
    makes the second wait and see the first. Other groups are not held up.

    :param db: Database session; the lock is released at commit or rollback.
    :param group: Group of the committee.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"committee_offices:{group.id}"},
    )


def _checked(
    db: Session, group: Group, values: OfficeValues, own_id: uuid.UUID | None
) -> OfficeValues:
    """Trims and checks the values of an office.

    :param db: Database session.
    :param group: Group of the committee.
    :param values: Entered values.
    :param own_id: The office that is changed, so it does not clash with itself.
    :return: The values with the cleaned texts.
    :raises CommitteeError: when a value breaks a rule.
    """
    name = required_text(values.name, "name", _("Der Name"))
    statement = (
        select(func.count())
        .select_from(CommitteeOffice)
        .where(
            CommitteeOffice.group_id == group.id, func.lower(CommitteeOffice.name) == name.lower()
        )
    )
    if own_id is not None:
        statement = statement.where(CommitteeOffice.id != own_id)
    if db.scalar(statement):
        raise coded(
            CommitteeError(_("Es gibt schon ein Amt mit diesem Namen."), "name"), "already_exists"
        )
    if not 0 <= values.seats_min <= MAX_PLACES:
        raise CommitteeError(
            _("Die Mindestzahl der Plätze liegt zwischen 0 und {limit}.").format(limit=MAX_PLACES),
            "seats_min",
        )
    if not values.seats_min <= values.seats_max <= MAX_PLACES:
        raise CommitteeError(
            _("Die Höchstzahl der Plätze liegt zwischen der Mindestzahl und {limit}.").format(
                limit=MAX_PLACES
            ),
            "seats_max",
        )
    if not 1 <= values.term_years <= MAX_TERM_YEARS:
        raise CommitteeError(
            _("Die Amtsdauer liegt zwischen 1 und {limit} Jahren.").format(limit=MAX_TERM_YEARS),
            "term_years",
        )
    bylaw_ref = text_or_none(values.bylaw_ref, "bylaw_ref", _("Der Verweis"), MAX_BYLAW_REF)
    return OfficeValues(
        name,
        values.seats_min,
        values.seats_max,
        values.in_committee,
        values.appointment,
        values.term_years,
        values.is_chair,
        bylaw_ref,
    )


def _write(office: CommitteeOffice, values: OfficeValues) -> None:
    """Copies checked values into an office.

    :param office: The office.
    :param values: Checked values.
    """
    office.name = values.name or ""
    office.seats_min = values.seats_min
    office.seats_max = values.seats_max
    office.in_committee = values.in_committee
    office.appointment = values.appointment
    office.term_years = values.term_years
    office.is_chair = values.is_chair
    office.bylaw_ref = values.bylaw_ref


def _flush_unique(db: Session) -> None:
    """Flushes and turns a clash with the unique index of the names into the usual error.

    :param db: Database session.
    :raises CommitteeError: when the name is taken after all (the index is the last defence).
    """
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        raise coded(
            CommitteeError(_("Es gibt schon ein Amt mit diesem Namen."), "name"), "already_exists"
        ) from error


def create_office(db: Session, group: Group, values: OfficeValues) -> CommitteeOffice:
    """Adds an office at the end of the order.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :return: The new office, flushed.
    :raises CommitteeError: when a value breaks a rule or the name is taken.
    """
    _lock_offices(db, group)
    checked = _checked(db, group, values, None)
    last = db.scalar(
        select(func.max(CommitteeOffice.position)).where(CommitteeOffice.group_id == group.id)
    )
    office = CommitteeOffice(
        id=uuid.uuid4(), group_id=group.id, position=0 if last is None else last + 1
    )
    _write(office, checked)
    db.add(office)
    _flush_unique(db)
    record_event(
        db,
        group_id=group.id,
        kind=OFFICE_KIND,
        object_id=office.id,
        event="created",
        data=office_state(office),
    )
    return office


def update_office(
    db: Session, group: Group, office: CommitteeOffice, values: OfficeValues
) -> CommitteeOffice:
    """Changes an office; seats that carried its old name as function follow the new name.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param office: The office, loaded with ``loading.office_in_group``.
    :param values: Entered values.
    :return: The office, flushed.
    :raises CommitteeError: when a value breaks a rule or the name is taken.
    """
    _lock_offices(db, group)
    checked = _checked(db, group, values, office.id)
    before = office_state(office)
    old_name = office.name
    _write(office, checked)
    _flush_unique(db)
    if old_name != office.name:
        for seat in db.scalars(select(CommitteeSeat).where(CommitteeSeat.office_id == office.id)):
            if seat.function == old_name:
                seat.function = office.name
    changes = changes_of(before, office_state(office))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=OFFICE_KIND,
            object_id=office.id,
            event="updated",
            data={"changes": changes},
        )
    return office


def order_offices(db: Session, group: Group, ids: Sequence[uuid.UUID]) -> list[CommitteeOffice]:
    """Sorts the offices: the listed ones come first in the given order, the rest follows.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param ids: Office ids in the wanted order.
    :return: All offices of the group in the new order.
    :raises CommitteeError: when an id occurs twice.
    :raises LookupError: when an id is not an office of the group.
    """
    named = set(ids)
    if len(named) != len(ids):
        raise CommitteeError(_("Ein Amt kommt mehrfach in der Reihenfolge vor."), "ids")
    chosen = [office_in_group(db, group, office_id) for office_id in ids]
    rest = [office for office in offices_of(db, group) if office.id not in named]
    ordered = [*chosen, *rest]
    for position, office in enumerate(ordered):
        if office.position != position:
            office.position = position
    db.flush()
    return ordered


def delete_office(db: Session, office: CommitteeOffice) -> None:
    """Deletes an office; its seats stay with the name as function, so the chronicle still reads.

    :param db: Database session, the caller commits.
    :param office: The office.
    """
    for seat in db.scalars(select(CommitteeSeat).where(CommitteeSeat.office_id == office.id)):
        seat.function = seat.function or office.name
        # The database does the same (SET NULL); the session shows it at once
        seat.office_id = None
    record_event(
        db,
        group_id=office.group_id,
        kind=OFFICE_KIND,
        object_id=office.id,
        event="deleted",
        data=office_state(office),
    )
    db.delete(office)
    db.flush()


def create_default_offices(db: Session, group: Group) -> list[CommitteeOffice]:
    """Adds the usual offices of a club that the group does not have yet.

    Runs only on request. An office counts as present when the group has one with the German or the
    translated name, so pressing the button in the other language adds nothing twice.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :return: The offices that were added, in order; empty when all exist.
    """
    _lock_offices(db, group)
    existing = {office.name.lower() for office in offices_of(db, group)}
    created = []
    for default in DEFAULT_OFFICES:
        known = {translations(language).ugettext(default.name).lower() for language in SUPPORTED}
        if known & existing:
            continue
        name = gettext(default.name)
        created.append(
            create_office(
                db,
                group,
                OfficeValues(
                    name,
                    default.seats_min,
                    default.seats_max,
                    default.in_committee,
                    default.appointment,
                    is_chair=default.is_chair,
                ),
            )
        )
        existing.add(name.lower())
    return created


# --- Settings -------------------------------------------------------------------------------


@dataclass(frozen=True)
class OfficeSettings:
    """The settings of the committee module for one group.

    :param next_assembly_on: Day of the next general meeting; empty means a year from today.
    :param hint_many_offices: Hint when a person holds more than two offices.
    :param hint_chair_staffing: Hint when the chair offices have fewer than two people.
    :param hint_auditor_in_committee: Hint when somebody holds an office outside the committee and
        one inside (auditors who sit on the committee).
    """

    next_assembly_on: date | None = None
    hint_many_offices: bool = True
    hint_chair_staffing: bool = True
    hint_auditor_in_committee: bool = True


def office_settings(db: Session, group: Group) -> OfficeSettings:
    """Reads the settings of the group; a missing row means the defaults.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The settings.
    """
    row = db.get(CommitteeSettings, group.id)
    if row is None:
        return OfficeSettings()
    return OfficeSettings(
        row.next_assembly_on,
        row.hint_many_offices,
        row.hint_chair_staffing,
        row.hint_auditor_in_committee,
    )


def store_office_settings(db: Session, group: Group, values: OfficeSettings) -> OfficeSettings:
    """Writes the settings of the group.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: The new settings.
    :return: The settings as stored.
    :raises CommitteeError: for a day of a year that cannot be meant.
    """
    row = db.get(CommitteeSettings, group.id)
    check_days(CommitteeError, row, next_assembly_on=values.next_assembly_on)
    if row is None:
        row = CommitteeSettings(group_id=group.id)
        db.add(row)
    row.next_assembly_on = values.next_assembly_on
    row.hint_many_offices = values.hint_many_offices
    row.hint_chair_staffing = values.hint_chair_staffing
    row.hint_auditor_in_committee = values.hint_auditor_in_committee
    db.flush()
    return values


# --- Elections due --------------------------------------------------------------------------


class DueReason(StrEnum):
    """Why a seat is up for election."""

    TERM_ENDS = "term_ends"
    BY_ELECTION = "by_election"
    ACTING = "acting"


class CutoffSource(StrEnum):
    """Where the cut-off day of ``elections_due`` came from."""

    GIVEN = "given"
    SETTING = "setting"
    DEFAULT = "default"


@dataclass(frozen=True)
class DueSeat:
    """A seat that is up for election.

    :param seat: The seat.
    :param office: Its office, ``None`` for a seat without one.
    :param reason: Why it is due.
    :param overdue: The term has already ended and the person still holds the seat.
    """

    seat: CommitteeSeat
    office: CommitteeOffice | None
    reason: DueReason
    overdue: bool

    @property
    def appointed(self) -> bool:
        """Tells whether the committee itself appoints the office (not the general meeting).

        :return: ``True`` for an office with ``appointment`` ``appointed``; a seat without an
            office counts as elected.
        """
        return self.office is not None and self.office.appointment is OfficeAppointment.APPOINTED


@dataclass(frozen=True)
class Vacancy:
    """An office with fewer people than its minimum.

    :param office: The office.
    :param held: People who hold it now.
    :param missing: Places missing to the minimum.
    """

    office: CommitteeOffice
    held: int
    missing: int

    @property
    def appointed(self) -> bool:
        """Tells whether the committee itself appoints the office.

        :return: ``True`` for an office with ``appointment`` ``appointed``.
        """
        return self.office.appointment is OfficeAppointment.APPOINTED


@dataclass(frozen=True)
class ElectionsDue:
    """What the next general meeting has to decide.

    :param cutoff: Seats whose term ends on or before this day are due.
    :param source: Where the cut-off came from.
    :param seats: Due seats, by the end of the term; ``appointed`` tells which the committee
        itself fills (``committee_seats``) and which the general meeting (``assembly_seats``).
    :param vacancies: Offices below their minimum, in the order of the offices, split the same way.
    """

    cutoff: date
    source: CutoffSource
    seats: list[DueSeat] = field(default_factory=list)
    vacancies: list[Vacancy] = field(default_factory=list)

    @property
    def assembly_seats(self) -> list[DueSeat]:
        """Lists the due seats the general meeting decides on.

        :return: Seats of offices that are elected, and seats without an office.
        """
        return [each for each in self.seats if not each.appointed]

    @property
    def committee_seats(self) -> list[DueSeat]:
        """Lists the due seats the committee itself appoints.

        :return: Seats of offices that are appointed.
        """
        return [each for each in self.seats if each.appointed]

    @property
    def assembly_vacancies(self) -> list[Vacancy]:
        """Lists the understaffed offices the general meeting elects.

        :return: Vacancies of elected offices.
        """
        return [each for each in self.vacancies if not each.appointed]

    @property
    def committee_vacancies(self) -> list[Vacancy]:
        """Lists the understaffed offices the committee appoints.

        :return: Vacancies of appointed offices.
        """
        return [each for each in self.vacancies if each.appointed]


def elections_due(db: Session, group: Group, cutoff: date | None = None) -> ElectionsDue:
    """Finds the seats and places that are up for election by a cut-off day.

    :param db: Database session.
    :param group: Group of the committee.
    :param cutoff: The day of the general meeting; empty takes the setting, else a year from today.
    :return: Seats whose term ends on or before the cut-off, all by-elections and acting seats,
        and offices below their minimum on that day. Somebody who starts until then fills a place,
        a seat in the first list is not counted as free once more.
    """
    if cutoff is not None:
        day, source = cutoff, CutoffSource.GIVEN
    elif (assembly := office_settings(db, group).next_assembly_on) is not None:
        day, source = assembly, CutoffSource.SETTING
    else:
        day, source = add_years(today(), 1), CutoffSource.DEFAULT
    offices = {office.id: office for office in offices_of(db, group)}
    due: list[DueSeat] = []
    for seat in seats_of(db, group, on=today()):
        office = offices.get(seat.office_id) if seat.office_id else None
        if seat.kind in (SeatKind.BY_ELECTION, SeatKind.ACTING):
            reason = DueReason(seat.kind.value)
        elif seat.elected_until is not None and seat.elected_until <= day:
            reason = DueReason.TERM_ENDS
        else:
            continue
        overdue = seat.elected_until is not None and seat.elected_until < today()
        due.append(DueSeat(seat, office, reason, overdue))
    due.sort(key=lambda each: (each.seat.elected_until or day, each.seat.position))
    # A cut-off in the past asks for today, nobody can be elected for yesterday
    seats = {seat.id: seat for seat in seats_of(db, group, on=max(day, today()))}
    seats |= {each.seat.id: each.seat for each in due}
    held = Counter(seat.office_id for seat in seats.values())
    vacancies = [
        Vacancy(office, held[office.id], office.seats_min - held[office.id])
        for office in offices.values()
        if held[office.id] < office.seats_min
    ]
    return ElectionsDue(day, source, due, vacancies)


# --- Hints ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class OfficeHint:
    """A hint on the occupation of the offices; it blocks nothing.

    :param code: ``many_offices``, ``chair_staffing``, ``auditor_in_committee``, ``overstaffed``,
        ``no_office`` or ``no_read``.
    :param message: What the hint says, in the language of the request.
    :param people: Names of the people it is about (of the offices for ``overstaffed``); empty when
        it is about nobody in particular.
    """

    code: str
    message: str
    people: list[str]


def _person_key(seat: CommitteeSeat) -> str:
    """Tells which person a seat belongs to, a member or a free-text name.

    :param seat: The seat.
    :return: A key equal for all seats of one person.
    """
    return f"m:{seat.membership_id}" if seat.membership_id else f"n:{(seat.name or '').lower()}"


def _counts(seat: CommitteeSeat, offices: Mapping[uuid.UUID, CommitteeOffice]) -> bool:
    """Tells whether a seat makes its holder a member of the committee.

    The same rule as ``quorum.seats_on_day``.

    :param seat: The seat.
    :param offices: Offices of the group by id.
    :return: ``True`` for every seat of a group without offices, otherwise for a seat at an office
        that belongs to the committee.
    """
    if not offices:
        return True
    return seat.office_id is not None and offices[seat.office_id].in_committee


def _without_office(
    db: Session, group: Group, offices: Mapping[uuid.UUID, CommitteeOffice]
) -> list[str]:
    """Names the people who are not in the committee because their seat has no office.

    Seats that start later count, so the office can be entered in time. Whoever holds an office of
    the committee at the same time is left out: they count anyway.

    :param db: Database session.
    :param group: Group of the committee.
    :param offices: Offices of the group by id.
    :return: Their names, sorted; empty for a group without offices.
    """
    if not offices:
        return []
    seats = seats_of(db, group, current_only=True)
    counting = [seat for seat in seats if _counts(seat, offices)]
    found = []
    for seat in seats:
        if seat.office_id is not None:
            continue
        # Today, for a seat that starts later its first day
        day = max(today(), seat.active_from or today())
        person = _person_key(seat)
        if not any(_person_key(other) == person and holds_on(other, day) for other in counting):
            found.append(seat)
    names = membership_names(db, (seat.membership_id for seat in found))
    labels = {
        names.get(seat.membership_id, "") if seat.membership_id else (seat.name or "")
        for seat in found
    }
    return sorted(label for label in labels if label)


def office_hints(
    db: Session, group: Group, shared: SharedState | None = None, *, with_roles: bool = True
) -> list[OfficeHint]:
    """Lists the hints on the occupation of the offices.

    The three rules of the settings can be switched off per group. Three more are always on:
    offices with more current seats than places (``overstaffed``), people whose seat has no office
    although the group keeps offices (``no_office``), as after an office was deleted: they do not
    count as members of the committee (``quorum.seats_on_day``, #1453), and members of the
    committee without a role that lets them read the minutes (``no_read``): offices grant no
    rights, so somebody has to say that the roles do not fit.

    :param db: Database session.
    :param group: Group of the committee.
    :param shared: Shared state for the cache of permissions, ``None`` for none.
    :param with_roles: ``False`` leaves out ``no_read``, which tells about roles and is for those
        who may maintain the line-up.
    :return: The hints, empty when everything is in order.
    """
    settings = office_settings(db, group)
    offices = {office.id: office for office in offices_of(db, group)}
    seats = [seat for seat in seats_of(db, group, on=today()) if seat.office_id in offices]
    names = membership_names(db, (seat.membership_id for seat in seats))

    def label(seat: CommitteeSeat) -> str:
        """Names the holder of a seat."""
        return (
            names.get(seat.membership_id, seat.name or "")
            if seat.membership_id
            else (seat.name or "")
        )

    by_person: dict[str, list[CommitteeSeat]] = defaultdict(list)
    for seat in seats:
        by_person[_person_key(seat)].append(seat)
    hints: list[OfficeHint] = []
    if settings.hint_many_offices:
        many = [
            label(held[0])
            for held in by_person.values()
            if len({seat.office_id for seat in held}) > MAX_OFFICES_PER_PERSON
        ]
        if many:
            hints.append(
                OfficeHint(
                    "many_offices",
                    _("Diese Personen halten mehr als zwei Ämter."),
                    sorted(many),
                )
            )
    chair_seats = [seat for seat in seats if offices[seat.office_id].is_chair]
    if settings.hint_chair_staffing and any(office.is_chair for office in offices.values()):
        chairs = {_person_key(seat): label(seat) for seat in chair_seats}
        if len(chairs) < MIN_CHAIR_PEOPLE:
            hints.append(
                OfficeHint(
                    "chair_staffing",
                    _("Die Vorsitzämter sind mit weniger als zwei Personen besetzt."),
                    sorted(chairs.values()),
                )
            )
    if settings.hint_auditor_in_committee:
        both = [
            label(held[0])
            for held in by_person.values()
            if any(offices[seat.office_id].in_committee for seat in held)
            and any(not offices[seat.office_id].in_committee for seat in held)
        ]
        if both:
            hints.append(
                OfficeHint(
                    "auditor_in_committee",
                    _(
                        "Diese Personen halten ein Amt außerhalb des Ausschusses (etwa "
                        "Kassenprüfung) und zugleich eines im Ausschuss."
                    ),
                    sorted(both),
                )
            )
    held = Counter(seat.office_id for seat in seats)
    over = [office.name for office in offices.values() if held[office.id] > office.seats_max]
    if over:
        hints.append(
            OfficeHint(
                "overstaffed",
                _("Diese Ämter haben mehr Personen als Plätze (überbesetzt)."),
                sorted(over),
            )
        )
    outside = _without_office(db, group, offices)
    if outside:
        hints.append(
            OfficeHint(
                "no_office",
                _(
                    "Diese Personen haben einen Platz ohne Amt. Sie zählen nicht zum Ausschuss, "
                    "also weder für die Teilnahmeliste noch für die Beschlussfähigkeit."
                ),
                outside,
            )
        )
    lacking = [
        seat
        for seat in (seats_without_read(db, group, shared) if with_roles else [])
        if _counts(seat, offices)
    ]
    if lacking:
        lacking_names = membership_names(db, (seat.membership_id for seat in lacking))
        hints.append(
            OfficeHint(
                "no_read",
                _(
                    "Diese Personen sitzen im Ausschuss, haben aber keine Rolle mit dem Recht, "
                    "die Protokolle zu lesen. Ämter vergeben keine Rechte."
                ),
                sorted({lacking_names.get(seat.membership_id, "") for seat in lacking}),
            )
        )
    return hints


# --- Chronicle ------------------------------------------------------------------------------


@dataclass(frozen=True)
class ChronicleEntry:
    """One person in one office for one period.

    :param seat: The seat; an ended seat is the record of the past.
    :param office: Its office, ``None`` when the seat has none or the office was deleted.
    :param office_name: Name of the office, else the function of the seat.
    :param person: Name of the holder.
    :param starts_on: First day: the seat's first day, else the election day.
    :param ends_on: Last day of the seat; empty while it is held.
    """

    seat: CommitteeSeat
    office: CommitteeOffice | None
    office_name: str
    person: str | None
    starts_on: date | None
    ends_on: date | None


def office_history(
    db: Session,
    group: Group,
    *,
    office_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
) -> list[ChronicleEntry]:
    """Lists who held which office when, ended seats included.

    :param db: Database session.
    :param group: Group of the committee.
    :param office_id: Only this office.
    :param membership_id: Only the seats of this member.
    :return: The entries by start (undated first), then by the order of the line-up. Seats
        without office and without function are left out.
    """
    offices = {office.id: office for office in offices_of(db, group)}
    seats = [
        seat
        for seat in seats_of(db, group)
        if (seat.office_id or seat.function)
        and (office_id is None or seat.office_id == office_id)
        and (membership_id is None or seat.membership_id == membership_id)
    ]
    names = membership_names(db, (seat.membership_id for seat in seats))
    entries = []
    for seat in seats:
        office = offices.get(seat.office_id) if seat.office_id else None
        holder = names.get(seat.membership_id) if seat.membership_id else seat.name
        entries.append(
            ChronicleEntry(
                seat,
                office,
                office.name if office else (seat.function or ""),
                holder or seat.name,
                seat.active_from or seat.elected_on,
                seat.active_to,
            )
        )
    entries.sort(key=lambda each: (each.starts_on or date.min, each.seat.position))
    return entries
