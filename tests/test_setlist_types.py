# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the setlist types of a group (#853).

The service creates the defaults lazily, keeps the names unique and refuses to delete a type that
setlists use. The web form and the API take the type by id and refuse the id of another group; an
old export with ``rehearsal`` still imports as the second type.
"""

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role, Setlist, SetlistKind, SetlistType, User
from tutti.modules.noten.setlists import types as types_module
from tutti.modules.noten.setlists.types import (
    SetlistTypeError,
    create_type,
    default_setlist_type,
    delete_type,
    move_type,
    rename_type,
    set_type_order,
    setlist_types,
    type_for_group,
)
from tutti.modules.noten.transfer import _import_setlist_types, _import_setlists

API = "/api/v1/g/beispiel"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def names(db: Session, group: Group) -> list[str]:
    """Lists the type names of a group in their order.

    :param db: Database session.
    :param group: The group.
    :return: Names by position.
    """
    return [item.name for item in setlist_types(db, group)]


def test_defaults_are_created_on_first_use(db_session: Session, group: Group) -> None:
    """A group without types gets Konzert, Probe, Umzug once, in this order."""
    assert db_session.scalars(select(SetlistType)).all() == []

    first = names(db_session, group)
    again = names(db_session, group)

    assert first == again == ["Konzert", "Probe", "Umzug"]
    assert db_session.scalar(select(SetlistType).where(SetlistType.position == 0)).name == "Konzert"
    assert default_setlist_type(db_session, group).name == "Konzert"


def test_english_defaults(db_session: Session, group: Group) -> None:
    """The caller can ask for the English default names."""
    assert [item.name for item in setlist_types(db_session, group, english=True)] == [
        "Concert",
        "Rehearsal",
        "Parade",
    ]


def test_types_are_per_group(db_session: Session, group: Group) -> None:
    """Another group keeps its own list and cannot use a foreign type id."""
    other = make_group(db_session, "anders")
    own = setlist_types(db_session, group)[0]
    create_type(db_session, other, "Nur hier")

    assert names(db_session, other) == ["Konzert", "Probe", "Umzug", "Nur hier"]
    assert type_for_group(db_session, group, own.id) == own
    assert type_for_group(db_session, other, own.id) is None
    assert type_for_group(db_session, group, None) is None


def test_unknown_type_id_is_none(db_session: Session, group: Group) -> None:
    """An id that does not exist finds nothing."""
    assert type_for_group(db_session, group, uuid.uuid4()) is None


def test_names_are_tidied_and_unique_ignoring_case(db_session: Session, group: Group) -> None:
    """Spaces collapse, empty names and duplicates are refused with a German message."""
    created = create_type(db_session, group, "  Kirchen   konzert ")
    assert created.name == "Kirchen konzert"
    assert created.position == 3

    with pytest.raises(SetlistTypeError, match="leer"):
        create_type(db_session, group, "   ")
    with pytest.raises(SetlistTypeError, match="schon einen Typ"):
        create_type(db_session, group, "KONZERT")
    with pytest.raises(SetlistTypeError, match="schon einen Typ"):
        rename_type(db_session, created, "probe")
    # Only the case of its own name may change
    assert rename_type(db_session, created, "kirchen Konzert").name == "kirchen Konzert"


def test_move_and_order(db_session: Session, group: Group) -> None:
    """Types move one place or all at once; the positions stay 0, 1, 2, ..."""
    types = setlist_types(db_session, group)

    move_type(db_session, types[2], "up")
    assert names(db_session, group) == ["Konzert", "Umzug", "Probe"]
    move_type(db_session, types[0], "up")
    assert names(db_session, group) == ["Konzert", "Umzug", "Probe"]

    set_type_order(db_session, group, [types[1].id, types[0].id])
    assert names(db_session, group) == ["Probe", "Konzert", "Umzug"]
    assert [item.position for item in setlist_types(db_session, group)] == [0, 1, 2]
    with pytest.raises(SetlistTypeError):
        move_type(db_session, types[0], "sideways")


def test_a_used_type_cannot_be_deleted(db_session: Session, group: Group) -> None:
    """A type with setlists stays; an unused one goes and the order closes up."""
    types = setlist_types(db_session, group)
    make_setlist(db_session, group, type=types[1])

    with pytest.raises(SetlistTypeError, match="noch von 1 Setlists"):
        delete_type(db_session, types[1])
    delete_type(db_session, types[0])
    db_session.commit()

    assert names(db_session, group) == ["Probe", "Umzug"]
    assert [item.position for item in setlist_types(db_session, group)] == [0, 1]


def test_the_last_type_cannot_be_deleted(db_session: Session, group: Group) -> None:
    """A group keeps at least one type."""
    types = setlist_types(db_session, group)
    delete_type(db_session, types[0])
    delete_type(db_session, types[1])

    with pytest.raises(SetlistTypeError, match="letzte"):
        delete_type(db_session, types[2])


def test_changing_the_type_keeps_date_location_and_entries(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A rehearsal setlist becomes a concert in the edit form and loses nothing else."""
    types = setlist_types(db_session, group)
    setlist = make_setlist(
        db_session,
        group,
        "Probe Donnerstag",
        type=types[1],
        event_date=date(2027, 3, 4),
        location="Probenraum",
    )
    score_set = make_score_set(db_session, group, "Marsch")
    add_piece_entry(db_session, setlist, score_set)
    log_in(client, editor, settings)

    edit_page = client.get(f"/g/beispiel/setlists/{setlist.id}/edit")
    assert f'value="{types[1].id}" selected' in edit_page.text

    response = client.post(
        f"/g/beispiel/setlists/{setlist.id}/edit",
        data={
            "name": "Probe Donnerstag",
            "kind": "event",
            "type_id": str(types[0].id),
            "event_date": "2027-03-04",
            "location": "Probenraum",
        },
        follow_redirects=False,
    )

    db_session.expire_all()
    stored = db_session.get(Setlist, setlist.id)
    assert response.status_code == 303
    assert stored.type_id == types[0].id
    assert (stored.event_date, stored.location) == (date(2027, 3, 4), "Probenraum")
    assert len(stored.entries) == 1
    assert "Konzert" in client.get(f"/g/beispiel/setlists/{setlist.id}").text


def test_new_setlist_form_preselects_the_first_type(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The form lists the group's types, the first one selected, and creates them lazily."""
    log_in(client, editor, settings)

    page = client.get("/g/beispiel/setlists/new")

    first = db_session.scalar(select(SetlistType).where(SetlistType.position == 0))
    assert f'value="{first.id}" selected' in page.text
    assert "Umzug" in page.text


def test_web_form_refuses_the_type_of_another_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Creating and saving with a foreign type id changes nothing."""
    other = make_group(db_session, "anders")
    foreign = setlist_types(db_session, other)[0]
    setlist = make_setlist(db_session, group)
    own_type = setlist.type_id
    log_in(client, editor, settings)

    created = client.post(
        "/g/beispiel/setlists",
        data={"name": "X", "kind": "event", "type_id": str(foreign.id)},
    )
    saved = client.post(
        f"/g/beispiel/setlists/{setlist.id}/edit",
        data={"name": "X", "kind": "event", "type_id": str(foreign.id)},
    )

    db_session.expire_all()
    assert created.status_code == 422
    assert saved.status_code == 400
    assert db_session.get(Setlist, setlist.id).type_id == own_type
    assert db_session.scalars(select(Setlist).where(Setlist.name == "X")).all() == []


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


def test_api_shows_and_takes_the_type(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """The API returns the type, takes ``type_id`` and defaults to the first type."""
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email, name="Edda"))
    types = setlist_types(db_session, group)
    db_session.commit()

    plain = client.post(f"{API}/setlists", json={"name": "A", "kind": "event"}, headers=headers)
    parade = client.post(
        f"{API}/setlists",
        json={"name": "B", "kind": "event", "type_id": str(types[2].id)},
        headers=headers,
    )
    folder = client.post(
        f"{API}/setlists",
        json={"name": "C", "kind": "repertoire", "type_id": str(types[2].id)},
        headers=headers,
    )
    foreign = client.post(
        f"{API}/setlists",
        json={"name": "D", "kind": "event", "type_id": "00000000-0000-4000-8000-000000000000"},
        headers=headers,
    )

    assert plain.json()["type_name"] == "Konzert"
    assert parade.json()["type_name"] == "Umzug"
    assert parade.json()["type_id"] == str(types[2].id)
    assert (folder.json()["kind"], folder.json()["type_id"], folder.json()["type_name"]) == (
        "repertoire",
        None,
        None,
    )
    assert foreign.status_code == 422

    # A change without type keeps the current one
    changed = client.put(
        f"{API}/setlists/{parade.json()['id']}",
        json={"name": "B2", "kind": "event", "version": parade.json()["version"]},
        headers=headers,
    )
    assert changed.json()["type_name"] == "Umzug"


def test_old_export_maps_the_occasion_to_the_default_types(
    db_session: Session, group: Group
) -> None:
    """``concert``, ``rehearsal`` and ``parade`` of an old export become the first three types."""
    types = _import_setlist_types(db_session, group, None)

    _import_setlists(
        db_session,
        group,
        [
            {"name": "Alt Probe", "kind": "rehearsal"},
            {"name": "Alt Umzug", "kind": "parade"},
            {"name": "Alt Konzert", "kind": "concert"},
        ],
        {},
        types,
    )
    db_session.commit()

    by_name = {
        s.name: s for s in db_session.scalars(select(Setlist).where(Setlist.group_id == group.id))
    }
    assert by_name["Alt Probe"].kind == SetlistKind.EVENT
    assert by_name["Alt Probe"].type.name == "Probe"
    assert by_name["Alt Umzug"].type.name == "Umzug"
    assert by_name["Alt Konzert"].type.name == "Konzert"


def test_new_export_brings_its_own_types(db_session: Session, group: Group) -> None:
    """The names of ``setlist_types`` are created in order and setlists find them by ``type``."""
    types = _import_setlist_types(db_session, group, ["Auftritt", "Probe", " auftritt "])

    _import_setlists(
        db_session,
        group,
        [
            {"name": "Neu", "kind": "event", "type": "Probe"},
            {"name": "Fremder Typ", "kind": "event", "type": "Frühschoppen"},
            {"name": "Mappe", "kind": "repertoire", "type": None},
        ],
        {},
        types,
    )
    db_session.commit()

    assert names(db_session, group) == ["Auftritt", "Probe", "Frühschoppen"]
    stored = {
        s.name: s for s in db_session.scalars(select(Setlist).where(Setlist.group_id == group.id))
    }
    assert stored["Neu"].type.name == "Probe"
    assert stored["Fremder Typ"].type.name == "Frühschoppen"
    assert stored["Mappe"].type is None


def test_default_creation_survives_types_inserted_by_another_session(
    db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent first read that inserted the defaults in between does not raise."""
    real = types_module._ordered
    calls = []

    def racing(db: Session, grp: Group) -> list[SetlistType]:
        """Reports no types the first time, as a reader that checked before the other inserted."""
        calls.append(1)
        if len(calls) == 1:
            for position, name in enumerate(("Konzert", "Probe", "Umzug")):
                db.add(SetlistType(group_id=grp.id, name=name, position=position))
            db.flush()
            return []
        return real(db, grp)

    monkeypatch.setattr(types_module, "_ordered", racing)

    assert [item.name for item in setlist_types(db_session, group)] == ["Konzert", "Probe", "Umzug"]
    assert db_session.scalar(select(func.count()).select_from(SetlistType)) == 3
