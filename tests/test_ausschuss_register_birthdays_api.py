# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the API for round birthdays from the member records (#960, web part of #721).

Listing and taking over need the committee right and ``mitglieder.lesen``; a birthday can be taken
over once, an unknown day answers 404 and the year of birth never appears. All people are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_ausschuss_meetings_api import BASE, _limited, idp  # noqa: F401
from tests.test_register_birthdays import member, turn_day
from tutti.models import CommitteeBirthday, Group
from tutti.modules import switch_modules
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


def test_register_birthdays_are_listed_and_taken_over_once(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The list offers the round birthday without the year of birth; taking it over works once."""
    headers = _limited(
        db_session,
        group,
        idp,
        "sub-both",
        "ausschuss.lesen",
        "ausschuss.schreiben",
        "mitglieder.lesen",
    )[0]
    person = member(db_session, group, "Rund", 50)
    db_session.commit()
    day = turn_day()

    listed = client.get(f"{BASE}/birthdays/register", headers=headers)
    body = {"person_id": str(person.id), "day": day.isoformat()}
    taken = client.post(f"{BASE}/birthdays/from-register", headers=headers, json=body)
    again = client.post(f"{BASE}/birthdays/from-register", headers=headers, json=body)
    unknown = client.post(
        f"{BASE}/birthdays/from-register",
        headers=headers,
        json={**body, "day": (day + timedelta(days=1)).isoformat()},
    )
    after = client.get(f"{BASE}/birthdays/register", headers=headers)

    assert listed.status_code == 200, listed.text
    (offered,) = listed.json()
    assert offered["name"] == "Erika Rund" and offered["age"] == 50 and offered["taken"] is False
    assert "birth" not in str(offered)
    assert taken.status_code == 201, taken.text
    assert taken.json()["name"] == "Erika Rund" and taken.json()["day"] == day.isoformat()
    assert again.status_code == 409
    assert unknown.status_code == 404
    assert after.json()[0]["taken"] is True
    stored = db_session.scalars(select(CommitteeBirthday)).all()
    assert [(entry.name, entry.day, entry.age) for entry in stored] == [("Erika Rund", day, 50)]


def test_register_birthdays_need_both_rights(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Without ``mitglieder.lesen`` or without the committee right both routes answer 403."""
    without_register = _limited(
        db_session, group, idp, "sub-committee", "ausschuss.lesen", "ausschuss.schreiben"
    )[0]
    without_committee = _limited(
        db_session, group, idp, "sub-register", "ausschuss.lesen", "mitglieder.lesen"
    )[0]
    person = member(db_session, group, "Rund", 50)
    db_session.commit()
    body = {"person_id": str(person.id), "day": turn_day().isoformat()}

    for headers in (without_register, without_committee):
        assert client.get(f"{BASE}/birthdays/register", headers=headers).status_code == 403
        post = client.post(f"{BASE}/birthdays/from-register", headers=headers, json=body)
        assert post.status_code == 403
    assert db_session.scalars(select(CommitteeBirthday)).all() == []


def test_the_stretch_of_register_birthdays_has_limits(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """``starts_on``/``ends_on`` narrow the list, three years at most, no year breaks it."""
    rights = ("ausschuss.lesen", "ausschuss.schreiben", "mitglieder.lesen")
    headers = _limited(db_session, group, idp, "sub-both", *rights)[0]
    person = member(db_session, group, "Rund", 50)
    db_session.commit()
    day = turn_day()

    def listed(first: date, last: date | None = None) -> list[str]:
        """Reads the days the list offers in a stretch."""
        params = {"starts_on": first.isoformat()} | ({"ends_on": last.isoformat()} if last else {})
        answer = client.get(f"{BASE}/birthdays/register", headers=headers, params=params)
        assert answer.status_code == 200, answer.text
        return [row["day"] for row in answer.json()]

    assert listed(day, day) == [day.isoformat()]
    assert listed(day + timedelta(days=1), day + timedelta(days=30)) == []
    assert listed(day, day - timedelta(days=1)) == []
    # The next round birthday is ten years on, beyond the three years
    assert listed(day, day + timedelta(days=11 * 366)) == [day.isoformat()]
    assert listed(date(9999, 6, 1)) == []
    assert listed(date(9999, 1, 1), date(9999, 12, 31)) == []
    late = client.post(
        f"{BASE}/birthdays/from-register",
        headers=headers,
        json={"person_id": str(person.id), "day": "9999-01-01"},
    )
    assert late.status_code == 404


def test_register_birthdays_without_the_module_and_with_a_name_too_long(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """A name the committee refuses is a 422; with the member records off nothing is offered."""
    rights = ("ausschuss.lesen", "ausschuss.schreiben", "mitglieder.lesen")
    headers = _limited(db_session, group, idp, "sub-both", *rights)[0]
    person = member(db_session, group, "Rund", 50)
    person.first_name, person.last_name = "E" * 120, "R" * 120
    db_session.commit()
    body = {"person_id": str(person.id), "day": turn_day().isoformat()}

    refused = client.post(f"{BASE}/birthdays/from-register", headers=headers, json=body)
    assert refused.status_code == 422
    assert db_session.scalars(select(CommitteeBirthday)).all() == []

    switch_modules(db_session, group, {"ausschuss"})
    db_session.commit()
    off = client.get(f"{BASE}/birthdays/register", headers=headers)
    assert (off.status_code, off.json()) == (200, [])
    gone = client.post(f"{BASE}/birthdays/from-register", headers=headers, json=body)
    assert gone.status_code == 404
