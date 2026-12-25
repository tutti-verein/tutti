# SPDX-License-Identifier: AGPL-3.0-or-later
"""Card index of helpers and their requests per project (#542): the only place writing them.

Decisions of 05.12.2026: the card index belongs to the group. It holds everybody who helps or is
asked at events, members as well as passive members, parents, friends of the club or the fire
brigade, people without an account who never have to become members. Phone, email and notes are
personal data of third parties: card index and requests need ``organisation.helfer`` (checked by
the routes), whoever only reads the plans sees nothing of them, later only names in the shift
plan (#541). Everybody with the right sees every request, a filter shows "von mir angefragt".

- The circle of a person ("Aktiv", "Passiv", "Extern") comes from a value list of the group
  (``value_lists`` kind ``circle``), preset with ``DEFAULT_CIRCLES`` until the group saves its own.
- A member taken over from the group stays linked (``membership_id``): the pages show the
  current display name, the stored names are the ones of the day it was linked and remain when
  the membership ends.
- A request records per project and person the answer (``RequestStatus``), who asked and when,
  a note, the number of shifts promised and wishes. Every change of a request is written to the
  history (``organisation.request``) without names, so it holds no personal data.
- "Vorjahr übernehmen" (``take_over_previous``) adds every person of the previous project
  (``plan_templates.previous_project``, #448) as open request; the note of the person stays, the
  note of last year's request does not. "Nächstes Mal planen" does the same through the copy part
  ``REQUESTS_PART`` when the people come along.
- Deleting a person anonymises their requests (person, note and wishes go, status and shifts
  stay for the figures). People nobody asked for ``retention_years`` years (3 unless the group
  set another number) and who were in no shift, duty or list to bring since are suggested for
  deletion (#1058); deleting stays a click of a person.

Shifts come from the shift plan (#541): ``shift_counts`` counts them for the card index and the
request list, ``mismatch_of`` compares them with the promise ("zugesagt, nicht eingeteilt",
"eingeteilt, nicht zugesagt", "mehr eingeteilt als zugesagt"), ``assigned_without_request``
names the people in shifts nobody asked. Deleting a person anonymises their assignments as well.

Objects are loaded restricted to the group (``*_in_group``); an id of another group raises
``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select, union_all
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.clock import to_local, today
from tutti.date_limits import check_days
from tutti.db import lock_row
from tutti.history.service import record_event
from tutti.i18n import N_, _, _l, lazy_pgettext
from tutti.models import (
    Group,
    Membership,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    PlanningSettings,
    PlanningShift,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    RequestStatus,
    User,
)
from tutti.modules.organisation.blueprint import COPY_PARTS, Anchor, CopyPart
from tutti.modules.organisation.contacts import EMAIL, MAX_EMAIL, MAX_PHONE, PHONE
from tutti.modules.organisation.register_link import RegisterData, add_people, register_data
from tutti.modules.organisation.service import MAX_DESCRIPTION, MAX_NAME, PlanningError
from tutti.value_lists import CIRCLE, ValueListError, find_value, read_list, set_list

# Kind of a request in the history
REQUEST_KIND = "organisation.request"
# Circles a group starts with until it saves its own list
DEFAULT_CIRCLES = ("Aktiv", "Passiv", "Extern")
# Years without a request, shift, duty or pledge after which a person is suggested for deletion
# (decision of 05.12.2026)
DEFAULT_RETENTION_YEARS = 3
MAX_RETENTION_YEARS = 20
MAX_PERSON_NAME = 100
MAX_SHIFTS = 99
# Name shown for a request whose person was deleted
DELETED = N_("Person gelöscht")

STATUS_LABELS = {
    RequestStatus.OPEN: _l("Offen"),
    RequestStatus.ASKED: _l("Angefragt"),
    RequestStatus.YES: lazy_pgettext("request answer", "Zusage"),
    RequestStatus.NO: _l("Absage"),
}
# Columns of a request in the history, with their German names; names (also of the member who
# asked, the actor of an event is recorded anyway) and notes are left out
REQUEST_FIELDS = {
    "status": N_("Antwort"),
    "requested_on": N_("Angefragt am"),
    "shifts": N_("Zugesagte Schichten"),
}
REQUEST_EVENTS = {"status": N_("Antwort geändert"), "anonymised": N_("Person gelöscht")}


@dataclass(frozen=True)
class PersonValues:
    """Values of a person of the card index as entered.

    :param last_name: Last name, or the only name; required.
    :param first_name: First name.
    :param phone: Phone number.
    :param email: Email address.
    :param circle: Circle from the list of the group.
    :param affiliation: Where one knows the person from.
    :param note: Note about the person, e.g. who keeps in touch with them.
    :param archived: Whether the person is no longer offered for new requests.
    """

    last_name: str
    first_name: str | None = None
    phone: str | None = None
    email: str | None = None
    circle: str | None = None
    affiliation: str | None = None
    note: str | None = None
    archived: bool = False


@dataclass(frozen=True)
class Asker:
    """The member who asks or changes a request.

    :param membership_id: Membership, ``None`` for an app admin without membership.
    :param name: Display name, kept with the request.
    """

    membership_id: uuid.UUID | None
    name: str


@dataclass(frozen=True)
class RequestValues:
    """Values of a request as entered.

    :param status: Answer.
    :param note: Note about this request.
    :param shifts: Number of shifts promised.
    :param wishes: Days or areas the person would like.
    :param requested_by_membership_id: Member who asked; ``None`` keeps nobody.
    :param requested_on: Day of asking.
    """

    status: RequestStatus = RequestStatus.OPEN
    note: str | None = None
    shifts: int | None = None
    wishes: str | None = None
    requested_by_membership_id: uuid.UUID | None = None
    requested_on: date | None = None


@dataclass(frozen=True)
class PersonRow:
    """A person of the card index as the pages and the API show it.

    :param person: The person.
    :param member_name: Current display name of the linked member, ``None`` without a link.
    :param last_asked: Day of the latest request, ``None`` when nobody asked yet.
    :param register: Data of the linked register person (#721), ``None`` without a link or while
        the module is off.
    :param last_helped: Latest day with a shift, duty or pledge, also one to come, ``None``
        without any.
    """

    person: PlanningPerson
    member_name: str | None = None
    last_asked: date | None = None
    register: RegisterData | None = None
    last_helped: date | None = None

    @property
    def phone(self) -> str | None:
        """Phone number to show: the register's while linked and the module is on.

        :return: The number, ``None`` when there is none to show.
        """
        return self.register.phone if self.register else self.person.phone

    @property
    def email(self) -> str | None:
        """Email address to show: the register's while linked and the module is on.

        :return: The address, ``None`` when there is none to show.
        """
        return self.register.email if self.register else self.person.email

    @property
    def name(self) -> str:
        """Name to show: the display name of a member, else first and last name.

        :return: The name.
        """
        if self.member_name:
            return self.member_name
        if self.register:
            return self.register.name
        return " ".join(part for part in (self.person.first_name, self.person.last_name) if part)

    @property
    def name_parts(self) -> tuple[str | None, str]:
        """First and last name from the same source as :attr:`name`.

        Members are split by the last word of their display name, linked register people use
        the register's fields, everybody else the fields of the card index.

        :return: First name (``None`` for none) and last name.
        """
        if self.member_name:
            return split_name(self.member_name)
        if self.register:
            return self.register.first_name, self.register.last_name
        return self.person.first_name, self.person.last_name

    @property
    def sort_key(self) -> tuple[str, str]:
        """Sorts by last name, then first name, from the same source as :attr:`name`.

        :return: The key.
        """
        first, last = self.name_parts
        return (last.casefold(), (first or "").casefold())


@dataclass(frozen=True)
class RequestRow:
    """A request with its person and last year's request of the same person.

    :param request: The request.
    :param person: The person, ``None`` once deleted.
    :param previous: Request of the same person in the previous project, if any.
    :param shifts_planned: Shifts the person is assigned to in this project (#541), ``None``
        while the project has no shift.
    """

    request: PlanningRequest
    person: PersonRow | None
    previous: PlanningRequest | None = None
    shifts_planned: int | None = None

    @property
    def mismatch(self) -> str | None:
        """Compares the promise with the shifts assigned (#541).

        :return: A key of ``MISMATCH_LABELS``, ``None`` when both agree or there is no plan.
        """
        return mismatch_of(self.request, self.shifts_planned)

    @property
    def name(self) -> str:
        """Name of the person, or the note that it was deleted.

        :return: The name.
        """
        return self.person.name if self.person is not None else _(DELETED)


# Differences between the request list and the shift plan (#541)
MISMATCH_LABELS = {
    "not_assigned": _l("Zugesagt, nicht eingeteilt"),
    "not_promised": _l("Eingeteilt, nicht zugesagt"),
    "more_than_promised": _l("Mehr eingeteilt als zugesagt"),
}


def mismatch_of(request: PlanningRequest, planned: int | None) -> str | None:
    """Compares the answer and the shifts promised of a request with the shifts assigned.

    :param request: The request.
    :param planned: Shifts assigned in the project, ``None`` while it has no shift.
    :return: ``not_assigned``, ``not_promised``, ``more_than_promised`` or ``None``.
    """
    if planned is None:
        return None
    if request.status == RequestStatus.YES:
        if planned == 0:
            return "not_assigned"
        if request.shifts is not None and planned > request.shifts:
            return "more_than_promised"
        return None
    return "not_promised" if planned > 0 else None


@dataclass(frozen=True)
class RequestFigures:
    """Figures of the requests of a project.

    :param open: Not asked yet.
    :param asked: Asked, no answer yet.
    :param yes: Promised.
    :param no: Declined.
    :param shifts: Shifts promised in total.
    """

    open: int = 0
    asked: int = 0
    yes: int = 0
    no: int = 0
    shifts: int = 0

    @property
    def total(self) -> int:
        """Counts every request.

        :return: The sum.
        """
        return self.open + self.asked + self.yes + self.no


@dataclass(frozen=True)
class PersonProject:
    """A project a person was asked for, for the page of the person.

    :param project: The project.
    :param request: The request.
    :param shifts_planned: Shifts assigned there (#541), ``None`` while it has no shift.
    """

    project: PlanningProject
    request: PlanningRequest
    shifts_planned: int | None = None


@dataclass
class RequestFilter:
    """Filters of the request list of a project.

    :param status: Only this answer, empty for all.
    :param asked_by: Only requests of this membership ("von mir angefragt").
    :param circle: Only people of this circle.
    :param query: Text searched in the names.
    """

    status: str = ""
    asked_by: uuid.UUID | None = None
    circle: str = ""
    query: str = ""

    @property
    def active(self) -> bool:
        """Tells whether any filter is set.

        :return: ``True`` when the list is narrowed.
        """
        return bool(self.status or self.asked_by or self.circle or self.query)


@dataclass
class PeopleFilter:
    """Filters of the card index.

    :param query: Text searched in names, affiliation and, with the right, phone and email.
    :param circle: Only this circle.
    :param affiliation: Only this affiliation.
    :param archived: Archived people instead of the active ones.
    :param stale: Only people suggested for deletion.
    """

    query: str = ""
    circle: str = ""
    affiliation: str = ""
    archived: bool = False
    stale: bool = False


def _text(value: str | None, field_name: str, label: str, limit: int) -> str | None:
    """Trims a text and checks its length.

    :param value: Entered text.
    :param field_name: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = (value or "").replace("\r\n", "\n").strip()
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field_name,
        )
    return trimmed or None


def split_name(name: str) -> tuple[str | None, str]:
    """Splits a full name into first and last name; the last word is the last name.

    :param name: Full name, e.g. a display name.
    :return: First name (``None`` for a single word) and last name.
    """
    words = name.split()
    if not words:
        return None, ""
    if len(words) == 1:
        return None, words[0]
    return " ".join(words[:-1]), words[-1]


# --- Settings -------------------------------------------------------------------------------


def circles(db: Session, group: Group) -> list[str]:
    """Lists the circles of the card index of a group.

    :param db: Database session.
    :param group: The group.
    :return: The saved list, ``DEFAULT_CIRCLES`` while the group has none.
    """
    return read_list(db, group.id, CIRCLE) or list(DEFAULT_CIRCLES)


def set_circles(db: Session, group: Group, values: Iterable[str]) -> list[str]:
    """Saves the circles of a group; people keep their circle also when it leaves the list.

    An empty list brings back ``DEFAULT_CIRCLES``.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param values: The circles in their order.
    :return: The circles as stored.
    :raises PlanningError: for a value that is too long or too many values.
    """
    try:
        return set_list(db, group.id, CIRCLE, "", values, field="circles") or list(DEFAULT_CIRCLES)
    except ValueListError as error:
        raise PlanningError(str(error), "circles") from None


def retention_years(db: Session, group: Group) -> int:
    """Gives the years without a request or help after which a person is suggested for deletion.

    :param db: Database session.
    :param group: The group.
    :return: The years, ``DEFAULT_RETENTION_YEARS`` unless the group set another number.
    """
    settings = db.get(PlanningSettings, group.id)
    return settings.helper_retention_years if settings is not None else DEFAULT_RETENTION_YEARS


def set_retention_years(db: Session, group: Group, years: int) -> int:
    """Sets the years after which the card index suggests deleting a person.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param years: Whole years, 1 to ``MAX_RETENTION_YEARS``.
    :return: The years as stored.
    :raises PlanningError: outside the range.
    """
    if not 1 <= years <= MAX_RETENTION_YEARS:
        raise PlanningError(
            _("Bitte eine Zahl von 1 bis {max} Jahren eingeben.").format(max=MAX_RETENTION_YEARS),
            "retention_years",
        )
    settings = db.get(PlanningSettings, group.id)
    if settings is None:
        settings = PlanningSettings(group_id=group.id)
        db.add(settings)
    settings.helper_retention_years = years
    db.flush()
    return years


# --- People ---------------------------------------------------------------------------------


def person_in_group(db: Session, group: Group, person_id: uuid.UUID) -> PlanningPerson:
    """Loads a person of the card index of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param person_id: Id of the person.
    :return: The person.
    :raises LookupError: when it does not exist in this group.
    """
    person = db.get(PlanningPerson, person_id)
    if person is None or person.group_id != group.id:
        raise LookupError(person_id)
    return person


def member_names(db: Session, group: Group) -> dict[uuid.UUID, str]:
    """Reads the display names of the members of a group.

    :param db: Database session.
    :param group: The group.
    :return: Display name by membership.
    """
    rows = db.execute(
        select(Membership.id, User.display_name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id)
    ).all()
    return {row[0]: row[1] for row in rows}


def last_asked(db: Session, group: Group) -> dict[uuid.UUID, date]:
    """Gives the day each person of a group was asked last.

    A request counts from the day it was asked, else from the day it was put on the list.

    :param db: Database session.
    :param group: The group.
    :return: Day by person; people never on a list are missing.
    """
    listed = func.max(PlanningRequest.created_at).filter(PlanningRequest.requested_on.is_(None))
    rows = db.execute(
        select(PlanningRequest.person_id, func.max(PlanningRequest.requested_on), listed)
        .where(PlanningRequest.group_id == group.id, PlanningRequest.person_id.is_not(None))
        .group_by(PlanningRequest.person_id)
    ).all()
    return {
        person_id: max(
            day for day in (asked, to_local(created).date() if created else None) if day is not None
        )
        for person_id, asked, created in rows
    }


def last_helped(db: Session, group: Group) -> dict[uuid.UUID, date]:
    """Gives the latest day each person of a group has a shift, a duty or something to bring.

    :param db: Database session.
    :param group: The group.
    :return: Day by person, also one to come; people never planned in are missing.
    """
    days = union_all(
        select(PlanningShiftAssignment.person_id, PlanningShiftDay.day)
        .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
        .where(PlanningShiftAssignment.group_id == group.id),
        # A duty names the entry of the card index or the member behind it
        select(PlanningPerson.id, PlanningShiftDay.day)
        .join(
            PlanningShiftRole,
            or_(
                PlanningShiftRole.person_id == PlanningPerson.id,
                PlanningShiftRole.membership_id == PlanningPerson.membership_id,
            ),
        )
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShiftRole.day_id)
        .where(PlanningPerson.group_id == group.id, PlanningShiftRole.group_id == group.id),
        select(PlanningBringPledge.person_id, PlanningShiftDay.day)
        .join(PlanningBringCategory, PlanningBringCategory.id == PlanningBringPledge.category_id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningBringCategory.day_id)
        .where(PlanningBringPledge.group_id == group.id),
    ).subquery()
    rows = db.execute(
        select(days.c.person_id, func.max(days.c.day))
        .where(days.c.person_id.is_not(None))
        .group_by(days.c.person_id)
    ).all()
    return {row[0]: row[1] for row in rows}


def _rows(
    db: Session, group: Group, people: Iterable[PlanningPerson], with_last: bool = True
) -> list[PersonRow]:
    """Builds the rows of people with the names of linked members, sorted by name.

    :param db: Database session.
    :param group: The group.
    :param people: The people.
    :param with_last: Whether the days of the latest request and help are read.
    :return: The rows by last name.
    """
    names = member_names(db, group)
    asked = last_asked(db, group) if with_last else {}
    helped = last_helped(db, group) if with_last else {}
    people = list(people)
    linked = register_data(
        db, group, [each.register_person_id for each in people if each.register_person_id]
    )
    rows = [
        PersonRow(
            person,
            names.get(person.membership_id) if person.membership_id else None,
            asked.get(person.id),
            linked.get(person.register_person_id) if person.register_person_id else None,
            helped.get(person.id),
        )
        for person in people
    ]
    return sorted(rows, key=lambda row: row.sort_key)


def person_rows(db: Session, group: Group, found: Iterable[PlanningPerson]) -> list[PersonRow]:
    """Builds the rows of some people without reading their latest request and help.

    :param db: Database session.
    :param group: The group.
    :param found: The people, all of this group.
    :return: The rows by name, with the data of the register where linked (#721).
    """
    return _rows(db, group, found, with_last=False)


def stale_since(db: Session, group: Group) -> date:
    """Gives the day before which a person counts as not asked and not planned in for too long.

    :param db: Database session.
    :param group: The group.
    :return: Today minus the retention years of the group.
    """
    years = retention_years(db, group)
    now = today()
    try:
        return now.replace(year=now.year - years)
    except ValueError:  # 29 February
        return now.replace(year=now.year - years, day=28)


def is_stale(row: PersonRow, since: date) -> bool:
    """Tells whether a person is suggested for deletion.

    :param row: The person with the days of the latest request and help.
    :param since: Day from ``stale_since``.
    :return: ``True`` when the latest request, shift, duty or pledge is older, without any of
        them the entry itself.
    """
    known = [day for day in (row.last_asked, row.last_helped) if day is not None]
    return max(known, default=to_local(row.person.created_at).date()) < since


def people(
    db: Session, group: Group, chosen: PeopleFilter | None = None, details: bool = True
) -> list[PersonRow]:
    """Lists the card index of a group, filtered.

    :param db: Database session.
    :param group: The group.
    :param chosen: Filters, ``None`` for every active person.
    :param details: Whether the search looks into phone and email.
    :return: The people by last name.
    """
    chosen = chosen or PeopleFilter()
    statement = select(PlanningPerson).where(PlanningPerson.group_id == group.id)
    if not chosen.stale:
        statement = statement.where(PlanningPerson.archived.is_(chosen.archived))
    if chosen.circle:
        statement = statement.where(func.lower(PlanningPerson.circle) == chosen.circle.lower())
    if chosen.affiliation:
        statement = statement.where(
            func.lower(PlanningPerson.affiliation) == chosen.affiliation.lower()
        )
    rows = _rows(db, group, db.scalars(statement))
    text = chosen.query.strip().casefold()
    if text:
        rows = [
            row
            for row in rows
            if text in row.name.casefold()
            or text
            in " ".join(filter(None, (row.person.first_name, row.person.last_name))).casefold()
            or text in (row.person.affiliation or "").casefold()
            or (details and text in (row.phone or "").casefold())
            or (details and text in (row.email or "").casefold())
        ]
    if chosen.stale:
        since = stale_since(db, group)
        rows = [row for row in rows if is_stale(row, since)]
    return rows


def people_total(db: Session, group: Group, archived: bool | None = False) -> int:
    """Counts the card index without search and filters, for the line "3 von 244 Personen" (#609).

    :param db: Database session.
    :param group: The group.
    :param archived: ``False`` for the active people, ``True`` for the archive, ``None`` for
        everybody (the deletion suggestions look at both).
    :return: The number of people.
    """
    statement = select(func.count()).where(PlanningPerson.group_id == group.id)
    if archived is not None:
        statement = statement.where(PlanningPerson.archived.is_(archived))
    return db.scalar(statement) or 0


def person_row(db: Session, group: Group, person: PlanningPerson) -> PersonRow:
    """Builds the row of one person.

    :param db: Database session.
    :param group: The group.
    :param person: The person.
    :return: The row with member name and latest request.
    """
    return _rows(db, group, [person])[0]


def rows_of(db: Session, group: Group, found: Iterable[PlanningPerson]) -> list[PersonRow]:
    """Builds the rows of several people like ``person_row``, reading the group only once.

    :param db: Database session.
    :param group: The group.
    :param found: The people, all of this group.
    :return: The rows in the order of the people.
    """
    found = list(found)
    rows = {row.person.id: row for row in _rows(db, group, found)}
    return [rows[person.id] for person in found]


def stale_count(db: Session, group: Group) -> int:
    """Counts the people suggested for deletion.

    :param db: Database session.
    :param group: The group.
    :return: The number.
    """
    return len(people(db, group, PeopleFilter(stale=True)))


def affiliations(db: Session, group: Group) -> list[str]:
    """Lists the affiliations used in the card index, for the filter.

    :param db: Database session.
    :param group: The group.
    :return: Distinct values by name.
    """
    values = db.scalars(
        select(PlanningPerson.affiliation)
        .where(PlanningPerson.group_id == group.id, PlanningPerson.affiliation.is_not(None))
        .distinct()
    )
    return sorted(set(values), key=str.casefold)


def _circle(db: Session, group: Group, value: str | None, current: str | None) -> str | None:
    """Checks a circle against the list of the group.

    :param db: Database session.
    :param group: The group.
    :param value: Entered circle.
    :param current: Circle the person had, allowed although no longer listed.
    :return: The circle as the list spells it, ``None`` for none.
    :raises PlanningError: for a circle outside the list.
    """
    text = " ".join((value or "").split())
    if not text:
        return None
    if current and text.casefold() == current.casefold():
        return current
    listed = find_value(circles(db, group), text)
    if listed is None:
        raise PlanningError(_("Diesen Kreis gibt es in der Liste der Gruppe nicht."), "circle")
    return listed


def _apply_person(db: Session, group: Group, person: PlanningPerson, values: PersonValues) -> None:
    """Checks the values of a person and writes them into it.

    :param db: Database session.
    :param group: The group.
    :param person: The person to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    last = _text(values.last_name, "last_name", _("Der Nachname"), MAX_PERSON_NAME)
    first = _text(values.first_name, "first_name", _("Der Vorname"), MAX_PERSON_NAME)
    if last is None:
        if first is None:
            raise PlanningError(_("Der Name fehlt."), "last_name")
        first, last = None, first
    phone = _text(values.phone, "phone", _("Die Telefonnummer"), MAX_PHONE)
    if phone is not None and not PHONE.match(phone):
        raise PlanningError(_("Bitte eine Telefonnummer aus Ziffern eingeben."), "phone")
    email = _text(values.email, "email", _("Die E-Mail-Adresse"), MAX_EMAIL)
    if email is not None and not EMAIL.match(email):
        raise PlanningError(_("Bitte eine gültige E-Mail-Adresse eingeben."), "email")
    person.circle = _circle(db, group, values.circle, person.circle)
    person.first_name = first
    person.last_name = last
    person.phone = phone
    person.email = email
    person.affiliation = _text(values.affiliation, "affiliation", _("Die Zuordnung"), MAX_NAME)
    person.note = _text(values.note, "note", _("Die Notiz"), MAX_DESCRIPTION)
    person.archived = values.archived


def create_person(db: Session, group: Group, values: PersonValues) -> PlanningPerson:
    """Adds a person to the card index of the group.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param values: Entered values.
    :return: The new person, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    person = PlanningPerson(id=uuid.uuid4(), group_id=group.id)
    _apply_person(db, group, person, values)
    db.add(person)
    db.flush()
    return person


def update_person(
    db: Session, group: Group, person: PlanningPerson, values: PersonValues
) -> PlanningPerson:
    """Changes a person of the card index.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param person: The person, loaded with ``person_in_group``.
    :param values: Entered values.
    :return: The person, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    _apply_person(db, group, person, values)
    db.flush()
    return person


def delete_person(db: Session, person: PlanningPerson) -> int:
    """Deletes a person and anonymises their requests in every project.

    The requests keep status and shifts for the figures of old projects; person, note and wishes
    go. They are changed through the session, so they get a new change number for the sync, and
    their history notes the event ``anonymised`` ("Person gelöscht"). Their assignments to shifts
    stay as "Person gelöscht" and their duties lose them (``shifts.anonymise_person``, #541), and so
    do their pledges of lists to bring (``bring.anonymise_person``, #544).

    :param db: Database session, the caller commits.
    :param person: The person, loaded with ``person_in_group``.
    :return: How many requests were anonymised.
    """
    # Before reading, and everything as it is then: a note somebody writes at this moment goes as
    # well, and a request that is gone already is not changed any more
    lock_groups(db, [person.group_id])
    requests = list(
        db.scalars(
            select(PlanningRequest)
            .where(PlanningRequest.person_id == person.id)
            .execution_options(populate_existing=True)
        )
    )
    for request in requests:
        request.person_id = None
        request.note = None
        request.wishes = None
    db.flush()
    for request in requests:
        _record(db, request, None, "anonymised")
    from tutti.modules.organisation.bring import anonymise_person as anonymise_pledges
    from tutti.modules.organisation.shifts import anonymise_person

    anonymise_person(db, person.id)
    anonymise_pledges(db, person.id)
    db.delete(person)
    db.flush()
    return len(requests)


def members_to_add(db: Session, group: Group) -> list[tuple[uuid.UUID, str]]:
    """Lists the members of a group not yet in its card index.

    :param db: Database session.
    :param group: The group.
    :return: Membership id and display name, by name.
    """
    linked = set(
        db.scalars(
            select(PlanningPerson.membership_id).where(
                PlanningPerson.group_id == group.id, PlanningPerson.membership_id.is_not(None)
            )
        )
    )
    names = member_names(db, group)
    found = [(key, name) for key, name in names.items() if key not in linked]
    return sorted(found, key=lambda row: row[1].casefold())


def add_members(
    db: Session, group: Group, membership_ids: Iterable[uuid.UUID], circle: str | None
) -> list[PlanningPerson]:
    """Takes members of the group into the card index, linked to their membership.

    Members already in the card index are skipped. Phone and email stay empty: members keep
    their contact data in their profile, the card index only asks for what a helper list needs.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param membership_ids: The members.
    :param circle: Circle of all of them, e.g. "Aktiv".
    :return: The new people, flushed.
    :raises PlanningError: for a membership of another group or an unknown circle.
    """
    # Members added by somebody else at the same moment have to be seen, they are skipped
    lock_groups(db, [group.id])
    names = member_names(db, group)
    open_ids = {key for key, _ in members_to_add(db, group)}
    chosen = _circle(db, group, circle, None)
    created = []
    for membership_id in dict.fromkeys(membership_ids):
        if membership_id not in names:
            raise PlanningError(_("Dieses Mitglied gehört nicht zur Gruppe."), "membership_ids")
        if membership_id not in open_ids:
            continue
        first, last = split_name(names[membership_id])
        person = PlanningPerson(
            id=uuid.uuid4(),
            group_id=group.id,
            first_name=(first or "")[:MAX_PERSON_NAME] or None,
            last_name=(last or names[membership_id])[:MAX_PERSON_NAME],
            circle=chosen,
            membership_id=membership_id,
        )
        db.add(person)
        created.append(person)
    db.flush()
    return created


def add_register_people(
    db: Session, group: Group, register_ids: Iterable[uuid.UUID], circle: str | None
) -> list[PlanningPerson]:
    """Takes people of the member register into the card index, linked to their record (#721).

    :param db: Database session, the caller commits.
    :param group: The group.
    :param register_ids: Register people of the account of the group.
    :param circle: Circle of all of them.
    :return: The new helpers, flushed.
    :raises PlanningError: for an unknown circle, a person of another club or while the module
        is off.
    """
    return add_people(db, group, register_ids, _circle(db, group, circle, None))


def person_projects(
    db: Session, person: PlanningPerson, *, offset: int = 0, limit: int | None = None
) -> list[PersonProject]:
    """Lists the projects a person was asked for, with the answer, newest first.

    :param db: Database session.
    :param person: The person.
    :param offset: Number of projects to skip.
    :param limit: Most projects to load, ``None`` for all.
    :return: Project and request per project.
    """
    rows = db.execute(
        select(PlanningProject, PlanningRequest)
        .join(PlanningRequest, PlanningRequest.project_id == PlanningProject.id)
        .where(PlanningRequest.person_id == person.id)
        .order_by(
            func.coalesce(PlanningProject.event_starts_on, PlanningProject.starts_on)
            .desc()
            .nulls_last(),
            PlanningProject.created_at.desc(),
            PlanningProject.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()
    ids = [row[0].id for row in rows]
    planned = shift_counts(db, ids)
    with_plan = projects_with_shifts(db, ids)
    return [
        PersonProject(
            row[0],
            row[1],
            planned.get((row[0].id, person.id), 0) if row[0].id in with_plan else None,
        )
        for row in rows
    ]


def person_project_count(db: Session, person: PlanningPerson) -> int:
    """Counts the projects a person was asked for.

    :param db: Database session.
    :param person: The person.
    :return: The number ``person_projects`` lists without a limit.
    """
    return db.scalar(select(func.count()).where(PlanningRequest.person_id == person.id)) or 0


def shift_counts(
    db: Session, project_ids: Sequence[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], int]:
    """Counts the shifts each person is assigned to per project (#541).

    :param db: Database session.
    :param project_ids: The projects.
    :return: Number by project and person; people without a shift are missing.
    """
    from tutti.modules.organisation.shifts import shift_counts as count

    return count(db, project_ids)


def projects_with_shifts(db: Session, project_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Tells which projects have a shift plan with at least one shift (#541).

    Only those compare promises and assignments; elsewhere the pages show no number.

    :param db: Database session.
    :param project_ids: The projects.
    :return: Ids of the projects with shifts.
    """
    from tutti.modules.organisation.shifts import has_shift_plan

    return has_shift_plan(db, project_ids)


def assigned_without_request(
    db: Session, group: Group, project: PlanningProject
) -> list[PersonRow]:
    """Lists the people assigned to shifts of a project who are not on its request list (#541).

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :return: The people by name.
    """
    from tutti.modules.organisation.shifts import assigned_people

    assigned = assigned_people(db, project)
    if not assigned:
        return []
    listed = set(
        db.scalars(
            select(PlanningRequest.person_id).where(
                PlanningRequest.project_id == project.id, PlanningRequest.person_id.is_not(None)
            )
        )
    )
    missing = assigned - listed
    if not missing:
        return []
    return _rows(
        db,
        group,
        db.scalars(select(PlanningPerson).where(PlanningPerson.id.in_(missing))),
        with_last=False,
    )


def asked_people(db: Session, project: PlanningProject) -> frozenset[uuid.UUID]:
    """Lists the people of the card index already asked for a project (#614).

    Asked means a request with the answer "angefragt", "zugesagt" or "abgesagt"; a person without
    a request or with the status "offen" was not asked yet, the shift plan marks them yellow.

    :param db: Database session.
    :param project: The project.
    :return: Ids of the people asked.
    """
    return frozenset(
        db.scalars(
            select(PlanningRequest.person_id).where(
                PlanningRequest.project_id == project.id,
                PlanningRequest.person_id.is_not(None),
                PlanningRequest.status != RequestStatus.OPEN,
            )
        )
    )


# --- Requests -------------------------------------------------------------------------------


def request_in_group(db: Session, group: Group, request_id: uuid.UUID) -> PlanningRequest:
    """Loads a request of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param request_id: Id of the request.
    :return: The request.
    :raises LookupError: when it does not exist in this group.
    """
    request = db.get(PlanningRequest, request_id)
    if request is None or request.group_id != group.id:
        raise LookupError(request_id)
    return request


def _previous_requests(db: Session, project: PlanningProject) -> dict[uuid.UUID, PlanningRequest]:
    """Reads the requests of the previous project ("Vorjahr", #448) by person.

    :param db: Database session.
    :param project: The project.
    :return: Request by person; empty without a previous project.
    """
    from tutti.modules.organisation.plan_templates import previous_project

    previous = previous_project(db, project)
    if previous is None:
        return {}
    rows = db.scalars(
        select(PlanningRequest).where(
            PlanningRequest.project_id == previous.id, PlanningRequest.person_id.is_not(None)
        )
    )
    return {row.person_id: row for row in rows if row.person_id is not None}


def has_previous(db: Session, project: PlanningProject) -> PlanningProject | None:
    """Gives the previous project of a project, for the column "Vorjahr" and the take-over.

    :param db: Database session.
    :param project: The project.
    :return: The previous project, ``None`` without one.
    """
    from tutti.modules.organisation.plan_templates import previous_project

    return previous_project(db, project)


def project_requests(
    db: Session, group: Group, project: PlanningProject, chosen: RequestFilter | None = None
) -> list[RequestRow]:
    """Lists the requests of a project with person and last year's answer, by name.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param chosen: Filters, ``None`` for all.
    :return: The rows; anonymised requests last.
    """
    chosen = chosen or RequestFilter()
    statement = select(PlanningRequest).where(PlanningRequest.project_id == project.id)
    if chosen.status in {status.value for status in RequestStatus}:
        statement = statement.where(PlanningRequest.status == RequestStatus(chosen.status))
    if chosen.asked_by is not None:
        statement = statement.where(PlanningRequest.requested_by_membership_id == chosen.asked_by)
    requests = list(db.scalars(statement))
    person_ids = [each.person_id for each in requests if each.person_id is not None]
    found = (
        db.scalars(select(PlanningPerson).where(PlanningPerson.id.in_(person_ids)))
        if person_ids
        else []
    )
    persons = {row.person.id: row for row in _rows(db, group, found, with_last=False)}
    previous = _previous_requests(db, project)
    planned = shift_counts(db, [project.id])
    with_plan = bool(projects_with_shifts(db, [project.id]))
    rows = [
        RequestRow(
            each,
            persons.get(each.person_id) if each.person_id else None,
            previous.get(each.person_id) if each.person_id else None,
            planned.get((project.id, each.person_id), 0) if each.person_id and with_plan else None,
        )
        for each in requests
    ]
    if chosen.circle:
        rows = [
            row
            for row in rows
            if row.person is not None
            and (row.person.person.circle or "").casefold() == chosen.circle.casefold()
        ]
    text = chosen.query.strip().casefold()
    if text:
        rows = [row for row in rows if text in row.name.casefold()]
    return sorted(
        rows,
        key=lambda row: (
            row.person is None,
            row.person.sort_key if row.person is not None else ("", ""),
        ),
    )


def request_figures(db: Session, project: PlanningProject) -> RequestFigures:
    """Counts the requests of a project by answer and sums the shifts promised.

    :param db: Database session.
    :param project: The project.
    :return: The figures.
    """
    rows = db.execute(
        select(
            PlanningRequest.status,
            func.count(),
            func.coalesce(func.sum(PlanningRequest.shifts), 0),
        )
        .where(PlanningRequest.project_id == project.id)
        .group_by(PlanningRequest.status)
    ).all()
    counts = {row[0]: row[1] for row in rows}
    promised = sum(row[2] for row in rows if row[0] == RequestStatus.YES)
    return RequestFigures(
        open=counts.get(RequestStatus.OPEN, 0),
        asked=counts.get(RequestStatus.ASKED, 0),
        yes=counts.get(RequestStatus.YES, 0),
        no=counts.get(RequestStatus.NO, 0),
        shifts=int(promised),
    )


def people_to_ask(db: Session, group: Group, project: PlanningProject) -> list[PersonRow]:
    """Lists the active people of the card index not yet on the list of a project.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :return: The people by name, with their latest request.
    """
    listed = select(PlanningRequest.person_id).where(
        PlanningRequest.project_id == project.id, PlanningRequest.person_id.is_not(None)
    )
    return _rows(
        db,
        group,
        db.scalars(
            select(PlanningPerson).where(
                PlanningPerson.group_id == group.id,
                PlanningPerson.archived.is_(False),
                PlanningPerson.id.not_in(listed),
            )
        ),
    )


def _snapshot(request: PlanningRequest) -> dict[str, Any]:
    """Reads the columns of a request that the history records.

    :param request: The request.
    :return: Values by name.
    """
    return {name: getattr(request, name) for name in REQUEST_FIELDS}


def _record(
    db: Session, request: PlanningRequest, before: dict[str, Any] | None, event: str | None = None
) -> None:
    """Writes what changed on a request to its history.

    A new request is the event ``created``; a changed answer the event ``status``, other changes
    ``updated``.

    :param db: Database session.
    :param request: The request after the change, flushed.
    :param before: Values before the change, ``None`` for a new request.
    :param event: Event to record instead, e.g. ``deleted``.
    """
    after = _snapshot(request)
    if event is not None or before is None:
        record_event(
            db,
            group_id=request.group_id,
            kind=REQUEST_KIND,
            object_id=request.id,
            event=event or "created",
            data={"project": request.project_id, **after},
        )
        return
    changes = {name: [before[name], after[name]] for name in after if before[name] != after[name]}
    status = changes.pop("status", None)
    if status is not None:
        record_event(
            db,
            group_id=request.group_id,
            kind=REQUEST_KIND,
            object_id=request.id,
            event="status",
            data={"status": status},
        )
    if changes:
        record_event(
            db,
            group_id=request.group_id,
            kind=REQUEST_KIND,
            object_id=request.id,
            event="updated",
            data=changes,
        )


def people_in_group(
    db: Session, group: Group, person_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, PlanningPerson]:
    """Loads people of the card index of the group in one query.

    :param db: Database session.
    :param group: Group of the request.
    :param person_ids: Ids of the people.
    :return: The people by id; those the group does not have are missing.
    """
    found = db.scalars(
        select(PlanningPerson).where(
            PlanningPerson.group_id == group.id, PlanningPerson.id.in_(list(person_ids))
        )
    )
    return {person.id: person for person in found}


def add_requests(
    db: Session,
    group: Group,
    project: PlanningProject,
    person_ids: Iterable[uuid.UUID],
    status: RequestStatus = RequestStatus.OPEN,
    asker: Asker | None = None,
) -> list[PlanningRequest]:
    """Puts people of the card index on the request list of a project.

    People already on the list are skipped. A request that is not open records who asked.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param person_ids: The people.
    :param status: Answer to start with.
    :param asker: Member who asked, recorded unless the status is open.
    :return: The new requests, flushed.
    :raises PlanningError: for a person of another group.
    """
    # Requests added by somebody else at the same moment have to be seen, they are skipped
    lock_groups(db, [group.id])
    listed = set(
        db.scalars(
            select(PlanningRequest.person_id).where(PlanningRequest.project_id == project.id)
        )
    )
    created = []
    wanted = list(dict.fromkeys(person_ids))
    people = people_in_group(db, group, wanted)
    for person_id in wanted:
        person = people.get(person_id)
        if person is None:
            raise PlanningError(_("Diese Person gibt es in der Kartei nicht."), "person_ids")
        if person.id in listed:
            continue
        request = PlanningRequest(
            id=uuid.uuid4(),
            group_id=group.id,
            project_id=project.id,
            person_id=person.id,
            status=status,
        )
        if status != RequestStatus.OPEN and asker is not None:
            _set_asker(request, asker)
        db.add(request)
        created.append(request)
        listed.add(person.id)
    db.flush()
    for request in created:
        _record(db, request, None)
    return created


def _set_asker(request: PlanningRequest, asker: Asker) -> None:
    """Records who asked and when, unless the request already names somebody.

    :param request: The request.
    :param asker: Member who asked.
    """
    if request.requested_by_name is None:
        request.requested_by_membership_id = asker.membership_id
        request.requested_by_name = asker.name
    if request.requested_on is None:
        request.requested_on = today()


def take_over_previous(db: Session, group: Group, project: PlanningProject) -> int:
    """Puts every person of the previous project on the list of a project, open ("Vorjahr").

    The note of a person stays with the person; notes and wishes of last year's requests do not
    come along. Deleted and archived people are left out, people already on the list as well.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :return: How many requests were added.
    :raises PlanningError: when the project has no previous project.
    """
    if has_previous(db, project) is None:
        raise PlanningError(_("Das Projekt hat kein Vorjahresprojekt."))
    previous = _previous_requests(db, project)
    people = people_in_group(db, group, previous)
    person_ids = [each for each in previous if each in people and not people[each].archived]
    return len(add_requests(db, group, project, person_ids))


def _apply_request(
    db: Session, group: Group, request: PlanningRequest, values: RequestValues, asker: Asker | None
) -> None:
    """Checks the values of a request and writes them into it.

    :param db: Database session.
    :param group: The group.
    :param request: The request.
    :param values: Entered values.
    :param asker: Member making the change; recorded as the one who asked when the request
        leaves "open" without naming anybody.
    :raises PlanningError: when a value breaks a rule.
    """
    if values.shifts is not None and not 0 <= values.shifts <= MAX_SHIFTS:
        raise PlanningError(
            _("Bitte eine Zahl von 0 bis {max} eingeben.").format(max=MAX_SHIFTS), "shifts"
        )
    if values.requested_on is not None and values.requested_on > today():
        raise PlanningError(_("Das Datum darf nicht in der Zukunft liegen."), "requested_on")
    check_days(PlanningError, request, requested_on=values.requested_on)
    if values.requested_by_membership_id is not None:
        names = member_names(db, group)
        if values.requested_by_membership_id not in names:
            raise PlanningError(_("Dieses Mitglied gehört nicht zur Gruppe."), "requested_by")
        if values.requested_by_membership_id != request.requested_by_membership_id:
            request.requested_by_membership_id = values.requested_by_membership_id
            request.requested_by_name = names[values.requested_by_membership_id]
    request.status = values.status
    request.note = _text(values.note, "note", _("Die Notiz"), MAX_DESCRIPTION)
    request.wishes = _text(values.wishes, "wishes", _("Die Wünsche"), MAX_DESCRIPTION)
    request.shifts = values.shifts
    request.requested_on = values.requested_on or request.requested_on
    if request.status != RequestStatus.OPEN and asker is not None:
        _set_asker(request, asker)


def lock_request(db: Session, request: PlanningRequest) -> None:
    """Locks a request and reads it again before its form or its new values are looked at.

    :param db: Database session, the locks hold until the commit.
    :param request: The request as the route loaded it.
    :raises PlanningError: when its person was deleted since then: what is written about them now
        would stay although the card is gone.
    """
    had_person = request.person_id is not None
    lock_groups(db, [request.group_id])
    lock_row(db, request)
    if had_person and request.person_id is None:
        raise PlanningError(_("Diese Person gibt es in der Kartei nicht."))


def update_request(
    db: Session,
    group: Group,
    request: PlanningRequest,
    values: RequestValues,
    asker: Asker | None = None,
) -> PlanningRequest:
    """Changes a request and records what changed.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param request: The request, loaded with ``request_in_group``.
    :param values: Entered values.
    :param asker: Member making the change.
    :return: The request, flushed.
    :raises PlanningError: when a value breaks a rule or the person was deleted meanwhile.
    """
    lock_request(db, request)
    before = _snapshot(request)
    _apply_request(db, group, request, values, asker)
    db.flush()
    _record(db, request, before)
    return request


def set_request_status(
    db: Session, request: PlanningRequest, status: RequestStatus, asker: Asker | None = None
) -> PlanningRequest:
    """Changes only the answer of a request, the quick change of the list.

    :param db: Database session, the caller commits.
    :param request: The request, loaded with ``request_in_group``.
    :param status: The new answer.
    :param asker: Member making the change, recorded as the one who asked when nobody is named.
    :return: The request, flushed.
    """
    before = _snapshot(request)
    request.status = status
    if status != RequestStatus.OPEN and asker is not None:
        _set_asker(request, asker)
    db.flush()
    _record(db, request, before)
    return request


def delete_request(db: Session, request: PlanningRequest) -> None:
    """Takes a request off the list of a project; the person stays in the card index.

    :param db: Database session, the caller commits.
    :param request: The request, loaded with ``request_in_group``.
    """
    _record(db, request, None, "deleted")
    db.delete(request)
    db.flush()


# --- Copies of a project (#448) -------------------------------------------------------------

# Key of the requests among the parts of a copy (``blueprint.COPY_PARTS``)
REQUESTS_PART_KEY = "requests"


def _read_part(db: Session, project: PlanningProject, anchor: date | None) -> dict[str, Any]:
    """Reads the people on the request list of a project, for "Nächstes Mal planen".

    :param db: Database session.
    :param project: The project.
    :param anchor: Anchor day; requests have no days of their own.
    :return: ``{"people": [ids]}`` of the people still in the card index.
    """
    del anchor
    ids = db.scalars(
        select(PlanningRequest.person_id).where(
            PlanningRequest.project_id == project.id, PlanningRequest.person_id.is_not(None)
        )
    )
    return {"people": [str(each) for each in ids]}


def _write_part(
    db: Session,
    group: Group,
    project: PlanningProject,
    data: Any,
    anchor: Anchor,
    keep_people: bool,
) -> None:
    """Puts the people of the copied project on the list of the copy, open.

    Archived and deleted people are left out, as in ``take_over_previous``.

    :param db: Database session.
    :param group: Group of the copy.
    :param project: The new project.
    :param data: Value of ``_read_part``.
    :param anchor: Anchor day of the copy, not needed.
    :param keep_people: Whether responsible people come along; the requests do not depend on it,
        "Nächstes Mal planen" leaves this part out unless asked for (``copy_project``).
    """
    del anchor, keep_people
    if not isinstance(data, dict):
        return
    ids = []
    for raw in data.get("people") or []:
        try:
            ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    people = people_in_group(db, group, ids)
    known = [each for each in ids if each in people and not people[each].archived]
    add_requests(db, group, project, known)


def _check_part(data: Any) -> dict[str, Any]:
    """Cleans the share of requests in a template or an import: templates hold no people.

    :param data: Data from an import, the API or a project saved as template.
    :return: Always empty; a template names functions, never people of a card index.
    """
    del data
    return {}


REQUESTS_PART = CopyPart(
    key=REQUESTS_PART_KEY, read_project=_read_part, write_project=_write_part, check=_check_part
)
if all(part.key != REQUESTS_PART_KEY for part in COPY_PARTS):
    COPY_PARTS.append(REQUESTS_PART)


def copy_parts(with_requests: bool) -> list[str]:
    """Lists the parts a copy of a project takes along.

    :param with_requests: Whether the people on the request list come along, open.
    :return: Keys of ``COPY_PARTS``; the requests only when asked for.
    """
    return [part.key for part in COPY_PARTS if with_requests or part.key != REQUESTS_PART_KEY]
