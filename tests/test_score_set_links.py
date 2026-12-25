# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the publisher page and recording of a score set (#530): checking the addresses, form
and detail page, API, print view of a setlist, "Meine Mappe" and account export and import."""

import json
import zipfile
from datetime import date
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
from tutti.models import Group, Loan, RecipientKind, Role, ScoreSet, Setlist, User
from tutti.modules.noten.setlists.print_options import (
    recordings_toggle_query,
    resolve_print_options,
)
from tutti.modules.noten.setlists.service import grant_share, mark_played
from tutti.web_links import MAX_URL_LENGTH, InvalidUrlError, clean_url, display_url

BASE = "/g/beispiel/scores"
API = "/api/v1/g/beispiel/scores"
RECORDING = "https://video.example/watch?v=probe&t=12"
PUBLISHER = "https://verlag.example/noten/marsch"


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
    """Creates a score set with both links.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    score_set = make_score_set(db_session, group, "Marsch der Probe", archive_number="A-1")
    score_set.publisher_url = PUBLISHER
    score_set.recording_url = RECORDING
    db_session.commit()
    return score_set


@pytest.fixture
def setlist(db_session: Session, group: Group, score_set: ScoreSet) -> Setlist:
    """Creates a setlist with the score set.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :param score_set: Score set on the setlist.
    :return: The setlist.
    """
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    add_piece_entry(db_session, setlist, score_set)
    db_session.commit()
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


# --- checking addresses ----------------------------------------------------------------------


def test_clean_url_keeps_http_and_https_and_empties_blank_text() -> None:
    """Absolute web addresses stay as typed (trimmed), empty input means no link."""
    assert clean_url("  https://verlag.example/a?b=1  ") == "https://verlag.example/a?b=1"
    assert clean_url("HTTP://audio.example") == "HTTP://audio.example"
    assert clean_url("") is None
    assert clean_url(None) is None


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "data:text/html,<p>x</p>",
        "/g/beispiel/scores",
        "verlag.example/noten",
        "ftp://verlag.example/datei",
        "https://",
        "https://verlag.example/mit leerzeichen",
        "https://verlag.example/\nzeile",
        "https://[::1",
        "https://verlag.example/" + "a" * MAX_URL_LENGTH,
    ],
)
def test_clean_url_refuses_everything_but_web_addresses(value: str) -> None:
    """Scripts, relative paths, other schemes, spaces and overlong text are refused."""
    with pytest.raises(InvalidUrlError):
        clean_url(value)


def test_display_url_drops_scheme_www_and_trailing_slash() -> None:
    """The readable form is short enough for a printed list."""
    assert display_url("https://www.video.example/watch?v=1") == "video.example/watch?v=1"
    assert display_url("http://verlag.example/") == "verlag.example"
    assert display_url(None) == ""


# --- form and detail page --------------------------------------------------------------------


def test_form_stores_both_links_and_the_detail_page_opens_them_outside(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """Saved links appear on the score set and open in a new tab without access to the app."""
    log_in(client, editor, settings)
    response = client.post(
        BASE,
        data={"title": "Polka", "publisher_url": PUBLISHER, "recording_url": f" {RECORDING} "},
        follow_redirects=False,
    )
    assert response.status_code == 303
    score_set = db_session.scalars(select(ScoreSet)).one()
    assert (score_set.publisher_url, score_set.recording_url) == (PUBLISHER, RECORDING)

    page = client.get(response.headers["location"]).text
    assert f'href="{PUBLISHER}" target="_blank" rel="noopener noreferrer"' in page
    assert 'href="https://video.example/watch?v=probe&amp;t=12"' in page
    assert "Verlagsseite" in page and "Aufnahme" in page


def test_form_refuses_a_script_link_and_keeps_the_old_one(
    client: TestClient, settings: Settings, db_session: Session, editor: User, score_set: ScoreSet
) -> None:
    """A ``javascript:`` address shows the form with a message, nothing is saved."""
    log_in(client, editor, settings)
    response = client.post(
        f"{BASE}/{score_set.id}/edit",
        data={"title": "Marsch der Probe", "recording_url": "javascript:alert(1)"},
    )
    assert response.status_code == 400
    assert "http://" in response.text
    db_session.refresh(score_set)
    assert score_set.recording_url == RECORDING


def test_editing_with_empty_fields_clears_the_links(
    client: TestClient, settings: Settings, db_session: Session, editor: User, score_set: ScoreSet
) -> None:
    """The form always sends both fields, so emptying them removes the links."""
    log_in(client, editor, settings)
    response = client.post(
        f"{BASE}/{score_set.id}/edit", data={"title": "Marsch der Probe"}, follow_redirects=False
    )
    assert response.status_code == 303
    db_session.refresh(score_set)
    assert (score_set.publisher_url, score_set.recording_url) == (None, None)


# --- API -------------------------------------------------------------------------------------


def test_api_reads_and_changes_the_links_and_keeps_them_when_left_out(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, score_set: ScoreSet
) -> None:
    """GET shows both links; PUT without them keeps them, ``null`` or empty text clears."""
    headers = auth(idp, editor)
    url = f"{API}/{score_set.id}"
    detail = client.get(url, headers=headers).json()
    assert (detail["publisher_url"], detail["recording_url"]) == (PUBLISHER, RECORDING)
    listed = client.get(API, headers=headers).json()["items"][0]
    assert listed["recording_url"] == RECORDING

    kept = client.put(
        url, json={"title": "Marsch der Probe", "version": detail["version"]}, headers=headers
    )
    assert kept.status_code == 200
    db_session.refresh(score_set)
    assert (score_set.publisher_url, score_set.recording_url) == (PUBLISHER, RECORDING)

    changed = client.put(
        url,
        json={
            "title": "Marsch der Probe",
            "publisher_url": None,
            "recording_url": "",
            "version": kept.json()["version"],
        },
        headers=headers,
    )
    assert changed.status_code == 200
    db_session.refresh(score_set)
    assert (score_set.publisher_url, score_set.recording_url) == (None, None)


def test_api_refuses_a_link_that_is_no_web_address(
    client: TestClient, idp: FakeIdp, db_session: Session, editor: User, score_set: ScoreSet
) -> None:
    """Anything but http and https is 422 and changes nothing."""
    headers = auth(idp, editor)
    url = f"{API}/{score_set.id}"
    response = client.put(
        url,
        json={
            "title": "Marsch der Probe",
            "recording_url": "javascript:alert(1)",
            **seen(client, url, headers),
        },
        headers=headers,
    )
    assert response.status_code == 422
    db_session.refresh(score_set)
    assert score_set.recording_url == RECORDING


# --- print view of a setlist -----------------------------------------------------------------


def test_print_view_adds_recordings_only_when_asked(
    client: TestClient, settings: Settings, member: User, setlist: Setlist
) -> None:
    """Without ``aufnahmen=1`` no link; with it the link is printed, readable and clickable."""
    log_in(client, member, settings)
    url = f"/g/beispiel/setlists/{setlist.id}/print"
    plain = client.get(f"{url}?variante=musiker").text
    with_links = client.get(f"{url}?variante=musiker&aufnahmen=1").text
    assert "video.example/watch" not in plain
    assert 'href="?variante=musiker&amp;aufnahmen=1">Aufnahmen mitdrucken' in plain
    assert "Aufnahme: video.example/watch?v=probe&amp;t=12</a>" in with_links
    assert "Aufnahmen weglassen" in with_links
    # The publisher page belongs to the score set only
    assert "verlag.example" not in with_links


def test_shared_setlist_never_shows_recordings(
    client: TestClient, db_session: Session, setlist: Setlist
) -> None:
    """The public link has no switch and ignores ``aufnahmen``."""
    grant_share(db_session, setlist, None)
    page = client.get(f"/s/{setlist.share_token}?aufnahmen=1").text
    assert "video.example" not in page
    assert "Aufnahmen mitdrucken" not in page


def test_recordings_switch_keeps_variant_and_columns() -> None:
    """The switch only flips the links; a custom column choice stays ticked."""
    custom = resolve_print_options(None, True, ["duration", "composer"], recordings=True)
    assert recordings_toggle_query(custom) == "?anpassen=1&spalten=composer&spalten=duration"
    gema = resolve_print_options("gema", False, None)
    assert recordings_toggle_query(gema) == "?variante=gema&aufnahmen=1"


# --- Meine Mappe -----------------------------------------------------------------------------


def test_folder_shows_recordings_after_the_user_switches_them_on(
    client: TestClient, settings: Settings, db_session: Session, member: User, setlist: Setlist
) -> None:
    """The choice is stored for the user and holds on the next visit; switching off hides again."""
    log_in(client, member, settings)
    url = f"/g/beispiel/folder/{setlist.id}"
    before = client.get(url).text
    assert "Aufnahmen einblenden" in before
    assert RECORDING.replace("&", "&amp;") not in before

    response = client.post(
        f"{url}/recordings", data={"show": "1", "since": "kaputt"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == url
    db_session.refresh(member)
    assert member.show_recordings is True
    after = client.get(url).text
    assert 'href="https://video.example/watch?v=probe&amp;t=12" target="_blank"' in after
    assert "Aufnahmen ausblenden" in after

    kept = client.post(
        f"{url}/recordings", data={"show": "", "since": "2026-01-02"}, follow_redirects=False
    )
    assert kept.headers["location"] == f"{url}?since=2026-01-02"
    db_session.refresh(member)
    assert member.show_recordings is False


def test_folder_hides_the_switch_without_recordings(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    member: User,
    setlist: Setlist,
    score_set: ScoreSet,
) -> None:
    """A folder without any recording needs no switch."""
    score_set.recording_url = None
    db_session.commit()
    log_in(client, member, settings)
    assert "Aufnahmen einblenden" not in client.get(f"/g/beispiel/folder/{setlist.id}").text


def test_folder_switch_of_another_group_is_unknown(
    client: TestClient, settings: Settings, db_session: Session, setlist: Setlist
) -> None:
    """A member of another group gets 404 and their setting stays."""
    other = make_group(db_session, "fremd", "Brassband Musterhausen")
    stranger = make_user(db_session, "Fremde")
    add_member(db_session, other, stranger, Role.MEMBER)
    log_in(client, stranger, settings)
    response = client.post(f"/g/beispiel/folder/{setlist.id}/recordings", data={"show": "1"})
    assert response.status_code == 404
    db_session.refresh(stranger)
    assert stranger.show_recordings is False


# --- account export and import ---------------------------------------------------------------


def rewrite_links(archive: Path, recording: str) -> None:
    """Replaces the recording of every score set in an export, as a hand-edited file would.

    :param archive: ZIP of the export, changed in place.
    :param recording: New value of ``recording_url``.
    """
    with zipfile.ZipFile(archive) as source:
        files = {name: source.read(name) for name in source.namelist()}
    data = json.loads(files["export.json"])
    for group in data["groups"]:
        for score_set in group["score_sets"]:
            score_set["recording_url"] = recording
    files["export.json"] = json.dumps(data).encode()
    with zipfile.ZipFile(archive, "w") as target:
        for name, content in files.items():
            target.writestr(name, content)


def test_account_round_trip_keeps_links_and_drops_a_broken_one(
    db_session: Session, settings: Settings
) -> None:
    """Links travel with the export; an import with a script address drops it with a note."""
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db_session, "orchester", "Orchester", account)
    add_member(db_session, group, owner, Role.EDITOR)
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    score_set.publisher_url = PUBLISHER
    score_set.recording_url = RECORDING
    db_session.commit()
    archive = exported_archive(db_session, settings, account)

    first, _ = import_archive(db_session, settings, archive, [make_user(db_session, "Eins")])
    db_session.commit()
    copied = db_session.scalars(
        select(ScoreSet).join(Group).where(Group.account_id == first.id)
    ).one()
    assert (copied.publisher_url, copied.recording_url) == (PUBLISHER, RECORDING)

    rewrite_links(archive, "javascript:alert(1)")
    second, notes = import_archive(db_session, settings, archive, [make_user(db_session, "Zwei")])
    db_session.commit()
    broken = db_session.scalars(
        select(ScoreSet).join(Group).where(Group.account_id == second.id)
    ).one()
    assert (broken.publisher_url, broken.recording_url) == (PUBLISHER, None)
    assert any("Link übersprungen" in note for note in notes)


# --- played setlists -------------------------------------------------------------------------


def played_print(client: TestClient, setlist: Setlist) -> str:
    """Opens the print view of a setlist with the recordings switched on.

    :param client: Logged-in test client.
    :param setlist: The setlist.
    :return: The page.
    """
    return client.get(f"/g/beispiel/setlists/{setlist.id}/print?aufnahmen=1").text


def set_snapshot_recording(db: Session, setlist: Setlist, value: object) -> None:
    """Replaces the recording in every row of the played snapshot, as an account import could.

    :param db: Database session of the test.
    :param setlist: Played setlist.
    :param value: New value; ``...`` removes the key, as in snapshots from before #530.
    """
    rows = []
    for row in setlist.played_snapshot["rows"]:
        row = dict(row)
        if value is ...:
            row.pop("recording_url", None)
        else:
            row["recording_url"] = value
        rows.append(row)
    setlist.played_snapshot = {**setlist.played_snapshot, "rows": rows}
    db.commit()


def test_played_setlist_prints_the_recording_of_its_snapshot(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    member: User,
    setlist: Setlist,
    score_set: ScoreSet,
) -> None:
    """The snapshot keeps the link of the evening, even when the score set changes later."""
    mark_played(db_session, setlist)
    score_set.recording_url = "https://audio.example/neu"
    db_session.commit()
    log_in(client, member, settings)
    page = played_print(client, setlist)
    assert "Aufnahme: video.example/watch?v=probe&amp;t=12" in page
    assert "audio.example/neu" not in page


def test_played_setlist_from_before_the_links_prints_without_them(
    client: TestClient, settings: Settings, db_session: Session, member: User, setlist: Setlist
) -> None:
    """A snapshot without ``recording_url`` still opens, just without links."""
    mark_played(db_session, setlist)
    set_snapshot_recording(db_session, setlist, ...)
    log_in(client, member, settings)
    page = played_print(client, setlist)
    assert "Marsch der Probe" in page
    assert "Aufnahme:" not in page


@pytest.mark.parametrize("value", ["javascript:alert(1)", 42, "data:text/html,x"])
def test_played_setlist_drops_a_snapshot_link_that_is_no_web_address(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    member: User,
    setlist: Setlist,
    value: object,
) -> None:
    """A manipulated snapshot (e.g. from an account import) never puts a script into an href."""
    mark_played(db_session, setlist)
    set_snapshot_recording(db_session, setlist, value)
    log_in(client, member, settings)
    page = played_print(client, setlist)
    assert "Marsch der Probe" in page
    assert "javascript:" not in page and "data:text" not in page
    assert "Aufnahme:" not in page


def test_detail_page_has_two_columns_and_a_folded_note_form(
    client: TestClient, settings: Settings, editor: User, score_set: ScoreSet
) -> None:
    """The score set page splits into work area and side column (#732); the note input is folded."""
    log_in(client, editor, settings)
    page = client.get(f"{BASE}/{score_set.id}").text

    main, rest = page.split('class="nw-score-side"')
    side, history = rest.split('class="nw-score-history"')
    assert 'class="nw-score-layout"' in main and 'class="nw-score-main"' in main
    assert 'id="parts-heading"' in main
    for anchor in ("ausleihe", "notes-heading", "kauf"):
        assert f'id="{anchor}"' in side
    # history follows the side column in the markup: last on a phone, under the parts on desktop
    assert 'id="verlauf"' in history and 'id="verlauf"' not in side
    assert page.count("<h1") == 1
    # the note form is a modal (#760), opened by a button in a fixed action row
    assert 'data-bs-target="#note-modal"' in side
    assert 'class="modal fade" id="note-modal"' in side
    assert "nw-note-new" not in side and "<details" not in side
    assert side.index('data-bs-target="#note-modal"') < side.index('id="body"')


def test_detail_page_side_column_for_a_plain_member(
    client: TestClient, settings: Settings, db_session: Session, member: User, score_set: ScoreSet
) -> None:
    """A member without noten.schreiben keeps loans and notes aside, but no purchase or history."""
    db_session.add(
        Loan(
            group_id=score_set.group_id,
            kind="noten.score_set",
            object_id=score_set.id,
            recipient_kind=RecipientKind.TEXT,
            recipient_name="Testkapelle",
            issued_on=date(2026, 1, 1),
        )
    )
    db_session.commit()
    log_in(client, member, settings)
    page = client.get(f"{BASE}/{score_set.id}").text

    assert 'class="nw-score-side"' in page
    side = page.split('class="nw-score-side"')[1]
    assert 'id="ausleihe"' in side
    assert 'id="notes-heading"' in side
    assert 'data-bs-target="#note-modal"' in side
    assert 'id="kauf"' not in side
    assert 'id="verlauf"' not in page and "nw-score-history" not in page
