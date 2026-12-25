# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the module "Noten": search, details, downloads, writing and setlists."""

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.test_score_files import instrument_named, make_pdf
from tutti.config import Settings
from tutti.models import (
    Group,
    Instrument,
    MemberInstrument,
    Membership,
    Piece,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    SetlistStatus,
    User,
)
from tutti.modules.noten.scores.service import download_filename
from tutti.storage import score_set_directory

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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as; memberships set in the app stay.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


# --- reading ---------------------------------------------------------------------------------


def test_member_lists_and_searches_score_sets(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    make_score_set(db_session, group, "Böhmischer Traum", composer="Norbert Gälle")
    make_score_set(db_session, group, "Egerländer Musikantenmarsch", composer="Ernst Mosch")

    everything = client.get(f"{BASE}/scores", headers=auth(idp, member)).json()
    typo = client.get(f"{BASE}/scores", params={"q": "bohmischer"}, headers=auth(idp, member))

    assert everything["total"] == 2
    assert [i["piece"]["title"] for i in everything["items"]] == [
        "Böhmischer Traum",
        "Egerländer Musikantenmarsch",
    ]
    assert [i["piece"]["title"] for i in typo.json()["items"]] == ["Böhmischer Traum"]


def test_filters_and_paging(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    for number in range(12):
        make_score_set(db_session, group, f"Stück {number:02}", genre="Marsch")
    make_score_set(db_session, group, "Walzer", genre="Walzer", status=ScoreSetStatus.INCOMPLETE)

    marches = client.get(
        f"{BASE}/scores", params={"genre": "Marsch", "per_page": 10}, headers=auth(idp, member)
    ).json()
    second = client.get(
        f"{BASE}/scores",
        params={"genre": "Marsch", "per_page": 10, "page": 2},
        headers=auth(idp, member),
    ).json()
    incomplete = client.get(
        f"{BASE}/scores", params={"status": "incomplete"}, headers=auth(idp, member)
    ).json()

    assert (marches["total"], len(marches["items"]), len(second["items"])) == (12, 10, 2)
    assert [i["piece"]["title"] for i in incomplete["items"]] == ["Walzer"]


def test_search_ignores_score_sets_of_other_groups(
    client: TestClient, idp: FakeIdp, db_session: Session, member: User
) -> None:
    make_score_set(db_session, make_group(db_session, "fremd"), "Fremdes Stück")

    body = client.get(f"{BASE}/scores", headers=auth(idp, member)).json()

    assert body["total"] == 0


def test_detail_lists_parts_in_score_order_and_marks_own_ones(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    tmp_path: Path,
) -> None:
    score_set = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    trumpet = instrument_named(db_session, "Trompete")
    horn = instrument_named(db_session, "Horn")
    for instrument, tuning, part in (
        (horn, "F", None),
        (trumpet, "B", "2"),
        (trumpet, "B", "1"),
    ):
        db_session.add(
            ScoreFile(
                score_set_id=score_set.id,
                role=ScoreFileRole.PART,
                instrument_id=instrument.id,
                tuning=tuning,
                part=part,
                stored_name=f"{uuid.uuid4()}.pdf",
                sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                size_bytes=10,
                page_count=2,
            )
        )
    membership = db_session.scalar(select(Membership).where(Membership.user_id == member.id))
    db_session.add(MemberInstrument(membership_id=membership.id, instrument_id=trumpet.id))
    db_session.commit()

    body = client.get(f"{BASE}/scores/{score_set.id}", headers=auth(idp, member)).json()

    labels = [(f["label"], f["own"]) for f in body["files"]]
    fields = {f["label"]: (f["tuning"], f["part"]) for f in body["files"]}
    assert sorted(labels) == sorted(
        [("Horn in F", False), ("Trompete in B 1", True), ("Trompete in B 2", True)]
    )
    assert fields["Trompete in B 2"] == ("B", "2")
    assert fields["Horn in F"] == ("F", None)
    assert body["files"][0]["filename"].startswith("A-1_Marsch_")


def test_download_sends_the_pdf_with_a_server_made_name(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    settings: Settings,
) -> None:
    score_set = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    content = make_pdf(1)
    directory = score_set_directory(settings.data_dir, group.id, score_set.id)
    directory.mkdir(parents=True)
    (directory / "x.pdf").write_bytes(content)
    score_file = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.PART,
        instrument_id=instrument_named(db_session, "Horn").id,
        tuning="F",
        stored_name="x.pdf",
        sha256="a" * 64,
        size_bytes=len(content),
        page_count=1,
    )
    db_session.add(score_file)
    db_session.commit()

    response = client.get(
        f"{BASE}/scores/{score_set.id}/files/{score_file.id}", headers=auth(idp, member)
    )

    assert response.status_code == 200
    # Without metadata=true the API sends the stored bytes, sha256 and size_bytes describe them
    assert response.content == content
    assert response.headers["content-type"] == "application/pdf"
    assert download_filename(score_set, score_file) == "A-1_Marsch_Horn in F.pdf"
    assert "A-1_Marsch_Horn%20in%20F.pdf" in response.headers["content-disposition"]
    assert "stored_name" not in str(
        client.get(f"{BASE}/scores/{score_set.id}", headers=auth(idp, member)).json()
    )


def test_download_of_a_missing_file_is_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    score_set = make_score_set(db_session, group)
    score_file = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.OTHER,
        stored_name="weg.pdf",
        sha256="b" * 64,
        size_bytes=1,
        page_count=1,
    )
    db_session.add(score_file)
    db_session.commit()

    response = client.get(
        f"{BASE}/scores/{score_set.id}/files/{score_file.id}", headers=auth(idp, member)
    )

    assert response.status_code == 404


def test_module_switched_off_answers_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    group.enabled_modules = []
    db_session.commit()

    assert client.get(f"{BASE}/scores", headers=auth(idp, member)).status_code == 404
    assert client.get(f"{BASE}/setlists", headers=auth(idp, member)).status_code == 404


# --- writing score sets ----------------------------------------------------------------------


def test_too_long_duration_is_refused(
    client: TestClient, idp: FakeIdp, group: Group, editor: User
) -> None:
    """A duration the database cannot hold is a wrong value and no error of the server (#1085)."""
    response = client.post(
        f"{BASE}/scores",
        json={"title": "Alte Kameraden", "duration_seconds": 2**31},
        headers=auth(idp, editor),
    )

    assert response.status_code == 422


def test_duration_ends_at_999_minutes(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """More than the form shows is refused at the field; what is stored may go back (#1222)."""
    headers = auth(idp, editor)
    body = {"title": "Alte Kameraden", "duration_seconds": 59_999}
    created = client.post(f"{BASE}/scores", json=body, headers=headers)
    assert (created.status_code, created.json()["piece"]["duration_seconds"]) == (201, 59_999)
    url = f"{BASE}/scores/{created.json()['id']}"

    text = "Die Dauer darf höchstens 999:59 Minuten betragen."
    longer = body | {"duration_seconds": 60_000}
    for answer in (
        client.post(f"{BASE}/scores", json=longer, headers=headers),
        client.put(url, json=longer | seen(client, url, headers), headers=headers),
    ):
        assert answer.status_code == 422
        assert answer.json()["detail"]["errors"] == [{"field": "duration_seconds", "message": text}]

    piece = db_session.scalars(select(Piece).where(Piece.title == "Alte Kameraden")).one()
    piece.duration_seconds = 60_000
    db_session.commit()
    other = longer | {"title": "Neuer Titel"}
    saved = client.put(url, json=other | seen(client, url, headers), headers=headers)
    assert saved.status_code == 200, saved.text
    stored = saved.json()["piece"]
    assert (stored["title"], stored["duration_seconds"]) == ("Neuer Titel", 60_000)
    again = other | {"duration_seconds": 60_001} | seen(client, url, headers)
    assert client.put(url, json=again, headers=headers).status_code == 422


def test_editor_creates_updates_and_deletes_a_score_set(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    headers = auth(idp, editor)

    created = client.post(
        f"{BASE}/scores",
        json={
            "title": " Alte Kameraden ",
            "composer": "Carl Teike",
            "duration_seconds": 180,
            "tags": ["Marsch", " "],
            "archive_number": "M-7",
        },
        headers=headers,
    )
    score_set_id = created.json()["id"]
    updated = client.put(
        f"{BASE}/scores/{score_set_id}",
        json={
            "title": "Alte Kameraden",
            "composer": "",
            "status": "incomplete",
            "version": created.json()["version"],
        },
        headers=headers,
    )
    deleted = client.delete(f"{BASE}/scores/{score_set_id}", headers=headers)

    assert created.status_code == 201
    assert created.json()["piece"]["title"] == "Alte Kameraden"
    assert created.json()["piece"]["tags"] == ["Marsch"]
    assert created.json()["archive_number"] == "M-7"
    assert updated.json()["piece"]["composer"] is None
    assert updated.json()["status"] == "incomplete"
    assert deleted.status_code == 204
    assert db_session.get(ScoreSet, uuid.UUID(score_set_id)) is None


def test_create_without_title_and_with_taken_archive_number_is_refused(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    make_score_set(db_session, group, archive_number="M-7")
    headers = auth(idp, editor)

    no_title = client.post(f"{BASE}/scores", json={"title": " "}, headers=headers)
    taken = client.post(
        f"{BASE}/scores", json={"title": "Neu", "archive_number": "M-7"}, headers=headers
    )

    assert no_title.status_code == 422
    assert taken.status_code == 409
    assert "Archivnummer" in taken.json()["detail"]["message"]


def test_existing_piece_is_reused(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    other = make_score_set(db_session, make_group(db_session, "fremd"), "Gemeinsames Stück")

    created = client.post(
        f"{BASE}/scores", json={"piece_id": str(other.piece_id)}, headers=auth(idp, editor)
    )
    unknown = client.post(
        f"{BASE}/scores", json={"piece_id": str(uuid.uuid4())}, headers=auth(idp, editor)
    )

    assert created.json()["piece"]["id"] == str(other.piece_id)
    assert unknown.status_code == 404


def test_suggestions_find_pieces_with_typos(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    make_score_set(db_session, group, "Böhmischer Traum")

    body = client.get(
        f"{BASE}/pieces/suggest", params={"title": "bohmischer"}, headers=auth(idp, editor)
    ).json()

    assert [p["title"] for p in body] == ["Böhmischer Traum"]


def test_score_set_on_a_setlist_cannot_be_deleted(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    score_set = make_score_set(db_session, group)
    add_piece_entry(db_session, make_setlist(db_session, group, "Konzert"), score_set)

    response = client.delete(f"{BASE}/scores/{score_set.id}", headers=auth(idp, editor))

    assert response.status_code == 409
    assert "Konzert" in response.json()["detail"]["message"]


def test_upload_and_delete_a_part(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    settings: Settings,
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    horn = instrument_named(db_session, "Horn")
    headers = auth(idp, editor)
    pdf = make_pdf(3)

    uploaded = client.post(
        f"{BASE}/scores/{score_set.id}/files",
        data={"instrument_id": str(horn.id), "part": "2", "tuning": "F"},
        files={"file": ("../../x.pdf", pdf, "application/pdf")},
        headers=headers,
    )
    again = client.post(
        f"{BASE}/scores/{score_set.id}/files",
        data={"instrument_id": str(horn.id)},
        files={"file": ("x.pdf", pdf, "application/pdf")},
        headers=headers,
    )
    invalid = client.post(
        f"{BASE}/scores/{score_set.id}/files",
        files={"file": ("x.pdf", b"no pdf", "application/pdf")},
        headers=headers,
    )
    directory = score_set_directory(settings.data_dir, group.id, score_set.id)
    stored = list(directory.glob("*.pdf"))
    deleted = client.delete(
        f"{BASE}/scores/{score_set.id}/files/{uploaded.json()['id']}", headers=headers
    )

    assert uploaded.status_code == 201
    assert (uploaded.json()["label"], uploaded.json()["page_count"]) == ("Horn in F 2", 3)
    assert (again.status_code, invalid.status_code) == (409, 422)
    assert len(stored) == 1
    assert deleted.status_code == 204
    assert list(directory.glob("*.pdf")) == []


def test_comments_by_members_and_deletion_rules(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    member: User,
) -> None:
    score_set = make_score_set(db_session, group)
    base = f"{BASE}/scores/{score_set.id}/comments"

    mine = client.post(base, json={"body": " Trompete fehlt "}, headers=auth(idp, member))
    blank = client.post(base, json={"body": "  "}, headers=auth(idp, member))
    other = client.post(base, json={"body": "Stimmt"}, headers=auth(idp, editor))
    foreign_delete = client.delete(f"{base}/{other.json()['id']}", headers=auth(idp, member))
    own_delete = client.delete(f"{base}/{mine.json()['id']}", headers=auth(idp, member))
    editor_delete = client.delete(f"{base}/{other.json()['id']}", headers=auth(idp, editor))

    assert mine.status_code == 201 and mine.json()["body"] == "Trompete fehlt"
    assert mine.json()["author_name"] == "Mitglied"
    assert blank.status_code == 422
    assert foreign_delete.status_code == 403
    assert own_delete.status_code == editor_delete.status_code == 204
    detail = client.get(f"{BASE}/scores/{score_set.id}", headers=auth(idp, member)).json()
    assert detail["comments"] == []


# --- setlists --------------------------------------------------------------------------------


def test_setlist_list_and_detail_with_rows(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    first = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    first.piece.duration_seconds = 150
    add_heading_entry(db_session, setlist, "Pause")
    add_piece_entry(db_session, setlist, first)
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Walzer"))

    listing = client.get(f"{BASE}/setlists", headers=auth(idp, member)).json()["items"]
    detail = client.get(f"{BASE}/setlists/{setlist.id}", headers=auth(idp, member)).json()

    assert [s["name"] for s in listing] == ["Frühjahrskonzert"]
    assert [(r["kind"], r["number"], r["title"]) for r in detail["rows"]] == [
        ("heading", None, None),
        ("piece", 1, "Marsch"),
        ("piece", 2, "Walzer"),
    ]
    assert detail["rows"][1]["score_set_id"] == str(first.id)
    assert detail["total_duration_seconds"] == 150
    assert detail["missing_durations"] == 1
    assert detail["sections"] == [
        {
            "row_index": 0,
            "text": "Pause",
            "piece_count": 2,
            "duration_seconds": 150,
            "missing_durations": 1,
        }
    ]


def test_editor_builds_a_setlist_and_plays_it(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    headers = auth(idp, editor)

    created = client.post(
        f"{BASE}/setlists",
        json={
            "name": "Konzert",
            "kind": "event",
            "event_date": "2026-12-24",
            "entries": [
                {"kind": "heading", "text": "Teil 1"},
                {"kind": "piece", "score_set_id": str(score_set.id)},
            ],
        },
        headers=headers,
    )
    setlist_id = created.json()["id"]
    kept = client.put(
        f"{BASE}/setlists/{setlist_id}",
        json={
            "name": "Weihnachtskonzert",
            "kind": "event",
            "version": created.json()["version"],
        },
        headers=headers,
    )
    played = client.post(f"{BASE}/setlists/{setlist_id}/played", headers=headers)

    assert created.status_code == 201
    assert [r["kind"] for r in created.json()["rows"]] == ["heading", "piece"]
    assert len(kept.json()["rows"]) == 2  # entries left out stay as they are
    assert kept.json()["name"] == "Weihnachtskonzert"
    assert played.json()["status"] == "played"
    assert played.json()["played_at"] is not None


def test_played_setlist_is_read_only_until_reopened(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    score_set = make_score_set(db_session, group, "Marsch")
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, score_set)
    headers = auth(idp, editor)
    body = {"name": "Neu", "kind": "event", "entries": []}
    client.post(f"{BASE}/setlists/{setlist.id}/played", headers=headers)
    score_set.piece.title = "Umbenannt"
    db_session.commit()

    url = f"{BASE}/setlists/{setlist.id}"
    refused = client.put(url, json={**body, **seen(client, url, headers)}, headers=headers)
    again = client.post(f"{BASE}/setlists/{setlist.id}/played", headers=headers)
    snapshot = client.get(f"{BASE}/setlists/{setlist.id}", headers=headers).json()
    reopened = client.post(f"{BASE}/setlists/{setlist.id}/reopen", headers=headers)
    changed = client.put(url, json={**body, **seen(client, url, headers)}, headers=headers)

    assert refused.status_code == again.status_code == 409
    assert snapshot["rows"][0]["title"] == "Marsch"  # the frozen state, not the new title
    assert snapshot["rows"][0]["score_set_id"] is None
    assert reopened.json()["status"] == SetlistStatus.PLANNED
    assert changed.status_code == 200 and changed.json()["rows"] == []


def test_invalid_entries_change_nothing(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    foreign = make_score_set(db_session, make_group(db_session, "fremd"), "Fremd")
    own = make_score_set(db_session, group, "Eigen")
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, own)
    headers = auth(idp, editor)

    known = seen(client, f"{BASE}/setlists/{setlist.id}", headers)

    def put(entries: list[dict]) -> int:
        return client.put(
            f"{BASE}/setlists/{setlist.id}",
            json={"name": "X", "kind": "event", "entries": entries, **known},
            headers=headers,
        ).status_code

    assert put([{"kind": "piece", "score_set_id": str(foreign.id)}]) == 422
    assert put([{"kind": "piece", "score_set_id": str(uuid.uuid4())}]) == 422
    assert put([{"kind": "piece"}]) == 422
    assert put([{"kind": "heading", "text": " "}]) == 422
    rows = client.get(f"{BASE}/setlists/{setlist.id}", headers=headers).json()["rows"]
    assert [r["title"] for r in rows] == ["Eigen"]


def test_editor_deletes_a_setlist(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    setlist = make_setlist(db_session, group)

    response = client.delete(f"{BASE}/setlists/{setlist.id}", headers=auth(idp, editor))

    assert response.status_code == 204
    assert client.get(f"{BASE}/setlists/{setlist.id}", headers=auth(idp, editor)).status_code == 404


def test_member_cannot_write(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    score_set = make_score_set(db_session, group)
    setlist = make_setlist(db_session, group)
    headers = auth(idp, member)

    assert client.post(f"{BASE}/scores", json={"title": "X"}, headers=headers).status_code == 403
    assert client.delete(f"{BASE}/scores/{score_set.id}", headers=headers).status_code == 403
    assert client.post(f"{BASE}/setlists/{setlist.id}/played", headers=headers).status_code == 403
    assert Instrument  # imported for the fixtures of the helper module


def test_invalid_entries_on_create_leave_no_setlist(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    response = client.post(
        f"{BASE}/setlists",
        json={"name": "Konzert", "kind": "event", "entries": [{"kind": "heading", "text": " "}]},
        headers=auth(idp, editor),
    )

    assert response.status_code == 422
    assert client.get(f"{BASE}/setlists", headers=auth(idp, editor)).json()["items"] == []


def test_api_upload_answers_with_part_and_label(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """The part is text; the answer shows it with the finished label."""
    score_set = make_score_set(db_session, group, "Marsch")
    horn = instrument_named(db_session, "Horn")

    uploaded = client.post(
        f"{BASE}/scores/{score_set.id}/files",
        data={"instrument_id": str(horn.id), "part": "3"},
        files={"file": ("x.pdf", make_pdf(1), "application/pdf")},
        headers=auth(idp, editor),
    )

    assert uploaded.status_code == 201
    body = uploaded.json()
    assert (body["part"], body["tuning"]) == ("3", None)
    assert "part_number" not in body
    assert body["label"] == "Horn 3"


def test_api_upload_takes_words_and_combined_parts(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """Parts like "Solo" and "1+2" come back as they were sent."""
    score_set = make_score_set(db_session, group, "Marsch")
    horn = instrument_named(db_session, "Horn")
    answers = []
    for index, part in enumerate(("Solo", "1+2")):
        answers.append(
            client.post(
                f"{BASE}/scores/{score_set.id}/files",
                data={"instrument_id": str(horn.id), "part": part, "tuning": "Es"},
                files={"file": ("x.pdf", make_pdf(1, marker=str(index)), "application/pdf")},
                headers=auth(idp, editor),
            ).json()
        )

    assert [(a["part"], a["tuning"]) for a in answers] == [("Solo", "Es"), ("1+2", "Es")]
