# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for repertoire folders ("Mappen") in the API of the module "Noten".

A folder is a setlist of kind ``repertoire``: no date or location, never played, every score set at
most once and, with the sort mode ``alphabetical``, sorted by title between two headings.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_setlist, make_user
from tutti.config import Settings
from tutti.models import Group, Role, ScoreSet, User

BASE = "/api/v1/g/beispiel"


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


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The member.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def pieces(db_session: Session, group: Group) -> dict[str, ScoreSet]:
    """Creates four invented score sets, keyed by title.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score sets.
    """
    titles = ["Zephyr-Marsch", "Adagio für Beispielstadt", "Menuett", "Musterhausener Polka"]
    return {title: make_score_set(db_session, group, title) for title in titles}


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def piece(score_set: ScoreSet) -> dict[str, str]:
    """Builds the entry of a piece for a request.

    :param score_set: Score set of the piece.
    :return: The entry.
    """
    return {"kind": "piece", "score_set_id": str(score_set.id)}


def heading(text: str) -> dict[str, str]:
    """Builds the entry of a heading for a request.

    :param text: Text of the heading.
    :return: The entry.
    """
    return {"kind": "heading", "text": text}


def folder_body(pieces: dict[str, ScoreSet], **values: object) -> dict[str, object]:
    """Builds the request of an alphabetical folder with two blocks, pieces unsorted.

    :param pieces: Score sets of the test.
    :param values: Values that replace the defaults.
    :return: The request body.
    """
    body: dict[str, object] = {
        "name": "Sommermappe",
        "kind": "repertoire",
        "sort_mode": "alphabetical",
        "event_date": "2026-07-01",
        "location": "Musterhausen",
        "entries": [
            heading("Märsche"),
            piece(pieces["Zephyr-Marsch"]),
            piece(pieces["Adagio für Beispielstadt"]),
            piece(pieces["Menuett"]),
            heading("Tänze"),
            piece(pieces["Musterhausener Polka"]),
        ],
    }
    body.update(values)
    return body


def titles(detail: dict[str, object]) -> list[str]:
    """Lists the rows of a setlist as heading texts and piece titles.

    :param detail: Setlist as returned by the API.
    :return: One string per row.
    """
    rows: list[dict[str, str]] = detail["rows"]  # type: ignore[assignment]
    return [r["text"] if r["kind"] == "heading" else r["title"] for r in rows]


def test_folder_is_created_without_date_and_sorted_per_block(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """A folder drops date and location and sorts the pieces by title inside each block."""
    response = client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=auth(idp, editor))

    body = response.json()
    assert response.status_code == 201
    assert body["kind"] == "repertoire"
    assert body["event_date"] is None
    assert body["location"] is None
    assert body["sort_mode"] == "alphabetical"
    assert titles(body) == [
        "Märsche",
        "Adagio für Beispielstadt",
        "Menuett",
        "Zephyr-Marsch",
        "Tänze",
        "Musterhausener Polka",
    ]


def test_update_without_sort_mode_keeps_alphabetical(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """A PUT that leaves out the sort mode keeps `alphabetical` and sorts the new entries."""
    headers = auth(idp, editor)
    folder = client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=headers).json()
    body = folder_body(pieces, entries=[piece(pieces["Zephyr-Marsch"]), piece(pieces["Menuett"])])
    del body["sort_mode"]
    body["version"] = folder["version"]

    response = client.put(f"{BASE}/setlists/{folder['id']}", json=body, headers=headers)

    assert response.status_code == 200
    assert response.json()["sort_mode"] == "alphabetical"
    assert titles(response.json()) == ["Menuett", "Zephyr-Marsch"]


def test_update_to_manual_keeps_the_sent_order(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """Switching a folder to `manual` stores the entries in the order sent."""
    headers = auth(idp, editor)
    folder = client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=headers).json()
    entries = [piece(pieces["Zephyr-Marsch"]), piece(pieces["Menuett"]), heading("Ende")]

    body = folder_body(pieces, sort_mode="manual", entries=entries)

    response = client.put(
        f"{BASE}/setlists/{folder['id']}",
        json={**body, "version": folder["version"]},
        headers=headers,
    )

    assert response.json()["sort_mode"] == "manual"
    assert titles(response.json()) == ["Zephyr-Marsch", "Menuett", "Ende"]


def test_concert_with_alphabetical_is_stored_as_manual(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """Only folders sort alphabetically; a concert is stored as `manual` in the order sent."""
    body = folder_body(pieces, kind="event", name="Frühjahrskonzert")
    body["entries"] = [piece(pieces["Zephyr-Marsch"]), piece(pieces["Adagio für Beispielstadt"])]

    response = client.post(f"{BASE}/setlists", json=body, headers=auth(idp, editor))

    assert response.status_code == 201
    assert response.json()["sort_mode"] == "manual"
    assert titles(response.json()) == ["Zephyr-Marsch", "Adagio für Beispielstadt"]


def test_folder_cannot_become_a_concert(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """A PUT with kind `concert` on a folder is refused with 422 and changes nothing."""
    headers = auth(idp, editor)
    created = client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=headers).json()

    response = client.put(
        f"{BASE}/setlists/{created['id']}",
        json={
            "name": "Umbenannt",
            "kind": "event",
            "entries": [],
            "version": created["version"],
        },
        headers=headers,
    )

    after = client.get(f"{BASE}/setlists/{created['id']}", headers=headers).json()
    assert response.status_code == 422
    assert after["name"] == "Sommermappe"
    assert after["kind"] == "repertoire"
    assert titles(after) == titles(created)


def test_concert_cannot_become_a_folder(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """A PUT with kind `repertoire` on a concert setlist is refused with 422."""
    concert = make_setlist(db_session, group, "Frühjahrskonzert")
    headers = auth(idp, editor)

    response = client.put(
        f"{BASE}/setlists/{concert.id}",
        json={
            "name": "Mappe",
            "kind": "repertoire",
            **seen(client, f"{BASE}/setlists/{concert.id}", headers),
        },
        headers=headers,
    )

    after = client.get(f"{BASE}/setlists/{concert.id}", headers=headers).json()
    assert response.status_code == 422
    assert after["kind"] == "event"
    assert after["name"] == "Frühjahrskonzert"


def test_score_set_twice_in_a_folder_is_refused(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """The same score set twice in one folder gives 422 and leaves no folder behind."""
    headers = auth(idp, editor)
    body = folder_body(pieces, entries=[piece(pieces["Menuett"]), piece(pieces["Menuett"])])

    response = client.post(f"{BASE}/setlists", json=body, headers=headers)

    assert response.status_code == 422
    assert client.get(f"{BASE}/setlists", headers=headers).json()["items"] == []


def test_folder_cannot_be_marked_as_played(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User
) -> None:
    """Marking a folder as played gives 409 and the folder stays planned."""
    headers = auth(idp, editor)
    folder_id = client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=headers).json()[
        "id"
    ]

    response = client.post(f"{BASE}/setlists/{folder_id}/played", headers=headers)

    after = client.get(f"{BASE}/setlists/{folder_id}", headers=headers).json()
    assert response.status_code == 409
    assert after["status"] == "planned"
    assert after["played_at"] is None


def test_list_filters_by_kind_and_shows_the_sort_mode(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    pieces: dict[str, ScoreSet],
    editor: User,
) -> None:
    """`kind=repertoire` lists only folders, without it all; every summary has a sort mode."""
    headers = auth(idp, editor)
    make_setlist(db_session, group, "Frühjahrskonzert")
    client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=headers)

    folders = client.get(f"{BASE}/setlists", params={"kind": "repertoire"}, headers=headers).json()[
        "items"
    ]
    everything = client.get(f"{BASE}/setlists", headers=headers).json()["items"]

    assert [s["name"] for s in folders] == ["Sommermappe"]
    assert sorted(s["name"] for s in everything) == ["Frühjahrskonzert", "Sommermappe"]
    assert {s["name"]: s["sort_mode"] for s in everything} == {
        "Frühjahrskonzert": "manual",
        "Sommermappe": "alphabetical",
    }


def test_member_reads_folders_but_cannot_create_one(
    client: TestClient, idp: FakeIdp, pieces: dict[str, ScoreSet], editor: User, member: User
) -> None:
    """A plain member may list folders (200) but not create one (403)."""
    client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=auth(idp, editor))

    listing = client.get(
        f"{BASE}/setlists", params={"kind": "repertoire"}, headers=auth(idp, member)
    )
    created = client.post(f"{BASE}/setlists", json=folder_body(pieces), headers=auth(idp, member))

    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 1
    assert created.status_code == 403
