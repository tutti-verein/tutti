# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the people of the card index (#711): list, master sheet, create, change, delete.

Covers ``/api/v1/g/{slug}/register/people`` and the service ``people.py``: the filters hold on a
day, the list needs the same number of queries for 50 and 500 people, a reader never sees the
memo, a possible duplicate and a taken member number answer 409, deleting asks the other
modules, the history keeps no sensitive values, and the rights and the 404 for another club.
All people are invented.
"""

import uuid
from dataclasses import dataclass
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_user
from tests.helpers import without_ids
from tests.register_link_helpers import lend_to
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    Group,
    Membership,
    ObjectEvent,
    RegisterAreaPeriod,
    RegisterContact,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import people

PEOPLE = "/api/v1/g/beispiel/register/people"


@dataclass
class Env:
    """The test world: client, token header, the group, a foreign group and the member."""

    client: TestClient
    headers: dict[str, str]
    group: Group
    foreign: Group
    membership: Membership
    db: Session

    def give(self, key: str | None) -> None:
        """Gives the member of the token one standard role, or none.

        :param key: Key of the standard role, ``None`` for none.
        """
        roles = [standard_role(self.db, self.group.id, key)] if key else []
        self.membership.roles = roles
        self.db.commit()

    def value(self, kind: ValueKind, name: str) -> RegisterValue:
        """Reads a value of the account by kind and name.

        :param kind: The list.
        :param name: Its name.
        :return: The value.
        """
        return self.db.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == self.group.account_id,
                RegisterValue.kind == kind,
                RegisterValue.name == name,
            )
        ).one()

    def person(self, number: str, first: str, last: str, **fields) -> RegisterPerson:  # noqa: ANN003
        """Stores a person of the club of the group.

        :param number: Member number.
        :param first: First name.
        :param last: Last name.
        :param fields: More columns.
        :return: The person.
        """
        person = RegisterPerson(
            account_id=self.group.account_id,
            member_number=number,
            first_name=first,
            last_name=last,
            **fields,
        )
        self.db.add(person)
        self.db.commit()
        return person


@pytest.fixture
def env(app: FastAPI, client: TestClient, settings: Settings, db_session: Session) -> Env:
    """Builds the group ``beispiel`` with the module on, a keeper member and a foreign club.

    :param app: The app, to connect the fake identity provider.
    :param client: Test client.
    :param settings: Settings of the test.
    :param db_session: Database session of the test.
    :return: The world.
    """
    group = make_group(db_session, "beispiel")
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    for each in (group, foreign):
        switch_modules(db_session, each, {"mitglieder"})
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER)
    world = Env(client, bearer(idp.token()), group, foreign, membership, db_session)
    world.give("mitglieder")
    return world


def ids(page: dict) -> list[str]:
    """Reads the member numbers of a page of the list.

    :param page: Answer of the list.
    :return: The numbers in order.
    """
    return [row["member_number"] for row in page["items"]]


def test_filter_by_area_holds_on_the_day(env: Env) -> None:
    """The area filter shows only who was in the area on the given day."""
    area = env.value(ValueKind.AREA, "Förderverein")
    anna = env.person("1", "Anna", "Beispiel")
    bernd = env.person("2", "Bernd", "Muster")
    env.person("3", "Clara", "Probe")
    env.db.add_all(
        [
            RegisterAreaPeriod(
                person_id=anna.id,
                value_id=area.id,
                valid_from=date(2020, 1, 1),
                valid_to=date(2022, 12, 31),
            ),
            RegisterAreaPeriod(person_id=bernd.id, value_id=area.id, valid_from=date(2023, 1, 1)),
        ]
    )
    env.db.commit()

    def listed(day: str) -> list[str]:
        response = env.client.get(
            PEOPLE, params={"area_id": str(area.id), "on": day}, headers=env.headers
        )
        assert response.status_code == 200
        return ids(response.json())

    assert listed("2021-06-01") == ["1"]
    assert listed("2024-06-01") == ["2"]
    assert listed("2019-01-01") == []


def test_row_shows_main_status_areas_and_age(env: Env) -> None:
    """A row carries the main status (first in list order), the running areas and the age."""
    person = env.person("1", "Anna", "Beispiel", birth_date=date(1990, 6, 15), city="Beispielstadt")
    passive = env.value(ValueKind.STATUS, "Passiv/Fördernd")
    active = env.value(ValueKind.STATUS, "Aktiv")
    area = env.value(ValueKind.AREA, "Förderverein")
    env.db.add_all(
        [
            RegisterStatusPeriod(
                person_id=person.id, value_id=passive.id, valid_from=date(2000, 1, 1)
            ),
            RegisterStatusPeriod(
                person_id=person.id, value_id=active.id, valid_from=date(2001, 1, 1)
            ),
            RegisterAreaPeriod(person_id=person.id, value_id=area.id, valid_from=date(2001, 1, 1)),
        ]
    )
    env.db.commit()
    row = env.client.get(PEOPLE, params={"on": "2024-06-14"}, headers=env.headers).json()["items"][
        0
    ]
    assert row["main_status"]["name"] == "Aktiv"
    assert [a["name"] for a in row["areas"]] == ["Förderverein"]
    assert row["age"] == 33
    assert row["name"] == "Anna Beispiel"
    older = env.client.get(PEOPLE, params={"on": "2024-06-15"}, headers=env.headers).json()
    assert older["items"][0]["age"] == 34


def test_search_sort_and_paging(env: Env) -> None:
    """Search words must all match name, number, city or a contact; sort and paging work."""
    anna = env.person("2", "Anna", "Zeller", city="Musterhausen", birth_date=date(2000, 1, 1))
    env.person("10", "Bernd", "Adler", city="Beispielstadt", birth_date=date(1960, 1, 1))
    env.person("1", "Clara", "Meier", birth_date=date(2010, 5, 5))
    env.db.add(RegisterContact(person_id=anna.id, kind="mobile", value="0151 123456"))
    env.db.commit()

    def get(**params):  # noqa: ANN003, ANN202
        return env.client.get(PEOPLE, params=params, headers=env.headers).json()

    assert ids(get()) == ["1", "2", "10"]
    assert ids(get(sort="-number")) == ["10", "2", "1"]
    assert ids(get(sort="name")) == ["10", "1", "2"]
    assert ids(get(sort="city")) == ["10", "2", "1"]
    assert ids(get(sort="age")) == ["1", "2", "10"]
    assert ids(get(q="anna zel")) == ["2"]
    assert ids(get(q="muster")) == ["2"]
    assert ids(get(q="123456")) == ["2"]
    assert ids(get(q="100%")) == []
    page = get(per_page=10)
    assert page["total"] == 3
    assert env.client.get(PEOPLE, params={"sort": "x"}, headers=env.headers).status_code == 422
    assert get(per_page=2, page=2)["items"][0]["member_number"] == "10"
    for size in (0, 201):
        refused = env.client.get(PEOPLE, params={"per_page": size}, headers=env.headers)
        assert refused.status_code == 422


def count_queries(db: Session, run) -> int:  # noqa: ANN001
    """Counts the statements ``run`` sends to the database.

    :param db: Database session.
    :param run: Function to call.
    :return: Number of statements.
    """
    seen: list[str] = []
    engine = db.get_bind()

    def before(conn, cursor, statement, *args):  # noqa: ANN001, ANN002, ANN202
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", before)
    return len(seen)


def test_list_needs_the_same_queries_for_50_and_500_people(env: Env) -> None:
    """The number of queries does not grow with the number of people."""
    status = env.value(ValueKind.STATUS, "Aktiv")
    area = env.value(ValueKind.AREA, "Förderverein")
    account = env.group.account_id

    def grow(start: int, stop: int) -> None:
        batch = [
            RegisterPerson(
                id=uuid.uuid4(),
                account_id=account,
                member_number=str(n),
                first_name=f"Vorname{n}",
                last_name=f"Name{n}",
            )
            for n in range(start, stop)
        ]
        env.db.add_all(batch)
        env.db.flush()
        for person in batch:
            env.db.add(
                RegisterStatusPeriod(
                    person_id=person.id, value_id=status.id, valid_from=date(2020, 1, 1)
                )
            )
            env.db.add(
                RegisterAreaPeriod(
                    person_id=person.id, value_id=area.id, valid_from=date(2020, 1, 1)
                )
            )
        env.db.commit()
        env.db.expire_all()

    flt = people.PeopleFilter(per_page=100, sort="status", query="vorname")
    grow(0, 50)
    small = count_queries(env.db, lambda: people.list_people(env.db, account, flt))
    grow(50, 500)
    env.db.expire_all()
    big = count_queries(env.db, lambda: people.list_people(env.db, account, flt))
    assert small == big
    assert len(people.list_people(env.db, account, flt).rows) == 100


def test_reader_never_sees_the_memo(env: Env) -> None:
    """The memo is ``null`` without ``mitglieder.bearbeiten``, for the editor it is there."""
    person = env.person("1", "Anna", "Beispiel", memo="Nur für den Vorstand")
    url = f"{PEOPLE}/{person.id}"
    assert env.client.get(url, headers=env.headers).json()["memo"] == "Nur für den Vorstand"
    env.give(COMMITTEE_KEY)
    response = env.client.get(url, headers=env.headers)
    assert response.status_code == 200
    assert response.json()["memo"] is None
    assert "Vorstand" not in response.text
    assert "memo" not in env.client.get(PEOPLE, headers=env.headers).text


def test_the_first_status_follows_the_rules_of_a_period(env: Env) -> None:
    """A helper does not collect time for the honours, and the history has the status (#1069)."""
    body = {
        "last_name": "Hilft",
        "initial_status_id": str(env.value(ValueKind.STATUS, "Aushilfe").id),
    }
    created = env.client.post(PEOPLE, json=body, headers=env.headers)
    assert created.status_code == 201
    assert created.json()["statuses"][0]["counts_for_honours"] is False
    history = env.client.get(f"{PEOPLE}/{created.json()['id']}/events", headers=env.headers)
    assert "Aushilfe" in history.text


def test_create_with_defaults_status_and_contacts(env: Env) -> None:
    """A new person gets the next number, an optional first status and its contacts in order."""
    active = env.value(ValueKind.STATUS, "Aktiv")
    body = {
        "first_name": " Anna ",
        "last_name": "Beispiel",
        "initial_status_id": str(active.id),
        "initial_status_from": "2024-01-01",
        "contacts": [
            {"kind": "email", "value": "anna@beispiel.example", "sharing": "verein"},
            {"kind": "phone", "value": "01234 5678", "scope": "business"},
        ],
    }
    created = env.client.post(PEOPLE, json=body, headers=env.headers)
    assert created.status_code == 201
    sheet = created.json()
    assert sheet["member_number"] == "1"
    assert sheet["first_name"] == "Anna"
    assert [c["kind"] for c in sheet["contacts"]] == ["email", "phone"]
    assert sheet["contacts"][0]["sharing"] == "verein"
    assert sheet["contacts"][1]["scope"] == "business"
    assert sheet["statuses"][0]["name"] == "Aktiv"
    assert sheet["main_status"]["name"] == "Aktiv"
    second = env.client.post(PEOPLE, json={"last_name": "Muster"}, headers=env.headers).json()
    assert second["member_number"] == "2"
    assert second["statuses"] == []
    assert env.client.post(PEOPLE, json={}, headers=env.headers).status_code == 422
    bad = {"last_name": "X", "contacts": [{"kind": "email", "value": "kein-mail"}]}
    assert env.client.post(PEOPLE, json=bad, headers=env.headers).status_code == 422
    future = {"last_name": "X", "birth_date": "2999-01-01"}
    assert env.client.post(PEOPLE, json=future, headers=env.headers).status_code == 422
    foreign = env.value(ValueKind.STATUS, "Aktiv")
    env.db.add(
        RegisterValue(account_id=env.foreign.account_id, kind=ValueKind.STATUS, name="Fremd")
    )
    env.db.commit()
    other = env.db.scalars(
        select(RegisterValue).where(RegisterValue.account_id == env.foreign.account_id)
    ).first()
    assert foreign is not None
    clash = {"last_name": "X", "initial_status_id": str(other.id)}
    assert env.client.post(PEOPLE, json=clash, headers=env.headers).status_code == 404


def test_member_number_is_unique_per_club(env: Env) -> None:
    """A taken number answers 409, also when changing; another club may use the same number."""
    env.person("7", "Anna", "Beispiel")
    taken = env.client.post(
        PEOPLE, json={"last_name": "Muster", "member_number": "7"}, headers=env.headers
    )
    assert taken.status_code == 409
    other = env.client.post(
        PEOPLE, json={"last_name": "Muster", "member_number": "A8"}, headers=env.headers
    )
    assert other.status_code == 201
    patch = env.client.patch(
        f"{PEOPLE}/{other.json()['id']}", json={"member_number": "7"}, headers=env.headers
    )
    assert patch.status_code == 409
    same = env.client.patch(
        f"{PEOPLE}/{other.json()['id']}", json={"member_number": "A8"}, headers=env.headers
    )
    assert same.status_code == 200
    env.db.add(
        RegisterPerson(account_id=env.foreign.account_id, member_number="7", last_name="Fremd")
    )
    env.db.commit()


def test_duplicate_is_reported_until_confirmed(env: Env) -> None:
    """Same name (any case) and birth date answers 409 with the hits; confirming creates it."""
    original = env.person("1", "Anna", "Beispiel", birth_date=date(1990, 1, 1))
    body = {"first_name": "ANNA", "last_name": "beispiel", "birth_date": "1990-01-01"}
    refused = env.client.post(PEOPLE, json=body, headers=env.headers)
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["duplicates"][0]["id"] == str(original.id)
    assert detail["duplicates"][0]["member_number"] == "1"
    other_day = {**body, "birth_date": "1991-01-01"}
    assert env.client.post(PEOPLE, json=other_day, headers=env.headers).status_code == 201
    confirmed = {**body, "confirm_duplicate": True}
    assert env.client.post(PEOPLE, json=confirmed, headers=env.headers).status_code == 201


def test_patch_changes_fields_and_replaces_contacts(env: Env) -> None:
    """Fields left out stay, null empties, contacts are replaced as a whole."""
    created = env.client.post(
        PEOPLE,
        json={
            "first_name": "Anna",
            "last_name": "Beispiel",
            "city": "Musterhausen",
            "contacts": [{"kind": "phone", "value": "111"}],
        },
        headers=env.headers,
    ).json()
    url = f"{PEOPLE}/{created['id']}"
    patched = env.client.patch(
        url,
        json={
            "city": None,
            "last_name": "Muster",
            "memo": "geheim",
            "contacts": [{"kind": "mobile", "value": "222"}, {"kind": "fax", "value": "333"}],
        },
        headers=env.headers,
    )
    assert patched.status_code == 200
    sheet = patched.json()
    assert (sheet["city"], sheet["last_name"], sheet["first_name"]) == (None, "Muster", "Anna")
    assert [c["value"] for c in sheet["contacts"]] == ["222", "333"]
    assert (
        env.client.patch(url, json={"member_number": None}, headers=env.headers).status_code == 422
    )
    blank = {"first_name": "", "last_name": ""}
    assert env.client.patch(url, json=blank, headers=env.headers).status_code == 422
    nothing = env.client.patch(url, json={"contacts": None}, headers=env.headers)
    assert nothing.status_code == 422
    cleared = env.client.patch(url, json={"contacts": []}, headers=env.headers).json()
    assert cleared["contacts"] == []


def test_history_names_fields_but_never_sensitive_values(env: Env) -> None:
    """Events record the change; birth date, memo and contacts show only that they changed."""
    created = env.client.post(
        PEOPLE,
        json={"first_name": "Anna", "last_name": "Beispiel", "birth_date": "1990-01-01"},
        headers=env.headers,
    ).json()
    url = f"{PEOPLE}/{created['id']}"
    env.client.patch(
        url,
        json={
            "city": "Musterhausen",
            "birth_date": "1991-02-03",
            "memo": "Streng vertraulich",
            "contacts": [{"kind": "phone", "value": "0999 8887"}],
        },
        headers=env.headers,
    )
    stored = env.db.scalars(
        select(ObjectEvent.data).where(
            ObjectEvent.object_id == uuid.UUID(created["id"]), ObjectEvent.event == "updated"
        )
    ).one()
    assert stored["city"] == ["", "Musterhausen"]
    env.client.delete(url, headers=env.headers)
    env.db.expire_all()
    events = list(
        env.db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == uuid.UUID(created["id"]))
            .order_by(ObjectEvent.seq)
        )
    )
    assert [e.event for e in events] == ["created", "updated", "deleted"]
    assert events[1].data["city"] == [None, None], "deleting clears the values (#1067)"
    assert set(events[1].data) == {"city", "birth_date", "memo", "contacts"}
    dump = without_ids(" ".join(str(e.data) for e in events))
    for secret in ("1990", "1991", "Streng", "0999", "Beispiel", "Anna"):
        assert secret not in dump
    assert all(e.group_id == env.group.id for e in events)


def test_delete_removes_dependents_and_asks_the_other_modules(env: Env) -> None:
    """Deleting takes contacts and periods along; an open loan refuses it with a 409."""
    person = env.person("1", "Anna", "Beispiel")
    status = env.value(ValueKind.STATUS, "Aktiv")
    env.db.add_all(
        [
            RegisterContact(person_id=person.id, kind="phone", value="1"),
            RegisterStatusPeriod(
                person_id=person.id, value_id=status.id, valid_from=date(2020, 1, 1)
            ),
        ]
    )
    env.db.commit()
    url = f"{PEOPLE}/{person.id}"
    loan = lend_to(env.db, env.group, person)
    blocked = env.client.delete(url, headers=env.headers)
    assert blocked.status_code == 409
    assert "Ausleihe" in blocked.json()["detail"]["message"]
    assert "Ausgetreten" in blocked.json()["detail"]["message"]
    loan.returned_on = date(2026, 1, 1)
    env.db.commit()
    assert env.client.delete(url, headers=env.headers).status_code == 204
    assert env.client.get(url, headers=env.headers).status_code == 404
    env.db.expire_all()
    assert env.db.scalars(select(RegisterContact)).all() == []
    assert env.db.scalars(select(RegisterStatusPeriod)).all() == []


def test_rights_module_switch_and_other_club(env: Env) -> None:
    """Reading needs lesen, changing bearbeiten; off module and foreign people answer 404."""
    person = env.person("1", "Anna", "Beispiel")
    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", last_name="Fremd"
    )
    env.db.add(foreign)
    env.db.commit()
    url = f"{PEOPLE}/{person.id}"
    for path in (f"{PEOPLE}/{foreign.id}",):
        assert env.client.get(path, headers=env.headers).status_code == 404
        assert env.client.patch(path, json={"city": "X"}, headers=env.headers).status_code == 404
        assert env.client.delete(path, headers=env.headers).status_code == 404
    assert [
        r["member_number"] for r in env.client.get(PEOPLE, headers=env.headers).json()["items"]
    ] == ["1"]

    env.give(None)
    assert env.client.get(PEOPLE, headers=env.headers).status_code == 403
    env.give(COMMITTEE_KEY)
    assert env.client.get(url, headers=env.headers).status_code == 200
    assert env.client.post(PEOPLE, json={"last_name": "X"}, headers=env.headers).status_code == 403
    assert env.client.patch(url, json={"city": "X"}, headers=env.headers).status_code == 403
    assert env.client.delete(url, headers=env.headers).status_code == 403

    env.give("mitglieder")
    env.group.enabled_modules = []
    env.db.commit()
    assert env.client.get(PEOPLE, headers=env.headers).status_code == 404
    assert env.client.post(PEOPLE, json={"last_name": "X"}, headers=env.headers).status_code == 404
