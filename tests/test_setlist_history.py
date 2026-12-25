# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the history of setlists and folders (#853): events, actor, page part, access."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_setlist, make_user
from tests.helpers import HTMX, log_in
from tutti.config import Settings
from tutti.models import Group, ObjectEvent, Role, Setlist, User
from tutti.modules.noten.setlists.history import SETLIST_KIND
from tutti.modules.noten.setlists.types import setlist_types

WEB = "/g/beispiel/setlists"
API = "/api/v1/g/beispiel/setlists"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group, client: TestClient, settings: Settings) -> User:
    """Creates an editor of the group and logs them in.

    :param db_session: Database session of the test.
    :param group: The group.
    :param client: Test client.
    :param settings: Settings of the app.
    :return: The editor.
    """
    user = make_user(db_session, "Edda Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def events_of(db: Session, setlist_id: object, event: str | None = None) -> list[ObjectEvent]:
    """Reads the stored events of a setlist, oldest first.

    :param db: Database session.
    :param setlist_id: Id of the setlist.
    :param event: Only this event.
    :return: The events.
    """
    db.expire_all()
    query = select(ObjectEvent).where(
        ObjectEvent.kind == SETLIST_KIND, ObjectEvent.object_id == setlist_id
    )
    if event:
        query = query.where(ObjectEvent.event == event)
    return list(db.scalars(query.order_by(ObjectEvent.seq)))


def save(client: TestClient, setlist: Setlist, entries: list[tuple[str, str]], **fields: str):
    """Posts the edit form like the browser does on "Speichern".

    :param client: Logged-in client.
    :param setlist: Setlist to save.
    :param entries: Pairs of kind and value in display order.
    :param fields: Details that differ from the current ones.
    :return: The response.
    """
    data = {
        "name": setlist.name,
        "kind": setlist.kind.value,
        "entries": "1",
        "entry_kind": [kind for kind, _ in entries],
        "entry_value": [value for _, value in entries],
        **fields,
    }
    return client.post(f"{WEB}/{setlist.id}/edit", data=data, follow_redirects=False)


def test_creating_via_web_records_created_with_actor(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A setlist created on the page has one ``created`` event under the member's name."""
    types = setlist_types(db_session, group)
    db_session.commit()
    client.post(
        WEB,
        data={
            "name": "Sommerfest",
            "type_id": str(types[1].id),
            "event_date": "2026-07-04",
            "location": "Festzelt",
        },
        follow_redirects=False,
    )
    setlist = db_session.scalar(select(Setlist).where(Setlist.name == "Sommerfest"))

    created = events_of(db_session, setlist.id, "created")

    assert len(created) == 1
    assert created[0].actor_name == "Edda Notenwart"
    assert created[0].data["type"] == "Probe"
    assert created[0].data["event_date"] == "2026-07-04"
    assert created[0].data["location"] == "Festzelt"


def test_type_change_is_stored_by_name(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """Changing the type keeping the entries gives an ``updated`` event with the type names."""
    setlist = make_setlist(db_session, group, "Auftritt")
    other = setlist_types(db_session, group)[1]

    save(client, setlist, [], type_id=str(other.id))

    updated = events_of(db_session, setlist.id, "updated")
    assert len(updated) == 1
    assert updated[0].data["changes"] == {"type": ["Konzert", "Probe"]}
    assert "entries_added" not in updated[0].data


def test_entries_summary_counts_added_and_removed(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """Adding three and removing one entry is one event with the counts and the page text."""
    sets = [make_score_set(db_session, group, f"Stück {n}") for n in range(4)]
    setlist = make_setlist(db_session, group, "Konzert")
    save(client, setlist, [("heading", "Teil 1"), ("piece", str(sets[0].id))])
    assert events_of(db_session, setlist.id, "updated")[0].data["entries_added"] == 2

    db_session.expire_all()
    setlist = db_session.get(Setlist, setlist.id)
    save(
        client,
        setlist,
        [("piece", str(sets[0].id)), *[("piece", str(s.id)) for s in sets[1:]]],
        name="Konzert 2",
    )

    last = events_of(db_session, setlist.id, "updated")[-1]
    assert last.data["entries_added"] == 3
    assert last.data["entries_removed"] == 1
    assert last.data["changes"] == {"name": ["Konzert", "Konzert 2"]}
    page = client.get(f"{WEB}/{setlist.id}/history", headers=HTMX).text
    assert "3 Einträge hinzugefügt, 1 Eintrag entfernt" in page


def test_unchanged_save_records_nothing(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """Saving the same setlist again writes no ``updated`` event."""
    score_set = make_score_set(db_session, group, "Marsch")
    setlist = make_setlist(db_session, group, "Umzug")
    save(client, setlist, [("piece", str(score_set.id))])
    before = len(events_of(db_session, setlist.id))

    db_session.expire_all()
    save(client, db_session.get(Setlist, setlist.id), [("piece", str(score_set.id))])

    assert len(events_of(db_session, setlist.id)) == before


def test_api_put_records_event_under_the_token_member(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """A change through the API appears with the name of the token's member."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email, name="Edda"))
    setlist = make_setlist(db_session, group, "Alt")

    url = f"{API}/{setlist.id}"
    response = client.put(
        url,
        json={"name": "Neu", "kind": "event", **seen(client, url, headers)},
        headers=headers,
    )

    assert response.status_code == 200
    updated = events_of(db_session, setlist.id, "updated")
    assert updated[-1].data["changes"] == {"name": ["Alt", "Neu"]}
    assert updated[-1].actor_name == "Edda"


def test_played_and_reopened_are_recorded(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """Marking as played and opening again write their own events."""
    setlist = make_setlist(db_session, group, "Konzert")

    client.post(f"{WEB}/{setlist.id}/played", follow_redirects=False)
    client.post(f"{WEB}/{setlist.id}/reopen", follow_redirects=False)

    names = [entry.event for entry in events_of(db_session, setlist.id)]
    assert names == ["created", "played", "reopened"]


def test_delete_keeps_the_history_with_a_deleted_event(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A deleted setlist leaves its events and a final ``deleted`` event."""
    setlist = make_setlist(db_session, group, "Weg")
    setlist_id = setlist.id

    client.post(f"{WEB}/{setlist_id}/delete", follow_redirects=False)

    names = [entry.event for entry in events_of(db_session, setlist_id)]
    assert names == ["created", "deleted"]


def test_history_part_is_shown_on_the_detail_page(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """The detail page loads the part and the part lists the event with the actor."""
    setlist = make_setlist(db_session, group, "Konzert")

    assert f"{WEB}/{setlist.id}/history" in client.get(f"{WEB}/{setlist.id}").text
    part = client.get(f"{WEB}/{setlist.id}/history", headers=HTMX).text
    assert "Angelegt" in part
    assert "Konzert" in part


def test_other_group_gets_404(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """The history of a setlist of another group is not reachable."""
    foreign = make_group(db_session, "fremd", "Musterhausen")
    setlist = make_setlist(db_session, foreign, "Fremd")

    assert client.get(f"{WEB}/{setlist.id}/history").status_code == 404


def test_member_without_read_permission_is_refused(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Without ``noten.lesen`` the history is refused, a plain member may read it."""
    setlist = make_setlist(db_session, group, "Konzert")
    outsider = make_user(db_session, "Otto Fremd")
    log_in(client, outsider, settings)
    assert client.get(f"{WEB}/{setlist.id}/history").status_code == 404

    member = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)
    assert client.get(f"{WEB}/{setlist.id}/history", headers=HTMX).status_code == 200


def test_one_save_with_several_changes_adds_exactly_one_updated_event(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """Name, type and entries changed in one save give one ``updated`` event, not one per field."""
    score_set = make_score_set(db_session, group, "Marsch")
    setlist = make_setlist(db_session, group, "Alt")
    other = setlist_types(db_session, group)[1]
    before = len(events_of(db_session, setlist.id, "updated"))

    save(client, setlist, [("piece", str(score_set.id))], name="Neu", type_id=str(other.id))

    updated = events_of(db_session, setlist.id, "updated")
    assert len(updated) == before + 1
    assert set(updated[-1].data["changes"]) == {"name", "type"}
    assert updated[-1].data["entries_added"] == 1
