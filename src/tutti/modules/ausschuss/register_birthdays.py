# SPDX-License-Identifier: AGPL-3.0-or-later
"""Round birthdays from the member records for the committee (#721, part 4).

With the module "Mitgliederverwaltung" on, the page "Geburtstage" lists the round birthdays of the
people in the card index, so nobody has to type them in. Nothing is stored: the dates are
computed from the date of birth of the record when the page is built, only the name, the day of
this year and the age reach the view. Only people who gave the consent "Geburtstag" (#715) are
listed, and only members (status "Aktiv", "Passiv/Fördernd" or "Ehrenmitglied" running on the
day). One click takes an entry over as an ordinary birthday of the committee, where gift,
serenade and visitors are kept (``birthdays.create_birthday``); the year of birth is never copied.
Reading needs ``mitglieder.lesen`` besides the committee right, the callers check both.
"""

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.models import (
    CommitteeBirthday,
    ConsentKind,
    Group,
    RegisterConsent,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
)
from tutti.modules.ausschuss.birthdays import (
    ACTIVE,
    HONORARY,
    SUPPORTING,
    BirthdayValues,
    create_birthday,
)
from tutti.modules.mitglieder.lineup import module_on
from tutti.modules.mitglieder.register import running_on

# Member status of the card index to the kind of membership of a committee birthday
STATUS_KINDS = {
    "aktiv": ACTIVE,
    "passiv/fördernd": SUPPORTING,
    "ehrenmitglied": HONORARY,
}
# Right to read the member records, needed besides the committee right
REGISTER_READ = "mitglieder.lesen"
# How far ahead the page and the API list round birthdays
REGISTER_AHEAD_DAYS = 365
# From this age on every fifth birthday counts as round, before it every tenth
FIFTH_FROM = 70
# A longer stretch is cut, so a wrong request cannot make the page walk through decades
MAX_SPAN_YEARS = 3
# Running statuses that end the membership, whatever else runs beside them
LEFT_STATUSES = {"ausgetreten", "verstorben"}


@dataclass(frozen=True)
class RegisterBirthday:
    """A round birthday computed from the card index.

    :ivar person_id: The record.
    :ivar name: First and last name.
    :ivar day: The birthday in the year it falls on, without the year of birth.
    :ivar age: Age that is turned.
    :ivar member_kind: ``active``, ``supporting`` or ``honorary``.
    :ivar taken: Whether the committee has an entry with this name and day already.
    """

    person_id: uuid.UUID
    name: str
    day: date
    age: int
    member_kind: str
    taken: bool


def is_round(age: int) -> bool:
    """Tells whether a birthday is round: every tenth, from 70 every fifth.

    :param age: Age that is turned.
    :return: ``True`` for a round birthday from 10 on.
    """
    if age < 10:
        return False
    return age % 10 == 0 or (age >= FIFTH_FROM and age % 5 == 0)


def birthday_in_year(born: date, year: int) -> date:
    """Gives the day of the birthday in a year; 29 February falls on 28 February in other years.

    :param born: Date of birth.
    :param year: The year.
    :return: The birthday of that year.
    """
    try:
        return born.replace(year=year)
    except ValueError:
        return date(year, 2, 28)


def register_birthdays(
    db: Session, group: Group, first: date, last: date
) -> list[RegisterBirthday]:
    """Lists the round birthdays of the club between two days.

    :param db: Database session.
    :param group: The group of the committee; the club is the account of the group.
    :param first: First day, included.
    :param last: Last day, included; stretches over more than ``MAX_SPAN_YEARS`` years are cut.
    :return: The birthdays by day and name; empty when the module is off.
    """
    if not module_on(group) or last < first:
        return []
    # Close to the last year a date can hold there is nothing to cut
    if first.year + MAX_SPAN_YEARS <= date.max.year:
        last = min(last, date(first.year + MAX_SPAN_YEARS, first.month, 1))
    people = db.scalars(
        select(RegisterPerson)
        .join(RegisterConsent, RegisterConsent.person_id == RegisterPerson.id)
        .where(
            RegisterPerson.account_id == group.account_id,
            RegisterPerson.birth_date.is_not(None),
            RegisterConsent.kind == ConsentKind.BIRTHDAY,
            RegisterConsent.granted.is_(True),
        )
    ).all()
    existing = {
        (entry.name.casefold(), entry.day)
        for entry in db.scalars(
            select(CommitteeBirthday).where(
                CommitteeBirthday.group_id == group.id,
                CommitteeBirthday.day >= first,
                CommitteeBirthday.day <= last,
            )
        )
    }
    found: list[RegisterBirthday] = []
    for person in people:
        assert person.birth_date is not None
        for year in range(first.year, last.year + 1):
            day = birthday_in_year(person.birth_date, year)
            age = year - person.birth_date.year
            if not first <= day <= last or not is_round(age):
                continue
            kind = _member_kind(db, person, day)
            if kind is None:
                continue
            name = f"{person.first_name} {person.last_name}".strip()
            found.append(
                RegisterBirthday(
                    person.id, name, day, age, kind, (name.casefold(), day) in existing
                )
            )
    return sorted(found, key=lambda entry: (entry.day, entry.name.casefold()))


def take_register_birthday(
    db: Session, group: Group, person_id: uuid.UUID, day: date
) -> CommitteeBirthday | None:
    """Takes a round birthday of the card index over as a birthday of the committee (#721).

    The birthday is computed again from the record, so only what the list offers can be taken:
    the person must have consented and be a member, the day must be one of their round
    birthdays. The year of birth is not copied.

    :param db: Database session, the caller commits.
    :param group: The group of the committee.
    :param person_id: The record.
    :param day: The day of the birthday.
    :return: The new birthday, flushed; ``None`` when the committee has one with this name and
        day already.
    :raises LookupError: when the record has no such round birthday.
    :raises CommitteeError: when the committee refuses a value, e.g. a name that is too long.
    """
    entry = next(
        (
            item
            for item in register_birthdays(db, group, day, day)
            if item.person_id == person_id and item.day == day
        ),
        None,
    )
    if entry is None:
        raise LookupError(str(person_id))
    if entry.taken:
        return None
    return create_birthday(
        db,
        group,
        BirthdayValues(
            name=entry.name, day=entry.day, age=entry.age, member_kind=entry.member_kind
        ),
    )


def _member_kind(db: Session, person: RegisterPerson, day: date) -> str | None:
    """Finds the kind of membership of a person on a day.

    :param db: Database session.
    :param person: The person.
    :param day: The day.
    :return: ``active``, ``supporting`` or ``honorary`` for the first running member status in
        the order of the value list, ``None`` for a person who is no member that day.
    """
    names = db.scalars(
        select(RegisterValue.name)
        .join(RegisterStatusPeriod, RegisterStatusPeriod.value_id == RegisterValue.id)
        .where(RegisterStatusPeriod.person_id == person.id, running_on(RegisterStatusPeriod, day))
        .order_by(RegisterValue.position)
    )
    kinds = []
    for name in names:
        if name.casefold() in LEFT_STATUSES:
            return None
        kind = STATUS_KINDS.get(name.casefold())
        if kind is not None:
            kinds.append(kind)
    return kinds[0] if kinds else None
