# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the round birthdays from the member records on the committee page (#721, part 4).

Only members who consented count, only round ages, the entry can be taken over once and the year
of birth never reaches the committee. All people are invented, no test calls ``today()`` at import.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CommitteeBirthday,
    ConsentKind,
    Group,
    RegisterConsent,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.ausschuss.register_birthdays import is_round, register_birthdays
from tutti.modules.mitglieder.register import ensure_default_values


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with committee and member records on, default statuses set.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    switch_modules(db_session, created, {"ausschuss", "mitglieder"})
    ensure_default_values(db_session, created.account)
    db_session.commit()
    return created


def turn_day() -> date:
    """Returns the day ten days from now, moved to 1 March if that is 29 February.

    29 February falls on 28 February in other years, so a person born on that day is only
    "in ten days" in leap years. Tests that need an unambiguous birthday avoid that day (#958).

    :return: The day on which the invented people have their birthday.
    """
    day = today() + timedelta(days=10)
    return day + timedelta(days=1) if (day.month, day.day) == (2, 29) else day


def member(
    db: Session, group: Group, last: str, age: int, *, consent: bool = True, status: str = "Aktiv"
) -> RegisterPerson:
    """Stores a person who turns ``age`` on ``turn_day()``, with status and consent.

    :param db: Database session.
    :param group: A group of the club.
    :param last: Last name.
    :param age: Age that is turned.
    :param consent: Whether the consent "Geburtstag" is given.
    :param status: Name of the running status.
    :return: The person.
    """
    day = turn_day()
    person = RegisterPerson(
        account_id=group.account_id,
        member_number=f"{last}-{age}",
        first_name="Erika",
        last_name=last,
        birth_date=date(day.year - age, day.month, day.day),
    )
    db.add(person)
    db.flush()
    value = db.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.name == status,
        )
    )
    db.add(
        RegisterStatusPeriod(person_id=person.id, value_id=value.id, valid_from=date(2000, 1, 1))
    )
    db.add(RegisterConsent(person_id=person.id, kind=ConsentKind.BIRTHDAY, granted=consent))
    db.flush()
    return person


def test_round_ages() -> None:
    """Every tenth birthday counts, from 70 every fifth."""
    assert [age for age in range(0, 101) if is_round(age)] == [
        10,
        20,
        30,
        40,
        50,
        60,
        70,
        75,
        80,
        85,
        90,
        95,
        100,
    ]


def test_only_consented_round_birthdays_of_members(db_session: Session, group: Group) -> None:
    """Consent, a round age and a member status are all needed; the module must be on."""
    kept = member(db_session, group, "Rund", 50)
    member(db_session, group, "Ohnezustimmung", 60, consent=False)
    member(db_session, group, "Unrund", 51)
    member(db_session, group, "Gast", 40, status="Extern")
    member(db_session, group, "Weg", 40, status="Ausgetreten")
    both = member(db_session, group, "Gegangen", 40)
    left = db_session.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id, RegisterValue.name == "Verstorben"
        )
    )
    db_session.add(
        RegisterStatusPeriod(
            person_id=both.id, value_id=left.id, valid_from=today() - timedelta(days=30)
        )
    )
    db_session.commit()
    first, last = today(), today() + timedelta(days=60)

    found = register_birthdays(db_session, group, first, last)

    assert [(entry.person_id, entry.age, entry.member_kind) for entry in found] == [
        (kept.id, 50, "active")
    ]
    switch_modules(db_session, group, {"ausschuss"})
    db_session.commit()
    assert register_birthdays(db_session, group, first, last) == []


def test_page_lists_and_takes_over_once(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The page offers the entry, taking it over stores no year of birth, and it shows as taken."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    person = member(db_session, group, "Rund", 50)
    db_session.commit()
    log_in(client, user, settings)
    day = turn_day()

    page = client.get("/g/beispiel/committee/birthdays")
    taken = client.post(
        "/g/beispiel/committee/birthdays/from-register",
        data={"person_id": str(person.id), "day": day.isoformat()},
    )
    again = client.post(
        "/g/beispiel/committee/birthdays/from-register",
        data={"person_id": str(person.id), "day": day.isoformat()},
    )
    stored = db_session.scalars(select(CommitteeBirthday)).all()
    unknown = client.post(
        "/g/beispiel/committee/birthdays/from-register",
        data={"person_id": str(person.id), "day": (day + timedelta(days=1)).isoformat()},
    )

    assert "Rund" in page.text and "Runde Geburtstage" in page.text
    assert taken.status_code in (200, 303) and again.status_code in (200, 303)
    assert [(entry.name, entry.day, entry.age) for entry in stored] == [("Erika Rund", day, 50)]
    assert unknown.status_code == 404
    assert "Schon angelegt" in client.get("/g/beispiel/committee/birthdays").text


def test_leap_day_and_year_change(db_session: Session, group: Group) -> None:
    """29 February falls on 28 February in other years, and a stretch over New Year works."""
    person = member(db_session, group, "Schalt", 40)
    person.birth_date = date(1968, 2, 29)
    born_late = member(db_session, group, "Silvester", 50)
    born_late.birth_date = date(1976, 12, 31)
    db_session.commit()

    in_leap = register_birthdays(db_session, group, date(2028, 1, 1), date(2028, 12, 31))
    in_normal = register_birthdays(db_session, group, date(2030, 1, 1), date(2030, 12, 31))
    over = register_birthdays(db_session, group, date(2026, 12, 20), date(2027, 1, 10))

    assert [(e.day, e.age) for e in in_leap if e.person_id == person.id] == [
        (date(2028, 2, 29), 60)
    ]
    assert [e for e in in_normal if e.person_id == person.id] == []  # 62 is not round
    assert [(e.day, e.age) for e in over if e.person_id == born_late.id] == [
        (date(2026, 12, 31), 50)
    ]


def test_no_birthdays_without_read_right_or_for_foreign_people(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Without ``mitglieder.lesen`` the section is missing and taking over answers 404."""
    user = make_user(db_session, "Otto Schreiber")
    add_member(db_session, group, user, Role.MEMBER)
    person = member(db_session, group, "Rund", 50)
    db_session.commit()
    log_in(client, user, settings)
    day = turn_day()

    page = client.get("/g/beispiel/committee/birthdays")
    taken = client.post(
        "/g/beispiel/committee/birthdays/from-register",
        data={"person_id": str(person.id), "day": day.isoformat()},
    )

    assert "Runde Geburtstage" not in page.text
    assert taken.status_code in (403, 404)
