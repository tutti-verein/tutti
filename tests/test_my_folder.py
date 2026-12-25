# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for Meine Mappe: own parts per setlist, missing parts, merged PDF, ZIP, rights, API."""

import hashlib
import io
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import count_queries, log_in
from tests.test_score_files import instrument_named, make_pdf
from tutti.config import Settings
from tutti.models import (
    Group,
    MemberInstrument,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    Setlist,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.noten.setlists.service import mark_played
from tutti.parts import split_tuned_name
from tutti.storage import score_set_directory


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def trumpeter(db_session: Session, group: Group) -> User:
    """Creates a member who plays the second trumpet.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Trompeter")
    membership = add_member(db_session, group, user, Role.MEMBER)
    trumpet = instrument_named(db_session, "Trompete")
    db_session.add(
        MemberInstrument(
            membership_id=membership.id, instrument_id=trumpet.id, tuning="B", part="2"
        )
    )
    db_session.commit()
    return user


def add_part(
    db: Session,
    settings: Settings,
    score_set: ScoreSet,
    instrument_name: str,
    part: int | str | None,
    pages: int,
) -> ScoreFile:
    """Stores a synthetic part on disk and in the database.

    :param db: Database session, committed at the end.
    :param settings: Settings holding the data directory.
    :param score_set: Score set the part belongs to.
    :param instrument_name: Name of an instrument of the base list, with its tuning if the part
        has one ("Trompete in B" is the instrument "Trompete" in tuning B).
    :param part: Part designation or ``None``.
    :param pages: Number of pages of the PDF.
    :return: The new file.
    """
    base_name, tuning = split_tuned_name(instrument_name) or (instrument_name, None)
    part = None if part is None else str(part)
    content = make_pdf(pages, marker=f"{score_set.id}-{instrument_name}-{part}")
    directory = score_set_directory(settings.data_dir, score_set.group_id, score_set.id)
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = f"{instrument_name}-{part}.pdf".replace(" ", "_")
    (directory / stored_name).write_bytes(content)
    score_file = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.PART,
        instrument_id=instrument_named(db, base_name).id,
        tuning=tuning,
        part=part,
        stored_name=stored_name,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        page_count=pages,
    )
    db.add(score_file)
    db.commit()
    return score_file


@pytest.fixture
def setlist(db_session: Session, settings: Settings, group: Group) -> Setlist:
    """Builds a setlist: a march with trumpet 1 and 2, a heading, a waltz with trumpet 1 only
    and a polka without any trumpet part.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :param group: Group of the test.
    :return: The setlist.
    """
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    march = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    waltz = make_score_set(db_session, group, "Walzer", archive_number="A-2")
    polka = make_score_set(db_session, group, "Polka", archive_number="A-3")
    add_part(db_session, settings, march, "Trompete in B", 1, 1)
    add_part(db_session, settings, march, "Trompete in B", 2, 2)
    add_part(db_session, settings, march, "Horn in F", None, 4)
    add_part(db_session, settings, waltz, "Trompete in B", 1, 3)
    add_part(db_session, settings, polka, "Horn in F", None, 1)
    add_piece_entry(db_session, setlist, march)
    add_heading_entry(db_session, setlist, "Pause")
    add_piece_entry(db_session, setlist, waltz)
    add_piece_entry(db_session, setlist, polka)
    return setlist


def test_page_lists_own_parts_and_names_missing_ones(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    log_in(client, trumpeter, settings)

    page = client.get(f"/g/beispiel/folder/{setlist.id}").text

    assert "1. Marsch" in page and "Trompete in B 2 (2 Seiten)" in page
    assert "Horn in F" not in page  # parts of other instruments stay out
    assert "3. Polka" in page and "Stimme fehlt" in page
    assert "Zu 2 Stücken fehlt deine Stimme" in page  # waltz has trumpet 1 only, polka none


def test_matching_part_number_only(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    log_in(client, trumpeter, settings)

    page = client.get(f"/g/beispiel/folder/{setlist.id}").text

    assert "Trompete in B 1" not in page  # the member plays part 2


def test_merged_pdf_follows_the_setlist_order(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "Mappe_Fr%C3%BChjahrskonzert.pdf" in response.headers["content-disposition"]
    reader = PdfReader(io.BytesIO(response.content))
    assert len(reader.pages) == 2  # only trumpet 2 of the march
    assert [o.title for o in reader.outline] == ["1. Marsch"]


def test_zip_holds_single_files_with_generated_names(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download?format=zip")

    assert response.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert names == ["01_A-1_Marsch_Trompete in B 2.pdf"]


def test_member_without_instrument_gets_a_hint_and_no_download(
    client: TestClient, settings: Settings, db_session: Session, group: Group, setlist: Setlist
) -> None:
    user = make_user(db_session, "Ohne")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    page = client.get(f"/g/beispiel/folder/{setlist.id}").text
    index = client.get("/g/beispiel/folder").text
    download = client.get(f"/g/beispiel/folder/{setlist.id}/download")

    assert "noch kein Instrument eingetragen" in page and "noch kein Instrument" in index
    assert download.status_code == 409


def test_played_setlist_still_gives_the_folder(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    mark_played(db_session, setlist)
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download")

    assert response.status_code == 200
    assert setlist.played_at is not None and utc_now() >= setlist.played_at


def test_missing_file_in_the_storage_is_a_clear_404(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    group_dir = settings.data_dir / str(setlist.group_id)
    for pdf in group_dir.rglob("Trompete_in_B-2.pdf"):
        pdf.unlink()
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download")

    assert response.status_code == 404
    assert "Datei fehlt" in response.text


def test_outsider_and_foreign_setlist_get_404(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    other = make_group(db_session, "fremd")
    foreign = make_setlist(db_session, other, "Fremd")
    outsider = make_user(db_session, "Fremder")
    log_in(client, outsider, settings)
    assert client.get(f"/g/beispiel/folder/{setlist.id}").status_code == 404

    log_in(client, trumpeter, settings)
    assert client.get(f"/g/beispiel/folder/{foreign.id}").status_code == 404
    assert client.get(f"/g/beispiel/folder/{foreign.id}/download").status_code == 404


def test_index_lists_setlists(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    log_in(client, trumpeter, settings)

    page = client.get("/g/beispiel/folder").text

    assert "Frühjahrskonzert" in page and f"/g/beispiel/folder/{setlist.id}" in page


def test_api_folder_and_downloads(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=trumpeter.oidc_subject, email=trumpeter.email))

    folder = client.get(f"/api/v1/g/beispiel/folder/{setlist.id}", headers=headers).json()
    part = folder["pieces"][0]["files"][0]
    single = client.get(part["download_path"], headers=headers)
    merged = client.get(f"/api/v1/g/beispiel/folder/{setlist.id}/download", headers=headers)
    zipped = client.get(
        f"/api/v1/g/beispiel/folder/{setlist.id}/download?format=zip", headers=headers
    )

    assert folder["has_instruments"] is True
    assert [p["title"] for p in folder["pieces"]] == ["Marsch", "Walzer", "Polka"]
    assert folder["missing"] == [2, 3]
    assert folder["page_count"] == 2
    assert part["label"] == "Trompete in B 2"
    assert single.status_code == 200 and single.headers["content-type"] == "application/pdf"
    assert part["sha256"] == hashlib.sha256(single.content).hexdigest()
    assert len(PdfReader(io.BytesIO(merged.content)).pages) == 2
    assert zipfile.ZipFile(io.BytesIO(zipped.content)).namelist() == [
        "01_A-1_Marsch_Trompete in B 2.pdf"
    ]
    assert client.get(f"/api/v1/g/beispiel/folder/{setlist.id}").status_code == 401


def test_folder_follows_the_tuning_and_combined_parts_of_the_profile(
    client: TestClient, settings: Settings, db_session: Session, group: Group, setlist: Setlist
) -> None:
    """A member in tuning Es gets no B parts, one without tuning gets every tuning, "1+2" counts."""
    march = setlist.entries[0].score_set
    add_part(db_session, settings, march, "Trompete in Es", "1+2", 1)
    trumpet = instrument_named(db_session, "Trompete")
    es_player = make_user(db_session, "Es-Spieler")
    any_player = make_user(db_session, "Allesspieler")
    for user, tuning in ((es_player, "Es"), (any_player, None)):
        membership = add_member(db_session, group, user, Role.MEMBER)
        db_session.add(
            MemberInstrument(
                membership_id=membership.id, instrument_id=trumpet.id, tuning=tuning, part="2"
            )
        )
    db_session.commit()

    log_in(client, es_player, settings)
    es_page = client.get(f"/g/beispiel/folder/{setlist.id}").text
    log_in(client, any_player, settings)
    any_page = client.get(f"/g/beispiel/folder/{setlist.id}").text

    assert "Trompete in Es 1+2" in es_page and "Trompete in B 2" not in es_page
    assert "Trompete in Es 1+2" in any_page and "Trompete in B 2" in any_page


def test_the_folder_asks_for_all_files_at_once(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """More pieces do not mean more queries (#1084)."""
    log_in(client, trumpeter, settings)

    def queries() -> int:
        """Counts what the page of the folder reads."""
        db_session.expire_all()
        with count_queries(db_session.get_bind()) as statements:
            assert client.get(f"/g/beispiel/folder/{setlist.id}").status_code == 200
        return len(statements)

    queries()  # the first visit reads a little more
    before = queries()
    for number in range(5):
        score_set = make_score_set(db_session, group, f"Stück {number}")
        add_piece_entry(db_session, setlist, score_set)
        add_part(db_session, settings, score_set, "Trompete", 1, pages=1)

    assert queries() == before
