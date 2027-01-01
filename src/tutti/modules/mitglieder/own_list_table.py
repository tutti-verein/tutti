# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fills a list the club made itself (#1439): looks for the people and writes the table.

``own_lists.py`` keeps the choice, this file turns it into a ``lists.ListTable``, which the page,
the CSV file, the PDF and the API show alike. The people are those of the member list on the day.

A list leaves the card index, so the rules of the other lists hold (``lists.py``): contacts only
when they are shared with the club or the association, the date of birth and the age only with the
consent "Geburtstag in Listen", also for the order. The age range picks from everybody, like the
age in the member list; the month of birth only from people with the consent. A filter that is
gone or not the reader's to see leaves the list empty (``own_lists.findings``).
"""

import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, format_day
from tutti.models import (
    ContactKind,
    Instrument,
    ListColumnKind,
    ListGrouping,
    RegisterContact,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder import fields as custom_fields
from tutti.modules.mitglieder.active_years import DAYS_PER_YEAR, Span, years_of
from tutti.modules.mitglieder.lists import MAX_PEOPLE, PASSED_ON, ListTable, collect_people
from tutti.modules.mitglieder.own_lists import (
    GROUPING_LABELS,
    ListViewer,
    column_title,
    findings,
)
from tutti.modules.mitglieder.people import (
    Incomplete,
    PeopleFilter,
    PersonRow,
    ValueRef,
    age_on,
    display_name,
    running_values,
)
from tutti.modules.mitglieder.register import OUTSIDE, meaning_not_in, running_on

OWN = "own"
_CONTACTS = {
    ListColumnKind.MOBILE: ContactKind.MOBILE,
    ListColumnKind.PHONE: ContactKind.PHONE,
    ListColumnKind.EMAIL: ContactKind.EMAIL,
}
# Sort keys that go by the date of birth, which only counts with the consent
_BY_BIRTHDAY = ("age", "birthday")
Values = dict[uuid.UUID, list[ValueRef]]


@dataclass
class _Details:
    """What the columns and groups need beyond the rows of the member list, by person."""

    on: date
    statuses: Values = field(default_factory=dict)
    functions: Values = field(default_factory=dict)
    instruments: Values = field(default_factory=dict)
    contacts: dict[tuple[uuid.UUID, ContactKind], list[str]] = field(default_factory=dict)
    # Periods of the membership in the own club, and who has one without a start day
    spans: dict[uuid.UUID, list[Span]] = field(default_factory=dict)
    unknown: set[uuid.UUID] = field(default_factory=set)
    # Text of the custom fields by field and person
    fields: dict[tuple[uuid.UUID, uuid.UUID], str] = field(default_factory=dict)


def _instruments(db: Session, ids: Sequence[uuid.UUID], on: date) -> Values:
    """Loads what people play on a day.

    :param db: Database session.
    :param ids: The people.
    :param on: The day.
    :return: Per person the instruments, the main one first.
    """
    found: Values = defaultdict(list)
    for person_id, instrument_id, name in db.execute(
        select(RegisterInstrument.person_id, Instrument.id, Instrument.name)
        .join(Instrument, Instrument.id == RegisterInstrument.instrument_id)
        .where(RegisterInstrument.person_id.in_(ids), running_on(RegisterInstrument, on))
        .order_by(RegisterInstrument.rank, Instrument.sort_order, Instrument.name)
    ):
        found[person_id].append(ValueRef(instrument_id, name))
    return found


def _memberships(
    db: Session, ids: Sequence[uuid.UUID], on: date
) -> tuple[dict[uuid.UUID, list[Span]], set[uuid.UUID]]:
    """Loads the periods in which people were members of the club.

    :param db: Database session.
    :param ids: The people.
    :param on: The day; later periods are left out.
    :return: The periods with a start day by person, without helpers, guests and the time in
        another club, and the people with a period nobody knows the start of.
    """
    spans: dict[uuid.UUID, list[Span]] = defaultdict(list)
    unknown = set()
    period = RegisterStatusPeriod
    for person_id, start, end in db.execute(
        select(period.person_id, period.valid_from, period.valid_to)
        .join(RegisterValue, RegisterValue.id == period.value_id)
        .where(
            period.person_id.in_(ids),
            meaning_not_in(OUTSIDE),
            RegisterValue.other_club.is_(False),
            period.valid_from.is_(None) | (period.valid_from <= on),
        )
    ):
        if start is None:
            unknown.add(person_id)
        else:
            spans[person_id].append((start, end))
    return spans, unknown


def _details(
    db: Session,
    rows: Sequence[PersonRow],
    columns: Sequence[RegisterOwnListColumn],
    group_by: ListGrouping | None,
    on: date,
) -> _Details:
    """Loads what the columns and the grouping need, one query each however many people there are.

    :param db: Database session.
    :param rows: The people.
    :param columns: The columns the reader gets.
    :param group_by: The grouping.
    :param on: The day.
    :return: The details.
    """
    details = _Details(on)
    ids = [row.person.id for row in rows]
    kinds = {column.kind for column in columns}
    if not ids:
        return details
    if ListColumnKind.STATUS in kinds or group_by == ListGrouping.STATUS:
        details.statuses = running_values(db, RegisterStatusPeriod, ids, on)
    if ListColumnKind.FUNCTIONS in kinds or group_by == ListGrouping.FUNCTION:
        details.functions = running_values(db, RegisterFunctionPeriod, ids, on)
    if ListColumnKind.INSTRUMENTS in kinds or group_by == ListGrouping.INSTRUMENT:
        details.instruments = _instruments(db, ids, on)
    if kinds & {ListColumnKind.JOINED, ListColumnKind.MEMBER_YEARS}:
        details.spans, details.unknown = _memberships(db, ids, on)
    if wanted := [_CONTACTS[kind] for kind in kinds if kind in _CONTACTS]:
        contacts = defaultdict(list)
        for contact in db.scalars(
            select(RegisterContact)
            .where(
                RegisterContact.person_id.in_(ids),
                RegisterContact.kind.in_(wanted),
                RegisterContact.sharing.in_(PASSED_ON),
            )
            .order_by(RegisterContact.position, RegisterContact.id)
        ):
            contacts[contact.person_id, contact.kind].append(contact.value)
        details.contacts = contacts
    shown = [column.field_id for column in columns if column.field_id is not None]
    if shown:
        account_id = columns[0].account_id
        by_id = {
            each.id: each
            for each in custom_fields.list_fields(db, account_id, include_restricted=True)
        }
        for person_id, field_id, value in db.execute(
            select(
                RegisterFieldValue.person_id, RegisterFieldValue.field_id, RegisterFieldValue.value
            ).where(RegisterFieldValue.person_id.in_(ids), RegisterFieldValue.field_id.in_(shown))
        ):
            details.fields[field_id, person_id] = custom_fields.display_value(
                by_id[field_id], value
            )
    return details


def _names(values: Sequence[ValueRef]) -> str:
    """Writes the names of values into one cell.

    :param values: The values.
    :return: The names, each once.
    """
    return ", ".join(dict.fromkeys(value.name for value in values))


def _joined(row: PersonRow, details: _Details) -> str:
    """Writes the day somebody joined the club.

    :param row: The person.
    :param details: The details.
    :return: The first day of a membership; empty when it is not known.
    """
    spans = details.spans.get(row.person.id, [])
    if not spans or row.person.id in details.unknown:
        return ""
    return format_day(min(start for start, _end in spans))


def _member_years(row: PersonRow, details: _Details) -> str:
    """Writes the full years of membership.

    :param row: The person.
    :param details: The details.
    :return: The years without the breaks, with "mind." when a period without a start day is
        missing; empty for somebody who never was a member.
    """
    unknown = row.person.id in details.unknown
    spans = details.spans.get(row.person.id, [])
    if not spans:
        return ""
    counted = years_of(spans, details.on)
    # Several memberships may have a year more in what each has beyond its full years
    years = str(counted.whole_years + int((counted.rest_days or 0) / DAYS_PER_YEAR))
    return _("mind. %(years)s") % {"years": years} if unknown else years


_PLAIN: dict[ListColumnKind, Callable[[PersonRow, _Details], str]] = {
    ListColumnKind.NUMBER: lambda row, _details: row.person.member_number,
    ListColumnKind.NAME: lambda row, _details: display_name(row.person),
    ListColumnKind.FIRST_NAME: lambda row, _details: row.person.first_name,
    ListColumnKind.LAST_NAME: lambda row, _details: row.person.last_name,
    ListColumnKind.STREET: lambda row, _details: row.person.street,
    ListColumnKind.POSTAL_CODE: lambda row, _details: row.person.postal_code,
    ListColumnKind.CITY: lambda row, _details: row.person.city,
    ListColumnKind.BIRTHDAY: lambda row, _details: format_day(row.birthday) if row.birthday else "",
    ListColumnKind.STATUS: lambda row, details: _names(details.statuses.get(row.person.id, [])),
    ListColumnKind.AREAS: lambda row, _details: _names(row.areas),
    ListColumnKind.FUNCTIONS: lambda row, details: _names(details.functions.get(row.person.id, [])),
    ListColumnKind.INSTRUMENTS: lambda row, details: _names(
        details.instruments.get(row.person.id, [])
    ),
    ListColumnKind.JOINED: _joined,
    ListColumnKind.MEMBER_YEARS: _member_years,
    ListColumnKind.BLANK: lambda _row, _details: "",
}


def _cell(row: PersonRow, column: RegisterOwnListColumn, details: _Details) -> str:
    """Writes one cell.

    :param row: The person.
    :param column: The column.
    :param details: The details.
    :return: The text, empty for what the person does not have or did not agree to.
    """
    if column.kind == ListColumnKind.AGE:
        age = age_on(row.birthday, details.on)
        return "" if age is None else str(age)
    if column.kind == ListColumnKind.FIELD:
        return details.fields.get((column.field_id, row.person.id), "")  # type: ignore[arg-type]
    if column.kind in _CONTACTS:
        return ", ".join(details.contacts.get((row.person.id, _CONTACTS[column.kind]), []))
    return _PLAIN[column.kind](row, details)


def _sorted_by_birthday(rows: list[PersonRow], sort: str) -> list[PersonRow]:
    """Sorts by the age or the day of the birthday, people without the consent at the end.

    :param rows: The people by name.
    :param sort: ``age`` (youngest first) or ``birthday`` (January first), ``-`` reverses.
    :return: The rows in order; whose order cannot be told stays by name.
    """
    known = [row for row in rows if row.birthday is not None]
    if sort.endswith("birthday"):
        known.sort(key=lambda row: (row.birthday.month, row.birthday.day), reverse=sort[0] == "-")  # type: ignore[union-attr]
    else:
        known.sort(key=lambda row: row.birthday, reverse=sort[0] != "-")  # type: ignore[arg-type,return-value]
    return known + [row for row in rows if row.birthday is None]


def _grouped(
    db: Session, own: RegisterOwnList, rows: list[PersonRow], details: _Details
) -> list[tuple[str, list[PersonRow]]]:
    """Sorts the people into the groups of a list.

    :param db: Database session.
    :param own: The list, with a grouping.
    :param rows: The people in their order.
    :param details: The details.
    :return: Heading and people of each group in the order of the value list, cities by name.
        Somebody in several areas is in each of them, and only in the one a list filters by.
        People without one come last.
    """
    if own.group_by == ListGrouping.CITY:
        cities: dict[str, tuple[str, list[PersonRow]]] = {}
        for row in rows:
            city = row.person.city.strip()
            cities.setdefault(city.casefold(), (city, []))[1].append(row)
        rest = cities.pop("", None)
        found = [cities[key] for key in sorted(cities)]
        return found + ([(_("Ohne Ort"), rest[1])] if rest else [])
    values, wanted, without = {
        ListGrouping.AREA: (
            {row.person.id: row.areas for row in rows},
            own.area_id,
            _("Ohne Bereich"),
        ),
        ListGrouping.STATUS: (details.statuses, own.status_id, _("Ohne Status")),
        ListGrouping.FUNCTION: (details.functions, own.function_id, _("Ohne Funktion")),
        ListGrouping.INSTRUMENT: (details.instruments, own.instrument_id, _("Ohne Instrument")),
    }[own.group_by]  # type: ignore[index]
    groups: dict[uuid.UUID | None, tuple[str, list[PersonRow]]] = {}
    for row in rows:
        mine = {
            value.id: value.name
            for value in values.get(row.person.id, [])
            if wanted in (None, value.id)
        }
        for value_id, name in (mine or {None: without}).items():
            groups.setdefault(value_id, (name, []))[1].append(row)  # type: ignore[arg-type]
    if own.group_by == ListGrouping.INSTRUMENT:
        order = db.scalars(select(Instrument.id).order_by(Instrument.sort_order, Instrument.name))
    else:
        order = db.scalars(
            select(RegisterValue.id)
            .where(
                RegisterValue.account_id == own.account_id,
                RegisterValue.kind == ValueKind(str(own.group_by)),
            )
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    return [groups[key] for key in (*order, None) if key in groups]


def _note(own: RegisterOwnList, columns: Sequence[RegisterOwnListColumn], cut: bool) -> str:
    """Tells what the list leaves out.

    :param own: The list.
    :param columns: The columns the reader gets.
    :param cut: Whether more people matched than a list takes.
    :return: The sentences, empty for none.
    """
    kinds = {column.kind for column in columns}
    parts = []
    if kinds & {ListColumnKind.BIRTHDAY, ListColumnKind.AGE} or own.birth_month is not None:
        parts.append(
            _("Geburtsdatum und Alter nur von Personen, die der Weitergabe zugestimmt haben.")
        )
    if kinds & _CONTACTS.keys():
        parts.append(
            _("Nur Kontakte, die an den Verein oder den Verband weitergegeben werden dürfen.")
        )
    if cut:
        parts.append(_("Die Liste zeigt nur die ersten {num} Personen.").format(num=MAX_PEOPLE))
    return " ".join(parts)


def build_table(db: Session, own: RegisterOwnList, viewer: ListViewer) -> ListTable:
    """Fills a list with the people of today.

    :param db: Database session.
    :param own: The list.
    :param viewer: Who opens it.
    :return: The table; without people when a filter is gone or not the reader's to see, or when
        no column is left to show.
    """
    on = today()
    found = findings(db, own, viewer)
    rows: list[PersonRow] = []
    cut = False
    by_birthday = own.sort.removeprefix("-") in _BY_BIRTHDAY
    if found.columns and not found.blocked:
        rows, cut = collect_people(
            db,
            own.account_id,
            PeopleFilter(
                query=own.query,
                status_id=own.status_id,
                area_id=own.area_id,
                function_id=own.function_id,
                instrument_id=own.instrument_id,
                field_id=own.field_id,
                field_value=own.field_value,
                unguarded=own.unguarded,
                incomplete=Incomplete(own.incomplete) if own.incomplete else None,
                former=own.former,
                age_from=own.age_from,
                age_to=own.age_to,
                birth_month=own.birth_month,
                on=on,
                sort="name" if by_birthday else own.sort,
            ),
            can_edit=viewer.restricted,
        )
    if by_birthday:
        rows = _sorted_by_birthday(rows, own.sort)
    details = _details(db, rows, found.columns, own.group_by, on)
    groups = _grouped(db, own, rows, details) if own.group_by and rows else []
    ordered = [row for _title, people in groups for row in people] if groups else rows
    return ListTable(
        kind=OWN,
        title=own.name,
        columns=tuple(column_title(column, found) for column in found.columns),
        rows=tuple(
            tuple(_cell(row, column, details) for column in found.columns) for row in ordered
        ),
        note=_note(own, found.columns, cut),
        on=on,
        groups=tuple((title, len(people)) for title, people in groups),
        group_label=str(GROUPING_LABELS[own.group_by]) if own.group_by else "",
        blank=tuple(
            place
            for place, column in enumerate(found.columns)
            if column.kind == ListColumnKind.BLANK
        ),
        landscape=own.landscape,
        missing=found.texts,
    )
