# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for tempo, time signature and key of a piece (#388).

Covers the three ways in: the REST API of the module "Noten" (including the rule that a
request without the fields keeps them), the account export and import, and the MCP tool
``update_score_set``.
"""

import json
import zipfile
from pathlib import Path
from typing import Any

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
from tests.test_accounts import build_world, exported_archive
from tests.test_mcp_server import call_tool, mcp_client, member, payload, token
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.models import Group, Role, ScoreSet, User
from tutti.modules.noten.transfer import musical_fields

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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


# --- API -------------------------------------------------------------------------------------


def test_create_sets_the_musical_fields_and_names_the_key(
    client: TestClient, idp: FakeIdp, group: Group, editor: User
) -> None:
    """Creating a score set stores the three fields and PieceOut adds the German key name."""
    response = client.post(
        f"{BASE}/scores",
        json={
            "title": "Alte Kameraden",
            "tempo_bpm": 112,
            "time_signature": " 6/8 ",
            "musical_key": "Eb",
        },
        headers=auth(idp, editor),
    )

    piece = response.json()["piece"]
    assert response.status_code == 201
    assert (piece["tempo_bpm"], piece["time_signature"]) == (112, "6/8")
    assert (piece["musical_key"], piece["musical_key_name"]) == ("Eb", "Es-Dur")


def test_b_is_b_major_in_german(
    client: TestClient, idp: FakeIdp, group: Group, editor: User
) -> None:
    """The code "B" is H-Dur, "Bb" is B-Dur."""
    headers = auth(idp, editor)
    h = client.post(f"{BASE}/scores", json={"title": "A", "musical_key": "B"}, headers=headers)
    b = client.post(f"{BASE}/scores", json={"title": "B", "musical_key": "Bb"}, headers=headers)

    assert h.json()["piece"]["musical_key_name"] == "H-Dur"
    assert b.json()["piece"]["musical_key_name"] == "B-Dur"


def test_piece_without_the_fields_returns_null(
    client: TestClient, idp: FakeIdp, group: Group, editor: User
) -> None:
    """A piece created without the fields shows null for all four values."""
    response = client.post(f"{BASE}/scores", json={"title": "Ohne"}, headers=auth(idp, editor))

    piece = response.json()["piece"]
    assert [
        piece[n] for n in ("tempo_bpm", "time_signature", "musical_key", "musical_key_name")
    ] == [
        None,
        None,
        None,
        None,
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {"tempo_bpm": 0},
        {"tempo_bpm": 401},
        {"time_signature": "3/0"},
        {"musical_key": "Es-Dur"},
        {"musical_key": "H#"},
    ],
)
def test_invalid_values_are_refused_with_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User, bad: dict
) -> None:
    """Out-of-range tempo, impossible time signature and unknown key codes answer 422, on
    create and on update, and store nothing."""
    headers = auth(idp, editor)
    score_set = make_score_set(db_session, group, "Marsch")

    created = client.post(f"{BASE}/scores", json={"title": "Neu", **bad}, headers=headers)
    url = f"{BASE}/scores/{score_set.id}"
    version = seen(client, url, headers)
    updated = client.put(url, json={"title": "Marsch", **version, **bad}, headers=headers)

    assert created.status_code == 422
    assert updated.status_code == 422
    db_session.refresh(score_set)
    assert (score_set.piece.tempo_bpm, score_set.piece.musical_key) == (None, None)


def test_update_without_the_fields_keeps_them(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """A PUT that leaves the three fields out (older client) does not clear them."""
    headers = auth(idp, editor)
    score_set_id = client.post(
        f"{BASE}/scores",
        json={"title": "Marsch", "tempo_bpm": 120, "time_signature": "2/4", "musical_key": "F#m"},
        headers=headers,
    ).json()["id"]

    url = f"{BASE}/scores/{score_set_id}"
    updated = client.put(
        url, json={"title": "Marsch neu", **seen(client, url, headers)}, headers=headers
    )

    piece = updated.json()["piece"]
    assert piece["title"] == "Marsch neu"
    assert (piece["tempo_bpm"], piece["time_signature"], piece["musical_key"]) == (
        120,
        "2/4",
        "F#m",
    )


def test_update_with_null_clears_the_fields(
    client: TestClient, idp: FakeIdp, group: Group, editor: User
) -> None:
    """A PUT that sends null for the three fields removes the stored values."""
    headers = auth(idp, editor)
    score_set_id = client.post(
        f"{BASE}/scores",
        json={"title": "Marsch", "tempo_bpm": 120, "time_signature": "2/4", "musical_key": "G"},
        headers=headers,
    ).json()["id"]

    url = f"{BASE}/scores/{score_set_id}"
    updated = client.put(
        url,
        json={
            "title": "Marsch",
            "tempo_bpm": None,
            "time_signature": None,
            "musical_key": None,
            **seen(client, url, headers),
        },
        headers=headers,
    )

    piece = updated.json()["piece"]
    assert (piece["tempo_bpm"], piece["time_signature"]) == (None, None)
    assert (piece["musical_key"], piece["musical_key_name"]) == (None, None)


def test_update_changes_the_fields(
    client: TestClient, idp: FakeIdp, group: Group, editor: User
) -> None:
    """A PUT with new values replaces the stored ones."""
    headers = auth(idp, editor)
    score_set_id = client.post(
        f"{BASE}/scores", json={"title": "Marsch", "tempo_bpm": 100}, headers=headers
    ).json()["id"]

    url = f"{BASE}/scores/{score_set_id}"
    updated = client.put(
        url,
        json={
            "title": "Marsch",
            "tempo_bpm": 140,
            "musical_key": "Am",
            **seen(client, url, headers),
        },
        headers=headers,
    )

    assert updated.json()["piece"]["tempo_bpm"] == 140
    assert updated.json()["piece"]["musical_key_name"] == "a-Moll"


def test_setlist_rows_carry_the_musical_fields(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """The rows of a setlist show tempo, time signature and key of their piece."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.piece.tempo_bpm = 96
    score_set.piece.time_signature = "6/8"
    score_set.piece.musical_key = "Eb"
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    add_piece_entry(db_session, setlist, score_set)
    db_session.commit()

    detail = client.get(f"{BASE}/setlists/{setlist.id}", headers=auth(idp, editor)).json()

    row = detail["rows"][0]
    assert (row["tempo_bpm"], row["time_signature"], row["musical_key"]) == (96, "6/8", "Eb")


# --- Account export and import ---------------------------------------------------------------


def piece_of_import(db: Session, account_id: Any) -> Any:
    """Loads the single piece of the groups of an imported account.

    :param db: Database session.
    :param account_id: Id of the imported account.
    :return: The piece.
    """
    group = db.scalars(select(Group).where(Group.account_id == account_id)).one()
    return db.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).one().piece


def archive_with_piece(path: Path, piece: dict[str, Any]) -> Path:
    """Writes a minimal export with one score set.

    :param path: Target ZIP.
    :param piece: The ``piece`` object of the score set.
    :return: ``path``.
    """
    document = {
        "format": "tutti-account-export",
        "version": 1,
        "account": {"name": "Test"},
        "groups": [
            {
                "slug": "test",
                "name": "Testgruppe",
                "score_sets": [{"id": "1", "status": "complete", "piece": piece}],
            }
        ],
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("export.json", json.dumps(document))
    return path


def test_export_and_import_keep_the_musical_fields(db_session: Session, settings: Settings) -> None:
    """A round trip through export and import keeps tempo, time signature and key."""
    account, group, _owner = build_world(db_session, settings)
    piece = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).one().piece
    piece.tempo_bpm, piece.time_signature, piece.musical_key = 88, "6/8", "F#m"
    db_session.commit()
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new_piece = piece_of_import(db_session, new_account.id)
    assert notes == []
    assert (new_piece.tempo_bpm, new_piece.time_signature, new_piece.musical_key) == (
        88,
        "6/8",
        "F#m",
    )


def test_import_of_an_export_without_the_fields_leaves_them_empty(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An export from before #388 imports with None and without a note."""
    archive = archive_with_piece(tmp_path / "alt.zip", {"title": "Alter Marsch"})

    account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.flush()

    piece = piece_of_import(db_session, account.id)
    assert notes == []
    assert (piece.tempo_bpm, piece.time_signature, piece.musical_key) == (None, None, None)


def test_import_stores_every_tag_once(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Older exports can have duplicate tags; they arrive as the form would store them (#1312)."""
    piece = {"title": "Marsch", "tags": ["Polka", " Fest", "Polka", ""]}
    archive = archive_with_piece(tmp_path / "doppelt.zip", piece)

    account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.flush()

    assert notes == []
    assert piece_of_import(db_session, account.id).tags == ["Fest", "Polka"]


def test_import_drops_invalid_values_with_a_note_and_keeps_the_piece(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Invalid values become None, each gets a note, the piece is still imported."""
    archive = archive_with_piece(
        tmp_path / "kaputt.zip",
        {"title": "Marsch", "tempo_bpm": 999, "time_signature": 34, "musical_key": "XYZ"},
    )

    account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.flush()

    piece = piece_of_import(db_session, account.id)
    assert piece.title == "Marsch"
    assert (piece.tempo_bpm, piece.time_signature, piece.musical_key) == (None, None, None)
    assert sorted(notes) == [
        "Taktart von „Marsch“ ist ungültig und wurde übersprungen.",
        "Tempo von „Marsch“ ist ungültig und wurde übersprungen.",
        "Tonart von „Marsch“ ist ungültig und wurde übersprungen.",
    ]


@pytest.mark.parametrize("tempo", ["fast", 999, True, 0])
def test_musical_fields_rejects_a_bad_tempo(tempo: object) -> None:
    """Strings, out-of-range numbers and booleans are no tempo."""
    notes: list[str] = []

    values = musical_fields({"title": "Marsch", "tempo_bpm": tempo}, notes)

    assert values["tempo_bpm"] is None
    assert notes == ["Tempo von „Marsch“ ist ungültig und wurde übersprungen."]


def test_musical_fields_accepts_valid_values_without_notes() -> None:
    """Valid values pass unchanged and leave no note."""
    notes: list[str] = []

    values = musical_fields(
        {"title": "Marsch", "tempo_bpm": 400, "time_signature": "2/2", "musical_key": "Bb"}, notes
    )

    assert values == {"tempo_bpm": 400, "time_signature": "2/2", "musical_key": "Bb"}
    assert notes == []


# --- MCP -------------------------------------------------------------------------------------


def test_mcp_sets_and_reads_the_musical_fields(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """update_score_set stores the three fields, get_score_set shows them with the key name."""
    idp = FakeIdp()
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    db_session.commit()
    member(db_session, group, Role.EDITOR, extra_roles=())
    arguments = {
        "score_set_id": str(score_set.id),
        "group": group.slug,
        "tempo_bpm": 126,
        "time_signature": "6/8",
        "musical_key": "Eb",
    }

    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "update_score_set", arguments)
        assert not result["isError"], result
        read = payload(
            call_tool(
                test_client,
                token(idp),
                "get_score_set",
                {"score_set_id": str(score_set.id), "group": group.slug},
            )
        )

    db_session.refresh(score_set)
    assert (score_set.piece.tempo_bpm, score_set.piece.time_signature) == (126, "6/8")
    assert score_set.piece.musical_key == "Eb"
    assert read["piece"]["tempo_bpm"] == 126
    assert read["piece"]["musical_key_name"] == "Es-Dur"


def test_mcp_refuses_an_invalid_key(app: FastAPI, settings: Settings, db_session: Session) -> None:
    """An unknown key code is an error and changes nothing."""
    idp = FakeIdp()
    group = make_group(db_session, "beispielstadt")
    score_set = make_score_set(db_session, group, "Marsch der Probe")
    db_session.commit()
    member(db_session, group, Role.EDITOR, extra_roles=())
    arguments = {"score_set_id": str(score_set.id), "group": group.slug, "musical_key": "Es-Dur"}

    with mcp_client(app, settings, db_session, idp) as test_client:
        result = call_tool(test_client, token(idp), "update_score_set", arguments)

    db_session.refresh(score_set)
    assert result["isError"]
    assert score_set.piece.musical_key is None
