# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the history of score sets (#221, #224): automatic events, actor, web and API.

The events come from the ``before_flush`` listener of ``tutti.modules.noten.history``, so
most tests change objects through the session or the web routes and read ``object_events``.
"""

from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import HTMX, log_in
from tests.test_score_files import instrument_named, make_pdf, upload
from tutti.config import Settings
from tutti.groups.role_admin import Actor, create_role, set_member_roles
from tutti.history.actor import set_actor
from tutti.history.service import suspended
from tutti.models import Group, ObjectEvent, Role, ScoreFile, ScoreSet, User
from tutti.models.catalog import Piece
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.lineup import LineupInput, set_lineup

WEB = "/g/beispiel/scores"
API = "/api/v1/g/beispiel/scores"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor (Notenwart) of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The editor.
    """
    user = make_user(db_session, "Edda Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``noten.schreiben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The member.
    """
    user = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set with a recorded history of one ``created`` event.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-1")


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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def events_of(db: Session, score_set: ScoreSet, event: str | None = None) -> list[ObjectEvent]:
    """Reads the stored events of a score set, oldest first.

    :param db: Database session.
    :param score_set: The score set.
    :param event: Only this event, all when ``None``.
    :return: The events.
    """
    query = select(ObjectEvent).where(
        ObjectEvent.kind == SCORE_SET_KIND, ObjectEvent.object_id == score_set.id
    )
    if event:
        query = query.where(ObjectEvent.event == event)
    return list(db.scalars(query.order_by(ObjectEvent.seq)))


# --- automatic events --------------------------------------------------------------------------


def test_creating_a_score_set_records_created_with_title(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A new score set writes one ``created`` event carrying its master data."""
    created = events_of(db_session, score_set, "created")

    assert len(created) == 1
    assert created[0].data["title"] == "Böhmischer Traum"
    assert created[0].data["archive_number"] == "A-1"
    assert created[0].group_id == score_set.group_id


def test_changing_location_and_archive_number_records_updated_changes(
    db_session: Session, score_set: ScoreSet
) -> None:
    """Changed score set fields appear as ``{field: [old, new]}`` in one ``updated`` event."""
    score_set.storage_location = "Regal 3"
    score_set.archive_number = "A-2"
    db_session.commit()

    updated = events_of(db_session, score_set, "updated")

    assert len(updated) == 1
    assert updated[0].data["changes"] == {
        "storage_location": [None, "Regal 3"],
        "archive_number": ["A-1", "A-2"],
    }


def test_an_unchanged_save_records_no_updated_event(
    db_session: Session, score_set: ScoreSet
) -> None:
    """Writing the same value again is no change and leaves no event."""
    score_set.archive_number = "A-1"
    db_session.commit()

    assert events_of(db_session, score_set, "updated") == []


def test_editing_the_piece_on_the_web_records_piece_fields_with_actor(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Changing a shared reference piece copies it; the event lists the changed piece fields."""
    reference = Piece(account_id=None, title="Radetzky-Marsch", composer="Johann Strauss")
    db_session.add(reference)
    db_session.commit()
    score_set = make_score_set(db_session, group, piece=reference)
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/{score_set.id}/edit",
        data={
            "title": "Radetzky-Marsch (Fassung A)",
            "composer": "Johann Strauss",
            "status": "complete",
        },
        follow_redirects=False,
    )

    updated = events_of(db_session, score_set, "updated")
    assert response.status_code in (302, 303)
    assert len(updated) == 1
    assert updated[0].data["changes"] == {
        "title": ["Radetzky-Marsch", "Radetzky-Marsch (Fassung A)"]
    }
    assert updated[0].actor_id == editor.id
    assert updated[0].actor_name == "Edda Notenwart"


def test_uploading_and_deleting_a_file_records_the_part_name(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Upload and delete of a file write ``files_added`` and ``files_removed`` with the part."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf(), instrument_named(db_session, "Trompete"), 2, tuning="B")

    added = events_of(db_session, score_set, "files_added")
    assert [e.data["files"] for e in added] == [["Trompete in B 2"]]

    stored = db_session.scalar(select(ScoreFile).where(ScoreFile.score_set_id == score_set.id))
    client.post(f"{WEB}/{score_set.id}/files/{stored.id}/delete")

    removed = events_of(db_session, score_set, "files_removed")
    assert [e.data["files"] for e in removed] == [["Trompete in B 2"]]


def test_changing_the_lineup_records_lineup_changed(
    db_session: Session, score_set: ScoreSet
) -> None:
    """Adding a lineup line writes ``lineup_changed`` naming instrument, tuning and parts."""
    set_lineup(
        db_session,
        score_set,
        [LineupInput(instrument_named(db_session, "Posaune").id, "B", ("1", "2"))],
    )
    db_session.commit()

    changed = events_of(db_session, score_set, "lineup_changed")

    assert len(changed) == 1
    assert changed[0].data["added"] == ["Posaune in B: 1, 2"]


def test_deleting_a_score_set_records_deleted_and_keeps_the_history(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Deleting writes ``deleted`` with master data; earlier events stay in ``object_events``."""
    score_set_id = score_set.id
    log_in(client, editor, settings)

    client.post(f"{WEB}/{score_set_id}/delete", follow_redirects=False)

    assert db_session.get(ScoreSet, score_set_id) is None
    stored = list(
        db_session.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == score_set_id)
            .order_by(ObjectEvent.seq)
        )
    )
    assert [e.event for e in stored] == ["created", "deleted"]
    assert stored[1].data["title"] == "Böhmischer Traum"
    assert stored[1].data["archive_number"] == "A-1"


# --- actor and suspension ---------------------------------------------------------------------


def test_events_without_actor_have_no_actor(db_session: Session, score_set: ScoreSet) -> None:
    """Outside a request nobody is set, so actor id and name stay empty."""
    created = events_of(db_session, score_set, "created")[0]

    assert created.actor_id is None
    assert created.actor_name is None


def test_events_carry_the_actor_set_in_the_session(
    db_session: Session, group: Group, editor: User
) -> None:
    """``set_actor`` puts id and display name of the user on every event of the session."""
    set_actor(db_session, editor)
    score_set = make_score_set(db_session, group, "Egerländer")

    created = events_of(db_session, score_set, "created")[0]

    assert created.actor_id == editor.id
    assert created.actor_name == "Edda Notenwart"


def test_suspended_switches_automatic_events_off(db_session: Session, group: Group) -> None:
    """Inside ``suspended`` nothing is recorded, after it recording works again."""
    with suspended(db_session):
        silent = make_score_set(db_session, group, "Leise")
    loud = make_score_set(db_session, group, "Laut")

    assert events_of(db_session, silent) == []
    assert [e.event for e in events_of(db_session, loud)] == ["created"]


# --- web ----------------------------------------------------------------------------------------


def test_editor_reads_the_history_page(
    client: TestClient, settings: Settings, score_set: ScoreSet, editor: User
) -> None:
    """The Notenwart gets the part "Verlauf" with the event names."""
    log_in(client, editor, settings)

    response = client.get(f"{WEB}/{score_set.id}/history", headers=HTMX)

    assert response.status_code == 200
    assert "Angelegt" in response.text
    assert "Böhmischer Traum" in response.text


def test_member_without_write_permission_gets_403_on_the_history(
    client: TestClient, settings: Settings, score_set: ScoreSet, member: User
) -> None:
    """A member without ``noten.schreiben`` may neither read nor correct."""
    log_in(client, member, settings)

    assert client.get(f"{WEB}/{score_set.id}/history").status_code == 403
    assert client.post(f"{WEB}/{score_set.id}/history", data={"note": "x"}).status_code == 403


def test_non_member_gets_404_on_the_history(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet
) -> None:
    """Somebody outside the group learns nothing, not even that the score set exists."""
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(f"{WEB}/{score_set.id}/history").status_code == 404
    assert client.post(f"{WEB}/{score_set.id}/history", data={"note": "x"}).status_code == 404


def test_web_history_shows_the_cost_the_german_way(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A new cost reads ``– → 1299,00 €`` as on the detail page, the API keeps ``1299.00``.

    Bug #327: the page showed the stored decimal text.
    """
    score_set.purchase_cost = Decimal("1299.00")
    db_session.commit()
    log_in(client, editor, settings)

    response = client.get(
        f"{WEB}/{score_set.id}/history", params={"event": "updated"}, headers=HTMX
    )

    assert events_of(db_session, score_set, "updated")[0].data["changes"] == {
        "purchase_cost": [None, "1299.00"]
    }
    assert "<li>Kosten: – → 1299,00 €</li>" in response.text


def test_history_filter_shows_only_the_chosen_event(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """``?event=updated`` hides the ``created`` entry."""
    score_set.storage_location = "Regal 3"
    db_session.commit()
    log_in(client, editor, settings)

    response = client.get(
        f"{WEB}/{score_set.id}/history", params={"event": "updated"}, headers=HTMX
    )

    body = response.text.split("</form>", 1)[1]
    assert "Regal 3" in body
    assert "Angelegt" not in body


def test_web_correction_adds_an_event_and_keeps_old_ones(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A correction becomes a new ``correction`` event with its note; the ``created`` row stays."""
    before = events_of(db_session, score_set)[0]
    before_data = dict(before.data)
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/{score_set.id}/history",
        data={"note": "  Lagerort war Regal 4  "},
        follow_redirects=False,
    )

    events = events_of(db_session, score_set)
    assert response.status_code == 303
    assert [e.event for e in events] == ["created", "correction"]
    assert events[1].note == "Lagerort war Regal 4"
    assert events[1].actor_id == editor.id
    assert events[0].id == before.id and events[0].data == before_data and events[0].note is None


def add_corrections(db: Session, score_set: ScoreSet, editor: User, count: int) -> None:
    """Writes corrections into the history, so it has more than one page.

    :param db: Database session of the test.
    :param score_set: The score set.
    :param editor: Author of the corrections.
    :param count: Number of corrections.
    """
    for number in range(count):
        db.add(
            ObjectEvent(
                group_id=score_set.group_id,
                kind=SCORE_SET_KIND,
                object_id=score_set.id,
                event="correction",
                actor_id=editor.id,
                actor_name=editor.display_name,
                note=f"Korrektur {number}",
            )
        )
    db.commit()


def test_history_page_size_is_chosen_in_the_form(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """``per_page`` sets the entries per page, the pages keep it in their links (#252)."""
    add_corrections(db_session, score_set, editor, 30)
    log_in(client, editor, settings)

    default = client.get(f"{WEB}/{score_set.id}/history", headers=HTMX).text
    small = client.get(
        f"{WEB}/{score_set.id}/history", params={"per_page": "10"}, headers=HTMX
    ).text

    assert default.count('class="nw-note"') == 5
    assert "Seite 1 von 7" in default
    assert "per_page=" not in default.split("page=2")[1].split('"')[0]
    assert '<option value="5" selected>' in default
    assert small.count('class="nw-note"') == 10
    assert "Seite 1 von 4" in small
    assert "page=2&amp;per_page=10" in small or "page=2&per_page=10" in small
    assert '<option value="10" selected>' in small


@pytest.mark.parametrize("per_page", ["7", "²", "9" * 5000, "abc"])
def test_history_ignores_other_page_sizes(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    per_page: str,
) -> None:
    """Anything but the offered sizes gives the default, never a server error."""
    add_corrections(db_session, score_set, editor, 30)
    log_in(client, editor, settings)

    response = client.get(
        f"{WEB}/{score_set.id}/history", params={"per_page": per_page[:8]}, headers=HTMX
    )

    assert response.status_code == 200
    assert response.text.count('class="nw-note"') == 5


# --- API ----------------------------------------------------------------------------------------


def test_api_lists_events_as_a_page(
    client: TestClient, idp: FakeIdp, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """GET events returns a page of the common shape, newest first."""
    score_set.storage_location = "Regal 3"
    db_session.commit()

    body = client.get(f"{API}/{score_set.id}/events", headers=auth(idp, editor)).json()

    assert (body["total"], body["page"], body["per_page"]) == (2, 1, 50)
    assert [item["event"] for item in body["items"]] == ["updated", "created"]
    assert body["items"][0]["data"]["changes"] == {"storage_location": [None, "Regal 3"]}
    assert body["items"][1]["label"] == "Angelegt"


def test_api_correction_returns_201_and_is_listed(
    client: TestClient, idp: FakeIdp, score_set: ScoreSet, editor: User
) -> None:
    """POST events creates a ``correction`` with the note and the actor from the token."""
    response = client.post(
        f"{API}/{score_set.id}/events",
        json={"note": "Beleg nachgereicht"},
        headers=auth(idp, editor),
    )

    assert response.status_code == 201
    assert response.json()["event"] == "correction"
    assert response.json()["note"] == "Beleg nachgereicht"
    assert response.json()["actor_name"] == "Edda Notenwart"
    listed = client.get(f"{API}/{score_set.id}/events", headers=auth(idp, editor)).json()
    assert listed["items"][0]["note"] == "Beleg nachgereicht"


@pytest.mark.parametrize("note", ["", "   "])
def test_api_correction_with_blank_note_is_422(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    note: str,
) -> None:
    """An empty or blank note is refused and nothing is stored."""
    response = client.post(
        f"{API}/{score_set.id}/events", json={"note": note}, headers=auth(idp, editor)
    )

    assert response.status_code == 422
    assert events_of(db_session, score_set, "correction") == []


def test_api_member_gets_403(
    client: TestClient, idp: FakeIdp, score_set: ScoreSet, member: User
) -> None:
    """A member without ``noten.schreiben`` may neither read nor correct through the API."""
    assert client.get(f"{API}/{score_set.id}/events", headers=auth(idp, member)).status_code == 403
    response = client.post(
        f"{API}/{score_set.id}/events", json={"note": "x"}, headers=auth(idp, member)
    )
    assert response.status_code == 403


def test_api_other_group_gets_404(
    client: TestClient, idp: FakeIdp, db_session: Session, score_set: ScoreSet
) -> None:
    """An editor of another group gets 404 on the history and cannot add a correction."""
    other = make_group(db_session, "anders", "Musterhausen")
    outsider = make_user(db_session, "Olga")
    add_member(db_session, other, outsider, Role.EDITOR)

    read = client.get(f"{API}/{score_set.id}/events", headers=auth(idp, outsider))
    write = client.post(
        f"{API}/{score_set.id}/events", json={"note": "x"}, headers=auth(idp, outsider)
    )

    assert read.status_code == 404
    assert write.status_code == 404
    assert events_of(db_session, score_set, "correction") == []


# --- loan events and recipient data -------------------------------------------------------------

LOAN_KIND = "noten.score_set"
SECRET_NAME = "Zacharias Freitext"
SECRET_CONTACT = "zacharias@beispiel.example"
SECRET_NOTE = "Stimme Tuba 2 fehlt"
# A condition of the list (#492): pages show the label, the API and the events the key
SECRET_CONDITION = "Reparaturbedürftig"
SECRET_CONDITION_KEY = "needs_repair"


@pytest.fixture
def writer(db_session: Session, group: Group, editor: User) -> User:
    """Creates a member whose only role grants ``noten.lesen`` and ``noten.schreiben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :param editor: An existing owner who creates the role.
    :return: The user, who may write score sets but not lend them.
    """
    user = make_user(db_session, "Willi Schreiber")
    membership = add_member(db_session, group, user, Role.MEMBER)
    role = create_role(
        db_session, group, "Nur Schreiben", ["noten.lesen", "noten.schreiben"], Actor.of(editor)
    )
    set_member_roles(db_session, group, membership, [role.id], Actor.of(editor))
    db_session.commit()
    return user


@pytest.fixture
def lent_and_returned(
    client: TestClient, idp: FakeIdp, score_set: ScoreSet, editor: User
) -> ScoreSet:
    """Lends the score set to a free-text recipient, extends and returns it, as the Notenwart.

    :param client: Test client.
    :param idp: Fake IdP for the token.
    :param score_set: The score set.
    :param editor: The Notenwart who lends.
    :return: The score set, its history now has loaned, extended and returned.
    """
    headers = auth(idp, editor)
    base = "/api/v1/g/beispiel/loans"
    created = client.post(
        base,
        json={
            "kind": LOAN_KIND,
            "object_id": str(score_set.id),
            "recipient": SECRET_NAME,
            "contact": SECRET_CONTACT,
            "due_on": "2099-01-01",
            "condition": SECRET_CONDITION,
            "note": SECRET_NOTE,
        },
        headers=headers,
    )
    loan_id = created.json()["id"]
    extended = client.post(
        f"{base}/{loan_id}/extend", json={"due_on": "2099-02-01"}, headers=headers
    )
    returned = client.post(f"{base}/{loan_id}/return", json={}, headers=headers)
    assert (created.status_code, extended.status_code, returned.status_code) == (201, 200, 200)
    return score_set


def test_web_history_hides_recipient_data_from_a_writer_without_loan_permission(
    client: TestClient, settings: Settings, lent_and_returned: ScoreSet, writer: User
) -> None:
    """Without noten.ausleihen the page shows no recipient, contact, condition or note."""
    log_in(client, writer, settings)

    response = client.get(f"{WEB}/{lent_and_returned.id}/history", headers=HTMX)

    assert response.status_code == 200
    for hidden in (SECRET_NAME, SECRET_CONTACT, SECRET_NOTE, SECRET_CONDITION):
        assert hidden not in response.text
    assert "Seit " in response.text


def test_web_history_shows_recipient_data_to_the_editor(
    client: TestClient, settings: Settings, lent_and_returned: ScoreSet, editor: User
) -> None:
    """The Notenwart (with noten.ausleihen) sees recipient name and note in the history."""
    log_in(client, editor, settings)

    response = client.get(f"{WEB}/{lent_and_returned.id}/history", headers=HTMX)

    assert response.status_code == 200
    assert SECRET_NAME in response.text
    assert SECRET_NOTE in response.text
    assert f"Zustand: {SECRET_CONDITION}" in response.text


def test_api_events_leave_out_recipient_data_for_a_writer_without_loan_permission(
    client: TestClient, idp: FakeIdp, lent_and_returned: ScoreSet, writer: User
) -> None:
    """GET events keeps only the dates of loan events and no note for a role that may not lend."""
    response = client.get(f"{API}/{lent_and_returned.id}/events", headers=auth(idp, writer))
    body = response.json()

    assert response.status_code == 200
    loan_items = [i for i in body["items"] if i["event"] in ("loaned", "extended", "returned")]
    assert {i["event"] for i in loan_items} == {"loaned", "extended", "returned"}
    for item in loan_items:
        assert not set(item["data"]) - {"issued_on", "due_on", "returned_on"}
        assert item["note"] is None
    loaned = next(i for i in loan_items if i["event"] == "loaned")
    assert loaned["data"]["issued_on"]
    for hidden in (SECRET_NAME, SECRET_NOTE, SECRET_CONTACT, SECRET_CONDITION_KEY):
        assert hidden not in response.text


def test_api_events_contain_recipient_data_for_the_editor(
    client: TestClient, idp: FakeIdp, lent_and_returned: ScoreSet, editor: User
) -> None:
    """GET events returns recipient name and note of the loan events to the Notenwart."""
    body = client.get(f"{API}/{lent_and_returned.id}/events", headers=auth(idp, editor)).json()

    loaned = next(i for i in body["items"] if i["event"] == "loaned")
    assert loaned["data"]["recipient_name"] == SECRET_NAME
    assert loaned["note"] == SECRET_NOTE


# --- shared piece and anonymised notes ----------------------------------------------------------


def test_changing_a_piece_of_the_account_records_updated_for_every_score_set_using_it(
    db_session: Session, group: Group
) -> None:
    """Two score sets (also in two groups of one account) on one piece each get "updated"."""
    other_group = make_group(db_session, "zweite", "Musterhausen")
    piece = Piece(account_id=group.account_id, title="Alter Titel")
    first = make_score_set(db_session, group, piece=piece)
    second = make_score_set(db_session, other_group, piece=piece)
    assert first.piece_id == second.piece_id

    piece.title = "Neuer Titel"
    db_session.commit()

    for score_set in (first, second):
        updated = events_of(db_session, score_set, "updated")
        assert len(updated) == 1
        assert updated[0].group_id == score_set.group_id
        assert updated[0].data["changes"] == {"title": ["Alter Titel", "Neuer Titel"]}


def test_deleting_a_returned_score_set_clears_name_contact_and_note_but_keeps_the_condition(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    lent_and_returned: ScoreSet,
    editor: User,
) -> None:
    """After the delete loan events hold the key "anonymised", no contact or note, same state."""
    score_id = lent_and_returned.id
    log_in(client, editor, settings)

    response = client.post(f"{WEB}/{score_id}/delete", follow_redirects=False)

    assert response.status_code == 303
    db_session.expire_all()
    events = list(
        db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == score_id,
                ObjectEvent.event.in_(["loaned", "extended", "returned"]),
            )
        )
    )
    assert {event.event for event in events} == {"loaned", "extended", "returned"}
    for event in events:
        assert event.data["recipient_name"] == "anonymised"
        assert event.data["recipient_contact"] is None
        assert event.note is None
    loaned = next(event for event in events if event.event == "loaned")
    assert loaned.data["condition"] == SECRET_CONDITION_KEY
