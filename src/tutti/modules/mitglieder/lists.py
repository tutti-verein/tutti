# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists of the card index for the board (#723): address, phone, birthdays, anniversaries, areas.

Every list is a table of text (``ListTable``) that the page, the CSV file and the PDF draw alike.
The people come from the filters of the member list (``people.PeopleFilter``), so "print what I
see" holds. Consents and sharing levels decide what appears, because a list leaves the card index:

* the phone list shows only contacts shared with the club or the association (``Sharing``), never
  the ones "Nur Vorstand";
* birthdays and anniversaries need the consent "Geburtstag in Listen" (#715), also for the
  wedding day, which has no consent of its own;
* the address list carries no bank data and no memo, nothing here reads either.

Reading needs ``mitglieder.lesen``, the callers check it. Nothing is stored.
"""

import csv
import io
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l, format_day
from tutti.models import ContactKind, RegisterContact, RegisterStatusPeriod, Sharing
from tutti.modules.mitglieder import people as people_service
from tutti.modules.mitglieder.people import PeopleFilter, PersonRow, display_name

ADDRESS = "address"
PHONE = "phone"
BIRTHDAYS = "birthdays"
ANNIVERSARIES = "anniversaries"
AREAS = "areas"
REPORT = "report"
KINDS = {
    ADDRESS: _l("Adressliste"),
    PHONE: _l("Telefonliste"),
    BIRTHDAYS: _l("Geburtstage"),
    ANNIVERSARIES: _l("Jubiläen"),
    AREAS: _l("Mitglieder je Bereich"),
    REPORT: _l("Verbandsmeldung"),
}
# What each list is for, shown on the overview page
DESCRIPTIONS = {
    ADDRESS: _l("Nummer, Name und Anschrift, zum Beispiel für Einladungen per Post."),
    PHONE: _l("Mobil- und Festnetznummern, die weitergegeben werden dürfen."),
    BIRTHDAYS: _l("Geburtstage eines Zeitraums, nur mit Einwilligung."),
    ANNIVERSARIES: _l("Runde Geburtstage ab 50, Hochzeitstage und Mitgliedsjahre eines Zeitraums."),
    AREAS: _l("Wer in welchem Bereich ist, zum Stichtag."),
    REPORT: _l("Zahl der Mitglieder nach Status, Alter und Geschlecht zum Stichtag."),
}
# Most people a list takes; the member list of a club of this size fits one printout
MAX_PEOPLE = 1000
# The report only counts, so it reads far more people than a printed list
REPORT_LIMIT = 100_000
# Wedding anniversaries that count, and the step of the years of membership
WEDDING_YEARS = (25, 40, 50, 60)
MEMBER_STEP = 10
ROUND_FROM = 50
BIRTHDAY_AHEAD_DAYS = 90
# Contacts that may be passed on beyond the board
PASSED_ON = (Sharing.CLUB, Sharing.ASSOCIATION)
# Age groups of the association report: label and the first age that no longer belongs to it
AGE_GROUPS = ((_l("unter 18"), 18), (_l("18 bis 27"), 28), (_l("ab 28"), 10_000))
_NUMBER = re.compile(r"[+-]?[\d\s()/.-]+")


@dataclass(frozen=True)
class ListTable:
    """One list as text.

    :param kind: One of ``KINDS``.
    :param title: Heading of the list.
    :param columns: Column headings.
    :param rows: One tuple of text per row, as long as ``columns``.
    :param note: A line about what the list leaves out, shown under it; empty for none.
    :param first: First day of the period, for the lists of a period, else ``None``.
    :param last: Last day of the period.
    :param on: Reference day of the filters.
    """

    kind: str
    title: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    note: str = ""
    first: date | None = None
    last: date | None = None
    on: date | None = None


def collect_people(
    db: Session, account_id: uuid.UUID, flt: PeopleFilter, limit: int = MAX_PEOPLE
) -> tuple[list[PersonRow], bool]:
    """Reads everybody the filters find, page after page.

    :param db: Database session.
    :param account_id: The club.
    :param flt: Filters of the member list; its page and size are replaced.
    :param limit: Most people to read; the report counts everybody and passes a high one.
    :return: The rows by the sort order, at most ``MAX_PEOPLE``, and whether more people matched.
    :raises RegisterPersonError: 422 for an unknown sort key.
    """
    rows: list[PersonRow] = []
    flt = replace(flt, page=1, per_page=max(people_service.PAGE_SIZES))
    total = 0
    while len(rows) < limit:
        page = people_service.list_people(db, account_id, flt)
        rows += page.rows
        total = page.total
        if page.page * page.per_page >= page.total:
            break
        flt = replace(flt, page=page.page + 1)
    return rows[:limit], total > limit


def _days_in(born: date, first: date, last: date) -> list[date]:
    """Finds the days of a yearly date inside a period.

    :param born: The original date (birth, wedding or entry).
    :param first: First day of the period, included.
    :param last: Last day, included.
    :return: One day per year of the period in which it falls inside; 29 February falls on
        28 February in other years.
    """
    days = []
    for year in range(first.year, last.year + 1):
        try:
            day = born.replace(year=year)
        except ValueError:
            day = date(year, 2, 28)
        if first <= day <= last:
            days.append(day)
    return days


def _address(rows: list[PersonRow]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Builds the address list.

    :param rows: The people.
    :return: Columns and rows: number, name, street, postal code and city.
    """
    columns = (_("Nr."), _("Name"), _("Straße"), _("PLZ"), _("Ort"))
    return columns, [
        (
            row.person.member_number,
            display_name(row.person),
            row.person.street,
            row.person.postal_code,
            row.person.city,
        )
        for row in rows
    ]


def _phone(db: Session, rows: list[PersonRow]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Builds the phone list from the contacts that may be passed on.

    :param db: Database session.
    :param rows: The people.
    :return: Columns and rows: number, name, mobile and phone; people without such a contact
        are left out.
    """
    columns = (_("Nr."), _("Name"), _("Mobil"), _("Telefon"))
    numbers: dict[uuid.UUID, dict[ContactKind, list[str]]] = defaultdict(lambda: defaultdict(list))
    ids = [row.person.id for row in rows]
    if ids:
        for contact in db.scalars(
            select(RegisterContact)
            .where(
                RegisterContact.person_id.in_(ids),
                RegisterContact.kind.in_((ContactKind.MOBILE, ContactKind.PHONE)),
                RegisterContact.sharing.in_(PASSED_ON),
            )
            .order_by(RegisterContact.position, RegisterContact.id)
        ):
            numbers[contact.person_id][contact.kind].append(contact.value)
    out = []
    for row in rows:
        mine = numbers.get(row.person.id)
        if not mine:
            continue
        out.append(
            (
                row.person.member_number,
                display_name(row.person),
                ", ".join(mine.get(ContactKind.MOBILE, [])),
                ", ".join(mine.get(ContactKind.PHONE, [])),
            )
        )
    return columns, out


def _birthdays(
    rows: list[PersonRow], first: date, last: date
) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Builds the birthday list of a period for the people with the consent.

    :param rows: The people; ``PersonRow.birthday`` is set only with the consent.
    :param first: First day, included.
    :param last: Last day, included.
    :return: Columns and rows by day: day, name and the age that is turned.
    """
    columns = (_("Tag"), _("Name"), _("Alter"))
    found: list[tuple[date, str, str]] = []
    for row in rows:
        if row.birthday is None:
            continue
        for day in _days_in(row.birthday, first, last):
            found.append((day, display_name(row.person), str(day.year - row.birthday.year)))
    found.sort()
    return columns, [(format_day(day), name, age) for day, name, age in found]


def _counting_spans(
    db: Session, person_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[date, date | None]]]:
    """Loads the periods that count for the honours of some people with one query.

    :param db: Database session.
    :param person_ids: The people.
    :return: ``(valid_from, valid_to)`` of their counting status periods by person.
    """
    spans: dict[uuid.UUID, list[tuple[date, date | None]]] = defaultdict(list)
    if person_ids:
        for person_id, start, end in db.execute(
            select(
                RegisterStatusPeriod.person_id,
                RegisterStatusPeriod.valid_from,
                RegisterStatusPeriod.valid_to,
            ).where(
                RegisterStatusPeriod.person_id.in_(person_ids),
                RegisterStatusPeriod.counts_for_honours.is_(True),
            )
        ):
            spans[person_id].append((start, end))
    return spans


def _anniversaries(
    db: Session, rows: list[PersonRow], first: date, last: date
) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Builds the anniversary list of a period.

    :param db: Database session.
    :param rows: The people; only those with the consent "Geburtstag" count.
    :param first: First day, included.
    :param last: Last day, included.
    :return: Columns and rows by day: day, name and the occasion (round birthday from 50, wedding
        after 25, 40, 50 or 60 years, years of membership in tens).
    """
    columns = (_("Tag"), _("Name"), _("Anlass"))
    found: list[tuple[date, str, str]] = []
    spans = _counting_spans(db, [row.person.id for row in rows])
    for row in rows:
        if row.birthday is None:
            continue
        name = display_name(row.person)
        for day in _days_in(row.birthday, first, last):
            age = day.year - row.birthday.year
            if age >= ROUND_FROM and age % 10 == 0:
                found.append((day, name, _("{age}. Geburtstag").format(age=age)))
        wedding = row.person.wedding_date
        if wedding is not None:
            for day in _days_in(wedding, first, last):
                if day.year - wedding.year in WEDDING_YEARS:
                    years = day.year - wedding.year
                    found.append((day, name, _("Hochzeitstag, {years} Jahre").format(years=years)))
        mine = spans.get(row.person.id, [])
        if mine:
            for day in _days_in(min(start for start, _end in mine), first, last):
                years = day.year - min(start for start, _end in mine).year
                running = any(start <= day and (end is None or end >= day) for start, end in mine)
                if years > 0 and years % MEMBER_STEP == 0 and running:
                    found.append((day, name, _("{years} Jahre Mitglied").format(years=years)))
    found.sort()
    return columns, [(format_day(day), name, text) for day, name, text in found]


def _areas(rows: list[PersonRow]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Builds the list of the people by area.

    :param rows: The people; their running areas are on the row.
    :return: Columns and rows: area, number and name; people without an area under "Ohne Bereich".
    """
    columns = (_("Bereich"), _("Nr."), _("Name"))
    found: list[tuple[str, str, str, str]] = []
    for row in rows:
        names = [area.name for area in row.areas] or [_("Ohne Bereich")]
        for name in names:
            found.append(
                (name.casefold(), name, row.person.member_number, display_name(row.person))
            )
    found.sort(key=lambda item: (item[0], item[3].casefold()))
    return columns, [(name, number, who) for _key, name, number, who in found]


def gender_of(salutation: str) -> int:
    """Reads the gender off the form of address, the card index has no field for it.

    :param salutation: The free text "Anrede".
    :return: 0 for "Herr", 1 for "Frau" (also with a title after it), 2 for anything else.
    """
    word = salutation.strip().casefold()
    if word.startswith("herr"):
        return 0
    if word.startswith("frau"):
        return 1
    return 2


def _report(rows: list[PersonRow]) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """Counts the people for the report to the association.

    :param rows: The people on the reference day.
    :return: Columns and rows: status, age group, male, female, without information and the sum,
        by status, and a final row with the totals. People without a birth date have their own
        age group. Only counts leave the card index, no names.
    """
    columns = (
        _("Status"),
        _("Alter"),
        _("Männlich"),
        _("Weiblich"),
        _("Ohne Angabe"),
        _("Gesamt"),
    )
    unknown = len(AGE_GROUPS)
    counts: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0, 0])
    for row in rows:
        status = row.main_status.name if row.main_status else _("Ohne Status")
        group = unknown
        if row.age is not None:
            group = next(i for i, (_label, limit) in enumerate(AGE_GROUPS) if row.age < limit)
        counts[(status, group)][gender_of(row.person.salutation)] += 1
    labels = [str(label) for label, _limit in AGE_GROUPS] + [_("Alter unbekannt")]
    body = []
    total = [0, 0, 0]
    for (status, group), found in sorted(
        counts.items(), key=lambda item: (item[0][0].casefold(), item[0][1])
    ):
        body.append((status, labels[group], *map(str, found), str(sum(found))))
        total = [a + b for a, b in zip(total, found, strict=True)]
    if body:
        body.append((_("Gesamt"), "", *map(str, total), str(sum(total))))
    return columns, body


def build_list(
    db: Session,
    account_id: uuid.UUID,
    kind: str,
    flt: PeopleFilter,
    first: date | None = None,
    last: date | None = None,
) -> ListTable:
    """Builds one list.

    :param db: Database session.
    :param account_id: The club.
    :param kind: One of ``KINDS``.
    :param flt: Filters of the member list.
    :param first: First day of a period, for birthdays (today) and anniversaries (1 January).
    :param last: Last day of a period (90 days after ``first``, or 31 December).
    :return: The table.
    :raises RegisterPersonError: 404 for an unknown kind, 422 for an unknown sort key.
    """
    if kind not in KINDS:
        raise people_service.RegisterPersonError("", 404)
    day = flt.on or today()
    if kind == ANNIVERSARIES:
        first = first or date(day.year, 1, 1)
        last = last or date(first.year, 12, 31)
    else:
        first = first or day
        last = last or date.fromordinal(first.toordinal() + BIRTHDAY_AHEAD_DAYS)
    last = max(first, min(last, date(first.year + 2, 12, 31)))
    rows, cut = collect_people(db, account_id, flt, REPORT_LIMIT if kind == REPORT else MAX_PEOPLE)
    note = ""
    period = kind in (BIRTHDAYS, ANNIVERSARIES)
    if kind == ADDRESS:
        columns, body = _address(rows)
    elif kind == PHONE:
        columns, body = _phone(db, rows)
        note = _("Nur Nummern, die an den Verein oder den Verband weitergegeben werden dürfen.")
    elif kind == BIRTHDAYS:
        columns, body = _birthdays(rows, first, last)
        note = _("Nur Personen, die der Weitergabe ihres Geburtstags zugestimmt haben.")
    elif kind == ANNIVERSARIES:
        columns, body = _anniversaries(db, rows, first, last)
        note = _(
            "Geburtstage und Hochzeitstage nur von Personen, die der Weitergabe ihres "
            "Geburtstags zugestimmt haben; Mitgliedsjahre nur bei laufender Mitgliedschaft."
        )
    elif kind == REPORT:
        columns, body = _report(rows)
        note = _(
            "Das Geschlecht folgt der Anrede: Herr, Frau, sonst ohne Angabe. Das Alter gilt "
            "zum Stichtag."
        )
    else:
        columns, body = _areas(rows)
    if cut and kind != REPORT:
        note = (note + " " if note else "") + _(
            "Die Liste zeigt nur die ersten {num} Personen."
        ).format(num=MAX_PEOPLE)
    return ListTable(
        kind=kind,
        title=str(KINDS[kind]),
        columns=columns,
        rows=tuple(body),
        note=note,
        first=first if period else None,
        last=last if period else None,
        on=day,
    )


def _cell(value: str) -> str:
    """Defuses a cell that a spreadsheet would run as a formula.

    :param value: The text.
    :return: The text, with a quote in front when it starts with ``=``, ``@`` or a sign and is not
        a plain number (a phone number like ``+49 123`` stays as it is).
    """
    if value.startswith(("=", "@", "\t", "\r")) or (
        value.startswith(("+", "-")) and not _NUMBER.fullmatch(value)
    ):
        return "'" + value
    return value


def to_csv(table: ListTable) -> str:
    """Writes a list as CSV for spreadsheets and mail merge.

    :param table: The list.
    :return: Semicolon separated text in UTF-8 with a byte order mark, so Excel reads the umlauts.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow([_cell(str(column)) for column in table.columns])
    for row in table.rows:
        writer.writerow([_cell(cell) for cell in row])
    return "\ufeff" + buffer.getvalue()
