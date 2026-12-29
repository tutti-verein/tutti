# SPDX-License-Identifier: AGPL-3.0-or-later
"""Services of the member records (#709): state on a day, periods, member numbers, default values.

Status, area, function and instrument of a person are periods with a start day and an optional end
day. These functions answer "what holds on this day" (default today, ``clock.today()``), find
periods of the same status that overlap (allowed, but worth a warning when saving) and check the
order of the two days. Also here: the next free member number and the default values of the value
lists that a club starts with. Nothing here commits; the caller owns the transaction.
"""

import re
import uuid
from collections.abc import Hashable, Iterable, Sequence
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, Select, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _
from tutti.models import (
    Account,
    Group,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder import events  # noqa: F401  (registers the change numbers)

# Default values per kind of a new card index, in the order shown (the first status is the
# main status when several run at once). Areas are added per group, see ``ensure_default_values``.
# The statuses with what they mean; a club may rename them, the meaning stays (#1066)
DEFAULT_STATUSES = {
    "Aktiv": StatusMeaning.ACTIVE,
    "Passiv/Fördernd": StatusMeaning.SUPPORTING,
    "Ehrenmitglied": StatusMeaning.HONORARY,
    "Extern": StatusMeaning.EXTERNAL,
    "Aushilfe": StatusMeaning.HELPER,
    "Gast": StatusMeaning.GUEST,
    "Ausgetreten": StatusMeaning.LEFT,
    "Verstorben": StatusMeaning.DECEASED,
}
_BY_NAME = {name.casefold(): meaning for name, meaning in DEFAULT_STATUSES.items()}
# People who play or help without being a member of the club (#713): they get a record and a login
# like members, but their time does not count towards the years of membership of the honours, so
# a period of one of these statuses starts with ``counts_for_honours`` off unless said otherwise.
# "Extern" is a person who is only in the card index as a relation of a member (#716): not counted
# as a member, never gets a membership (those follow the areas)
NON_MEMBER = (StatusMeaning.HELPER, StatusMeaning.GUEST, StatusMeaning.EXTERNAL)
# Statuses that end the membership: everything else of the person ends with them (#724), their
# time never counts for the honours and they do not keep a person "in"
LEFT = (StatusMeaning.LEFT, StatusMeaning.DECEASED)
# Statuses that are no membership
OUTSIDE = NON_MEMBER + LEFT
# How often the next free member number is tried when others take it at the same moment
NUMBER_ATTEMPTS = 5
# Age of full age; a person younger than this is a minor (#716)
ADULT_AGE = 18
# Relation kinds a new card index starts with: name (what person A is to B), the name seen from
# the other side (empty = the same), and whether A is guardian of B (``RegisterValue.guardian``)
DEFAULT_RELATIONS = (
    ("Ehepartner(in)/Lebenspartner(in)", "", False),
    ("Elternteil", "Kind", False),
    ("Erziehungsberechtigte(r)", "Kind (erziehungsberechtigt)", True),
    ("Geschwister", "", False),
    ("Kontoinhaber(in)", "Konto von", False),
)
DEFAULT_EXTRA_AREAS = ("Förderverein", "Pausiert")
# Longest name of a value (column of ``RegisterValue.name``)
MAX_VALUE_NAME = 120
DEFAULT_FUNCTIONS = (
    "1. Vorsitzende(r)",
    "2. Vorsitzende(r)",
    "Kassier(in)",
    "Schriftführer(in)",
    "Ausschussmitglied",
    "Dirigent(in)",
    "Jugendleiter(in)",
    "Notenwart(in)",
    "Inventarwart(in)",
)

# Qualifications a new card index starts with (#718): neutral names a club renames to its own. The
# steps are those of the wind band associations, the junior badge comes before D1 (#1400)
DEFAULT_QUALIFICATIONS = (
    "Juniorabzeichen",
    "Leistungsabzeichen D1 (Bronze)",
    "Leistungsabzeichen D2 (Silber)",
    "Leistungsabzeichen D3 (Gold)",
    "Dirigentenkurs",
    "Jugendleiterkarte",
    "Erste Hilfe",
    "Erweitertes Führungszeugnis (Einsicht)",
)

_DIGITS = re.compile(r"\d+")


def repeated_place(ids: Sequence[Hashable]) -> int | None:
    """Finds the first entry of a list that stands there already, to name its place in a refusal.

    :param ids: Ids, or pairs of them, as sent.
    :return: Its place, counted from 0; ``None`` when nothing is repeated.
    """
    seen: set[Hashable] = set()
    for place, each in enumerate(ids):
        if each in seen:
            return place
        seen.add(each)
    return None


def validate_period(valid_from: date | None, valid_to: date | None) -> None:
    """Checks that an end day does not lie before the start day.

    :param valid_from: Start day, ``None`` when it is not known.
    :param valid_to: End day, ``None`` for a period that is still running.
    :raises ValueError: When both are set and the end lies before the start; the message is
        meant for the user.
    """
    if valid_from is not None and valid_to is not None and valid_to < valid_from:
        raise ValueError(_("Das Enddatum darf nicht vor dem Startdatum liegen."))


def running_on(model: type, on: date):  # noqa: ANN202
    """Builds the condition "the period of ``model`` holds on a day".

    :param model: A period model with ``valid_from`` and ``valid_to``.
    :param on: The day.
    :return: SQL condition; a missing start day counts as "from the beginning".
    """
    started = (model.valid_from.is_(None)) | (model.valid_from <= on)
    return started & (model.valid_to.is_(None) | (model.valid_to >= on))


def current_statuses(
    db: Session, person: RegisterPerson, on: date | None = None
) -> list[RegisterStatusPeriod]:
    """Lists the statuses a person has on a day, in the order of the value list.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: Running status periods, main status first.
    """
    return _current_values(db, person, RegisterStatusPeriod, on or today())


def current_areas(
    db: Session, person: RegisterPerson, on: date | None = None
) -> list[RegisterAreaPeriod]:
    """Lists the areas a person belongs to on a day, in the order of the value list.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: Running area periods.
    """
    return _current_values(db, person, RegisterAreaPeriod, on or today())


def current_functions(
    db: Session, person: RegisterPerson, on: date | None = None
) -> list[RegisterFunctionPeriod]:
    """Lists the functions a person holds on a day, in the order of the value list.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: Running function periods.
    """
    return _current_values(db, person, RegisterFunctionPeriod, on or today())


def _current_values(db: Session, person: RegisterPerson, model: type, on: date) -> list:
    """Loads the running periods of one history, ordered by the value list.

    :param db: Database session.
    :param person: The person.
    :param model: Status, area or function period model.
    :param on: The day.
    :return: Running periods ordered by the position of their value, then start day.
    """
    return list(
        db.scalars(
            select(model)
            .join(RegisterValue, RegisterValue.id == model.value_id)
            .where(model.person_id == person.id, running_on(model, on))
            .order_by(RegisterValue.position, RegisterValue.name, model.valid_from)
        )
    )


def current_instruments(
    db: Session, person: RegisterPerson, on: date | None = None
) -> list[RegisterInstrument]:
    """Lists the instruments a person plays on a day.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: Running instrument rows, main instrument (lowest rank) first.
    """
    return list(
        db.scalars(
            select(RegisterInstrument)
            .where(
                RegisterInstrument.person_id == person.id,
                running_on(RegisterInstrument, on or today()),
            )
            .order_by(RegisterInstrument.rank, RegisterInstrument.id)
        )
    )


def main_status(
    db: Session, person: RegisterPerson, on: date | None = None
) -> RegisterStatusPeriod | None:
    """Returns the main status of a person: the first running one in the order of the value list.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: The status period, ``None`` when no status runs.
    """
    running = current_statuses(db, person, on)
    return running[0] if running else None


def overlapping_status_periods(
    db: Session,
    person: RegisterPerson,
    value_id: uuid.UUID,
    valid_from: date | None,
    valid_to: date | None,
    exclude_id: uuid.UUID | None = None,
) -> list[RegisterStatusPeriod]:
    """Finds periods of the same status that overlap a new or changed one.

    Overlaps are allowed; the caller shows a warning when saving.

    :param db: Database session.
    :param person: The person.
    :param value_id: The status value of the period.
    :param valid_from: Start day, ``None`` for "from the beginning".
    :param valid_to: End day, ``None`` for an open end.
    :param exclude_id: Period to leave out, the one being changed.
    :return: The overlapping periods, oldest first.
    """
    query = select(RegisterStatusPeriod).where(
        RegisterStatusPeriod.person_id == person.id,
        RegisterStatusPeriod.value_id == value_id,
    )
    # Two periods overlap when each starts before the other ends; an open end never ends
    if valid_from is not None:
        query = query.where(
            RegisterStatusPeriod.valid_to.is_(None) | (RegisterStatusPeriod.valid_to >= valid_from)
        )
    if valid_to is not None:
        query = query.where(
            RegisterStatusPeriod.valid_from.is_(None)
            | (RegisterStatusPeriod.valid_from <= valid_to)
        )
    if exclude_id is not None:
        query = query.where(RegisterStatusPeriod.id != exclude_id)
    return list(db.scalars(query.order_by(RegisterStatusPeriod.valid_from.asc().nulls_first())))


def next_member_number(db: Session, account_id: uuid.UUID) -> str:
    """Proposes the next free member number: the largest purely numeric number plus one.

    Numbers like ``A12`` are free text and do not count.

    :param db: Database session.
    :param account_id: The club.
    :return: The number as text, ``"1"`` for an empty card index.
    """
    numbers = db.scalars(
        select(RegisterPerson.member_number).where(RegisterPerson.account_id == account_id)
    )
    largest = max((int(number) for number in numbers if _DIGITS.fullmatch(number)), default=0)
    return str(largest + 1)


def add_numbered_person(
    db: Session, account_id: uuid.UUID, proposed: str | None = None, **data: Any
) -> RegisterPerson:
    """Writes a new person with the next free member number.

    Two people added at the same moment both read the same next number. Nobody chose it, so the
    one that comes second takes the number after it (#1071).

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param proposed: The number to try first, for a caller that already knows the next one.
    :param data: Columns of the person.
    :return: The new person.
    :raises IntegrityError: When the next number was taken time and again.
    """
    for attempt in range(1, NUMBER_ATTEMPTS + 1):
        person = RegisterPerson(
            id=uuid.uuid4(),
            account_id=account_id,
            member_number=proposed or next_member_number(db, account_id),
            **data,
        )
        proposed = None
        try:
            with db.begin_nested():
                db.add(person)
            break
        except IntegrityError:
            if attempt == NUMBER_ATTEMPTS:
                raise
    return person


def default_meaning(kind: ValueKind | str, name: str) -> StatusMeaning | None:
    """Gives a value with one of the names Tutti starts with the meaning that belongs to it.

    :param kind: The list of the value.
    :param name: Its name, the case does not matter.
    :return: The meaning, ``None`` for another name or another list than the statuses.
    """
    return _BY_NAME.get(name.casefold()) if kind == ValueKind.STATUS else None


def meaning_not_in(meanings: Iterable[StatusMeaning]) -> ColumnElement[bool]:
    """Builds the condition that a status means none of the given things.

    :param meanings: What to leave out.
    :return: Condition on ``RegisterValue``, true for a status without a meaning as well.
    """
    return or_(RegisterValue.meaning.is_(None), RegisterValue.meaning.not_in(tuple(meanings)))


def ensure_default_values(db: Session, account: Account) -> None:
    """Creates the default values of a club for every kind whose list is still empty.

    Status and function names are fixed; areas are one per group of the account (linked to the
    group) plus "Förderverein" and "Pausiert". A list that already has entries, even archived
    ones, is left alone, so calling this again changes nothing. The one exception are areas of
    groups: a group without an area of its own gets one on every call, so a group that joins the
    account later (or is imported after another) still shows up. Names are unique within a list:
    a second group of the same name becomes "Name (2)", a fixed area whose name a group has taken
    is skipped. The name of a group is cut to the length of a value.

    :param db: Database session; flushed, not committed.
    :param account: The club.
    """
    filled = set(
        db.scalars(select(RegisterValue.kind).where(RegisterValue.account_id == account.id))
    )
    if ValueKind.STATUS not in filled:
        _add_values(db, account, ValueKind.STATUS, DEFAULT_STATUSES)
    existing = db.execute(
        select(RegisterValue.name, RegisterValue.group_id, RegisterValue.position).where(
            RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.AREA
        )
    ).all()
    used = {row.name for row in existing}
    linked = {row.group_id for row in existing if row.group_id is not None}
    position = max((row.position for row in existing), default=-1) + 1
    groups = db.scalars(
        select(Group).where(Group.account_id == account.id).order_by(Group.name)
    ).all()
    for group in groups:
        if group.id in linked:
            continue
        name, copy = group.name[:MAX_VALUE_NAME], 2
        while name in used:
            suffix = f" ({copy})"
            name = group.name[: MAX_VALUE_NAME - len(suffix)] + suffix
            copy += 1
        used.add(name)
        db.add(
            RegisterValue(
                account_id=account.id,
                kind=ValueKind.AREA,
                name=name,
                position=position,
                group_id=group.id,
            )
        )
        position += 1
    if ValueKind.AREA not in filled:
        extras = tuple(name for name in DEFAULT_EXTRA_AREAS if name not in used)
        _add_values(db, account, ValueKind.AREA, extras, start=position)
    if ValueKind.FUNCTION not in filled:
        _add_values(db, account, ValueKind.FUNCTION, DEFAULT_FUNCTIONS)
    if ValueKind.QUALIFICATION not in filled:
        _add_values(db, account, ValueKind.QUALIFICATION, DEFAULT_QUALIFICATIONS)
    if ValueKind.RELATION not in filled:
        for position, (name, reverse, guardian) in enumerate(DEFAULT_RELATIONS):
            db.add(
                RegisterValue(
                    account_id=account.id,
                    kind=ValueKind.RELATION,
                    name=name,
                    reverse_name=reverse,
                    guardian=guardian,
                    position=position,
                )
            )
    db.flush()


def ensure_non_member_statuses(db: Session, account: Account) -> None:
    """Adds the statuses "Aushilfe", "Gast" and "Extern" to a status list filled before (#713).

    ``ensure_default_values`` leaves a filled list alone; clubs that started before these
    statuses existed ("Extern" came with #716) get them here, at the end of the list. One that
    exists under any name (also archived) is left alone. Called when a group switches the
    module on.

    :param db: Database session; flushed, not committed.
    :param account: The club.
    """
    rows = db.execute(
        select(RegisterValue.name, RegisterValue.position, RegisterValue.meaning).where(
            RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.STATUS
        )
    ).all()
    if not rows:
        return
    have = {row.name.lower() for row in rows}
    position = max(row.position for row in rows) + 1
    meant = {row.meaning for row in rows}
    names = {meaning: name for name, meaning in DEFAULT_STATUSES.items()}
    missing = [
        names[meaning]
        for meaning in NON_MEMBER
        if meaning not in meant and names[meaning].lower() not in have
    ]
    _add_values(db, account, ValueKind.STATUS, missing, start=position)
    db.flush()


def _add_values(
    db: Session, account: Account, kind: ValueKind, names: Iterable[str], start: int = 0
) -> None:
    """Adds values of one kind in the given order.

    :param db: Database session.
    :param account: The club.
    :param kind: The list.
    :param names: Names in display order.
    :param start: Position of the first name.
    """
    for offset, name in enumerate(names):
        db.add(
            RegisterValue(
                account_id=account.id,
                kind=kind,
                name=name,
                meaning=default_meaning(kind, name),
                position=start + offset,
            )
        )


def adult_cutoff(on: date) -> date:
    """Names the latest birth date of a person who is of full age on a day.

    Whoever was born on or before this day has turned ``ADULT_AGE``. A 29 February that does not
    exist 18 years back becomes 28 February, so a person born on 1 March is a minor on 29 February
    (the same result as the age in full years, ``people.age_on``).

    :param on: The day.
    :return: Birth dates up to and including this day are adults.
    """
    try:
        return on.replace(year=on.year - ADULT_AGE)
    except ValueError:
        return on.replace(year=on.year - ADULT_AGE, day=28)


def is_minor(person: RegisterPerson, on: date | None = None) -> bool:
    """Tells whether a person is a minor on a day (computed from the birth date, never stored).

    The one place that answers it; the guardians' access, the sheet and the list ask it, and the
    loan slip of the inventory (#420) will do so when #721 links loan people to records. A person
    without a birth date counts as an adult, because nobody knows better.

    :param person: The person.
    :param on: The day, today (``clock.today()``) when left out.
    :return: ``True`` when the birth date is known and the person has not turned 18 yet.
    """
    if person.birth_date is None:
        return False
    return person.birth_date > adult_cutoff(on or today())


def minor_clause(on: date | None = None) -> ColumnElement[bool]:
    """Builds the SQL condition for ``is_minor``.

    :param on: The day, today when left out.
    :return: Condition on ``RegisterPerson.birth_date``.
    """
    return RegisterPerson.birth_date > adult_cutoff(on or today())


def people_without_guardian(db: Session, person_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Finds, among some people, those who have no guardian.

    :param db: Database session.
    :param person_ids: People to look at, typically a page of the list.
    :return: Ids without a relation of a guardian kind in which they are person B.
    """
    if not person_ids:
        return set()
    with_guardian = set(
        db.scalars(
            select(RegisterRelation.person_b_id)
            .join(RegisterValue, RegisterValue.id == RegisterRelation.kind_value_id)
            .where(RegisterRelation.person_b_id.in_(person_ids), RegisterValue.guardian.is_(True))
        )
    )
    return set(person_ids) - with_guardian


def unguarded_minor_clause(on: date | None = None) -> ColumnElement[bool]:
    """Builds the SQL condition "a minor without a guardian" for the list filter.

    :param on: The day, today when left out.
    :return: Condition on ``RegisterPerson``.
    """
    guarded = exists().where(
        RegisterRelation.person_b_id == RegisterPerson.id,
        RegisterValue.id == RegisterRelation.kind_value_id,
        RegisterValue.guardian.is_(True),
    )
    return minor_clause(on) & ~guarded


def is_external(db: Session, person: RegisterPerson, on: date | None = None) -> bool:
    """Tells whether the main status of a person is "Extern" (#716).

    External people are in the card index only as a relation of a member (a parent, an account
    holder). They have no membership, so no figure of the groups counts them, and
    ``member_count`` leaves them out.

    :param db: Database session.
    :param person: The person.
    :param on: The day, today when left out.
    :return: ``True`` when the first running status means a person outside the club.
    """
    status = main_status(db, person, on)
    if status is None:
        return False
    value = db.get(RegisterValue, status.value_id)
    return value is not None and value.meaning == StatusMeaning.EXTERNAL


def external_people(day: date) -> Select[tuple[uuid.UUID]]:
    """Selects the people whose running statuses are all "Extern" on a day.

    A person without a running status is not in the selection: a person in the card index without
    a status is not outside the club by that.

    :param day: The day.
    :return: Query for the ids of those people, usable in ``not_in``.
    """
    return (
        select(RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(running_on(RegisterStatusPeriod, day))
        .group_by(RegisterStatusPeriod.person_id)
        .having(func.bool_and(~meaning_not_in([StatusMeaning.EXTERNAL])))
    )


def member_count(db: Session, account_id: uuid.UUID, on: date | None = None) -> int:
    """Counts the people of a club who are not external.

    A person counts when at least one running status is not "Extern", or no status runs at all (a
    person in the card index without a status is not outside the club by that). External people
    are excluded, so a parent entered for a child does not raise a count of members.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day, today when left out.
    :return: Number of people.
    """
    external = external_people(on or today())
    query = (
        select(func.count())
        .select_from(RegisterPerson)
        .where(RegisterPerson.account_id == account_id, RegisterPerson.id.not_in(external))
    )
    return db.scalar(query) or 0
