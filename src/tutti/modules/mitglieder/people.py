# SPDX-License-Identifier: AGPL-3.0-or-later
"""Services for the people of the card index (#711): list, master sheet, create, change, delete.

The card index belongs to the account (see ``access.py``), so every function takes the account or
a group context whose account it uses. The list answers with a fixed number of queries however
many people there are: the filtered page of people first, then the running statuses and areas of
that page in one query each. Status, area, function and instrument filters hold on a day (default
today, ``clock.today()``), so "who was in the area on 1 March" is answerable. Creating checks the
member number (unique per club) and warns about a person with the same name and birth date;
deleting asks the checks registered in ``DELETE_CHECKS`` (other modules that point at a person).
Every change writes an event to the history (``history.py``) that never holds sensitive values.
Nothing here commits; the caller owns the transaction.
"""

import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.role_admin import Actor
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    Account,
    ConsentKind,
    ContactKind,
    ContactScope,
    Instrument,
    RegisterAreaPeriod,
    RegisterContact,
    RegisterField,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Sharing,
    User,
    ValueKind,
)
from tutti.modules.mitglieder import fields as custom_fields
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.active_years import ActiveYears, active_years
from tutti.modules.mitglieder.consents import granted_ids
from tutti.modules.mitglieder.history import PERSON_FIELDS, PERSON_KIND, SENSITIVE_FIELDS
from tutti.modules.mitglieder.honours import drop_person_files
from tutti.modules.mitglieder.membership_sync import sync_user
from tutti.modules.mitglieder.photos import PhotoView, drop_photo_file, photo_views
from tutti.modules.mitglieder.qualifications import (
    drop_person_files as drop_qualification_files,
)
from tutti.modules.mitglieder.register import (
    is_minor,
    next_member_number,
    people_without_guardian,
    running_on,
    unguarded_minor_clause,
)

# Page sizes the list accepts, like the other lists
PAGE_SIZES = (10, 25, 50, 100)
# Sort keys of the list; a leading "-" reverses the order
SORTS = ("number", "name", "city", "age", "status")
# Longest memo and number of contacts of a person
MAX_MEMO = 20000
MAX_CONTACTS = 50
# Master data columns a change may set, by name; ``member_number`` is checked separately
TEXT_FIELDS = (
    "salutation",
    "first_name",
    "last_name",
    "birth_name",
    "birth_place",
    "marital_status",
    "occupation",
    "street",
    "postal_code",
    "city",
    "district",
    "country",
    "remark",
    "memo",
)
DATE_FIELDS = ("birth_date", "wedding_date")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# Checks of other modules whether something points at a person: each gets the session and the
# person and returns a German text naming the reference ("hat noch Ausleihen"), or ``None``.
# Helpers and loans of #721 register theirs here; deleting is allowed only while all say ``None``.
DELETE_CHECKS: list[Callable[[Session, RegisterPerson], str | None]] = []


class RegisterPersonError(ValueError):
    """A change of a person that is refused; the message is meant for the user."""

    def __init__(
        self,
        message: str,
        status: int,
        duplicates: Sequence[RegisterPerson] = (),
        field: str | None = None,
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown person or value), ``409`` (number taken, possible
            duplicate, still referenced) or ``422`` (wrong input).
        :param duplicates: People that look like the new one, only for a duplicate warning.
        :param field: Form field of the web dialog the message belongs to, ``None`` when unknown.
        """
        super().__init__(message)
        self.status = status
        self.duplicates = list(duplicates)
        self.field = field


@dataclass(frozen=True)
class ValueRef:
    """A value of a list (a status or an area) as the list shows it."""

    id: uuid.UUID
    name: str


@dataclass(frozen=True)
class PeopleFilter:
    """What the list shows and in which order.

    :param query: Words that must all appear in a name, the number, the city or a contact value.
    :param status_id: Only people with this status on the day.
    :param area_id: Only people in this area on the day.
    :param function_id: Only people with this function on the day.
    :param instrument_id: Only people who play this instrument on the day.
    :param field_id: Only people whose custom field (#716) equals ``field_value``; the field must be
        one the viewer may see (``list_people`` checks that).
    :param field_value: The wanted value of that field, as entered.
    :param unguarded: Only minors without a guardian relation (#716).
    :param former: Also people whose running status on the day is "Ausgetreten" or "Verstorben"
        (#724); without it they are left out, unless a status filter asks for them.
    :param on: The day for the filters and the columns; today when ``None``.
    :param sort: One of ``SORTS``, a leading ``-`` reverses.
    :param page: Page from 1.
    :param per_page: One of ``PAGE_SIZES``.
    """

    query: str = ""
    status_id: uuid.UUID | None = None
    area_id: uuid.UUID | None = None
    function_id: uuid.UUID | None = None
    instrument_id: uuid.UUID | None = None
    field_id: uuid.UUID | None = None
    field_value: str = ""
    unguarded: bool = False
    former: bool = False
    on: date | None = None
    sort: str = "number"
    page: int = 1
    per_page: int = 25


@dataclass(frozen=True)
class PersonRow:
    """One line of the list."""

    person: RegisterPerson
    main_status: ValueRef | None
    areas: list[ValueRef]
    age: int | None
    # The birth date, only for a person with the consent "Geburtstag in Listen" (#715), else None
    birthday: date | None = None
    # The photo this viewer gets (#716): own photo with consent, else the profile picture
    photo: PhotoView | None = None
    # Under 18 on the day (#716), and whether such a minor has no guardian relation yet
    minor: bool = False
    guardian_missing: bool = False


@dataclass(frozen=True)
class PeoplePage:
    """One page of the list."""

    rows: list[PersonRow]
    total: int
    page: int
    per_page: int
    on: date


@dataclass(frozen=True)
class PeriodRow:
    """A status, area or function of a person with the name of its value."""

    id: uuid.UUID
    value_id: uuid.UUID
    name: str
    valid_from: date
    valid_to: date | None
    remark: str
    current: bool
    counts_for_honours: bool | None = None


@dataclass(frozen=True)
class InstrumentRow:
    """An instrument of a person with its name."""

    id: uuid.UUID
    instrument_id: uuid.UUID
    name: str
    rank: int
    valid_from: date | None
    valid_to: date | None
    remark: str
    current: bool


@dataclass
class PersonSheet:
    """The master sheet of a person: data, contacts and the histories."""

    person: RegisterPerson
    contacts: list[RegisterContact]
    statuses: list[PeriodRow]
    areas: list[PeriodRow]
    functions: list[PeriodRow]
    instruments: list[InstrumentRow]
    main_status: ValueRef | None
    age: int | None
    # Time that counts for the honours up to ``on`` (#712)
    active_years: ActiveYears
    on: date = field(default_factory=today)
    # Under 18 on the day, and whether such a minor has no guardian relation yet (#716)
    minor: bool = False
    guardian_missing: bool = False


def age_on(birth_date: date | None, on: date) -> int | None:
    """Computes the age in full years on a day.

    :param birth_date: Birth date, ``None`` when unknown.
    :param on: The day.
    :return: Years, ``None`` without a birth date or for a day before it.
    """
    if birth_date is None or on < birth_date:
        return None
    return on.year - birth_date.year - ((on.month, on.day) < (birth_date.month, birth_date.day))


def display_name(person: RegisterPerson) -> str:
    """Builds the name as the list shows it.

    :param person: The person.
    :return: ``First Last``, whichever part exists.
    """
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def _like(text: str) -> str:
    """Turns a search word into a LIKE pattern that matches it anywhere, without wildcards.

    :param text: Word from the user.
    :return: Pattern for ``ilike(..., escape="\\\\")``.
    """
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _filtered(
    account_id: uuid.UUID, flt: PeopleFilter, on: date, field: RegisterField | None = None
) -> Select[Any]:
    """Builds the query of the people matching the filters, not yet sorted.

    :param account_id: The club.
    :param flt: Filters.
    :param on: The day of the period filters.
    :param field: The custom field of ``flt.field_id``, already checked for the viewer.
    :return: Query for ``RegisterPerson``.
    """
    query = select(RegisterPerson).where(RegisterPerson.account_id == account_id)
    for word in flt.query.split():
        pattern = _like(word)
        query = query.where(
            or_(
                *(
                    column.ilike(pattern, escape="\\")
                    for column in (
                        RegisterPerson.first_name,
                        RegisterPerson.last_name,
                        RegisterPerson.birth_name,
                        RegisterPerson.member_number,
                        RegisterPerson.city,
                    )
                ),
                exists().where(
                    RegisterContact.person_id == RegisterPerson.id,
                    RegisterContact.value.ilike(pattern, escape="\\"),
                ),
            )
        )
    for model, value_id in (
        (RegisterStatusPeriod, flt.status_id),
        (RegisterAreaPeriod, flt.area_id),
        (RegisterFunctionPeriod, flt.function_id),
    ):
        if value_id is not None:
            query = query.where(
                exists().where(
                    model.person_id == RegisterPerson.id,
                    model.value_id == value_id,
                    running_on(model, on),
                )
            )
    if flt.instrument_id is not None:
        query = query.where(
            exists().where(
                RegisterInstrument.person_id == RegisterPerson.id,
                RegisterInstrument.instrument_id == flt.instrument_id,
                running_on(RegisterInstrument, on),
            )
        )
    if field is not None:
        query = query.where(custom_fields.filter_clause(field, flt.field_value))
    if flt.unguarded:
        query = query.where(unguarded_minor_clause(on))
    if not flt.former and flt.status_id is None:
        query = query.where(
            ~exists().where(
                RegisterStatusPeriod.person_id == RegisterPerson.id,
                running_on(RegisterStatusPeriod, on),
                RegisterStatusPeriod.value_id.in_(
                    select(RegisterValue.id).where(
                        RegisterValue.kind == ValueKind.STATUS,
                        func.lower(RegisterValue.name).in_(("ausgetreten", "verstorben")),
                    )
                ),
            )
        )
    return query


def _ordered(query: Select[Any], sort: str, on: date) -> Select[Any]:
    """Sorts the people; missing values come last, the id breaks ties.

    :param query: Query for ``RegisterPerson``.
    :param sort: One of ``SORTS``, a leading ``-`` reverses.
    :param on: The day for the status order.
    :return: The sorted query.
    :raises RegisterPersonError: 422 for an unknown sort key.
    """
    key = sort.removeprefix("-")
    descending = sort.startswith("-")
    if key not in SORTS:
        raise RegisterPersonError(_("Unbekannte Sortierung."), 422)
    person = RegisterPerson
    if key == "number":
        # Plain numbers in numeric order: shorter first, then by text
        columns: list[Any] = [func.length(person.member_number), person.member_number]
    elif key == "name":
        columns = [func.lower(person.last_name), func.lower(person.first_name)]
    elif key == "city":
        # An empty city counts as missing and comes last
        columns = [func.nullif(func.lower(person.city), ""), func.lower(person.last_name)]
    elif key == "age":
        # Ascending is youngest first: the latest birth date
        columns = [person.birth_date.desc() if not descending else person.birth_date.asc()]
        descending = False
    else:
        main_position = (
            select(func.min(RegisterValue.position))
            .select_from(RegisterStatusPeriod)
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterStatusPeriod.person_id == person.id, running_on(RegisterStatusPeriod, on)
            )
            .scalar_subquery()
        )
        columns = [main_position, func.lower(person.last_name)]
    ordering = [
        (column.desc() if descending else column).nulls_last()
        if hasattr(column, "nulls_last")
        else column
        for column in columns
    ]
    return query.order_by(*ordering, person.id)


def _running_values(
    db: Session, model: type, person_ids: Sequence[uuid.UUID], on: date
) -> dict[uuid.UUID, list[ValueRef]]:
    """Loads the values running on a day for several people with one query.

    :param db: Database session.
    :param model: Status or area period model.
    :param person_ids: People of the page.
    :param on: The day.
    :return: Per person the running values in the order of the value list (main status first).
    """
    found: dict[uuid.UUID, list[ValueRef]] = defaultdict(list)
    if not person_ids:
        return found
    rows = db.execute(
        select(model.person_id, RegisterValue.id, RegisterValue.name)
        .join(RegisterValue, RegisterValue.id == model.value_id)
        .where(model.person_id.in_(person_ids), running_on(model, on))
        .order_by(RegisterValue.position, RegisterValue.name, model.valid_from)
    )
    for person_id, value_id, name in rows:
        found[person_id].append(ValueRef(value_id, name))
    return found


def list_people(
    db: Session, account_id: uuid.UUID, flt: PeopleFilter, *, can_edit: bool = False
) -> PeoplePage:
    """Lists one page of the people of a club, filtered and sorted.

    A fixed number of queries however many people exist: count, page, running statuses, running
    areas, the consents "Geburtstag in Listen" of the page (#715: a birthday is shown only with the
    consent), for the photos (#716) the consents "Foto in Tutti" and the profile pictures, and the
    guardian relations of the page.

    :param db: Database session.
    :param account_id: The club.
    :param flt: Filters, sort order and page.
    :param can_edit: Whether the viewer holds ``mitglieder.bearbeiten``: only then a custom field
        with the visibility ``bearbeiten`` may be filtered by, and photos without the consent
        "Foto in Tutti" are shown.
    :return: The page with the main status, the areas and the age on the day.
    :raises RegisterPersonError: 422 for an unknown sort key, page size or a filter value that
        does not fit its field, 404 for a field the viewer may not see.
    """
    if flt.per_page not in PAGE_SIZES:
        raise RegisterPersonError(_("Die Seitengröße muss 10, 25, 50 oder 100 sein."), 422)
    on = flt.on or today()
    field = None
    if flt.field_id is not None:
        try:
            field = custom_fields.find_field(
                db, account_id, flt.field_id, include_restricted=can_edit
            )
            custom_fields.filter_clause(field, flt.field_value)
        except custom_fields.RegisterFieldError as error:
            raise RegisterPersonError(str(error), error.status) from error
    query = _filtered(account_id, flt, on, field)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    pages = max(1, -(-total // flt.per_page))
    page = min(max(1, flt.page), pages)
    people = list(
        db.scalars(
            _ordered(query, flt.sort, on).offset((page - 1) * flt.per_page).limit(flt.per_page)
        )
    )
    ids = [person.id for person in people]
    statuses = _running_values(db, RegisterStatusPeriod, ids, on)
    areas = _running_values(db, RegisterAreaPeriod, ids, on)
    shown_birthdays = granted_ids(db, ids, ConsentKind.BIRTHDAY)
    photos = photo_views(db, people, sees_all=can_edit)
    unguarded = people_without_guardian(db, ids)
    rows = [
        PersonRow(
            person,
            statuses[person.id][0] if statuses.get(person.id) else None,
            areas.get(person.id, []),
            age_on(person.birth_date, on),
            person.birth_date if person.id in shown_birthdays else None,
            photos.get(person.id),
            minor=is_minor(person, on),
            guardian_missing=is_minor(person, on) and person.id in unguarded,
        )
        for person in people
    ]
    return PeoplePage(rows, total, page, flt.per_page, on)


def find_person(db: Session, account_id: uuid.UUID, person_id: uuid.UUID) -> RegisterPerson:
    """Loads a person of the club.

    :param db: Database session.
    :param account_id: The club.
    :param person_id: Id of the person.
    :return: The person.
    :raises RegisterPersonError: 404 when the club has no such person.
    """
    person = db.get(RegisterPerson, person_id)
    if person is None or person.account_id != account_id:
        raise RegisterPersonError("", 404)
    return person


def _periods(
    db: Session, model: type, person: RegisterPerson, on: date, honours: bool = False
) -> list[PeriodRow]:
    """Loads all periods of one history of a person, the running ones marked.

    :param db: Database session.
    :param model: Status, area or function period model.
    :param person: The person.
    :param on: The day that decides which periods are ``current``.
    :param honours: Fill ``counts_for_honours`` (status periods only).
    :return: Newest start first.
    """
    rows = db.execute(
        select(model, RegisterValue.name)
        .join(RegisterValue, RegisterValue.id == model.value_id)
        .where(model.person_id == person.id)
        .order_by(model.valid_from.desc(), RegisterValue.position)
    )
    return [
        PeriodRow(
            period.id,
            period.value_id,
            name,
            period.valid_from,
            period.valid_to,
            period.remark,
            period.valid_from <= on and (period.valid_to is None or period.valid_to >= on),
            period.counts_for_honours if honours else None,
        )
        for period, name in rows
    ]


def person_sheet(
    db: Session, account_id: uuid.UUID, person_id: uuid.UUID, on: date | None = None
) -> PersonSheet:
    """Loads a person with contacts, all periods and instruments.

    :param db: Database session.
    :param account_id: The club.
    :param person_id: Id of the person.
    :param on: The day for "current" and the age, today when left out.
    :return: The sheet. The memo is part of the person; the caller hides it without the right.
    :raises RegisterPersonError: 404 when the club has no such person.
    """
    day = on or today()
    person = find_person(db, account_id, person_id)
    contacts = list(
        db.scalars(
            select(RegisterContact)
            .where(RegisterContact.person_id == person.id)
            .order_by(RegisterContact.position, RegisterContact.id)
        )
    )
    statuses = _periods(db, RegisterStatusPeriod, person, day, honours=True)
    instruments = [
        InstrumentRow(
            row.id,
            row.instrument_id,
            name,
            row.rank,
            row.valid_from,
            row.valid_to,
            row.remark,
            (row.valid_from is None or row.valid_from <= day)
            and (row.valid_to is None or row.valid_to >= day),
        )
        for row, name in db.execute(
            select(RegisterInstrument, Instrument.name)
            .join(Instrument, Instrument.id == RegisterInstrument.instrument_id)
            .where(RegisterInstrument.person_id == person.id)
            .order_by(RegisterInstrument.rank, Instrument.name)
        )
    ]
    running = _running_values(db, RegisterStatusPeriod, [person.id], day).get(person.id)
    minor = is_minor(person, day)
    return PersonSheet(
        person,
        contacts,
        statuses,
        _periods(db, RegisterAreaPeriod, person, day),
        _periods(db, RegisterFunctionPeriod, person, day),
        instruments,
        running[0] if running else None,
        age_on(person.birth_date, day),
        active_years(db, person.id, day),
        day,
        minor,
        minor and bool(people_without_guardian(db, [person.id])),
    )


def clean_contacts(raw: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Checks and trims a list of contacts.

    :param raw: Entries with ``kind``, ``value`` and optionally ``scope``, ``remark``, ``sharing``.
    :return: Entries with enums and trimmed text, in the given order.
    :raises RegisterPersonError: 422 for an empty value, a bad email address, an unknown kind,
        scope or sharing level, a text that is too long or too many entries.
    """
    if len(raw) > MAX_CONTACTS:
        raise RegisterPersonError(
            _("Höchstens %(max)d Kontakte je Person.") % {"max": MAX_CONTACTS}, 422
        )
    cleaned = []
    for entry in raw:
        try:
            kind = ContactKind(entry["kind"])
            scope = ContactScope(entry.get("scope") or ContactScope.PRIVATE)
            sharing = Sharing(entry.get("sharing") or Sharing.INTERN)
        except (KeyError, ValueError) as error:
            raise RegisterPersonError(
                _("Unbekannte Art, Zuordnung oder Weitergabe."), 422
            ) from error
        value = (entry.get("value") or "").strip()
        remark = (entry.get("remark") or "").strip()
        if not value:
            raise RegisterPersonError(_("Ein Kontakt braucht einen Wert."), 422)
        if len(value) > 255 or len(remark) > 255:
            raise RegisterPersonError(_("Ein Kontakt ist zu lang (höchstens 255 Zeichen)."), 422)
        if kind == ContactKind.EMAIL and not _EMAIL.fullmatch(value):
            raise RegisterPersonError(_("Das ist keine gültige E-Mail-Adresse."), 422)
        cleaned.append(
            {"kind": kind, "scope": scope, "value": value, "remark": remark, "sharing": sharing}
        )
    return cleaned


def _clean_fields(values: dict[str, Any], on: date) -> dict[str, Any]:
    """Trims and checks the master data that was given.

    :param values: Any of the text and date fields; a text of ``None`` becomes empty.
    :param on: Today, for the check of the birth date.
    :return: The cleaned values for the keys given.
    :raises RegisterPersonError: 422 for a text that is too long or a birth date in the future.
    """
    cleaned: dict[str, Any] = {}
    columns = RegisterPerson.__table__.c
    for name in TEXT_FIELDS:
        if name not in values:
            continue
        text = (values[name] or "").strip()
        limit = MAX_MEMO if name == "memo" else columns[name].type.length
        if len(text) > limit:
            raise RegisterPersonError(
                _("%(field)s ist zu lang (höchstens %(max)d Zeichen).")
                % {"field": PERSON_FIELDS[name], "max": limit},
                422,
            )
        cleaned[name] = text
    for name in DATE_FIELDS:
        if name in values:
            cleaned[name] = values[name]
    birth = cleaned.get("birth_date")
    if birth is not None and birth > on:
        raise RegisterPersonError(_("Das Geburtsdatum liegt in der Zukunft."), 422)
    if "gema_free" in values and values["gema_free"] is not None:
        cleaned["gema_free"] = bool(values["gema_free"])
    return cleaned


def _check_number(
    db: Session, account_id: uuid.UUID, number: str, exclude_id: uuid.UUID | None = None
) -> str:
    """Trims a member number and checks that nobody else of the club has it.

    :param db: Database session.
    :param account_id: The club.
    :param number: The wanted number.
    :param exclude_id: The person being changed.
    :return: The trimmed number.
    :raises RegisterPersonError: 422 for an empty or long number, 409 when it is taken.
    """
    cleaned = number.strip()
    if not cleaned or len(cleaned) > 32:
        raise RegisterPersonError(_("Die Mitgliedsnummer muss 1 bis 32 Zeichen haben."), 422)
    query = select(RegisterPerson.id).where(
        RegisterPerson.account_id == account_id, RegisterPerson.member_number == cleaned
    )
    if exclude_id is not None:
        query = query.where(RegisterPerson.id != exclude_id)
    if db.scalar(query.limit(1)) is not None:
        raise RegisterPersonError(_("Diese Mitgliedsnummer gibt es schon."), 409)
    return cleaned


def possible_duplicates(
    db: Session,
    account_id: uuid.UUID,
    first_name: str,
    last_name: str,
    birth_date: date | None,
    exclude_id: uuid.UUID | None = None,
) -> list[RegisterPerson]:
    """Finds people with the same first and last name (ignoring case) and the same birth date.

    :param db: Database session.
    :param account_id: The club.
    :param first_name: First name.
    :param last_name: Last name.
    :param birth_date: Birth date; without one nobody counts as a duplicate.
    :param exclude_id: A person to leave out.
    :return: The matching people by member number.
    """
    if birth_date is None:
        return []
    query = select(RegisterPerson).where(
        RegisterPerson.account_id == account_id,
        func.lower(RegisterPerson.first_name) == first_name.strip().lower(),
        func.lower(RegisterPerson.last_name) == last_name.strip().lower(),
        RegisterPerson.birth_date == birth_date,
    )
    if exclude_id is not None:
        query = query.where(RegisterPerson.id != exclude_id)
    return list(db.scalars(query.order_by(RegisterPerson.member_number)))


def _flush_checked(db: Session) -> None:
    """Flushes and turns a race on the unique member number into a refusal.

    :param db: Database session.
    :raises RegisterPersonError: 409 when the number was taken meanwhile.
    """
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise RegisterPersonError(_("Diese Mitgliedsnummer gibt es schon."), 409) from error


def _contact_key(contacts: Sequence[Any]) -> list[tuple[Any, ...]]:
    """Reduces contacts to comparable tuples.

    :param contacts: ``RegisterContact`` rows or cleaned dicts.
    :return: Tuples in order, for the comparison before and after a change.
    """
    rows = [
        (c["kind"], c["scope"], c["value"], c["remark"], c["sharing"])
        if isinstance(c, dict)
        else (c.kind, c.scope, c.value, c.remark, c.sharing)
        for c in contacts
    ]
    return rows


def _set_contacts(db: Session, person: RegisterPerson, contacts: list[dict[str, Any]]) -> None:
    """Replaces the contacts of a person; the order given becomes the position.

    :param db: Database session.
    :param person: The person.
    :param contacts: Cleaned contacts.
    """
    for old in db.scalars(select(RegisterContact).where(RegisterContact.person_id == person.id)):
        db.delete(old)
    db.flush()
    for position, entry in enumerate(contacts):
        db.add(RegisterContact(person_id=person.id, position=position, **entry))


def create_person(
    db: Session,
    ctx: GroupContext,
    values: dict[str, Any],
    *,
    member_number: str | None = None,
    contacts: Sequence[dict[str, Any]] = (),
    initial_status_id: uuid.UUID | None = None,
    initial_status_from: date | None = None,
    confirm_duplicate: bool = False,
) -> RegisterPerson:
    """Adds a person to the card index.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request (its account is the club, its group owns the event).
    :param values: Master data (``TEXT_FIELDS``, ``DATE_FIELDS``, ``gema_free``).
    :param member_number: Free choice; the next free number when ``None`` or empty.
    :param contacts: Contacts in order.
    :param initial_status_id: A status value to start with, none when ``None``.
    :param initial_status_from: Start of that status, today when left out.
    :param confirm_duplicate: Create although a person with the same name and birth date exists.
    :return: The new person.
    :raises RegisterPersonError: 422 for a missing name or bad input, 404 for a status of another
        club, 409 for a taken number or an unconfirmed duplicate (with the hits).
    """
    account_id = account_scope(ctx)
    day = today()
    data = _clean_fields(values, day)
    if not data.get("first_name") and not data.get("last_name"):
        raise RegisterPersonError(_("Ein Vorname oder Nachname ist nötig."), 422)
    number = (
        _check_number(db, account_id, member_number)
        if member_number and member_number.strip()
        else next_member_number(db, account_id)
    )
    cleaned_contacts = clean_contacts(contacts)
    status_value = None
    if initial_status_id is not None:
        status_value = db.get(RegisterValue, initial_status_id)
        if (
            status_value is None
            or status_value.account_id != account_id
            or status_value.kind != ValueKind.STATUS
        ):
            raise RegisterPersonError("", 404)
        if status_value.archived:
            raise RegisterPersonError(_("Dieser Status ist archiviert."), 422)
    if not confirm_duplicate:
        hits = possible_duplicates(
            db,
            account_id,
            data.get("first_name", ""),
            data.get("last_name", ""),
            data.get("birth_date"),
        )
        if hits:
            raise RegisterPersonError(
                _("Es gibt schon eine Person mit gleichem Namen und Geburtsdatum."), 409, hits
            )
    person = RegisterPerson(id=uuid.uuid4(), account_id=account_id, member_number=number, **data)
    db.add(person)
    _flush_checked(db)
    _set_contacts(db, person, cleaned_contacts)
    if status_value is not None:
        db.add(
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=status_value.id,
                valid_from=initial_status_from or day,
            )
        )
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="created",
        data={"member_number": number},
    )
    db.flush()
    return person


def update_person(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    changes: dict[str, Any],
) -> RegisterPerson:
    """Changes master data, member number and contacts of a person.

    Only the keys of ``changes`` are touched; ``contacts`` replaces the whole list.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param changes: Any of ``member_number``, the master data fields and ``contacts``.
    :return: The person.
    :raises RegisterPersonError: 422 for bad input (also an empty name or number), 409 for a taken
        number.
    """
    data = _clean_fields(changes, today())
    if "member_number" in changes:
        number = _check_number(db, person.account_id, changes["member_number"] or "", person.id)
        if number != person.member_number:
            data["member_number"] = number
    contacts = clean_contacts(changes["contacts"]) if "contacts" in changes else None
    first = data.get("first_name", person.first_name)
    last = data.get("last_name", person.last_name)
    if not first and not last:
        raise RegisterPersonError(_("Ein Vorname oder Nachname ist nötig."), 422)
    # Names the history records: sensitive values are replaced by a bare marker
    changed: dict[str, Any] = {}
    for name, new in data.items():
        old = getattr(person, name)
        if old != new:
            changed[name] = [None, None] if name in SENSITIVE_FIELDS else [old, new]
            setattr(person, name, new)
    if contacts is not None:
        old_contacts = list(
            db.scalars(
                select(RegisterContact)
                .where(RegisterContact.person_id == person.id)
                .order_by(RegisterContact.position, RegisterContact.id)
            )
        )
        if _contact_key(old_contacts) != _contact_key(contacts):
            _set_contacts(db, person, contacts)
            changed["contacts"] = [None, None]
    _flush_checked(db)
    if changed:
        record_event(
            db,
            group_id=ctx.group.id,
            kind=PERSON_KIND,
            object_id=person.id,
            event="updated",
            data=changed,
        )
        db.flush()
    return person


def delete_blockers(db: Session, person: RegisterPerson) -> list[str]:
    """Asks the registered checks what still points at a person.

    :param db: Database session.
    :param person: The person.
    :return: German texts naming the references, empty when the person may be deleted.
    """
    return [text for check in DELETE_CHECKS if (text := check(db, person))]


def delete_person(
    db: Session, ctx: GroupContext, person: RegisterPerson, settings: Settings | None = None
) -> None:
    """Deletes a person with contacts, periods, instruments and photo, when nothing points at it.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param settings: Settings naming the file store; given, the photo file goes after the commit
        and its bytes leave the storage counter (#716).
    :raises RegisterPersonError: 409 while another module still points at the person; the
        message names the references and suggests ending the membership instead.
    """
    blockers = delete_blockers(db, person)
    if blockers:
        raise RegisterPersonError(
            _(
                "Die Person kann nicht gelöscht werden: %(why)s. Trage stattdessen einen "
                "Austritt ein (Status „Ausgetreten“)."
            )
            % {"why": ", ".join(blockers)},
            409,
        )
    # Only the number stays in the history, no name or birth data
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="deleted",
        data={"member_number": person.member_number},
    )
    user_id, account_id = person.user_id, person.account_id
    if settings is not None:
        drop_photo_file(db, settings, person, group_id=ctx.group.id)
        drop_person_files(db, settings, person, group_id=ctx.group.id)
        drop_qualification_files(db, settings, person, group_id=ctx.group.id)
    db.delete(person)
    db.flush()
    # The memberships the card index made for the login end at once, not at the next round
    user = db.get(User, user_id) if user_id is not None else None
    account = db.get(Account, account_id)
    if user is not None and account is not None:
        sync_user(db, account, user, actor=Actor.of(ctx.user))
