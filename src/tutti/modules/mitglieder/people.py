# SPDX-License-Identifier: AGPL-3.0-or-later
"""Services for the people of the card index (#711): list, master sheet, create, change, delete.

The card index belongs to the account (see ``access.py``), so every function takes the account or
a group context whose account it uses. The list answers with a fixed number of queries however
many people there are: the filtered page of people first, then the running statuses and areas of
that page in one query each. Status, area, function and instrument filters hold on a day (default
today, ``clock.today()``), so "who was in the area on 1 March" is answerable. Creating checks the
member number (unique per club) and warns about a person with the same name and birth date;
deleting waits until everything lent to the person is back and has the other modules clear their
copies of the data (``elsewhere.py``, #1152).
Every change writes an event to the history (``history.py``) that never holds sensitive values.
Nothing here commits; the caller owns the transaction.
"""

import re
import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.error_codes import coded, passed_on
from tutti.groups.role_admin import Actor
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    Account,
    ConsentKind,
    ContactKind,
    ContactScope,
    Instrument,
    PaymentMethod,
    RegisterAreaPeriod,
    RegisterBankAccount,
    RegisterConsent,
    RegisterContact,
    RegisterCreditor,
    RegisterFeeCharge,
    RegisterFeeKind,
    RegisterField,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterMandate,
    RegisterPerson,
    RegisterPersonFee,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterValue,
    Sharing,
    StatusMeaning,
    User,
    ValueKind,
)
from tutti.modules.mitglieder import fields as custom_fields
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.active_years import (
    ActiveYears,
    active_years_by_person,
    yearly_day,
)
from tutti.modules.mitglieder.consents import granted_ids
from tutti.modules.mitglieder.elsewhere import (
    ElsewhereError,
    check_removal,
    hold_references,
    release_person,
)
from tutti.modules.mitglieder.history import (
    KEPT_AFTER_DELETE,
    PERSON_FIELDS,
    PERSON_KIND,
    SENSITIVE_FIELDS,
    clear_values,
    elsewhere_data,
)
from tutti.modules.mitglieder.honours import drop_person_files
from tutti.modules.mitglieder.membership_sync import sync_user
from tutti.modules.mitglieder.photos import PhotoView, drop_photo_file, photo_views
from tutti.modules.mitglieder.qualifications import (
    drop_person_files as drop_qualification_files,
)
from tutti.modules.mitglieder.register import (
    LEFT,
    add_numbered_person,
    is_minor,
    people_without_guardian,
    running_on,
    unguarded_minor_clause,
)

# Page sizes the list accepts, like the other lists
PAGE_SIZES = (10, 25, 50, 100)
# Sort keys of the list; a leading "-" reverses the order
SORTS = ("number", "name", "city", "age", "status")


class Incomplete(StrEnum):
    """What a person of the list lacks (#722), for the clean-up after an import."""

    ANY = "any"
    CONTACTS = "contacts"
    MANDATE = "mandate"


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
FLAGS = ("gema_free", "no_honours")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class RegisterPersonError(ValueError):
    """A change of a person that is refused; the message is meant for the user."""

    def __init__(
        self,
        message: str,
        status: int,
        duplicates: Sequence[RegisterPerson] = (),
        field: str | None = None,
        *,
        api_code: str = "",
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown person or value), ``409`` (number taken, possible
            duplicate, still referenced) or ``422`` (wrong input).
        :param duplicates: People that look like the new one, only for a duplicate warning.
        :param field: Field the message belongs to, by its name in the API; needed with ``422``
            (``tests/test_refused_fields.py``). A dialog that names it otherwise maps it.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.duplicates = list(duplicates)
        self.field = field
        self.api_code = api_code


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
    :param incomplete: Only people who lack something (#722): a contact value, or the mandate for
        the direct debit they pay by. The caller checks the right to see the mandate.
    :param former: Also people whose running status on the day is "Ausgetreten" or "Verstorben"
        (#724); without it they are left out, unless a status filter asks for them.
    :param age_from: Only people at least this old on the day, for the lists of the club (#1439).
    :param age_to: Only people at most this old on the day.
    :param birth_month: Only people born in this month who agreed to be listed with their birthday.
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
    incomplete: Incomplete | None = None
    former: bool = False
    age_from: int | None = None
    age_to: int | None = None
    birth_month: int | None = None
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
    valid_from: date | None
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


def incomplete_filter(wanted: Incomplete | None, *, sees_fees: bool) -> Incomplete | None:
    """Limits the filter for incomplete people to what the viewer may know.

    :param wanted: The filter asked for.
    :param sees_fees: Whether the viewer holds ``mitglieder.beitraege``, which the way of paying and
        the mandate need.
    :return: The filter to use; ``any`` means only the contacts without the right.
    :raises RegisterPersonError: 403 for ``mandate`` without the right.
    """
    if sees_fees or wanted in (None, Incomplete.CONTACTS):
        return wanted
    if wanted == Incomplete.MANDATE:
        raise RegisterPersonError(
            _("Dafür fehlt dir das Recht, Beiträge und Bankdaten zu sehen."), 403
        )
    return Incomplete.CONTACTS


def _incomplete_clause(wanted: Incomplete, on: date) -> ColumnElement[bool]:
    """Builds the condition for people who lack something.

    :param wanted: What they lack; the mandate is that of each legal entity they pay fees to.
    :param on: The day, fees that ended before need no mandate.
    :return: The condition for a query of ``RegisterPerson``.
    """
    contacts = ~exists().where(RegisterContact.person_id == RegisterPerson.id)
    bank, fee, kind = RegisterBankAccount, RegisterPersonFee, RegisterFeeKind

    # An honorary member owes nothing to a legal entity that says so (#1409)
    period, creditor, club = RegisterStatusPeriod, RegisterCreditor, RegisterSettings
    honorary = (
        exists()
        .where(
            period.person_id == fee.person_id,
            period.value_id == RegisterValue.id,
            RegisterValue.meaning == StatusMeaning.HONORARY,
            or_(period.valid_from.is_(None), period.valid_from <= on),
            or_(period.valid_to.is_(None), period.valid_to >= on),
        )
        .correlate(fee)
    )
    waived = or_(
        exists()
        .where(creditor.books_id == kind.accounting_books_id, creditor.honorary_exempt)
        .correlate(kind),
        and_(
            kind.accounting_books_id.is_(None),
            exists()
            .where(club.account_id == kind.account_id, club.honorary_exempt)
            .correlate(kind),
        ),
    )

    free = and_(honorary, waived)

    def assigned(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
        """Builds the condition that the person has to pay for an assignment that has not ended.

        :param conditions: What the assignment and its kind have to meet.
        :return: The condition.
        """
        return (
            exists()
            .where(
                or_(
                    fee.payer_person_id == bank.person_id,
                    and_(fee.payer_person_id.is_(None), fee.person_id == bank.person_id),
                ),
                or_(fee.valid_to.is_(None), fee.valid_to >= on),
                fee.exempt.is_(False),
                kind.id == fee.fee_kind_id,
                *conditions,
            )
            .correlate(bank)
        )

    def pays(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
        """Builds the condition that the person pays a fee that costs something.

        :param conditions: What the kind of the fee has to meet.
        :return: The condition.
        """
        return assigned(~free, *conditions)

    # Named, because SQLAlchemy only finds the tables of the query right around this one itself
    signed = (
        exists()
        .where(
            RegisterMandate.person_id == bank.person_id,
            RegisterMandate.books_id == kind.accounting_books_id,
            RegisterMandate.mandate_date.is_not(None),
        )
        .correlate(bank, kind)
    )
    to_club, to_other = kind.accounting_books_id.is_(None), kind.accounting_books_id.is_not(None)
    mandate = exists().where(
        bank.person_id == RegisterPerson.id,
        bank.payment_method == PaymentMethod.DIRECT_DEBIT,
        or_(
            # Who pays another legal entity only owes the club itself no mandate (#1391), and
            # neither does who pays nothing as an honorary member
            and_(
                bank.mandate_date.is_(None),
                or_(pays(to_club), and_(~pays(to_other), ~assigned(free))),
            ),
            pays(to_other, ~signed),
        ),
    )
    return {
        Incomplete.CONTACTS: contacts,
        Incomplete.MANDATE: mandate,
        Incomplete.ANY: or_(contacts, mandate),
    }[wanted]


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
    if flt.incomplete is not None:
        query = query.where(_incomplete_clause(flt.incomplete, on))
    # Who is n years old was born on or before this day n years ago, as in ``age_on``
    if flt.age_from is not None:
        query = query.where(RegisterPerson.birth_date <= yearly_day(on, on.year - flt.age_from))
    if flt.age_to is not None:
        query = query.where(RegisterPerson.birth_date > yearly_day(on, on.year - flt.age_to - 1))
    if flt.birth_month is not None:
        query = query.where(
            func.extract("month", RegisterPerson.birth_date) == flt.birth_month,
            exists().where(
                RegisterConsent.person_id == RegisterPerson.id,
                RegisterConsent.kind == ConsentKind.BIRTHDAY,
                RegisterConsent.granted.is_(True),
            ),
        )
    if not flt.former and flt.status_id is None:
        query = query.where(
            ~exists().where(
                RegisterStatusPeriod.person_id == RegisterPerson.id,
                running_on(RegisterStatusPeriod, on),
                RegisterStatusPeriod.value_id.in_(
                    select(RegisterValue.id).where(
                        RegisterValue.kind == ValueKind.STATUS,
                        RegisterValue.meaning.in_(LEFT),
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
        raise field_error(_("Unbekannte Sortierung."), "sort")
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


def running_values(
    db: Session, model: type, person_ids: Sequence[uuid.UUID], on: date
) -> dict[uuid.UUID, list[ValueRef]]:
    """Loads the values running on a day for several people with one query.

    :param db: Database session.
    :param model: Status, area or function period model.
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
    :raises RegisterPersonError: 422 for an unknown sort key or a filter value that
        does not fit its field, 404 for a field the viewer may not see.
    """
    on = flt.on or today()
    field = None
    if flt.field_id is not None:
        try:
            field = custom_fields.find_field(
                db, account_id, flt.field_id, include_restricted=can_edit
            )
            custom_fields.filter_clause(field, flt.field_value)
        except custom_fields.RegisterFieldError as error:
            # A 404 is about the field itself and names none
            wrong = "field_value" if error.status == 422 else None
            raise passed_on(
                RegisterPersonError(str(error), error.status, field=wrong), error
            ) from error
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
    statuses = running_values(db, RegisterStatusPeriod, ids, on)
    areas = running_values(db, RegisterAreaPeriod, ids, on)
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
    db: Session, model: type, person_ids: Sequence[uuid.UUID], on: date, honours: bool = False
) -> dict[uuid.UUID, list[PeriodRow]]:
    """Loads all periods of one history of several people, the running ones marked.

    :param db: Database session.
    :param model: Status, area or function period model.
    :param person_ids: The people.
    :param on: The day that decides which periods are ``current``.
    :param honours: Fill ``counts_for_honours`` (status periods only).
    :return: Per person the periods, newest start first, those without a start last.
    """
    found: dict[uuid.UUID, list[PeriodRow]] = defaultdict(list)
    rows = db.execute(
        select(model, RegisterValue.name)
        .join(RegisterValue, RegisterValue.id == model.value_id)
        .where(model.person_id.in_(person_ids))
        .order_by(model.valid_from.desc().nulls_last(), RegisterValue.position)
    )
    for period, name in rows:
        found[period.person_id].append(
            PeriodRow(
                period.id,
                period.value_id,
                name,
                period.valid_from,
                period.valid_to,
                period.remark,
                (period.valid_from is None or period.valid_from <= on)
                and (period.valid_to is None or period.valid_to >= on),
                period.counts_for_honours if honours else None,
            )
        )
    return found


def _instruments(
    db: Session, person_ids: Sequence[uuid.UUID], on: date
) -> dict[uuid.UUID, list[InstrumentRow]]:
    """Loads the instruments of several people, the running ones marked.

    :param db: Database session.
    :param person_ids: The people.
    :param on: The day that decides which are ``current``.
    :return: Per person the instruments by rank.
    """
    found: dict[uuid.UUID, list[InstrumentRow]] = defaultdict(list)
    rows = db.execute(
        select(RegisterInstrument, Instrument.name)
        .join(Instrument, Instrument.id == RegisterInstrument.instrument_id)
        .where(RegisterInstrument.person_id.in_(person_ids))
        .order_by(RegisterInstrument.rank, Instrument.name)
    )
    for row, name in rows:
        found[row.person_id].append(
            InstrumentRow(
                row.id,
                row.instrument_id,
                name,
                row.rank,
                row.valid_from,
                row.valid_to,
                row.remark,
                (row.valid_from is None or row.valid_from <= on)
                and (row.valid_to is None or row.valid_to >= on),
            )
        )
    return found


def person_sheets(
    db: Session, people: Sequence[RegisterPerson], on: date | None = None
) -> list[PersonSheet]:
    """Loads the sheets of several people, with as many queries as for one (#1070).

    :param db: Database session.
    :param people: The people, the caller has checked that they belong to the club.
    :param on: The day for "current" and the age, today when left out.
    :return: The sheets in the order of the people. The memo is part of the person; the caller
        hides it without the right.
    """
    if not people:
        return []
    day = on or today()
    ids = [person.id for person in people]
    contacts: dict[uuid.UUID, list[RegisterContact]] = defaultdict(list)
    for contact in db.scalars(
        select(RegisterContact)
        .where(RegisterContact.person_id.in_(ids))
        .order_by(RegisterContact.position, RegisterContact.id)
    ):
        contacts[contact.person_id].append(contact)
    statuses = _periods(db, RegisterStatusPeriod, ids, day, honours=True)
    areas = _periods(db, RegisterAreaPeriod, ids, day)
    functions = _periods(db, RegisterFunctionPeriod, ids, day)
    instruments = _instruments(db, ids, day)
    running = running_values(db, RegisterStatusPeriod, ids, day)
    years = active_years_by_person(db, ids, day)
    minors = {person.id for person in people if is_minor(person, day)}
    unguarded = people_without_guardian(db, list(minors))
    return [
        PersonSheet(
            person,
            contacts[person.id],
            statuses[person.id],
            areas[person.id],
            functions[person.id],
            instruments[person.id],
            next(iter(running[person.id]), None),
            age_on(person.birth_date, day),
            years[person.id],
            day,
            person.id in minors,
            person.id in unguarded,
        )
        for person in people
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
    return person_sheets(db, [find_person(db, account_id, person_id)], on)[0]


def field_error(message: str, field: str) -> RegisterPersonError:
    """Builds the refusal of a wrong input that names its field.

    :param message: German text for the user.
    :param field: Name of the field.
    :return: The error, 422.
    """
    return RegisterPersonError(message, 422, field=field)


def _contact_choice[C: StrEnum](kind: type[C], value: Any, field: str) -> C:
    """Reads one of the choices of a contact.

    :param kind: The enum of the choice.
    :param value: The value sent.
    :param field: Name of the field.
    :return: The choice.
    :raises RegisterPersonError: 422 for a value the enum does not have.
    """
    try:
        return kind(value)
    except ValueError as error:
        raise field_error(_("Unbekannte Art, Zuordnung oder Weitergabe."), field) from error


def clean_contact(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Checks and trims a contact.

    :param entry: ``kind``, ``value`` and optionally ``scope``, ``remark``, ``sharing``.
    :return: The contact with enums and trimmed text.
    :raises RegisterPersonError: 422 for an empty value, a bad email address, an unknown kind,
        scope or sharing level or a text that is too long; its field is the key of ``entry``.
    """
    kind = _contact_choice(ContactKind, entry.get("kind"), "kind")
    scope = _contact_choice(ContactScope, entry.get("scope") or ContactScope.PRIVATE, "scope")
    sharing = _contact_choice(Sharing, entry.get("sharing") or Sharing.INTERN, "sharing")
    value = (entry.get("value") or "").strip()
    remark = (entry.get("remark") or "").strip()
    if not value:
        raise field_error(_("Ein Kontakt braucht einen Wert."), "value")
    for name, text in (("value", value), ("remark", remark)):
        if len(text) > 255:
            raise field_error(_("Ein Kontakt ist zu lang (höchstens 255 Zeichen)."), name)
    if kind == ContactKind.EMAIL and not _EMAIL.fullmatch(value):
        raise field_error(_("Das ist keine gültige E-Mail-Adresse."), "value")
    return {"kind": kind, "scope": scope, "value": value, "remark": remark, "sharing": sharing}


def clean_contacts(raw: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Checks and trims a list of contacts.

    :param raw: Entries as ``clean_contact`` takes them.
    :return: The cleaned entries in the given order.
    :raises RegisterPersonError: 422 for too many entries or one ``clean_contact`` refuses, then
        with the path to the field like ``contacts.0.value``.
    """
    if len(raw) > MAX_CONTACTS:
        raise field_error(
            _("Höchstens %(max)d Kontakte je Person.") % {"max": MAX_CONTACTS}, "contacts"
        )
    cleaned = []
    for index, entry in enumerate(raw):
        try:
            cleaned.append(clean_contact(entry))
        except RegisterPersonError as error:
            error.field = f"contacts.{index}.{error.field}"
            raise
    return cleaned


def _clean_fields(
    values: dict[str, Any], on: date, person: RegisterPerson | None = None
) -> dict[str, Any]:
    """Trims and checks the master data that was given.

    :param values: Any of the text and date fields; a text of ``None`` becomes empty.
    :param on: Today, for the check of the birth date.
    :param person: The person being changed, ``None`` for a new one.
    :return: The cleaned values for the keys given.
    :raises RegisterPersonError: 422 for a text that is too long, a birth date in the future or a
        day of a year that cannot be meant.
    """
    cleaned: dict[str, Any] = {}
    columns = RegisterPerson.__table__.c
    for name in TEXT_FIELDS:
        if name not in values:
            continue
        text = (values[name] or "").strip()
        limit = MAX_MEMO if name == "memo" else columns[name].type.length
        if len(text) > limit:
            raise field_error(
                _("%(field)s ist zu lang (höchstens %(max)d Zeichen).")
                % {"field": PERSON_FIELDS[name], "max": limit},
                name,
            )
        cleaned[name] = text
    for name in DATE_FIELDS:
        if name in values:
            cleaned[name] = values[name]
    birth = cleaned.get("birth_date")
    if birth is not None and birth > on:
        raise field_error(_("Das Geburtsdatum liegt in der Zukunft."), "birth_date")
    # Historic: a card index also keeps the members of the first hour
    check_days(
        field_error, person, historic=True, **{name: cleaned.get(name) for name in DATE_FIELDS}
    )
    for name in FLAGS:
        if values.get(name) is not None:
            cleaned[name] = bool(values[name])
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
        raise field_error(_("Die Mitgliedsnummer muss 1 bis 32 Zeichen haben."), "member_number")
    query = select(RegisterPerson.id).where(
        RegisterPerson.account_id == account_id, RegisterPerson.member_number == cleaned
    )
    if exclude_id is not None:
        query = query.where(RegisterPerson.id != exclude_id)
    if db.scalar(query.limit(1)) is not None:
        raise _number_taken()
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


def _number_taken() -> RegisterPersonError:
    """Builds the refusal of a member number somebody else of the club has.

    :return: The error to raise.
    """
    return RegisterPersonError(
        _("Diese Mitgliedsnummer gibt es schon."),
        409,
        field="member_number",
        api_code="already_exists",
    )


def _flush_checked(db: Session) -> None:
    """Flushes and turns a race on the unique member number into a refusal.

    :param db: Database session.
    :raises RegisterPersonError: 409 when the number was taken meanwhile.
    """
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise _number_taken() from error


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


def _add_person(
    db: Session, account_id: uuid.UUID, number: str | None, data: dict[str, Any]
) -> RegisterPerson:
    """Writes a new person, with the next free member number when nobody chose one.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param number: The chosen number, ``None`` for the next free one.
    :param data: Cleaned master data.
    :return: The new person.
    :raises RegisterPersonError: 409 when the chosen number was taken meanwhile, or the next one
        time and again.
    """
    if number is None:
        try:
            return add_numbered_person(db, account_id, **data)
        except IntegrityError as error:
            raise _number_taken() from error
    person = RegisterPerson(id=uuid.uuid4(), account_id=account_id, member_number=number, **data)
    db.add(person)
    _flush_checked(db)
    return person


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
    :param values: Master data (``TEXT_FIELDS``, ``DATE_FIELDS``, ``FLAGS``).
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
    check_days(field_error, historic=True, initial_status_from=initial_status_from)
    if not data.get("first_name") and not data.get("last_name"):
        raise field_error(_("Ein Vorname oder Nachname ist nötig."), "first_name")
    chosen = member_number and member_number.strip()
    number = _check_number(db, account_id, chosen) if chosen else None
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
            raise coded(
                field_error(_("Dieser Status ist archiviert."), "initial_status_id"), "archived"
            )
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
                _("Es gibt schon eine Person mit gleichem Namen und Geburtsdatum."),
                409,
                hits,
                api_code="possible_duplicate",
            )
    person = _add_person(db, account_id, number, data)
    _set_contacts(db, person, cleaned_contacts)
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="created",
        data={"member_number": person.member_number},
    )
    db.flush()
    if status_value is not None:
        # Here, because the periods build on this file. The same rules and history as for a period
        # that is added later (#1069)
        from tutti.modules.mitglieder.periods import add_period

        add_period(
            db,
            ctx,
            person,
            "status",
            ref_id=status_value.id,
            valid_from=initial_status_from or day,
        )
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
    data = _clean_fields(changes, today(), person)
    if "member_number" in changes:
        number = _check_number(db, person.account_id, changes["member_number"] or "", person.id)
        if number != person.member_number:
            data["member_number"] = number
    contacts = clean_contacts(changes["contacts"]) if "contacts" in changes else None
    first = data.get("first_name", person.first_name)
    last = data.get("last_name", person.last_name)
    if not first and not last:
        raise field_error(_("Ein Vorname oder Nachname ist nötig."), "first_name")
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


def check_removable(remove: Collection[str]) -> None:
    """Refuses unknown keys before anything is locked or said (``elsewhere.check_removal``).

    :param remove: Keys of findings whose entries are to be deleted altogether.
    :raises RegisterPersonError: 422 for an unknown key.
    """
    try:
        check_removal(remove)
    except ElsewhereError as error:
        raise RegisterPersonError(str(error), error.status, field=error.field) from error


def clear_waive_reasons(db: Session, person_id: uuid.UUID) -> None:
    """Empties the reasons why fees of a person were waived (#1225).

    The charges stay as records of the club, the free text about the person does not.

    :param db: Database session.
    :param person_id: Who pays or whom the fee is for.
    """
    charge = RegisterFeeCharge
    db.execute(
        update(charge)
        .where(
            or_(charge.payer_person_id == person_id, charge.person_id == person_id),
            charge.waive_reason != "",
        )
        .values(waive_reason="")
    )


def clear_elsewhere(
    db: Session, ctx: GroupContext, person: RegisterPerson, remove: Collection[str]
) -> dict[str, int]:
    """Has the other modules clear what they hold about a person (``elsewhere.release_person``).

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person, locked with ``hold_references`` and not changed yet.
    :param remove: Keys of findings whose entries are deleted altogether, e.g. ``helpers``.
    :return: The numbers for the history.
    :raises RegisterPersonError: 409 with an open loan.
    """
    try:
        return release_person(db, ctx, person, remove)
    except ElsewhereError as error:
        raise RegisterPersonError(str(error), 409, api_code="in_use") from error


def delete_person(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    settings: Settings | None = None,
    remove: Collection[str] = (),
) -> None:
    """Deletes a person with contacts, periods, instruments and photo, when nothing is open.

    Other modules clear their copies of the data as well (#1152).

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param settings: Settings naming the file store; given, the photo file goes after the commit
        and its bytes leave the storage counter (#716).
    :param remove: What to delete altogether elsewhere (``clear_elsewhere``).
    :raises RegisterPersonError: 409 while the person still has something on loan; the message
        says what and suggests ending the membership instead. 422 for an unknown key.
    :raises ObjectDeletedError: when somebody else deleted the person during the wait.
    """
    check_removable(remove)
    held = hold_references(db, person)
    try:
        elsewhere = clear_elsewhere(db, ctx, person, remove)
    except RegisterPersonError as error:
        hint = _("Wer den Verein verlassen hat, bekommt den Status „Ausgetreten“.")
        raise RegisterPersonError(f"{error} {hint}", 409, api_code=error.api_code) from error
    drop_person(db, ctx, person, settings, held, elsewhere)


def drop_person(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    settings: Settings | None,
    held: set[uuid.UUID],
    elsewhere: dict[str, int],
) -> None:
    """Deletes the record of a person the other modules have let go of.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param settings: Settings naming the file store, ``None`` leaves the files alone.
    :param held: The locked groups (``hold_references``).
    :param elsewhere: The numbers of what was cleared, for the history.
    """
    # Only the number stays in the history, no name, address or birth data (#1067)
    clear_values(db, person.id, KEPT_AFTER_DELETE)
    clear_waive_reasons(db, person.id)
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="deleted",
        data={"member_number": person.member_number, **elsewhere_data(elsewhere)},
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
        sync_user(db, account, user, actor=Actor.of(ctx.user), held=held)
