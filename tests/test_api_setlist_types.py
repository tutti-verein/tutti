# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F401, F811
"""Tests of the setlist type endpoints of the API (#853)."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, seen
from tests.factories import make_group, make_setlist
from tests.test_api_noten import BASE, auth, editor, group, idp, member
from tutti.models import Group, User


def names(client: TestClient, headers: dict[str, str]) -> list[str]:
    """Lists the type names in their order."""
    return [t["name"] for t in client.get(f"{BASE}/setlist-types", headers=headers).json()]


def test_member_lists_the_default_types_with_counts(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
) -> None:
    make_setlist(db_session, group, "Frühjahrskonzert")

    listing = client.get(f"{BASE}/setlist-types", headers=auth(idp, member)).json()

    assert [(t["name"], t["position"], t["setlist_count"]) for t in listing] == [
        ("Konzert", 0, 1),
        ("Probe", 1, 0),
        ("Umzug", 2, 0),
    ]


def test_editor_creates_renames_and_reorders(
    client: TestClient,
    idp: FakeIdp,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)

    created = client.post(f"{BASE}/setlist-types", json={"name": " Frühschoppen "}, headers=headers)
    assert created.status_code == 201
    assert created.json()["name"] == "Frühschoppen"
    assert created.json()["position"] == 3
    type_id = created.json()["id"]

    renamed = client.put(
        f"{BASE}/setlist-types/{type_id}", json={"name": "Auftritt"}, headers=headers
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "Auftritt"

    moved = client.put(f"{BASE}/setlist-types/{type_id}", json={"position": 0}, headers=headers)
    assert moved.json()["position"] == 0
    assert names(client, headers) == ["Auftritt", "Konzert", "Probe", "Umzug"]

    client.put(f"{BASE}/setlist-types/{type_id}", json={"position": 99}, headers=headers)
    assert names(client, headers)[-1] == "Auftritt"


def test_bad_names_are_refused(
    client: TestClient,
    idp: FakeIdp,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)

    assert (
        client.post(f"{BASE}/setlist-types", json={"name": "konzert"}, headers=headers).status_code
        == 409
    )
    assert (
        client.post(f"{BASE}/setlist-types", json={"name": "  "}, headers=headers).status_code
        == 422
    )
    assert client.post(f"{BASE}/setlist-types", json={}, headers=headers).status_code == 422
    first = client.get(f"{BASE}/setlist-types", headers=headers).json()[0]
    clash = client.put(
        f"{BASE}/setlist-types/{first['id']}", json={"name": "PROBE"}, headers=headers
    )
    assert clash.status_code == 409


def test_unused_type_is_deleted_and_the_gap_closes(
    client: TestClient,
    idp: FakeIdp,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)
    types = client.get(f"{BASE}/setlist-types", headers=headers).json()

    assert (
        client.delete(f"{BASE}/setlist-types/{types[0]['id']}", headers=headers).status_code == 204
    )

    after = client.get(f"{BASE}/setlist-types", headers=headers).json()
    assert [(t["name"], t["position"]) for t in after] == [("Probe", 0), ("Umzug", 1)]


def test_used_and_last_type_cannot_be_deleted(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)
    make_setlist(db_session, group)
    types = client.get(f"{BASE}/setlist-types", headers=headers).json()

    used = client.delete(f"{BASE}/setlist-types/{types[0]['id']}", headers=headers)
    assert used.status_code == 409 and "Konzert" in used.json()["detail"]["message"]

    for item in types[1:]:
        assert (
            client.delete(f"{BASE}/setlist-types/{item['id']}", headers=headers).status_code == 204
        )
    last = client.delete(f"{BASE}/setlist-types/{types[0]['id']}", headers=headers)
    assert last.status_code == 409


def test_foreign_and_unknown_types_are_404(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)
    other = make_group(db_session, "fremd", "Musterhausen")
    foreign = make_setlist(db_session, other).type_id

    for method in (client.put, client.delete):
        for type_id in (foreign, "00000000-0000-0000-0000-000000000000"):
            kwargs = {"json": {"name": "X"}} if method is client.put else {}
            assert (
                method(f"{BASE}/setlist-types/{type_id}", headers=headers, **kwargs).status_code
                == 404
            )


def test_member_cannot_write_types(
    client: TestClient,
    idp: FakeIdp,
    group: Group,
    member: User,
) -> None:
    headers = auth(idp, member)
    first = client.get(f"{BASE}/setlist-types", headers=headers).json()[0]["id"]

    assert (
        client.post(f"{BASE}/setlist-types", json={"name": "X"}, headers=headers).status_code == 403
    )
    assert (
        client.put(f"{BASE}/setlist-types/{first}", json={"name": "X"}, headers=headers).status_code
        == 403
    )
    assert client.delete(f"{BASE}/setlist-types/{first}", headers=headers).status_code == 403


def test_type_of_another_group_is_refused_on_create_and_update(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)
    other = make_group(db_session, "fremd", "Musterhausen")
    foreign = str(make_setlist(db_session, other).type_id)
    own = make_setlist(db_session, group, "Eigene")

    created = client.post(
        f"{BASE}/setlists",
        json={"name": "X", "kind": "event", "type_id": foreign},
        headers=headers,
    )
    updated = client.put(
        f"{BASE}/setlists/{own.id}",
        json={
            "name": "Eigene",
            "kind": "event",
            "type_id": foreign,
            **seen(client, f"{BASE}/setlists/{own.id}", headers),
        },
        headers=headers,
    )

    assert created.status_code == updated.status_code == 422
    db_session.refresh(own)
    assert str(own.type_id) != foreign


def test_changing_the_type_of_a_played_setlist_is_refused(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    headers = auth(idp, editor)
    setlist = make_setlist(db_session, group)
    types = client.get(f"{BASE}/setlist-types", headers=headers).json()
    client.post(f"{BASE}/setlists/{setlist.id}/played", headers=headers)

    response = client.put(
        f"{BASE}/setlists/{setlist.id}",
        json={
            "name": "Auftritt",
            "kind": "event",
            "type_id": types[1]["id"],
            **seen(client, f"{BASE}/setlists/{setlist.id}", headers),
        },
        headers=headers,
    )

    assert response.status_code == 409
