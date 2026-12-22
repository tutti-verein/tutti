# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the member records model and services (#709): state on a day, numbers, defaults."""

import uuid
from datetime import date

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tutti.groups.accounts import create_account, default_account
from tutti.models import (
    Account,
    Instrument,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.register import (
    current_areas,
    current_functions,
    current_instruments,
    current_statuses,
    ensure_default_values,
    main_status,
    next_member_number,
    overlapping_status_periods,
    validate_period,
)

DAY = date(2026, 6, 15)


def make_account(db: Session, name: str) -> Account:
    """Creates a club with a fresh owner.

    :param db: Database session.
    :param name: Name of the club.
    :return: The account.
    """
    return create_account(db, name, [make_user(db, f"Besitzer {name}")])


def make_value(
    db: Session, account: Account, kind: ValueKind, name: str, position: int = 0
) -> RegisterValue:
    """Creates a value of a list.

    :param db: Database session.
    :param account: The club.
    :param kind: The list.
    :param name: Name of the value.
    :param position: Position in the list.
    :return: The value.
    """
    value = RegisterValue(account_id=account.id, kind=kind, name=name, position=position)
    db.add(value)
    db.flush()
    return value


def make_person(
    db: Session, account: Account, number: str = "1", **fields: object
) -> RegisterPerson:
    """Creates a person of the card index.

    :param db: Database session.
    :param account: The club.
    :param number: Member number.
    :param fields: Further columns.
    :return: The person.
    """
    person = RegisterPerson(
        account_id=account.id, member_number=number, last_name="Muster", **fields
    )
    db.add(person)
    db.flush()
    return person


def status_period(
    db: Session, person: RegisterPerson, value: RegisterValue, start: date, end: date | None
) -> RegisterStatusPeriod:
    """Creates a status period.

    :param db: Database session.
    :param person: The person.
    :param value: The status.
    :param start: Start day.
    :param end: End day or ``None``.
    :return: The period.
    """
    period = RegisterStatusPeriod(
        person_id=person.id, value_id=value.id, valid_from=start, valid_to=end
    )
    db.add(period)
    db.flush()
    return period


def test_state_on_a_day_covers_running_ended_and_future_periods(db_session: Session) -> None:
    """A period counts from its first to its last day, an open end keeps running."""
    account = default_account(db_session)
    person = make_person(db_session, account)
    running = make_value(db_session, account, ValueKind.STATUS, "Aktiv")
    ended = make_value(db_session, account, ValueKind.STATUS, "Passiv", 1)
    future = make_value(db_session, account, ValueKind.STATUS, "Ehrenmitglied", 2)
    status_period(db_session, person, running, date(2020, 1, 1), None)
    status_period(db_session, person, ended, date(2010, 1, 1), date(2020, 12, 31))
    status_period(db_session, person, future, date(2027, 1, 1), None)

    names = {
        db_session.get(RegisterValue, p.value_id).name
        for p in current_statuses(db_session, person, DAY)
    }
    assert names == {"Aktiv"}
    # First and last day are inside, the day after the end and the day before the start are not
    on_last = current_statuses(db_session, person, date(2020, 12, 31))
    assert {db_session.get(RegisterValue, p.value_id).name for p in on_last} == {"Aktiv", "Passiv"}
    assert len(current_statuses(db_session, person, date(2021, 1, 1))) == 1
    assert len(current_statuses(db_session, person, date(2027, 1, 1))) == 2


def test_state_defaults_to_today(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a day the state is that of ``clock.today()``."""
    monkeypatch.setattr("tutti.modules.mitglieder.register.today", lambda: date(2015, 5, 5))
    account = default_account(db_session)
    person = make_person(db_session, account)
    value = make_value(db_session, account, ValueKind.STATUS, "Aktiv")
    status_period(db_session, person, value, date(2015, 1, 1), date(2015, 12, 31))
    assert len(current_statuses(db_session, person)) == 1


def test_areas_functions_and_instruments_on_a_day(db_session: Session) -> None:
    """Areas, functions and instruments follow the same rule; instruments sort by rank."""
    account = default_account(db_session)
    person = make_person(db_session, account)
    area = make_value(db_session, account, ValueKind.AREA, "Trompeten")
    function = make_value(db_session, account, ValueKind.FUNCTION, "Kassier(in)")
    db_session.add_all(
        [
            RegisterAreaPeriod(person_id=person.id, value_id=area.id, valid_from=date(2020, 1, 1)),
            RegisterFunctionPeriod(
                person_id=person.id,
                value_id=function.id,
                valid_from=date(2020, 1, 1),
                valid_to=date(2021, 1, 1),
            ),
        ]
    )
    horn = Instrument(name=f"Horn {uuid.uuid4()}", sort_order=999)
    tuba = Instrument(name=f"Tuba {uuid.uuid4()}", sort_order=999)
    db_session.add_all([horn, tuba])
    db_session.flush()
    db_session.add_all(
        [
            RegisterInstrument(person_id=person.id, instrument_id=tuba.id, rank=2),
            RegisterInstrument(person_id=person.id, instrument_id=horn.id, rank=1),
            RegisterInstrument(
                person_id=person.id,
                instrument_id=tuba.id,
                rank=3,
                valid_from=date(2030, 1, 1),
            ),
        ]
    )
    db_session.flush()

    assert len(current_areas(db_session, person, DAY)) == 1
    assert current_functions(db_session, person, DAY) == []
    assert len(current_functions(db_session, person, date(2020, 6, 1))) == 1
    ranks = [row.rank for row in current_instruments(db_session, person, DAY)]
    assert ranks == [1, 2]


def test_main_status_follows_the_order_of_the_value_list(db_session: Session) -> None:
    """Of several running statuses the one first in the list is the main status."""
    account = default_account(db_session)
    person = make_person(db_session, account)
    second = make_value(db_session, account, ValueKind.STATUS, "Ehrenmitglied", 5)
    first = make_value(db_session, account, ValueKind.STATUS, "Aktiv", 1)
    assert main_status(db_session, person, DAY) is None
    # Started earlier, but later in the list
    status_period(db_session, person, second, date(2000, 1, 1), None)
    status_period(db_session, person, first, date(2024, 1, 1), None)
    main = main_status(db_session, person, DAY)
    assert main is not None
    assert main.value_id == first.id


def test_validate_period_refuses_an_end_before_the_start() -> None:
    """The end may equal the start, an open end and a missing start are fine."""
    validate_period(date(2020, 1, 1), date(2020, 1, 1))
    validate_period(date(2020, 1, 1), None)
    validate_period(None, date(2020, 1, 1))
    with pytest.raises(ValueError, match="Enddatum"):
        validate_period(date(2020, 1, 2), date(2020, 1, 1))


def test_database_refuses_an_end_before_the_start(db_session: Session) -> None:
    """The CHECK constraint backs up the service."""
    account = default_account(db_session)
    person = make_person(db_session, account)
    value = make_value(db_session, account, ValueKind.STATUS, "Aktiv")
    with pytest.raises(IntegrityError):
        status_period(db_session, person, value, date(2020, 1, 2), date(2020, 1, 1))


def test_overlapping_periods_of_the_same_status_are_found(db_session: Session) -> None:
    """Touching or overlapping periods of the same status are reported, other statuses not."""
    account = default_account(db_session)
    person = make_person(db_session, account)
    active = make_value(db_session, account, ValueKind.STATUS, "Aktiv")
    passive = make_value(db_session, account, ValueKind.STATUS, "Passiv", 1)
    existing = status_period(db_session, person, active, date(2020, 1, 1), date(2020, 12, 31))
    status_period(db_session, person, passive, date(2020, 1, 1), None)

    def found(start: date, end: date | None, exclude: uuid.UUID | None = None) -> int:
        return len(overlapping_status_periods(db_session, person, active.id, start, end, exclude))

    assert found(date(2020, 6, 1), date(2021, 6, 1)) == 1
    assert found(date(2020, 12, 31), None) == 1
    assert found(date(2019, 1, 1), date(2020, 1, 1)) == 1
    assert found(date(2021, 1, 1), None) == 0
    assert found(date(2019, 1, 1), date(2019, 12, 31)) == 0
    assert found(date(2020, 6, 1), None, exclude=existing.id) == 0


def test_next_member_number(db_session: Session) -> None:
    """Empty gives 1, otherwise the largest purely numeric number plus one."""
    account = default_account(db_session)
    other = make_account(db_session, "Anderer Verein")
    assert next_member_number(db_session, account.id) == "1"
    make_person(db_session, account, "7")
    make_person(db_session, account, "A12")
    make_person(db_session, other, "40")
    assert next_member_number(db_session, account.id) == "8"
    assert next_member_number(db_session, other.id) == "41"


def test_default_values_are_created_once(db_session: Session) -> None:
    """Defaults fill empty lists in order, one area per group, and a second call changes nothing."""
    account = default_account(db_session)
    group_b = make_group(db_session, "register-b", "Beta", account)
    group_a = make_group(db_session, "register-a", "Alpha", account)
    foreign = make_account(db_session, "Fremd")
    make_group(db_session, "register-fremd", "Fremdgruppe", foreign)

    ensure_default_values(db_session, account)
    ensure_default_values(db_session, account)

    def names(kind: ValueKind) -> list[str]:
        return list(
            db_session.scalars(
                select(RegisterValue.name)
                .where(RegisterValue.account_id == account.id, RegisterValue.kind == kind)
                .order_by(RegisterValue.position)
            )
        )

    assert names(ValueKind.STATUS)[:3] == ["Aktiv", "Passiv/Fördernd", "Ehrenmitglied"]
    assert len(names(ValueKind.STATUS)) == 8
    areas = names(ValueKind.AREA)
    assert areas[-2:] == ["Förderverein", "Pausiert"]
    assert "Alpha" in areas and "Beta" in areas and "Fremdgruppe" not in areas
    linked = {
        row.group_id
        for row in db_session.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.AREA
            )
        )
        if row.group_id
    }
    assert {group_a.id, group_b.id} <= linked
    assert names(ValueKind.FUNCTION)[0] == "1. Vorsitzende(r)"
    assert len(names(ValueKind.FUNCTION)) == 9
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(RegisterValue)
            .where(RegisterValue.account_id == foreign.id)
        )
        == 0
    )


def test_default_values_leave_a_filled_list_alone(db_session: Session) -> None:
    """A list that already has entries is not topped up."""
    account = default_account(db_session)
    make_value(db_session, account, ValueKind.STATUS, "Mein Status")
    ensure_default_values(db_session, account)
    statuses = db_session.scalars(
        select(RegisterValue.name).where(
            RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.STATUS
        )
    ).all()
    assert list(statuses) == ["Mein Status"]


def test_member_number_and_user_are_unique_per_account(db_session: Session) -> None:
    """The same number or login twice in one club is refused, in another club it is fine."""
    account = default_account(db_session)
    other = make_account(db_session, "Anderer Verein")
    user = make_user(db_session)
    make_person(db_session, account, "1", user_id=user.id)
    make_person(db_session, other, "1", user_id=user.id)
    # Several people without a login are fine
    make_person(db_session, account, "2")
    make_person(db_session, account, "3")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        make_person(db_session, account, "1")
    with pytest.raises(IntegrityError), db_session.begin_nested():
        make_person(db_session, account, "4", user_id=user.id)


def test_deleting_the_account_deletes_the_card_index(db_session: Session) -> None:
    """Values, people and their periods go with the account (see ``delete_account``)."""
    account = make_account(db_session, "Auflösung")
    person = make_person(db_session, account)
    value = make_value(db_session, account, ValueKind.STATUS, "Aktiv")
    status_period(db_session, person, value, date(2020, 1, 1), None)
    db_session.commit()
    account_id = account.id

    # As in ``delete_account``: the people go first, their periods point at the values
    db_session.execute(delete(RegisterPerson).where(RegisterPerson.account_id == account_id))
    db_session.execute(delete(Account).where(Account.id == account_id))
    db_session.flush()
    db_session.expire_all()

    for model in (RegisterPerson, RegisterValue):
        assert (
            db_session.scalar(
                select(func.count()).select_from(model).where(model.account_id == account_id)
            )
            == 0
        )
    assert db_session.scalar(select(func.count()).select_from(RegisterStatusPeriod)) == 0
