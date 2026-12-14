# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for GET /api/v1/g/{slug}/changes, the delta sync of the offline folder of the app."""

import dataclasses
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_piece_entry, make_group, make_score_set, make_setlist
from tests.test_my_folder import add_part
from tutti.config import Settings
from tutti.models import Group, Role, ScoreSet, SyncDeletion
from tutti.models.base import utc_now
from tutti.modules.noten.setlists.types import rename_type, setlist_types
from tutti.modules.noten.sync import api as sync_api
from tutti.modules.noten.sync.service import CHANGES_RETENTION

URL = "/api/v1/g/beispiel/changes"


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

    body = sync(client, headers)

    assert body["full"] is True and body["has_more"] is False
    assert [s["id"] for s in body["score_sets"]] == [str(score_set.id)]
    file = body["score_sets"][0]["files"][0]
    assert file["sha256"] == part.sha256 and file["size_bytes"] == part.size_bytes
    assert file["download_path"].endswith(f"/scores/{score_set.id}/files/{part.id}")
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
            score_set_ids=[gone, *page.score_set_ids],
            setlist_ids=[gone, *page.setlist_ids],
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
