# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for PDF uploads, downloads, storage cleanup and the part filter for members.

All PDFs are generated on the fly, real scores never belong in the repository.
"""

import io
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    Instrument,
    MemberInstrument,
    Membership,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    User,
)
from tutti.modules.noten.scores.service import download_filename, is_own_file
from tutti.storage import score_set_directory


def make_pdf(pages: int = 2, *, password: str | None = None, marker: str = "") -> bytes:
    """Generates a synthetic PDF with blank pages.

    :param pages: Number of A4 pages.
    :param password: Encrypts the PDF with this password when given.
    :param marker: Title metadata that makes otherwise equal PDFs differ.
    :return: Content of the PDF.
    """
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    if marker:
        writer.add_metadata({"/Title": marker})
    if password:
        writer.encrypt(password, algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def instrument_named(db: Session, name: str) -> Instrument:
    """Looks up an instrument of the base list by name.

    :param db: Database session.
    :param name: Exact instrument name.
    :return: The instrument.
    """
    return db.scalar(select(Instrument).where(Instrument.name == name))


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` used by the tests.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates the score set the files are uploaded to.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The score set with archive number ``A-1``.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-1")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> Membership:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The membership, its instruments drive the part filter.
    """
    return add_member(db_session, group, make_user(db_session, "Max"), Role.MEMBER)


def upload(
    client: TestClient,
    score_set: ScoreSet,
    content: bytes,
    instrument: Instrument | None = None,
    part: int | str | None = None,
    filename: str = "../../boese.pdf",
    tuning: str | None = None,
) -> object:
    """Uploads a file to a score set like the form does.

    :param client: Logged-in editor client.
    :param score_set: Target score set.
    :param content: File content.
    :param instrument: Instrument of the part, ``None`` for other material.
    :param part: Part designation, left out when ``None``.
    :param filename: Client file name, a path traversal attempt by default.
    :param tuning: Tuning of the part, left out when ``None``.
    :return: Response of the upload, without following the redirect.
    """
    data = {"instrument_id": str(instrument.id) if instrument else ""}
    if part:
        data["part"] = str(part)
    if tuning:
        data["tuning"] = tuning
    return client.post(
        f"/g/beispiel/scores/{score_set.id}/files",
        data=data,
        files={"file": (filename, content, "application/pdf")},
        follow_redirects=False,
    )


def stored_files(settings: Settings, score_set: ScoreSet) -> list[Path]:
    """Lists the files in the storage directory of a score set.

    :param settings: Settings with the data directory.
    :param score_set: Score set whose directory is listed.
    :return: Sorted paths, empty when the directory does not exist.
    """
    directory = score_set_directory(settings.data_dir, score_set.group_id, score_set.id)
    return sorted(directory.iterdir()) if directory.exists() else []


def test_upload_stores_pdf_with_metadata(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Size, page count, role and uploader are stored together with the file."""
    log_in(client, editor, settings)
    content = make_pdf(pages=3)

    response = upload(
        client, score_set, content, instrument_named(db_session, "Horn"), 2, tuning="Bb"
    )

    score_file = db_session.scalar(select(ScoreFile))
    assert response.status_code == 303
    assert score_file.role == ScoreFileRole.PART
    assert score_file.part == "2"
    assert score_file.tuning == "B"
    assert score_file.label == "Horn in B 2"
    assert score_file.page_count == 3
    assert score_file.size_bytes == len(content)
    assert score_file.uploaded_by_id == editor.id
    assert [path.name for path in stored_files(settings, score_set)] == [score_file.stored_name]


def test_filename_is_generated_by_the_server(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """The client file name never reaches the file system."""
    log_in(client, editor, settings)

    upload(client, score_set, make_pdf(), filename="../../../etc/passwd.pdf")

    score_file = db_session.scalar(select(ScoreFile))
    assert "passwd" not in score_file.stored_name
    assert "/" not in score_file.stored_name
    assert len(stored_files(settings, score_set)) == 1


def test_score_instrument_sets_score_role_and_ignores_part_and_tuning(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A score has neither part nor tuning even if they are sent."""
    log_in(client, editor, settings)

    upload(
        client,
        score_set,
        make_pdf(),
        instrument_named(db_session, "Partitur/Direktion"),
        3,
        tuning="B",
    )

    score_file = db_session.scalar(select(ScoreFile))
    assert score_file.role == ScoreFileRole.SCORE
    assert score_file.part is None and score_file.tuning is None


def test_file_without_instrument_is_other(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Uploads without instrument count as other material."""
    log_in(client, editor, settings)

    upload(client, score_set, make_pdf())

    assert db_session.scalar(select(ScoreFile)).role == ScoreFileRole.OTHER


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"Das ist nur Text, kein PDF.", "keine PDF-Datei"),
        (b"%PDF-1.7\nkaputt", "beschädigt"),
        (make_pdf(password="geheim"), "Verschlüsselte"),
    ],
    ids=["no-pdf", "damaged", "encrypted"],
)
def test_invalid_upload_is_rejected_and_leaves_no_file(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    content: bytes,
    message: str,
) -> None:
    """Rejected uploads show the reason and leave neither file nor row behind.

    :param content: Invalid file content.
    :param message: Expected part of the error message.
    """
    log_in(client, editor, settings)

    response = upload(client, score_set, content)

    assert response.status_code == 400
    assert message in response.text
    assert stored_files(settings, score_set) == []
    assert db_session.scalar(select(func.count()).select_from(ScoreFile)) == 0


def test_file_over_the_limit_is_rejected(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A file slightly over the limit is stopped while it is stored."""
    log_in(client, editor, settings)
    content = make_pdf() + b"\0" * (1024 * 1024 + 1024)
    assert settings.max_upload_mb == 1

    response = upload(client, score_set, content)

    assert response.status_code == 400
    assert "zu groß" in response.text
    assert stored_files(settings, score_set) == []


def test_request_far_over_the_limit_is_stopped_by_declared_length(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A Content-Length far over the limit is rejected before the body is read."""
    log_in(client, editor, settings)

    response = upload(client, score_set, b"\0" * (2 * 1024 * 1024))

    assert response.status_code == 413
    assert "zu groß" in response.text


def test_request_without_declared_length_is_counted(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Chunked bodies without Content-Length are counted while they arrive."""
    log_in(client, editor, settings)

    def oversized_body() -> Iterator[bytes]:
        """Streams a body larger than the limit in chunks.

        :return: Iterator over the chunks.
        """
        for _ in range(3):
            yield b"\0" * (1024 * 1024)

    response = client.post(
        f"/g/beispiel/scores/{score_set.id}/files",
        content=oversized_body(),
        headers={"Content-Type": "multipart/form-data; boundary=grenze"},
    )

    assert response.status_code == 413


def test_same_file_twice_is_rejected_and_leaves_no_copy(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A duplicate is detected by its checksum and its copy removed again."""
    log_in(client, editor, settings)
    content = make_pdf()

    upload(client, score_set, content)
    response = upload(client, score_set, content)

    assert response.status_code == 400
    assert "schon hochgeladen" in response.text
    assert len(stored_files(settings, score_set)) == 1


def test_member_downloads_any_file_of_the_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    member: Membership,
) -> None:
    """Members may download every part, served privately as attachment."""
    log_in(client, editor, settings)
    content = make_pdf()
    upload(client, score_set, content, instrument_named(db_session, "Partitur/Direktion"))
    score_file = db_session.scalar(select(ScoreFile))
    log_in(client, member.user, settings)

    response = client.get(f"/g/beispiel/scores/{score_set.id}/files/{score_file.id}")

    assert response.status_code == 200
    # The metadata (#345) is appended as an update, the stored bytes stay in front
    assert response.content.startswith(content)
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment")
    assert "private" in response.headers["cache-control"]


def test_inline_view_opens_in_the_browser(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """``disposition=inline`` lets the browser show the PDF."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf())
    score_file = db_session.scalar(select(ScoreFile))

    response = client.get(
        f"/g/beispiel/scores/{score_set.id}/files/{score_file.id}", params={"disposition": "inline"}
    )

    assert response.headers["content-disposition"].startswith("inline")


def test_outsider_cannot_download_file(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Neither the foreign group's path nor the own group's path serves the file."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf())
    score_file = db_session.scalar(select(ScoreFile))

    other_group = make_group(db_session, "andere")
    outsider = make_user(db_session, "Fremd")
    add_member(db_session, other_group, outsider, Role.EDITOR)
    log_in(client, outsider, settings)

    direct = client.get(f"/g/beispiel/scores/{score_set.id}/files/{score_file.id}")
    through_own_group = client.get(f"/g/andere/scores/{score_set.id}/files/{score_file.id}")

    assert direct.status_code == 404
    assert through_own_group.status_code == 404


def test_file_of_other_score_set_is_not_served_under_this_one(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """A file id only works below the score set it belongs to."""
    other_score_set = make_score_set(db_session, group, "Anderes Stück")
    log_in(client, editor, settings)
    upload(client, other_score_set, make_pdf())
    score_file = db_session.scalar(select(ScoreFile))

    response = client.get(f"/g/beispiel/scores/{score_set.id}/files/{score_file.id}")

    assert response.status_code == 404


def test_missing_file_on_disk_gives_clear_error(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A row without its file gives a clear 404 instead of a server error."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf())
    stored_files(settings, score_set)[0].unlink()
    score_file = db_session.scalar(select(ScoreFile))

    response = client.get(f"/g/beispiel/scores/{score_set.id}/files/{score_file.id}")

    assert response.status_code == 404
    assert "fehlt im Speicher" in response.text


def test_delete_removes_database_row_and_file(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Deleting a file removes row and stored file."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf())
    score_file = db_session.scalar(select(ScoreFile))

    client.post(f"/g/beispiel/scores/{score_set.id}/files/{score_file.id}/delete")

    assert db_session.scalar(select(func.count()).select_from(ScoreFile)) == 0
    assert stored_files(settings, score_set) == []


def test_deleting_score_set_removes_its_files(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Deleting a score set removes its whole storage directory."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf())
    directory = score_set_directory(settings.data_dir, score_set.group_id, score_set.id)
    assert directory.exists()

    client.post(f"/g/beispiel/scores/{score_set.id}/delete")

    assert not directory.exists()


def test_download_name_follows_the_archive_scheme(db_session: Session, score_set: ScoreSet) -> None:
    """Download names combine archive number, title and part."""
    score_file = ScoreFile(instrument=instrument_named(db_session, "Horn"), tuning="F", part="2")

    assert download_filename(score_set, score_file) == "A-1_Böhmischer Traum_Horn in F 2.pdf"


def test_download_name_removes_path_separators(db_session: Session, group: Group) -> None:
    """Slashes and other unsafe characters in titles become hyphens."""
    score_set = make_score_set(db_session, group, "Auf/Ab: Marsch\\Polka")

    name = download_filename(score_set, ScoreFile())

    assert "/" not in name
    assert "\\" not in name
    assert name == "Auf-Ab- Marsch-Polka_Sonstiges.pdf"


def file_labels(page: str) -> list[str]:
    """Extracts the file labels from the parts section of the detail page.

    :param page: HTML of the score set page.
    :return: Labels in display order.
    """
    section = page.split("Stimmen und Besetzung</h2>")[1].split("Notizen</h2>")[0]
    return [
        chunk.split("</strong>")[0].strip()
        for chunk in section.split("<strong data-part-label>")[1:]
    ]


@pytest.fixture
def files_for_filter(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Uploads a score, horn parts 1 and 2 and a tuba part without number.

    :param client: Test client, logged in as the editor afterwards.
    :param settings: Settings of the app under test.
    :param db_session: Database session of the test.
    :param score_set: Score set to upload to.
    :param editor: Editor who uploads.
    """
    log_in(client, editor, settings)
    upload(
        client, score_set, make_pdf(marker="p"), instrument_named(db_session, "Partitur/Direktion")
    )
    upload(
        client,
        score_set,
        make_pdf(marker="h1"),
        instrument_named(db_session, "Horn"),
        1,
        tuning="F",
    )
    upload(
        client,
        score_set,
        make_pdf(marker="h2"),
        instrument_named(db_session, "Horn"),
        2,
        tuning="F",
    )
    upload(client, score_set, make_pdf(marker="t"), instrument_named(db_session, "Tuba"))


def add_own_instrument(
    db: Session,
    member: Membership,
    name: str,
    part: str | None = None,
    tuning: str | None = None,
) -> None:
    """Adds an instrument to a member's profile.

    :param db: Database session, committed at the end.
    :param member: Membership to extend, expired so it reloads its instruments.
    :param name: Instrument name.
    :param part: Part designation, ``None`` for all parts.
    :param tuning: Tuning, ``None`` for every tuning.
    """
    db.add(
        MemberInstrument(
            membership_id=member.id,
            instrument_id=instrument_named(db, name).id,
            tuning=tuning,
            part=part,
        )
    )
    db.commit()
    db.expire(member)


def test_member_sees_own_voice_first_and_can_show_all(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    member: Membership,
    files_for_filter: None,
) -> None:
    """Members see their own part by default and can switch to all parts."""
    add_own_instrument(db_session, member, "Horn", "2")
    log_in(client, member.user, settings)

    default_page = client.get(f"/g/beispiel/scores/{score_set.id}").text
    all_page = client.get(f"/g/beispiel/scores/{score_set.id}", params={"voices": "all"}).text

    assert file_labels(default_page) == ["Horn in F 2"]
    assert "Alle Stimmen anzeigen (4)" in default_page
    assert file_labels(all_page) == [
        "Partitur/Direktion",
        "Horn in F 1",
        "Horn in F 2",
        "Tuba",
    ]


def test_profile_without_part_shows_all_parts_of_the_instrument(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    member: Membership,
    files_for_filter: None,
) -> None:
    """A profile entry without part number matches every part of the instrument."""
    add_own_instrument(db_session, member, "Horn")
    log_in(client, member.user, settings)

    page = client.get(f"/g/beispiel/scores/{score_set.id}").text

    assert file_labels(page) == ["Horn in F 1", "Horn in F 2"]


def test_part_without_number_matches_every_part_of_the_profile(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    member: Membership,
    files_for_filter: None,
) -> None:
    """A file without part number matches any part number in the profile."""
    add_own_instrument(db_session, member, "Tuba", "2")
    log_in(client, member.user, settings)

    assert file_labels(client.get(f"/g/beispiel/scores/{score_set.id}").text) == ["Tuba"]


def test_member_without_instruments_sees_all_with_hint(
    client: TestClient,
    settings: Settings,
    score_set: ScoreSet,
    member: Membership,
    files_for_filter: None,
) -> None:
    """Without instruments in the profile all parts show with a hint to add some."""
    log_in(client, member.user, settings)

    page = client.get(f"/g/beispiel/scores/{score_set.id}").text

    assert len(file_labels(page)) == 4
    assert "deine Instrumente ein" in page


def test_member_without_matching_voice_is_told_so(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    member: Membership,
    files_for_filter: None,
) -> None:
    """When no part matches, the page says so and offers all parts."""
    add_own_instrument(db_session, member, "Posaune")
    log_in(client, member.user, settings)

    page = client.get(f"/g/beispiel/scores/{score_set.id}").text

    assert file_labels(page) == []
    assert "noch keine Stimme" in page
    assert "Alle Stimmen anzeigen (4)" in page


def test_editor_sees_all_by_default_and_can_filter(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
    files_for_filter: None,
) -> None:
    """Editors see all parts by default and can filter to their own."""
    membership = db_session.scalar(select(Membership).where(Membership.user_id == editor.id))
    add_own_instrument(db_session, membership, "Tuba")

    default_page = client.get(f"/g/beispiel/scores/{score_set.id}").text
    filtered_page = client.get(f"/g/beispiel/scores/{score_set.id}", params={"voices": "mine"}).text

    assert len(file_labels(default_page)) == 4
    assert file_labels(filtered_page) == ["Tuba"]


def test_member_has_no_upload_or_delete_controls(
    client: TestClient,
    settings: Settings,
    score_set: ScoreSet,
    member: Membership,
    files_for_filter: None,
) -> None:
    """Controls that members cannot use are not shown to them."""
    log_in(client, member.user, settings)

    page = client.get(f"/g/beispiel/scores/{score_set.id}").text

    assert "Hochladen" not in page
    assert "/delete" not in page.split("Stimmen und Besetzung</h2>")[1].split("Notizen</h2>")[0]


@pytest.mark.parametrize(
    "form", [{"instrument_id": "keine-uuid"}, {"part": "x" * 21}, {"tuning": "B" * 21}]
)
def test_manipulated_upload_fields_give_a_clean_error(
    client: TestClient,
    settings: Settings,
    score_set: ScoreSet,
    editor: User,
    form: dict[str, str],
) -> None:
    """Invalid form fields lead to the 422 page and store nothing.

    :param form: Manipulated form fields.
    """
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/scores/{score_set.id}/files",
        data=form,
        files={"file": ("a.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 422
    assert stored_files(settings, score_set) == []


def test_unknown_instrument_is_rejected_before_storing(
    client: TestClient, settings: Settings, score_set: ScoreSet, editor: User
) -> None:
    """An unknown instrument is rejected before the file is written."""
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/scores/{score_set.id}/files",
        data={"instrument_id": str(uuid.uuid4())},
        files={"file": ("a.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 404
    assert stored_files(settings, score_set) == []


def test_files_without_instrument_are_listed_last(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """Other material comes after all instrument parts."""
    log_in(client, editor, settings)
    upload(client, score_set, make_pdf(marker="sonstiges"))
    upload(client, score_set, make_pdf(marker="tuba"), instrument_named(db_session, "Tuba"))

    assert file_labels(client.get(f"/g/beispiel/scores/{score_set.id}").text) == [
        "Tuba",
        "Sonstiges",
    ]


def test_file_field_gets_a_full_row_in_the_upload_modal(
    client: TestClient, settings: Settings, score_set: ScoreSet, editor: User
) -> None:
    """The file field needs room for button and text (#86): a full row in the upload modal."""
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/scores/{score_set.id}").text

    modal = page.split('id="upload-modal"')[1].split('id="lineup-modal"')[0]
    file_field = modal.split('for="file"')[0].rsplit('<div class="', 1)[1]
    assert file_field.startswith("col-12")
    assert "modal-fullscreen-sm-down" in page.split('id="upload-modal"')[1][:200]
    assert 'class="col-6"' in modal  # tuning and part fields share a row


# --- tuning and part per file (#282) ------------------------------------------------------


def test_upload_normalises_part_and_tuning(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Part "02" is stored as "2", tuning "in Es" as "Es"."""
    log_in(client, editor, settings)

    upload(
        client,
        score_set,
        make_pdf(),
        instrument_named(db_session, "Klarinette"),
        "02",
        tuning="in Es",
    )

    score_file = db_session.scalar(select(ScoreFile))
    assert (score_file.part, score_file.tuning) == ("2", "Es")


def own(db: Session, name: str, tuning: str | None, part: str | None) -> MemberInstrument:
    """Builds a member instrument without storing it.

    :param db: Database session.
    :param name: Instrument name.
    :param tuning: Tuning, ``None`` for every tuning.
    :param part: Part designation, ``None`` for every part.
    :return: The member instrument.
    """
    return MemberInstrument(instrument_id=instrument_named(db, name).id, tuning=tuning, part=part)


def part_file(db: Session, name: str, tuning: str | None, part: str | None) -> ScoreFile:
    """Builds a part file without storing it.

    :param db: Database session.
    :param name: Instrument name.
    :param tuning: Tuning of the file.
    :param part: Part designation of the file.
    :return: The file.
    """
    return ScoreFile(instrument_id=instrument_named(db, name).id, tuning=tuning, part=part)


def test_is_own_file_tuning_rules(db_session: Session) -> None:
    """A member without tuning plays every tuning, one with a tuning only that one or none."""
    file_b = part_file(db_session, "Klarinette", "B", "1")
    file_es = part_file(db_session, "Klarinette", "Es", "1")
    file_plain = part_file(db_session, "Klarinette", None, "1")

    assert is_own_file(file_b, [own(db_session, "Klarinette", None, None)])
    assert is_own_file(file_es, [own(db_session, "Klarinette", None, None)])
    assert is_own_file(file_b, [own(db_session, "Klarinette", "b", None)])
    assert not is_own_file(file_es, [own(db_session, "Klarinette", "B", None)])
    assert is_own_file(file_plain, [own(db_session, "Klarinette", "B", None)])


def test_is_own_file_part_rules(db_session: Session) -> None:
    """A combined part "1+2" is own for parts 1 and 2, a file without part for every part."""
    combined = part_file(db_session, "Klarinette", None, "1+2")
    plain = part_file(db_session, "Klarinette", None, None)
    solo = part_file(db_session, "Klarinette", None, "Solo")

    assert is_own_file(combined, [own(db_session, "Klarinette", None, "1")])
    assert is_own_file(combined, [own(db_session, "Klarinette", None, "2")])
    assert not is_own_file(combined, [own(db_session, "Klarinette", None, "3")])
    assert is_own_file(plain, [own(db_session, "Klarinette", None, "3")])
    assert is_own_file(solo, [own(db_session, "Klarinette", None, "solo")])
    assert not is_own_file(solo, [own(db_session, "Klarinette", None, "1")])
    assert not is_own_file(combined, [own(db_session, "Posaune", None, "1")])
