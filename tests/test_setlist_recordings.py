# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the own recordings of a setlist (#778): checking, editing after the event, rights and
group isolation, API and sync, print view and share link, account export and import, seeds."""

import json
import re
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.test_accounts import second_account
from tests.test_purchase import exported_archive
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.models import Group, Role, ScoreSet, Setlist, SetlistKind, SetlistStatus, User
from tutti.modules.noten.setlists.recordings import (
    MAX_LABEL_LENGTH,
    MAX_RECORDINGS,
    RecordingError,
    clean_recordings,
    pair_form_values,
    safe_recordings,
)
from tutti.modules.noten.setlists.service import grant_share, mark_played, revoke_share

BASE = "/g/beispiel/setlists"
API = "/api/v1/g/beispiel"
VIDEO = "https://video.example/watch?v=konzert&t=5"
PLAYLIST = "https://video.example/playlist?list=konzert"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates a Notenwart of the group.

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
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Marsch der Probe")


@pytest.fixture
def played(db_session: Session, group: Group, score_set: ScoreSet) -> Setlist:
    """Creates a played setlist with one piece and one recording.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :param score_set: Score set on the setlist.
    :return: The played setlist.
    """
    setlist = make_setlist(db_session, group, "Jahreskonzert")
    add_piece_entry(db_session, setlist, score_set)
    setlist.recordings = [{"label": "Mitschnitt", "url": VIDEO}]
    mark_played(db_session, setlist)
    return setlist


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


# --- checking the lines ----------------------------------------------------------------------


def test_clean_recordings_trims_drops_empty_lines_and_keeps_the_order() -> None:
    """Label and address are trimmed, an empty row of the form is dropped."""
    lines = clean_recordings([(" Teil 1 ", f" {VIDEO} "), ("", ""), (None, PLAYLIST)])
    assert lines == [{"label": "Teil 1", "url": VIDEO}, {"label": None, "url": PLAYLIST}]


@pytest.mark.parametrize(
    ("items", "field"),
    [
        ([("Teil 1", "")], "url"),
        ([("", "javascript:alert(1)")], "url"),
        ([("", "/intern/pfad")], "url"),
        ([("x" * (MAX_LABEL_LENGTH + 1), VIDEO)], "label"),
        ([("", VIDEO)] * (MAX_RECORDINGS + 1), None),
    ],
)
def test_clean_recordings_refuses_bad_lines(
    items: list[tuple[str, str]], field: str | None
) -> None:
    """A label without address, a non-web address, a long label and too many lines are refused."""
    with pytest.raises(RecordingError) as error:
        clean_recordings(items)
    assert error.value.field == field


def test_refusal_names_the_faulty_line_for_the_form() -> None:
    """A refusal names its line, so the right one of the repeated fields is marked."""
    with pytest.raises(RecordingError) as error:
        clean_recordings([("", VIDEO), ("", ""), ("Teil 2", "")])
    assert error.value.form_field == "url#2"
    with pytest.raises(RecordingError) as too_many:
        clean_recordings([("", VIDEO)] * (MAX_RECORDINGS + 1))
    assert too_many.value.form_field is None


def test_pair_form_values_never_shifts_lines_when_a_field_is_missing() -> None:
    """A shorter list of labels leaves the rest empty instead of moving the addresses."""
    assert pair_form_values(["A"], [VIDEO, PLAYLIST]) == [("A", VIDEO), ("", PLAYLIST)]
    assert pair_form_values(None, None) == []


def test_safe_recordings_drops_what_is_no_valid_line() -> None:
    """Imported data: broken lines are dropped, the rest stays, at most the maximum."""
    raw = [
        {"label": "ok", "url": VIDEO},
        {"label": 5, "url": VIDEO},
        {"url": "javascript:alert(1)"},
        "text",
        {"label": "   ", "url": PLAYLIST},
    ]
    assert safe_recordings(raw) == [
        {"label": "ok", "url": VIDEO},
        {"label": None, "url": PLAYLIST},
    ]
    assert safe_recordings(None) == [] and safe_recordings("x") == []
    many = [{"label": None, "url": VIDEO}] * (MAX_RECORDINGS + 3)
    assert len(safe_recordings(many)) == MAX_RECORDINGS


# --- web form --------------------------------------------------------------------------------


def test_editor_sets_changes_and_deletes_recordings_of_a_played_setlist(
    client: TestClient, settings: Settings, db_session: Session, editor: User, played: Setlist
) -> None:
    """The recordings stay editable after the event; entries, snapshot and status do not change."""
    log_in(client, editor, settings)
    snapshot = json.dumps(played.played_snapshot, sort_keys=True)
    url = f"{BASE}/{played.id}/recordings"

    saved = client.post(
        url, data={"label": ["Teil 1", ""], "url": [f" {VIDEO} ", PLAYLIST]}, follow_redirects=False
    )
    assert saved.status_code == 303
    db_session.refresh(played)
    assert played.recordings == [
        {"label": "Teil 1", "url": VIDEO},
        {"label": None, "url": PLAYLIST},
    ]

    page = client.get(f"{BASE}/{played.id}")
    assert page.status_code == 200

    client.post(url, data={"label": ["Teil 1"], "url": [PLAYLIST]})
    db_session.refresh(played)
    assert played.recordings == [{"label": "Teil 1", "url": PLAYLIST}]

    client.post(url, data={})
    db_session.refresh(played)
    assert played.recordings == []
    assert played.status == SetlistStatus.PLAYED
    assert json.dumps(played.played_snapshot, sort_keys=True) == snapshot
    assert len(played.entries) == 1


def version_in_dialog(page: str) -> str:
    """Reads the version the dialog of the recordings sends along.

    :param page: Page of the setlist.
    :return: The version.
    """
    dialog = page.split('id="recordings-modal"')[1].split("</form>")[0]
    assert "data-nw-renew-version" in dialog
    return re.search(r'type="hidden" name="version" value="([0-9a-f]+)"', dialog)[1]


def test_the_later_of_two_saves_notices_the_first_and_replaces_it_only_the_second_time(
    client: TestClient, settings: Settings, db_session: Session, editor: User, played: Setlist
) -> None:
    """Two windows are open; the second save is told of the first and has to be repeated (#1300)."""
    log_in(client, editor, settings)
    url = f"{BASE}/{played.id}/recordings"
    before = version_in_dialog(client.get(f"{BASE}/{played.id}").text)

    client.post(url, data={"url": [VIDEO, PLAYLIST], "version": before})
    both = [{"label": None, "url": VIDEO}, {"label": None, "url": PLAYLIST}]
    db_session.refresh(played)
    assert played.recordings == both

    late = {"label": ["Meine"], "url": [VIDEO]}
    page = client.post(url, data=late | {"version": before}).text
    db_session.refresh(played)
    assert played.recordings == both
    # The dialog opens again with the lines typed and takes the new version of this page
    assert "Jemand hat inzwischen gespeichert." in page
    assert 'data-field="version"' in page
    assert version_in_dialog(page) != before

    client.post(url, data=late | {"version": version_in_dialog(page)})
    db_session.refresh(played)
    assert played.recordings == [{"label": "Meine", "url": VIDEO}]


def test_recordings_keep_what_others_changed_on_the_setlist(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """As in the API the version covers the whole setlist; without one the dialog saves at once.
    Either way only the recordings are written (#1300)."""
    setlist = make_setlist(db_session, group, "Konzert")
    log_in(client, editor, settings)
    url = f"{BASE}/{setlist.id}/recordings"
    before = version_in_dialog(client.get(f"{BASE}/{setlist.id}").text)
    setlist.name = "Sommerkonzert"
    db_session.commit()

    page = client.post(url, data={"url": [VIDEO], "version": before}).text
    assert "Jemand hat inzwischen gespeichert." in page
    db_session.refresh(setlist)
    assert setlist.recordings == []

    client.post(url, data={"url": [VIDEO]})
    db_session.refresh(setlist)
    assert (setlist.name, setlist.recordings) == ("Sommerkonzert", [{"label": None, "url": VIDEO}])


def test_form_refuses_a_script_address_and_keeps_the_old_list(
    client: TestClient, settings: Settings, db_session: Session, editor: User, played: Setlist
) -> None:
    """A refused line comes back as a red message at its field, nothing is saved."""
    log_in(client, editor, settings)
    response = client.post(
        f"{BASE}/{played.id}/recordings",
        data={"label": ["", ""], "url": [VIDEO, "javascript:alert(1)"]},
        follow_redirects=True,
    )
    assert response.status_code == 200
    # The second line is the faulty one, the form marks exactly that field
    assert 'data-field="url#1"' in response.text
    db_session.refresh(played)
    assert played.recordings == [{"label": "Mitschnitt", "url": VIDEO}]


def test_other_edit_routes_stay_locked_for_a_played_setlist(
    client: TestClient, settings: Settings, editor: User, played: Setlist
) -> None:
    """Only the recordings are the exception: edit page and save are still 409."""
    log_in(client, editor, settings)
    assert client.get(f"{BASE}/{played.id}/edit").status_code == 409
    saved = client.post(f"{BASE}/{played.id}/edit", data={"name": "Neu", "kind": "event"})
    assert saved.status_code == 409


def test_a_plain_member_may_read_but_not_set_the_recordings(
    client: TestClient, settings: Settings, db_session: Session, member: User, played: Setlist
) -> None:
    """Everyone with access sees the links, the right to edit the setlist is needed to set them."""
    log_in(client, member, settings)
    page = client.get(f"{BASE}/{played.id}/print?aufnahmen=1").text
    assert 'href="https://video.example/watch?v=konzert&amp;t=5"' in page
    denied = client.post(f"{BASE}/{played.id}/recordings", data={"url": [PLAYLIST]})
    assert denied.status_code == 403
    db_session.refresh(played)
    assert played.recordings == [{"label": "Mitschnitt", "url": VIDEO}]


def test_setlist_of_another_group_is_unknown(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """An editor of one group neither reads nor changes the recordings of another group (404)."""
    foreign_group = make_group(db_session, "fremd", "Brassband Musterhausen")
    foreign = make_setlist(
        db_session, foreign_group, "Fremdes Konzert", recordings=[{"label": None, "url": VIDEO}]
    )
    log_in(client, editor, settings)
    assert (
        client.post(
            f"/g/fremd/setlists/{foreign.id}/recordings", data={"url": [PLAYLIST]}
        ).status_code
        == 404
    )
    # The own group does not know the id either
    assert (
        client.post(f"{BASE}/{foreign.id}/recordings", data={"url": [PLAYLIST]}).status_code == 404
    )
    db_session.refresh(foreign)
    assert foreign.recordings == [{"label": None, "url": VIDEO}]


# --- pages: section, dialog, list symbol, share form -----------------------------------------


def test_setlist_page_shows_the_links_for_everybody_without_a_player(
    client: TestClient, settings: Settings, member: User, played: Setlist
) -> None:
    """A member sees the links (new tab, no referrer) but neither the dialog nor a player."""
    log_in(client, member, settings)
    page = client.get(f"{BASE}/{played.id}").text
    assert 'id="aufnahmen"' in page
    assert (
        '<a href="https://video.example/watch?v=konzert&amp;t=5" target="_blank" '
        'rel="noopener noreferrer">' in page
    )
    assert "Mitschnitt" in page
    assert "recordings-modal" not in page
    for player in ("<audio", "<video", "<iframe"):
        assert player not in page


def test_editor_gets_the_dialog_with_the_lines_and_an_empty_one_even_when_played(
    client: TestClient, settings: Settings, editor: User, played: Setlist
) -> None:
    """The played setlist stays locked except for the recordings: the dialog has the saved line
    and one empty line (so it works without script), posts to the recordings route."""
    log_in(client, editor, settings)
    page = client.get(f"{BASE}/{played.id}").text
    assert 'data-bs-target="#recordings-modal"' in page
    assert f'action="{BASE}/{played.id}/recordings"' in page
    # The saved line, the empty one and the copy in the <template> the script clones
    assert page.count('name="url"') == 3
    assert page.count('name="label"') == 3
    assert page.split("<template")[0].count('name="url"') == 2
    assert 'value="Mitschnitt"' in page
    assert "js/setlist-recordings.js" in page
    assert "Gespielt am" in page


def test_setlist_without_recordings_shows_nothing_to_members_and_a_trigger_to_editors(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    member: User,
) -> None:
    """No section for a reader, "Aufnahme hinzufügen" for a writer, on a planned setlist."""
    setlist = make_setlist(db_session, group, "Frühlingskonzert")
    log_in(client, member, settings)
    assert 'id="aufnahmen"' not in client.get(f"{BASE}/{setlist.id}").text
    log_in(client, editor, settings)
    page = client.get(f"{BASE}/{setlist.id}").text
    assert 'id="aufnahmen"' in page
    assert "Aufnahme hinzufügen" in page


def test_setlist_list_marks_the_setlists_with_recordings(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    played: Setlist,
) -> None:
    """A small symbol with a text for screen readers, only on the setlist that has recordings."""
    make_setlist(db_session, group, "Ohne Mitschnitt")
    log_in(client, member, settings)
    page = client.get(BASE).text
    assert page.count("nw-recordings-mark") == 1
    assert "Mit Aufnahmen" in page


def test_my_folder_lists_the_recordings_of_the_setlist(
    client: TestClient, settings: Settings, member: User, played: Setlist
) -> None:
    """ "Meine Mappe" shows the links, editing is left to the page of the setlist."""
    log_in(client, member, settings)
    page = client.get(f"/g/beispiel/folder/{played.id}").text
    assert 'target="_blank" rel="noopener noreferrer"' in page
    assert "video.example/watch" in page
    assert "recordings-modal" not in page


def test_share_form_offers_the_recordings_option_and_names_the_choice_of_a_link(
    client: TestClient, settings: Settings, editor: User, played: Setlist
) -> None:
    """The checkbox is off, and a created link says whether it shows the recordings."""
    log_in(client, editor, settings)
    page = client.get(f"{BASE}/{played.id}").text
    assert 'name="show_recordings"' in page
    assert 'name="show_recordings" id="show_recordings" value="1" aria-describedby' in page
    assert "checked" not in page.split('name="show_recordings"')[1].split(">")[0]
    client.post(f"{BASE}/{played.id}/share", data={"show_recordings": "1"})
    assert "Die öffentliche Seite zeigt die Aufnahmen." in client.get(f"{BASE}/{played.id}").text
    client.post(f"{BASE}/{played.id}/share", data={})
    assert "zeigt die Aufnahmen nicht" in client.get(f"{BASE}/{played.id}").text


# --- print view and share link ---------------------------------------------------------------


def test_print_view_adds_the_recordings_only_with_the_option(
    client: TestClient, settings: Settings, member: User, played: Setlist
) -> None:
    """The option "Aufnahmen" also prints the own recordings, label first."""
    log_in(client, member, settings)
    url = f"{BASE}/{played.id}/print?variante=musiker"
    assert "video.example" not in client.get(url).text
    with_links = client.get(f"{url}&aufnahmen=1").text
    assert 'class="recording" href="https://video.example/watch?v=konzert&amp;t=5"' in with_links
    assert "Mitschnitt" in with_links


def test_share_link_shows_the_recordings_only_when_chosen(
    client: TestClient, settings: Settings, db_session: Session, editor: User, played: Setlist
) -> None:
    """Default is off, the choice belongs to the link and a new link starts again at off."""
    log_in(client, editor, settings)
    client.post(f"{BASE}/{played.id}/share", data={})
    db_session.refresh(played)
    assert played.share_show_recordings is False
    assert "video.example" not in client.get(f"/s/{played.share_token}").text

    client.post(f"{BASE}/{played.id}/share", data={"show_recordings": "1"})
    db_session.refresh(played)
    assert played.share_show_recordings is True
    assert "video.example/watch" in client.get(f"/s/{played.share_token}").text

    client.post(f"{BASE}/{played.id}/share", data={})
    db_session.refresh(played)
    assert played.share_show_recordings is False
    assert "video.example" not in client.get(f"/s/{played.share_token}").text


def test_revoking_the_share_link_resets_the_choice(db_session: Session, played: Setlist) -> None:
    """A revoked link takes its choice with it."""
    grant_share(db_session, played, None, show_recordings=True)
    revoke_share(db_session, played)
    assert played.share_show_recordings is False


# --- API and sync ----------------------------------------------------------------------------


def test_api_reads_the_recordings_in_detail_and_list(
    client: TestClient, idp: FakeIdp, member: User, played: Setlist
) -> None:
    """Members read the list on the setlist and in the overview."""
    headers = auth(idp, member)
    detail = client.get(f"{API}/setlists/{played.id}", headers=headers).json()
    assert detail["recordings"] == [{"label": "Mitschnitt", "url": VIDEO}]
    listed = client.get(f"{API}/setlists", headers=headers).json()["items"]
    assert listed[0]["recordings"] == [{"label": "Mitschnitt", "url": VIDEO}]


def test_api_changes_only_the_recordings_of_a_played_setlist(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, played: Setlist
) -> None:
    """PUT with unchanged details sets, replaces and clears; left out keeps; more is 409."""
    headers = auth(idp, editor)
    url = f"{API}/setlists/{played.id}"
    details = {"name": played.name, "kind": "event"}

    changed = client.put(
        url,
        json={
            **details,
            "recordings": [{"label": "Teil 1", "url": VIDEO}, {"url": PLAYLIST}],
            **seen(client, url, headers),
        },
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["recordings"] == [
        {"label": "Teil 1", "url": VIDEO},
        {"label": None, "url": PLAYLIST},
    ]
    assert changed.json()["status"] == "played"

    details = {**details, **seen(client, url, headers)}
    kept = client.put(url, json=details, headers=headers)
    assert kept.status_code == 200
    assert len(kept.json()["recordings"]) == 2

    # Anything beyond the recordings is still refused, and nothing is saved then
    renamed = client.put(url, json={**details, "name": "Anders", "recordings": []}, headers=headers)
    assert renamed.status_code == 409
    with_entries = client.put(
        url, json={**details, "entries": [], "recordings": []}, headers=headers
    )
    assert with_entries.status_code == 409
    db_session.refresh(played)
    assert len(played.recordings) == 2 and len(played.entries) == 1

    cleared = client.put(url, json={**details, "recordings": []}, headers=headers)
    assert cleared.status_code == 200 and cleared.json()["recordings"] == []


@pytest.mark.parametrize(
    "recordings",
    [
        [{"url": "javascript:alert(1)"}],
        [{"label": "Teil 1", "url": ""}],
        [{"url": VIDEO}] * (MAX_RECORDINGS + 1),
        [{"label": "x" * (MAX_LABEL_LENGTH + 1), "url": VIDEO}],
    ],
)
def test_api_refuses_invalid_recordings(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    editor: User,
    played: Setlist,
    recordings: list,
) -> None:
    """Bad addresses, empty ones, too many and long labels are 422 and change nothing."""
    response = client.put(
        f"{API}/setlists/{played.id}",
        json={
            "name": played.name,
            "kind": "event",
            "recordings": recordings,
            **seen(client, f"{API}/setlists/{played.id}", auth(idp, editor)),
        },
        headers=auth(idp, editor),
    )
    assert response.status_code == 422
    db_session.refresh(played)
    assert played.recordings == [{"label": "Mitschnitt", "url": VIDEO}]


def test_api_planned_setlist_saves_details_entries_and_recordings_together(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, group: Group
) -> None:
    """On a planned setlist the recordings are one more part of the normal save."""
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    response = client.put(
        f"{API}/setlists/{setlist.id}",
        json={
            "name": "Frühjahr",
            "kind": "event",
            "recordings": [{"url": VIDEO}],
            **seen(client, f"{API}/setlists/{setlist.id}", auth(idp, editor)),
        },
        headers=auth(idp, editor),
    )
    assert response.status_code == 200
    db_session.refresh(setlist)
    assert (setlist.name, setlist.recordings) == ("Frühjahr", [{"label": None, "url": VIDEO}])


def test_api_creates_a_setlist_with_its_recordings(
    client: TestClient, idp: FakeIdp, editor: User
) -> None:
    """The recordings sent with a new setlist are stored and come back (#1235)."""
    response = client.post(
        f"{API}/setlists",
        json={
            "name": "Konzert",
            "kind": "event",
            "recordings": [{"label": "Teil 1", "url": VIDEO}],
        },
        headers=auth(idp, editor),
    )
    assert response.status_code == 201
    assert response.json()["recordings"] == [{"label": "Teil 1", "url": VIDEO}]


@pytest.mark.parametrize(("kind", "url"), [("event", "javascript:alert(1)"), ("repertoire", VIDEO)])
def test_api_creates_nothing_with_refused_recordings(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, kind: str, url: str
) -> None:
    """A bad address and a folder with recordings are 422, no setlist stays behind (#1235)."""
    response = client.post(
        f"{API}/setlists",
        json={"name": "Neu", "kind": kind, "recordings": [{"url": url}]},
        headers=auth(idp, editor),
    )
    assert response.status_code == 422
    assert db_session.scalar(select(Setlist.id).where(Setlist.name == "Neu")) is None


def test_a_plain_member_may_not_write_recordings_through_the_api(
    client: TestClient, idp: FakeIdp, member: User, played: Setlist
) -> None:
    """Writing needs the right to edit setlists."""
    response = client.put(
        f"{API}/setlists/{played.id}",
        json={
            "name": played.name,
            "kind": "event",
            "recordings": [],
            **seen(client, f"{API}/setlists/{played.id}", auth(idp, member)),
        },
        headers=auth(idp, member),
    )
    assert response.status_code == 403


def test_a_change_of_the_recordings_reaches_the_offline_sync(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, played: Setlist
) -> None:
    """The setlist gets a new change number, so the next sync delivers it with its recordings."""
    headers = auth(idp, editor)
    full = client.get(f"{API}/sync", headers=headers).json()
    assert [s["recordings"] for s in full["setlists"]] == [[{"label": "Mitschnitt", "url": VIDEO}]]
    before = played.change_seq

    client.put(
        f"{API}/setlists/{played.id}",
        json={
            "name": played.name,
            "kind": "event",
            "recordings": [{"url": PLAYLIST}],
            **seen(client, f"{API}/setlists/{played.id}", headers),
        },
        headers=headers,
    )
    db_session.refresh(played)
    assert played.change_seq > before
    delta = client.get(f"{API}/sync", params={"since": full["cursor"]}, headers=headers).json()
    assert [s["recordings"] for s in delta["setlists"]] == [[{"label": None, "url": PLAYLIST}]]


def test_reading_the_setlist_of_another_group_through_the_api_is_404(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User
) -> None:
    """The recordings of a foreign group are as unknown as its setlist."""
    foreign_group = make_group(db_session, "fremd", "Brassband Musterhausen")
    foreign = make_setlist(db_session, foreign_group, "Fremdes Konzert")
    assert client.get(f"{API}/setlists/{foreign.id}", headers=auth(idp, editor)).status_code == 404


# --- account export and import ---------------------------------------------------------------


def rewrite_recordings(archive: Path, recordings: object) -> None:
    """Replaces the recordings of every setlist in an export, as a hand-edited file would.

    :param archive: ZIP of the export, changed in place.
    :param recordings: New value of ``recordings``.
    """
    with zipfile.ZipFile(archive) as source:
        files = {name: source.read(name) for name in source.namelist()}
    data = json.loads(files["export.json"])
    for group in data["groups"]:
        for setlist in group["setlists"]:
            setlist["recordings"] = recordings
    files["export.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(archive, "w") as target:
        for name, content in files.items():
            target.writestr(name, content)


def test_account_round_trip_keeps_the_recordings_and_drops_broken_lines(
    db_session: Session, settings: Settings
) -> None:
    """Recordings and the share choice travel with the export; a script address is dropped."""
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db_session, "orchester", "Orchester", account)
    add_member(db_session, group, owner, Role.EDITOR)
    setlist = make_setlist(
        db_session,
        group,
        "Jahreskonzert",
        recordings=[{"label": "Teil 1", "url": VIDEO}],
        share_show_recordings=True,
    )
    archive = exported_archive(db_session, settings, account)
    exported = json.loads(zipfile.ZipFile(archive).read("export.json"))["groups"][0]["setlists"]
    assert exported[0]["recordings"] == [{"label": "Teil 1", "url": VIDEO}]
    assert setlist.share_show_recordings is True

    first, _ = import_archive(db_session, settings, archive, [make_user(db_session, "Eins")])
    db_session.commit()
    copied = db_session.scalars(
        select(Setlist).join(Group).where(Group.account_id == first.id)
    ).one()
    assert copied.recordings == [{"label": "Teil 1", "url": VIDEO}]
    assert copied.share_show_recordings is True

    rewrite_recordings(archive, [{"url": "javascript:alert(1)"}, {"url": PLAYLIST}])
    second, _ = import_archive(db_session, settings, archive, [make_user(db_session, "Zwei")])
    db_session.commit()
    cleaned = db_session.scalars(
        select(Setlist).join(Group).where(Group.account_id == second.id)
    ).one()
    assert cleaned.recordings == [{"label": None, "url": PLAYLIST}]


def test_import_of_an_export_from_before_the_recordings_gives_an_empty_list(
    db_session: Session, settings: Settings
) -> None:
    """Exports without the keys import as setlists without recordings, share choice off."""
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db_session, "orchester", "Orchester", account)
    add_member(db_session, group, owner, Role.EDITOR)
    make_setlist(db_session, group, "Jahreskonzert")
    archive = exported_archive(db_session, settings, account)
    with zipfile.ZipFile(archive) as source:
        files = {name: source.read(name) for name in source.namelist()}
    data = json.loads(files["export.json"])
    for exported_group in data["groups"]:
        for setlist in exported_group["setlists"]:
            del setlist["recordings"]
            del setlist["share_show_recordings"]
    files["export.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(archive, "w") as target:
        for name, content in files.items():
            target.writestr(name, content)

    imported, _ = import_archive(db_session, settings, archive, [make_user(db_session, "Eins")])
    db_session.commit()
    copied = db_session.scalars(
        select(Setlist).join(Group).where(Group.account_id == imported.id)
    ).one()
    assert (copied.recordings, copied.share_show_recordings) == ([], False)


def test_a_repertoire_folder_starts_without_recordings(db_session: Session, group: Group) -> None:
    """The column has a default, so every way to create a setlist gets an empty list."""
    folder = Setlist(group_id=group.id, name="Mappe", kind=SetlistKind.REPERTOIRE)
    db_session.add(folder)
    db_session.commit()
    assert folder.recordings == []


def test_narrow_api_endpoint_replaces_only_the_recordings_of_a_played_setlist(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, played: Setlist
) -> None:
    """``PUT .../recordings`` takes just the list, leaves the details alone and bumps the sync."""
    url = f"{API}/setlists/{played.id}/recordings"
    before = played.change_seq
    played_name = played.name

    saved = client.put(
        url, json=[{"label": "Teil 1", "url": VIDEO}, {"url": PLAYLIST}], headers=auth(idp, editor)
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["status"] == "played"
    assert saved.json()["name"] == played_name
    assert saved.json()["recordings"] == [
        {"label": "Teil 1", "url": VIDEO},
        {"label": None, "url": PLAYLIST},
    ]
    db_session.refresh(played)
    assert played.change_seq > before

    cleared = client.put(url, json=[], headers=auth(idp, editor))
    assert cleared.status_code == 200 and cleared.json()["recordings"] == []


def test_narrow_api_endpoint_compares_the_version_if_one_is_sent(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, played: Setlist
) -> None:
    """The later of two lists is refused with the version of before, without one it counts."""
    headers = auth(idp, editor)
    url = f"{API}/setlists/{played.id}/recordings"
    read = client.get(f"{API}/setlists/{played.id}", headers=headers).json()["version"]

    first = client.put(url, params={"version": read}, json=[{"url": VIDEO}], headers=headers)
    late = client.put(url, params={"version": read}, json=[{"url": PLAYLIST}], headers=headers)
    assert first.status_code == 200, first.text
    assert late.status_code == 409, late.text
    assert late.json()["detail"]["code"] == "version_conflict"
    db_session.refresh(played)
    assert [line["url"] for line in played.recordings] == [VIDEO]

    again = client.put(
        url,
        params={"version": first.json()["version"]},
        json=[{"url": PLAYLIST}],
        headers=headers,
    )
    assert again.status_code == 200, again.text
    assert client.put(url, json=[], headers=headers).json()["recordings"] == []


@pytest.mark.parametrize(
    "recordings",
    [
        [{"url": "javascript:alert(1)"}],
        [{"label": "Teil 1", "url": ""}],
        [{"url": VIDEO}] * (MAX_RECORDINGS + 1),
    ],
)
def test_narrow_api_endpoint_refuses_invalid_recordings(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    editor: User,
    played: Setlist,
    recordings: list,
) -> None:
    """Bad addresses and too many lines are 422 and change nothing."""
    response = client.put(
        f"{API}/setlists/{played.id}/recordings", json=recordings, headers=auth(idp, editor)
    )
    assert response.status_code == 422
    db_session.refresh(played)
    assert played.recordings == [{"label": "Mitschnitt", "url": VIDEO}]


def test_narrow_api_endpoint_needs_the_right_to_write(
    client: TestClient, idp: FakeIdp, db_session: Session, member: User, played: Setlist
) -> None:
    """A plain member gets 403 and the list stays."""
    response = client.put(
        f"{API}/setlists/{played.id}/recordings",
        json=[{"url": PLAYLIST}],
        headers=auth(idp, member),
    )
    assert response.status_code == 403
    db_session.refresh(played)
    assert len(played.recordings) == 1


def test_recordings_are_for_events_not_for_repertoire_folders(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    editor: User,
    group: Group,
) -> None:
    """A folder has no recordings: the form route is 404, the API answers 422 (narrow endpoint and
    the general PUT), the page shows neither the section nor the dialog."""
    folder = Setlist(group_id=group.id, name="Marschmappe", kind=SetlistKind.REPERTOIRE)
    db_session.add(folder)
    db_session.commit()
    headers = auth(idp, editor)

    narrow = client.put(
        f"{API}/setlists/{folder.id}/recordings", json=[{"url": VIDEO}], headers=headers
    )
    general = client.put(
        f"{API}/setlists/{folder.id}",
        json={
            "name": "Marschmappe",
            "kind": "repertoire",
            "recordings": [{"url": VIDEO}],
            **seen(client, f"{API}/setlists/{folder.id}", headers),
        },
        headers=headers,
    )
    assert (narrow.status_code, general.status_code) == (422, 422)
    # Clearing is harmless and allowed
    assert (
        client.put(f"{API}/setlists/{folder.id}/recordings", json=[], headers=headers).status_code
        == 200
    )

    log_in(client, editor, settings)
    assert (
        client.post(
            f"/g/beispiel/setlists/{folder.id}/recordings", data={"url": [VIDEO]}
        ).status_code
        == 404
    )
    page = client.get(f"/g/beispiel/setlists/{folder.id}")
    assert page.status_code == 200
    assert 'id="recordings-modal"' not in page.text and 'id="aufnahmen"' not in page.text
    assert 'name="show_recordings"' not in page.text
    db_session.refresh(folder)
    assert folder.recordings == []
