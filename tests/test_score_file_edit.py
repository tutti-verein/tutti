# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for editing the instrument, tuning and part of a stored PDF (#284): service, web and API.

Only the description of a file changes, never the PDF itself. The rows are created without a
PDF on disk, so the tests also show that editing does not touch the storage.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_lineup import lineup
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.models import (
    Group,
    Instrument,
    ObjectEvent,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    User,
)
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.service import describe_file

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
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates an incomplete score set of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", status=ScoreSetStatus.INCOMPLETE)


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
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def headers_of(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def add_file(
    db: Session,
    score_set: ScoreSet,
    name: str | None,
    part: str | None = None,
    tuning: str | None = None,
) -> ScoreFile:
    """Adds a file row without a PDF on disk.

    :param db: Database session.
    :param score_set: Target score set.
    :param name: Instrument name, ``None`` for other material.
    :param part: Part designation or ``None``.
    :param tuning: Tuning or ``None``.
    :return: The file.
    """
    instrument = instrument_named(db, name) if name else None
    if instrument is None:
        role = ScoreFileRole.OTHER
    else:
        role = ScoreFileRole.SCORE if instrument.is_score else ScoreFileRole.PART
    score_file = ScoreFile(
        score_set_id=score_set.id,
        role=role,
        instrument_id=instrument.id if instrument else None,
        tuning=tuning,
        part=part,
        stored_name=f"{name}-{tuning}-{part}.pdf",
        sha256=f"{name}-{tuning}-{part}".ljust(64, "0"),
        size_bytes=7,
        page_count=1,
    )
    db.add(score_file)
    db.commit()
    db.refresh(score_set)
    return score_file


def edit_url(score_set: ScoreSet, score_file: ScoreFile) -> str:
    """Builds the web URL that edits a file.

    :param score_set: Score set of the file.
    :param score_file: The file.
    :return: Path of the edit route.
    """
    return f"{WEB}/{score_set.id}/files/{score_file.id}/edit"


# --- service ---------------------------------------------------------------------------------


def test_describe_file_sets_role_instrument_and_cleaned_values(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A part gets instrument, role, a normalised tuning and its part."""
    score_file = add_file(db_session, score_set, None)

    changed = describe_file(score_file, instrument_named(db_session, "Horn"), "Bb", " 2 ")

    assert changed is True
    assert score_file.role == ScoreFileRole.PART
    assert score_file.instrument_id == instrument_named(db_session, "Horn").id
    assert (score_file.tuning, score_file.part) == ("B", "2")


def test_describe_file_drops_tuning_and_part_for_scores_and_other_material(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A score and other material carry neither tuning nor part, the role follows."""
    score_file = add_file(db_session, score_set, "Trompete", "2", "B")
    conductor = db_session.scalar(select(Instrument).where(Instrument.is_score.is_(True)))

    describe_file(score_file, conductor, "B", "2")
    as_score = (score_file.role, score_file.tuning, score_file.part)
    describe_file(score_file, instrument_named(db_session, "Trompete"), "B", "1")
    describe_file(score_file, None, "B", "1")

    assert as_score == (ScoreFileRole.SCORE, None, None)
    assert score_file.role == ScoreFileRole.OTHER
    assert (score_file.instrument_id, score_file.tuning, score_file.part) == (None, None, None)


def test_describe_file_returns_false_when_nothing_changes(
    db_session: Session, score_set: ScoreSet
) -> None:
    """The same values again are no change."""
    score_file = add_file(db_session, score_set, "Trompete", "2", "B")

    changed = describe_file(score_file, instrument_named(db_session, "Trompete"), "B", "2")

    assert changed is False


# --- web -------------------------------------------------------------------------------------


def test_editor_corrects_a_part_and_the_pdf_stays(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """The edit redirects to the file, flashes the new label and keeps the stored PDF."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    stored_name, sha256 = score_file.stored_name, score_file.sha256
    log_in(client, editor, settings)

    response = client.post(
        edit_url(score_set, score_file),
        data={
            "instrument_id": str(instrument_named(db_session, "Posaune").id),
            "tuning": "C",
            "part": "2",
        },
        follow_redirects=False,
    )
    page = client.get(response.headers["location"].split("#")[0])

    db_session.refresh(score_file)
    assert response.status_code == 303
    assert response.headers["location"] == (
        f"{WEB}/{score_set.id}?voices=all&open={score_file.id}#file-{score_file.id}"
    )
    assert score_file.label == "Posaune in C 2"
    assert "Stimme gespeichert: Posaune in C 2." in page.text
    assert (score_file.stored_name, score_file.sha256) == (stored_name, sha256)


def test_empty_instrument_makes_the_file_other_material(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """An empty instrument means Sonstiges: role other, tuning and part cleared."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    log_in(client, editor, settings)

    client.post(
        edit_url(score_set, score_file),
        data={"instrument_id": "", "tuning": "B", "part": "1"},
        follow_redirects=False,
    )

    db_session.refresh(score_file)
    assert score_file.role == ScoreFileRole.OTHER
    assert (score_file.instrument_id, score_file.tuning, score_file.part) == (None, None, None)


def test_unknown_instrument_is_404_and_changes_nothing(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """An instrument id that does not exist answers 404."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    log_in(client, editor, settings)

    response = client.post(
        edit_url(score_set, score_file),
        data={"instrument_id": "00000000-0000-4000-8000-000000000000"},
        follow_redirects=False,
    )

    db_session.refresh(score_file)
    assert response.status_code == 404
    assert score_file.label == "Trompete in B 1"


def test_member_without_right_gets_403_and_stranger_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    member: User,
) -> None:
    """A plain member may not edit (403), a non-member does not even see the group (404)."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    stranger = make_user(db_session, "Fritz Fremd")
    other = make_group(db_session, "andere", "Musterhausen")
    add_member(db_session, other, stranger, Role.EDITOR)
    data = {"instrument_id": str(instrument_named(db_session, "Horn").id)}

    log_in(client, member, settings)
    as_member = client.post(edit_url(score_set, score_file), data=data, follow_redirects=False)
    log_in(client, stranger, settings)
    as_stranger = client.post(edit_url(score_set, score_file), data=data, follow_redirects=False)

    db_session.refresh(score_file)
    assert as_member.status_code == 403
    assert as_stranger.status_code == 404
    assert score_file.label == "Trompete in B 1"


def test_file_of_another_group_is_404(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A file of a foreign group cannot be edited through one's own group, with either set."""
    other = make_group(db_session, "andere", "Musterhausen")
    foreign_set = make_score_set(db_session, other, "Fremder Marsch")
    foreign_file = add_file(db_session, foreign_set, "Trompete", "1", "B")
    data = {"instrument_id": str(instrument_named(db_session, "Horn").id)}
    log_in(client, editor, settings)

    via_foreign_set = client.post(edit_url(foreign_set, foreign_file), data=data)
    via_own_set = client.post(edit_url(score_set, foreign_file), data=data)

    db_session.refresh(foreign_file)
    assert via_foreign_set.status_code == via_own_set.status_code == 404
    assert foreign_file.label == "Trompete in B 1"


def test_correcting_a_part_recalculates_the_status_from_the_lineup(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Trompete 1 corrected to 2 leaves part 1 missing; correcting it back completes the set."""
    lineup(db_session, score_set, ("Trompete", 2))
    first = add_file(db_session, score_set, "Trompete", "1", "B")
    add_file(db_session, score_set, "Trompete", "2", "B")
    trumpet = str(instrument_named(db_session, "Trompete").id)
    log_in(client, editor, settings)

    client.post(
        edit_url(score_set, first), data={"instrument_id": trumpet, "tuning": "B", "part": "2"}
    )
    db_session.refresh(score_set)
    after_wrong = score_set.status
    client.post(
        edit_url(score_set, first), data={"instrument_id": trumpet, "tuning": "B", "part": "1"}
    )
    db_session.refresh(score_set)

    assert after_wrong is ScoreSetStatus.INCOMPLETE
    assert score_set.status is ScoreSetStatus.COMPLETE


def test_edit_is_recorded_in_the_history_and_advances_the_sync_counter(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """The edit writes a ``files_changed`` event and raises the group's change counter."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    db_session.refresh(group)
    before = group.change_seq
    log_in(client, editor, settings)

    client.post(
        edit_url(score_set, score_file),
        data={"instrument_id": str(instrument_named(db_session, "Horn").id), "part": "1"},
    )

    db_session.refresh(group)
    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == SCORE_SET_KIND,
            ObjectEvent.object_id == score_set.id,
            ObjectEvent.event == "files_changed",
        )
    ).all()
    assert len(events) == 1
    assert group.change_seq > before


def test_detail_page_shows_the_edit_form_only_for_editors(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    member: User,
) -> None:
    """Editors get the edit modal (#760) with its action, plain members do not."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    action = f'action="{WEB}/{score_set.id}/files/{score_file.id}/edit"'

    log_in(client, editor, settings)
    as_editor = client.get(f"{WEB}/{score_set.id}?voices=all")
    log_in(client, member, settings)
    as_member = client.get(f"{WEB}/{score_set.id}?voices=all")

    assert as_editor.status_code == as_member.status_code == 200
    assert f'data-bs-target="#edit-file-{score_file.id}"' in as_editor.text
    assert f'id="edit-file-{score_file.id}"' in as_editor.text
    assert action in as_editor.text
    assert '/edit"' not in as_member.text.replace(f"{WEB}/{score_set.id}/edit", "")


# --- API -------------------------------------------------------------------------------------


def test_api_patch_changes_only_the_sent_fields(
    client: TestClient, idp: FakeIdp, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Only the part is sent, so instrument and tuning stay; the answer shows the new label."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")

    response = client.patch(
        f"{API}/{score_set.id}/files/{score_file.id}",
        json={"part": "3"},
        headers=headers_of(idp, editor),
    )

    body = response.json()
    assert response.status_code == 200
    assert (body["tuning"], body["part"], body["part_number"]) == ("B", "3", 3)
    assert body["label"] == "Trompete in B 3"


def test_api_patch_with_null_instrument_makes_other_material(
    client: TestClient, idp: FakeIdp, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """``instrument_id: null`` clears instrument, tuning and part and sets the role other."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")

    response = client.patch(
        f"{API}/{score_set.id}/files/{score_file.id}",
        json={"instrument_id": None},
        headers=headers_of(idp, editor),
    )

    db_session.refresh(score_file)
    assert response.status_code == 200
    assert response.json()["tuning"] is None
    assert response.json()["part"] is None
    assert score_file.role == ScoreFileRole.OTHER
    assert score_file.instrument_id is None


def test_api_patch_refusals(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    member: User,
) -> None:
    """Unknown instrument 404, plain member 403, foreign group's file 404, long part 422."""
    score_file = add_file(db_session, score_set, "Trompete", "1", "B")
    other = make_group(db_session, "andere", "Musterhausen")
    foreign_set = make_score_set(db_session, other, "Fremder Marsch")
    foreign_file = add_file(db_session, foreign_set, "Trompete", "1", "B")
    url = f"{API}/{score_set.id}/files/{score_file.id}"
    editor_headers = headers_of(idp, editor)

    unknown = client.patch(
        url,
        json={"instrument_id": "00000000-0000-4000-8000-000000000000"},
        headers=editor_headers,
    )
    forbidden = client.patch(url, json={"part": "2"}, headers=headers_of(idp, member))
    foreign = client.patch(
        f"{API}/{foreign_set.id}/files/{foreign_file.id}",
        json={"part": "2"},
        headers=editor_headers,
    )
    too_long = client.patch(url, json={"part": "x" * 21}, headers=editor_headers)

    db_session.refresh(score_file)
    db_session.refresh(foreign_file)
    assert unknown.status_code == 404
    assert forbidden.status_code == 403
    assert foreign.status_code == 404
    assert too_long.status_code == 422
    assert score_file.label == "Trompete in B 1"
    assert foreign_file.part == "1"
