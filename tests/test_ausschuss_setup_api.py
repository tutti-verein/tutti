# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the setup routes of the committee below /api/v1/g/{slug}/committee (#593).

Rubrics, templates and the line-up: reading with ``ausschuss.lesen``, writing with
``ausschuss.vorlagen`` (403), another group 404, module off 404, bad values 422.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
    make_user,
)
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import Group, GroupRole, Membership, Role, RolePermission
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.seats import SeatValues, create_seat

BASE = "/api/v1/g/beispiel/committee"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def give(db: Session, group: Group, membership: Membership, *keys: str) -> None:
    """Gives a member a role with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param membership: The member.
    :param keys: Permission keys.
    """
    role = GroupRole(group_id=group.id, name=f"Nur {'+'.join(keys)}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes the API user a member with the role Ausschuss (every right of the module).

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    return bearer(idp.token())


@pytest.fixture
def reader(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a second API user a member who may only read the committee.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-reader")
    give(db_session, group, membership, "ausschuss.lesen")
    return bearer(idp.token(sub="sub-reader", email="reader@example.org"))


def test_reader_reads_but_cannot_change_anything(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Every GET answers 200, every change 403."""
    rubric = make_rubric(db_session, group)

    for path in ("rubrics", "templates", "seats", f"rubrics/{rubric.id}"):
        assert client.get(f"{BASE}/{path}", headers=reader).status_code == 200
    changes = [
        ("post", "rubrics", {"name": "Neu"}),
        ("put", "rubrics/order", {"ids": []}),
        ("post", "rubrics/defaults", None),
        ("patch", f"rubrics/{rubric.id}", {"name": "Neu"}),
        ("delete", f"rubrics/{rubric.id}", None),
        ("post", "templates", {"name": "Neu"}),
        ("post", "seats", {"name": "Toni"}),
        ("put", "seats/order", {"ids": []}),
    ]
    for method, path, body in changes:
        response = client.request(method, f"{BASE}/{path}", headers=reader, json=body)
        assert response.status_code == 403, (method, path)


def test_member_without_read_gets_403_and_module_off_404(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """A plain member is refused, a group with the module off answers 404 for everybody."""
    membership = api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    assert client.get(f"{BASE}/rubrics", headers=headers).status_code == 403

    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{BASE}/rubrics", headers=headers).status_code == 404
    assert client.post(f"{BASE}/rubrics", headers=headers, json={"name": "X"}).status_code == 404


def test_outsider_gets_404(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Somebody outside the group learns nothing about it."""
    other = make_group(db_session, "nachbar")
    api_member(db_session, other, Role.EDITOR)

    response = client.get(f"{BASE}/rubrics", headers=bearer(idp.token()))

    assert response.status_code == 404


def test_rubric_life_cycle(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Create, rename, archive, list, sort and delete a rubric."""
    first = client.post(f"{BASE}/rubrics", headers=maintainer, json={"name": "Vorstand"})
    second = client.post(f"{BASE}/rubrics", headers=maintainer, json={"name": "Finanzen"})

    assert first.status_code == 201
    assert first.json()["name"] == "Vorstand"
    assert (first.json()["position"], second.json()["position"]) == (0, 1)
    assert (first.json()["meetings"], first.json()["templates"]) == (0, 0)

    one = f"{BASE}/rubrics/{first.json()['id']}"
    patched = client.patch(
        one, headers=maintainer, json={"name": "Vorstandschaft", "archived": True}
    )
    assert patched.status_code == 200
    assert (patched.json()["name"], patched.json()["archived"]) == ("Vorstandschaft", True)
    assert client.get(one, headers=maintainer).json()["archived"] is True
    active = client.get(f"{BASE}/rubrics?include_archived=false", headers=maintainer)
    assert [each["name"] for each in active.json()] == ["Finanzen"]

    ordered = client.put(
        f"{BASE}/rubrics/order", headers=maintainer, json={"ids": [second.json()["id"]]}
    )
    assert [each["name"] for each in ordered.json()] == ["Finanzen", "Vorstandschaft"]
    assert client.delete(one, headers=maintainer).status_code == 204
    assert client.get(one, headers=maintainer).status_code == 404


def test_rubric_errors(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Taken or empty name, unknown id and double ids answer 422 or 404."""
    rubric = make_rubric(db_session, group)
    other = make_rubric(db_session, make_group(db_session, "nachbar"), "Fremd")

    assert (
        client.post(f"{BASE}/rubrics", headers=maintainer, json={"name": "vorstand"}).status_code
        == 409
    )
    assert client.post(f"{BASE}/rubrics", headers=maintainer, json={"name": ""}).status_code == 422
    assert (
        client.patch(
            f"{BASE}/rubrics/{rubric.id}", headers=maintainer, json={"name": None}
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"{BASE}/rubrics/order", headers=maintainer, json={"ids": [str(rubric.id)] * 2}
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"{BASE}/rubrics/order", headers=maintainer, json={"ids": [str(other.id)]}
        ).status_code
        == 404
    )
    assert client.get(f"{BASE}/rubrics/{other.id}", headers=maintainer).status_code == 404


def test_used_rubric_cannot_be_deleted(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A rubric in a template answers 422 with the reason; the counts show the use."""
    rubric = make_rubric(db_session, group)
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    section.rubric_id = rubric.id
    db_session.commit()
    created = client.post(
        f"{BASE}/templates",
        headers=maintainer,
        json={"name": "Sitzung", "sections": [{"rubric_id": str(rubric.id)}]},
    )
    assert created.status_code == 201

    response = client.delete(f"{BASE}/rubrics/{rubric.id}", headers=maintainer)

    assert response.status_code == 409
    assert "archiviert" in response.json()["detail"]["message"]
    read = client.get(f"{BASE}/rubrics/{rubric.id}", headers=maintainer).json()
    assert (read["meetings"], read["templates"]) == (1, 1)


def test_default_rubrics_follow_the_language_header(
    client: TestClient, group: Group, maintainer: dict[str, str]
) -> None:
    """The button adds what is missing, in the language of the request, and is idempotent."""
    first = client.post(f"{BASE}/rubrics/defaults", headers={**maintainer, "Accept-Language": "en"})
    again = client.post(f"{BASE}/rubrics/defaults", headers=maintainer)

    assert first.status_code == 201
    assert [each["name"] for each in first.json()][:2] == ["Board", "Music"]
    assert len(first.json()) == 8
    assert again.json() == []


def test_template_life_cycle(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Create with rubrics, read, change the order, copy, mark as default, delete."""
    a, b = make_rubric(db_session, group, "A"), make_rubric(db_session, group, "B", 1)

    created = client.post(
        f"{BASE}/templates",
        headers=maintainer,
        json={
            "name": "Ausschusssitzung",
            "title": "Sitzung",
            "location": "Probelokal",
            "start_time": "19:30",
            "sections": [
                {"rubric_id": str(a.id), "blocks": ["appointments"], "preset": "* Offen"},
                {"rubric_id": str(b.id)},
            ],
        },
    )

    assert created.status_code == 201
    body = created.json()
    assert (body["start_time"], body["end_time"], body["is_default"]) == ("19:30", None, True)
    assert [(each["rubric_name"], each["blocks"]) for each in body["sections"]] == [
        ("A", ["appointments"]),
        ("B", []),
    ]
    assert body["sections"][0]["preset"] == "* Offen"

    one = f"{BASE}/templates/{body['id']}"
    changed = client.patch(
        one,
        headers=maintainer,
        json={"title": None, "sections": [{"rubric_id": str(b.id)}, {"rubric_id": str(a.id)}]},
    )
    assert changed.json()["title"] is None
    assert changed.json()["location"] == "Probelokal"
    assert [each["rubric_name"] for each in changed.json()["sections"]] == ["B", "A"]

    copy = client.post(f"{one}/copy", headers=maintainer, json={})
    assert copy.status_code == 201
    assert copy.json()["name"] == "Ausschusssitzung (Kopie)"
    assert copy.json()["is_default"] is False
    assert [each["rubric_name"] for each in copy.json()["sections"]] == ["B", "A"]

    taken = client.patch(
        f"{BASE}/templates/{copy.json()['id']}", headers=maintainer, json={"is_default": True}
    )
    assert taken.json()["is_default"] is True
    listing = client.get(f"{BASE}/templates", headers=maintainer).json()
    assert [(each["name"], each["is_default"]) for each in listing] == [
        ("Ausschusssitzung (Kopie)", True),
        ("Ausschusssitzung", False),
    ]
    assert client.delete(one, headers=maintainer).status_code == 204
    assert client.get(one, headers=maintainer).status_code == 404


@pytest.mark.parametrize(
    "bad",
    [
        {"start_time": "19:10"},
        {"start_time": "20:00", "end_time": "19:00"},
        {"sections": [{"rubric_id": "00000000-0000-0000-0000-000000000000", "blocks": ["x"]}]},
    ],
)
def test_template_with_a_bad_value_is_422_or_404(
    client: TestClient, group: Group, maintainer: dict[str, str], bad: dict
) -> None:
    """Off the quarter hour, end before start; an unknown rubric is not found."""
    response = client.post(f"{BASE}/templates", headers=maintainer, json={"name": "X", **bad})

    assert response.status_code in (404, 422)
    assert response.status_code == (404 if "sections" in bad else 422)


def test_template_cannot_use_a_rubric_of_another_group(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A rubric id of another group answers 404 and creates nothing."""
    foreign = make_rubric(db_session, make_group(db_session, "nachbar"), "Fremd")

    response = client.post(
        f"{BASE}/templates",
        headers=maintainer,
        json={"name": "X", "sections": [{"rubric_id": str(foreign.id)}]},
    )

    assert response.status_code == 404
    assert client.get(f"{BASE}/templates", headers=maintainer).json() == []


def test_seat_life_cycle_with_member_name_and_stepping_down(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Add a member and a name, change the person, step down, sort, delete."""
    member = add_member(db_session, group, make_user(db_session, "Anna"), Role.MEMBER)

    by_member = client.post(
        f"{BASE}/seats",
        headers=maintainer,
        json={"membership_id": str(member.id), "short_name": "Anna B.", "function": "Kassier"},
    )
    by_name = client.post(
        f"{BASE}/seats", headers=maintainer, json={"name": "Toni", "short_name": "Toni"}
    )

    assert by_member.status_code == 201
    assert by_member.json()["display_name"] == "Anna"
    assert by_member.json()["name"] is None
    assert by_member.json()["lacks_read"] is True
    assert by_name.json()["lacks_read"] is None
    assert by_name.json()["current"] is True

    toni = f"{BASE}/seats/{by_name.json()['id']}"
    ended = client.patch(toni, headers=maintainer, json={"ends_on": "2020-12-31"})
    assert ended.json()["ends_on"] == "2020-12-31"
    assert ended.json()["current"] is False
    assert ended.json()["name"] == "Toni"
    current = client.get(f"{BASE}/seats?current=true", headers=maintainer).json()
    assert [each["display_name"] for each in current] == ["Anna"]

    switched = client.patch(
        toni, headers=maintainer, json={"membership_id": str(member.id), "ends_on": None}
    )
    assert switched.json()["membership_id"] == str(member.id)
    assert switched.json()["name"] is None
    ordered = client.put(
        f"{BASE}/seats/order", headers=maintainer, json={"ids": [by_name.json()["id"]]}
    )
    assert [each["id"] for each in ordered.json()][0] == by_name.json()["id"]
    assert client.delete(toni, headers=maintainer).status_code == 204
    assert client.get(toni, headers=maintainer).status_code == 404


def test_seat_errors_and_the_read_hint_only_for_maintainers(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    reader: dict[str, str],
) -> None:
    """Nickname taken, nobody named, a member of another group: 422; readers see no hint."""
    stranger = add_member(
        db_session, make_group(db_session, "nachbar"), make_user(db_session, "Fremd"), Role.MEMBER
    )
    plain = add_member(db_session, group, make_user(db_session, "Paul"), Role.MEMBER)
    client.post(f"{BASE}/seats", headers=maintainer, json={"name": "A", "short_name": "Toni"})
    client.post(f"{BASE}/seats", headers=maintainer, json={"membership_id": str(plain.id)})

    for body, status in (
        ({"name": "B", "short_name": "TONI"}, 409),
        ({"short_name": "Leer"}, 422),
        ({"membership_id": str(stranger.id)}, 422),
        ({"name": "C", "starts_on": "2026-05-01", "ends_on": "2026-04-01"}, 422),
    ):
        response = client.post(f"{BASE}/seats", headers=maintainer, json=body)
        assert response.status_code == status, body
    seen = client.get(f"{BASE}/seats", headers=reader).json()
    assert all(each["lacks_read"] is None for each in seen)
    assert [
        each["lacks_read"] for each in client.get(f"{BASE}/seats", headers=maintainer).json()
    ] == [
        None,
        True,
    ]


def test_the_days_of_a_seat_are_starts_on_and_ends_on(
    client: TestClient, maintainer: dict[str, str]
) -> None:
    """A change keeps the day it does not send, a refusal names the field of the request (#1285)."""
    created = client.post(
        f"{BASE}/seats",
        headers=maintainer,
        json={"name": "Toni", "starts_on": "2020-01-01", "ends_on": "2022-12-31"},
    ).json()
    path = f"{BASE}/seats/{created['id']}"

    moved = client.patch(path, headers=maintainer, json={"starts_on": "2021-01-01"}).json()
    renamed = client.patch(path, headers=maintainer, json={"function": "Kasse"}).json()

    def refused(body: dict[str, str]) -> list[str]:
        answer = client.patch(path, headers=maintainer, json=body)
        assert answer.status_code == 422, body
        return [each["field"] for each in answer.json()["detail"]["errors"]]

    assert (created["starts_on"], created["ends_on"]) == ("2020-01-01", "2022-12-31")
    assert (moved["starts_on"], moved["ends_on"]) == ("2021-01-01", "2022-12-31")
    assert (renamed["starts_on"], renamed["ends_on"]) == ("2021-01-01", "2022-12-31")
    assert refused({"ends_on": "2020-06-30"}) == ["ends_on"]
    assert refused({"starts_on": "0026-01-01"}) == ["starts_on"]
    # An app that still sends the old name is told so, nothing is ignored
    assert refused({"active_to": "2023-12-31"}) == ["active_to"]
    assert client.get(path, headers=maintainer).json()["ends_on"] == "2022-12-31"


def test_seat_of_another_group_is_not_found(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Reading, changing and sorting with a seat of another group answer 404."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    seat = create_seat(db_session, other, SeatValues(Person(name="Fremd")))
    db_session.commit()
    path = f"{BASE}/seats/{seat.id}"

    assert client.get(path, headers=maintainer).status_code == 404
    assert client.patch(path, headers=maintainer, json={"function": "X"}).status_code == 404
    assert client.delete(path, headers=maintainer).status_code == 404
    assert (
        client.put(
            f"{BASE}/seats/order", headers=maintainer, json={"ids": [str(seat.id)]}
        ).status_code
        == 404
    )
