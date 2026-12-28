# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for GET /api/v1/g/{slug}/sync, the delta sync of the offline folder of the app."""

import dataclasses
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.test_my_folder import add_part
from tutti.change_sync import CHANGES_RETENTION
from tutti.config import Settings
from tutti.groups.roles import set_standard_role
from tutti.links.service import links_for
from tutti.models import Group, Instrument, Role, ScoreSet, SyncDeletion
from tutti.models.base import utc_now
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.setlists.types import rename_type, setlist_types
from tutti.modules.noten.sync import api as sync_api

URL = "/api/v1/g/beispiel/sync"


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
    """Creates the group of the tests.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def headers(idp: FakeIdp, db_session: Session, group: Group) -> dict[str, str]:
    """Token header of a member of the group.

    :param idp: Fake IdP.
    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: Authorization header.
    """
    api_member(db_session, group)
    return bearer(idp.token())


def sync(client: TestClient, headers: dict[str, str], since: str | None = None, **params) -> dict:
    """Calls the changes endpoint.

    :param client: Test client.
    :param headers: Token header.
    :param since: Cursor or ``None`` for a full sync.
    :param params: Further query parameters.
    :return: The JSON answer.
    """
    query = {**params, **({"since": since} if since else {})}
    response = client.get(URL, headers=headers, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def test_full_sync_lists_everything_with_checksums(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    settings: Settings,
    group: Group,
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    part = add_part(db_session, settings, score_set, "Trompete in B", 1, 1)
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, score_set)
    # Read before the sync, the first call creates the short link and numbers the score set again
    detail = client.get(URL.replace("/sync", f"/scores/{score_set.id}"), headers=headers).json()

    body = sync(client, headers)

    assert body["full"] is True and body["has_more"] is False
    assert [s["id"] for s in body["score_sets"]] == [str(score_set.id)]
    file = body["score_sets"][0]["files"][0]
    assert file["sha256"] == part.sha256 and file["size_bytes"] == part.size_bytes
    assert file["download_path"].endswith(f"/scores/{score_set.id}/files/{part.id}")
    # The score set and the folder name the same checksum, so no file is loaded twice (#1064)
    assert detail["files"][0]["sha256"] == part.sha256
    assert [s["id"] for s in body["setlists"]] == [str(setlist.id)]
    assert body["setlists"][0]["rows"][0]["title"] == "Marsch"
    assert body["deleted"] == []
    # Nothing happened since: the next call is empty
    again = sync(client, headers, body["cursor"])
    assert again == {**again, "score_sets": [], "setlists": [], "deleted": [], "full": False}


def test_delta_brings_changes_new_files_and_deletions(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    settings: Settings,
    group: Group,
) -> None:
    kept = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    gone = make_score_set(db_session, group, "Walzer", archive_number="A-2")
    untouched = make_score_set(db_session, group, "Polka", archive_number="A-3")
    setlist = make_setlist(db_session, group)
    cursor = sync(client, headers)["cursor"]

    add_part(db_session, settings, kept, "Trompete in B", 2, 1)
    db_session.delete(gone)
    db_session.delete(setlist)
    db_session.commit()
    body = sync(client, headers, cursor)

    assert [s["id"] for s in body["score_sets"]] == [str(kept.id)]
    assert len(body["score_sets"][0]["files"]) == 1
    assert {(d["kind"], d["id"]) for d in body["deleted"]} == {
        ("score_set", str(gone.id)),
        ("setlist", str(setlist.id)),
    }
    assert str(untouched.id) not in str(body)


def test_piece_change_reaches_score_set_and_setlist(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, score_set)
    cursor = sync(client, headers)["cursor"]

    score_set.piece.title = "Neuer Marsch"
    db_session.commit()
    body = sync(client, headers, cursor)

    assert body["score_sets"][0]["piece"]["title"] == "Neuer Marsch"
    assert body["setlists"][0]["rows"][0]["title"] == "Neuer Marsch"


def test_a_new_archive_number_reaches_the_setlists(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    """The lines of a setlist show the number, but not the place of the sheets (#1084)."""
    score_set = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, score_set)
    cursor = sync(client, headers)["cursor"]

    score_set.storage_location = "Schrank 2"
    db_session.commit()
    moved = sync(client, headers, cursor)
    score_set.archive_number = "B-7"
    db_session.commit()
    renumbered = sync(client, headers, moved["cursor"])

    assert (len(moved["score_sets"]), moved["setlists"]) == (1, [])
    assert renumbered["setlists"][0]["rows"][0]["archive_number"] == "B-7"


def test_pages_follow_each_other_without_gaps(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    created = {str(make_score_set(db_session, group, f"Stück {n}").id) for n in range(5)}

    seen, cursor, calls = set(), None, 0
    while True:
        body = sync(client, headers, cursor, limit=2)
        seen |= {s["id"] for s in body["score_sets"]}
        cursor, calls = body["cursor"], calls + 1
        if not body["has_more"]:
            break

    assert seen == created and calls == 3


def test_change_during_full_sync_arrives_with_the_next_delta(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    first = make_score_set(db_session, group, "A")
    make_score_set(db_session, group, "B")
    page = sync(client, headers, limit=1)
    db_session.delete(first)
    db_session.commit()

    rest = sync(client, headers, page["cursor"], limit=10)
    delta = sync(client, headers, rest["cursor"])

    assert rest["full"] is True
    assert ("score_set", str(first.id)) in {(d["kind"], d["id"]) for d in delta["deleted"]}


def test_expired_deletion_during_full_sync_starts_it_again(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    """The deletion happened after the start and its record is gone: the pages would miss it."""
    first = make_score_set(db_session, group, "A")
    make_score_set(db_session, group, "B")
    page = sync(client, headers, limit=1)
    db_session.delete(first)
    db_session.commit()
    db_session.execute(
        update(SyncDeletion).values(deleted_at=utc_now() - CHANGES_RETENTION - timedelta(days=1))
    )
    db_session.commit()

    response = client.get(URL, headers=headers, params={"since": page["cursor"]})

    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "cursor_expired"


def test_old_or_unknown_cursor_asks_for_a_full_sync(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    gone = make_score_set(db_session, group, "Alt")
    cursor = sync(client, headers)["cursor"]
    db_session.delete(gone)
    db_session.commit()
    db_session.execute(
        update(SyncDeletion).values(deleted_at=utc_now() - CHANGES_RETENTION - timedelta(days=1))
    )
    db_session.commit()

    expired = client.get(URL, headers=headers, params={"since": cursor})
    garbage = client.get(URL, headers=headers, params={"since": "kein-cursor"})

    for response in (expired, garbage):
        assert response.status_code == 410
        assert response.json()["detail"]["code"] == "cursor_expired"
    assert db_session.scalars(select(SyncDeletion)).all() == []


def test_changes_of_another_group_stay_out(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    group: Group,
) -> None:
    other = make_group(db_session, "musterhausen")
    cursor = sync(client, headers)["cursor"]
    make_score_set(db_session, other, "Fremd")

    assert sync(client, headers, cursor)["score_sets"] == []


def test_part_download_supports_ranges(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    settings: Settings,
    group: Group,
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    part = add_part(db_session, settings, score_set, "Trompete in B", 1, 1)
    path = f"/api/v1/g/beispiel/scores/{score_set.id}/files/{part.id}"

    whole = client.get(path, headers=headers)
    rest = client.get(path, headers={**headers, "Range": "bytes=100-"})

    assert rest.status_code == 206
    assert rest.content == whole.content[100:]


def test_change_numbers_grow_per_group(db_session: Session, group: Group) -> None:
    first = make_score_set(db_session, group, "A")
    second = make_score_set(db_session, group, "B")
    db_session.refresh(first)
    db_session.refresh(second)
    db_session.refresh(group)

    assert 0 < first.change_seq < second.change_seq == group.change_seq
    assert db_session.scalar(select(ScoreSet.change_seq).where(ScoreSet.id == second.id)) > 0


def test_editor_role_is_not_needed(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    api_member(db_session, group, Role.MEMBER)

    assert client.get(URL, headers=bearer(idp.token())).status_code == 200


def test_object_deleted_while_loading_is_skipped(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    group: Group,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    gone = uuid.uuid4()
    original = sync_api.changes_since

    def with_a_vanished_object(*args, **kwargs):
        """Reads the page and adds ids that no longer exist, as after a concurrent delete.

        :param args: Arguments of ``changes_since``.
        :param kwargs: Keyword arguments of ``changes_since``.
        :return: The page with the extra ids.
        """
        page = original(*args, **kwargs)
        return dataclasses.replace(
            page,
            changed={kind: [gone, *page.ids(kind)] for kind in ("score_set", "setlist")},
        )

    monkeypatch.setattr(sync_api, "changes_since", with_a_vanished_object)

    body = sync(client, headers)

    assert [s["id"] for s in body["score_sets"]] == [str(score_set.id)]
    assert body["setlists"] == []


def test_renaming_a_setlist_type_reaches_its_setlists(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    setlist = make_setlist(db_session, group)
    other = make_setlist(db_session, group, "Probe 1", type=setlist_types(db_session, group)[1])
    cursor = sync(client, headers)["cursor"]

    rename_type(db_session, setlist.type, "Galakonzert")
    db_session.commit()
    body = sync(client, headers, cursor)

    assert [s["id"] for s in body["setlists"]] == [str(setlist.id)]
    assert str(other.id) not in str(body)
    assert body["setlists"][0]["type_name"] == "Galakonzert"


def test_new_own_instrument_asks_for_a_full_sync(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    headers: dict[str, str],
) -> None:
    """An instrument added to the profile makes its parts ``own`` on the device (#1062)."""
    score_set = make_score_set(db_session, group, "Marsch")
    add_part(db_session, settings, score_set, "Tenorhorn", None, 1)
    full = sync(client, headers)
    assert full["score_sets"][0]["files"][0]["own"] is False

    instrument = db_session.scalars(select(Instrument).where(Instrument.name == "Tenorhorn")).one()
    added = client.post(
        "/api/v1/g/beispiel/profile/instruments",
        headers=headers,
        json={"instrument_id": str(instrument.id)},
    )
    assert added.status_code == 201, added.text

    assert client.get(URL, headers=headers, params={"since": full["cursor"]}).status_code == 410
    again = sync(client, headers)
    assert again["score_sets"][0]["files"][0]["own"] is True
    assert sync(client, headers, again["cursor"])["score_sets"] == []


def test_changed_rights_ask_for_a_full_sync(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Without ``noten.ausleihen`` the recipient of a loan goes from the device (#1062)."""
    membership = api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    score_set = make_score_set(db_session, group, "Marsch")
    lent = client.post(
        "/api/v1/g/beispiel/loans",
        headers=headers,
        json={
            "kind": "noten.score_set",
            "object_id": str(score_set.id),
            "recipient": "Erika Muster",
        },
    )
    assert lent.status_code == 201, lent.text
    full = sync(client, headers)
    assert full["score_sets"][0]["loan"]["recipient_name"] == "Erika Muster"

    set_standard_role(db_session, membership, Role.MEMBER)
    membership.roles = [each for each in membership.roles if each.key == "member"]
    db_session.commit()

    assert client.get(URL, headers=headers, params={"since": full["cursor"]}).status_code == 410
    assert sync(client, headers)["score_sets"][0]["loan"]["recipient_name"] is None


def test_cursor_of_another_group_is_refused(
    client: TestClient, db_session: Session, headers: dict[str, str]
) -> None:
    """A cursor only fits the group it was made for (#1062)."""
    other = make_group(db_session, "andere")
    api_member(db_session, other)
    foreign = client.get("/api/v1/g/andere/sync", headers=headers).json()["cursor"]
    assert client.get(URL, headers=headers, params={"since": foreign}).status_code == 410


def test_lost_app_admin_asks_for_a_full_sync(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The rights of an app admin come from the token, losing them counts as well (#1062)."""
    api_member(db_session, group)
    admin = bearer(idp.token(groups=["tutti-admins"]))
    score_set = make_score_set(db_session, group, "Marsch")
    lent = client.post(
        "/api/v1/g/beispiel/loans",
        headers=admin,
        json={
            "kind": "noten.score_set",
            "object_id": str(score_set.id),
            "recipient": "Erika Muster",
        },
    )
    assert lent.status_code == 201, lent.text
    full = sync(client, admin)
    assert full["score_sets"][0]["loan"]["recipient_name"] == "Erika Muster"

    member = bearer(idp.token())
    assert client.get(URL, headers=member, params={"since": full["cursor"]}).status_code == 410
    assert sync(client, member)["score_sets"][0]["loan"]["recipient_name"] is None


def test_rights_of_others_keep_the_cursor(
    client: TestClient, db_session: Session, group: Group, headers: dict[str, str]
) -> None:
    """A role given to somebody else starts no full sync on this device (#1062)."""
    cursor = sync(client, headers)["cursor"]
    other = add_member(db_session, group, make_user(db_session, "Andere Person"))
    set_standard_role(db_session, other, Role.EDITOR)
    db_session.commit()
    assert client.get(URL, headers=headers, params={"since": cursor}).status_code == 200


def test_score_set_getting_a_short_link_comes_again_with_its_code(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    """Opening a score set creates its code; the next delta lists it, a scan works offline."""
    score_set = make_score_set(db_session, group, "Marsch")
    make_score_set(db_session, group, "Polka")
    first = sync(client, headers)
    assert [s["short_code"] for s in first["score_sets"]] == [None, None]
    path = URL.replace("/sync", f"/scores/{score_set.id}")

    code = client.get(path, headers=headers).json()["short_code"]
    assert code
    body = sync(client, headers, first["cursor"])

    assert [(s["id"], s["short_code"]) for s in body["score_sets"]] == [(str(score_set.id), code)]
    # Opening it again changes nothing
    client.get(path, headers=headers)
    assert sync(client, headers, body["cursor"])["score_sets"] == []


def test_score_set_page_that_creates_the_code_lists_it_in_the_delta(
    client: TestClient, settings: Settings, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """The page in the browser creates the code as well, the apps hear of it the same way."""
    user = api_member(db_session, group).user
    headers = bearer(idp.token())
    score_set = make_score_set(db_session, group, "Marsch")
    first = sync(client, headers)
    log_in(client, user, settings)

    assert client.get(f"/g/beispiel/scores/{score_set.id}").status_code == 200
    body = sync(client, headers, first["cursor"])

    assert [s["id"] for s in body["score_sets"]] == [str(score_set.id)]
    assert body["score_sets"][0]["short_code"]


def test_codes_of_a_label_sheet_list_only_score_sets_that_had_none(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    """A sheet for the archive numbers the score sets with a new code, the others stay quiet."""
    coded, *plain = [make_score_set(db_session, group, name) for name in ("Marsch", "Polka", "Duo")]
    links_for(db_session, group.id, SCORE_SET_KIND, [coded.id])
    db_session.commit()
    full = sync(client, headers)
    assert {s["id"]: bool(s["short_code"]) for s in full["score_sets"]} == {
        str(coded.id): True,
        **{str(each.id): False for each in plain},
    }

    codes = links_for(db_session, group.id, SCORE_SET_KIND, [coded.id, *(p.id for p in plain)])
    db_session.commit()
    body = sync(client, headers, full["cursor"])

    assert {s["id"]: s["short_code"] for s in body["score_sets"]} == {
        str(each.id): codes[each.id] for each in plain
    }


def test_cursor_from_before_the_newest_field_asks_for_a_full_sync(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    group: Group,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the update an app loads the codes of labels that were printed long ago (#1339)."""
    score_set = make_score_set(db_session, group, "Marsch")
    links_for(db_session, group.id, SCORE_SET_KIND, [score_set.id])
    db_session.commit()
    with monkeypatch.context() as before:
        before.setattr("tutti.modules.noten.sync.service.NEWEST_FIELD", "")
        cursor = sync(client, headers)["cursor"]

    assert client.get(URL, headers=headers, params={"since": cursor}).status_code == 410
    assert sync(client, headers)["score_sets"][0]["short_code"]
