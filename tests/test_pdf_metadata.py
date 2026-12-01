# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the PDF metadata of delivered parts (#345): fields, downloads, cache, folder.

A part handed to a member carries the data of its score set (title, composer, genre, tags, duration)
in the info dictionary of the PDF copy; the stored file stays as it was uploaded.
"""

import io
import zipfile
from datetime import timedelta
from pathlib import Path

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_score_set, make_user
from tests.helpers import log_in
from tests.test_my_folder import (  # noqa: F401 - pytest fixtures shared with the folder tests
    add_part,
    group,
    setlist,
    trumpeter,
)
from tutti.config import Settings
from tutti.models import Group, Membership, Role, ScoreFile, ScoreSet, Setlist, User
from tutti.modules.noten.delivery import (
    PdfMetadata,
    cached_file,
    copy_with_metadata,
    part_cache_directory,
    part_metadata,
)
from tutti.modules.noten.folder.service import folder_cache_key, plan_folder
from tutti.storage import score_set_directory


@pytest.fixture
def member(db_session: Session, group: Group) -> User:  # noqa: F811
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The member.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def part(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
) -> ScoreFile:
    """Stores a part of a score set with composer, arranger, genre, tags and duration.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :param group: Group of the test.
    :return: The part of the march "Marsch Beispiel".
    """
    score_set = make_score_set(
        db_session,
        group,
        "Marsch Beispiel",
        composer="Erika Muster",
        arranger="Hans Beispiel",
        genre="Marsch",
        archive_number="A-1",
    )
    score_set.piece.tags = ["Konzert", "Fruehling"]
    score_set.piece.duration_seconds = 185
    db_session.commit()
    return add_part(db_session, settings, score_set, "Trompete in B", 2, 2)


def info_of(content: bytes) -> dict[str, str]:
    """Reads the info dictionary of a PDF.

    :param content: Bytes of the PDF.
    :return: PyMuPDF metadata (``title``, ``author``, ``subject``, ``keywords`` and more).
    """
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return dict(document.metadata)


def stored_bytes(settings: Settings, score_set: ScoreSet, score_file: ScoreFile) -> bytes:
    """Reads the stored file of a part.

    :param settings: Settings holding the data directory.
    :param score_set: Score set of the part.
    :param score_file: The part.
    :return: Bytes as uploaded.
    """
    directory = score_set_directory(settings.data_dir, score_set.group_id, score_set.id)
    return (directory / score_file.stored_name).read_bytes()


def cached_parts(settings: Settings, group: Group) -> list[Path]:  # noqa: F811
    """Lists the delivered copies in the parts cache of the group.

    :param settings: Settings holding the data directory.
    :param group: The group.
    :return: Finished files of the cache directory.
    """
    directory = part_cache_directory(settings.data_dir, group.id)
    return sorted(p for p in directory.glob("*.pdf"))


# --- part_metadata ---------------------------------------------------------------------------


def test_part_metadata_names_the_data_of_the_score_set(part: ScoreFile) -> None:
    """Title, authors, genre and keywords (part label, tags, duration) come from the piece."""
    metadata = part_metadata(part.score_set, part)

    assert metadata.title == "Marsch Beispiel"
    assert metadata.authors == ("Erika Muster", "Hans Beispiel")
    assert metadata.subject == "Marsch"
    assert metadata.keywords == (part.label, "Konzert", "Fruehling", "duration:185")
    assert metadata.fields()["author"] == "Erika Muster, Hans Beispiel"


def test_part_metadata_replaces_commas_in_values(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
) -> None:
    """Commas between names become " / " so forScore keeps one entry; other values get a space."""
    score_set = make_score_set(
        db_session,
        group,
        "Walzer Beispiel",
        composer="Erika Muster, Hans Beispiel",
        arranger="Franz Neumann; Grete Probe",
        genre="Walzer, Konzert",
    )
    score_file = add_part(db_session, settings, score_set, "Horn in F", None, 1)

    metadata = part_metadata(score_set, score_file)

    # Two entries for forScore, composer and arranger, each keeping all of its names (#402)
    assert metadata.authors == ("Erika Muster / Hans Beispiel", "Franz Neumann / Grete Probe")
    assert metadata.fields()["author"] == (
        "Erika Muster / Hans Beispiel, Franz Neumann / Grete Probe"
    )
    assert metadata.subject == "Walzer Konzert"


def test_part_metadata_lists_an_arranger_equal_to_the_composer_once(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
) -> None:
    """Composer and arranger that differ only in case appear once among the authors."""
    score_set = make_score_set(
        db_session, group, "Polka Beispiel", composer="Erika Muster", arranger="erika muster"
    )
    score_file = add_part(db_session, settings, score_set, "Horn in F", None, 1)

    assert part_metadata(score_set, score_file).authors == ("Erika Muster",)


@pytest.mark.parametrize("duration", [None, 0])
def test_part_metadata_has_no_duration_keyword_without_a_duration(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    duration: int | None,
) -> None:
    """A missing or zero duration adds no ``duration:`` keyword."""
    score_set = make_score_set(db_session, group, "Polka Beispiel")
    score_set.piece.duration_seconds = duration
    score_set.piece.tags = ["Konzert"]
    db_session.commit()
    score_file = add_part(db_session, settings, score_set, "Horn in F", None, 1)

    keywords = part_metadata(score_set, score_file).keywords

    assert keywords == (score_file.label, "Konzert")


# --- web download ----------------------------------------------------------------------------


def test_web_download_carries_the_metadata_and_leaves_the_stored_file(
    client: TestClient,
    settings: Settings,
    member: User,
    part: ScoreFile,
) -> None:
    """The web download has title, author, subject and keywords; the stored bytes stay unchanged."""
    original = stored_bytes(settings, part.score_set, part)
    log_in(client, member, settings)

    response = client.get(f"/g/beispiel/scores/{part.score_set_id}/files/{part.id}")

    assert response.status_code == 200
    info = info_of(response.content)
    assert info["title"] == "Marsch Beispiel"
    assert info["author"] == "Erika Muster, Hans Beispiel"
    assert info["subject"] == "Marsch"
    assert info["keywords"] == f"{part.label}, Konzert, Fruehling, duration:185"
    # The metadata is an appended update: the uploaded bytes stay in front
    assert response.content.startswith(original)
    assert response.content != original
    assert stored_bytes(settings, part.score_set, part) == original


def test_second_identical_download_reuses_the_cached_copy(
    client: TestClient,
    settings: Settings,
    group: Group,  # noqa: F811
    member: User,
    part: ScoreFile,
) -> None:
    """Two downloads with unchanged data leave exactly one file in the parts cache."""
    log_in(client, member, settings)
    url = f"/g/beispiel/scores/{part.score_set_id}/files/{part.id}"

    first = client.get(url)
    second = client.get(url)

    assert first.status_code == second.status_code == 200
    assert second.content == first.content
    assert len(cached_parts(settings, group)) == 1


def test_changed_composer_gives_a_new_author_and_a_new_cache_file(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    member: User,
    part: ScoreFile,
) -> None:
    """After the composer changes, the next download shows the new author from a new copy."""
    log_in(client, member, settings)
    url = f"/g/beispiel/scores/{part.score_set_id}/files/{part.id}"
    before = client.get(url)

    part.score_set.piece.composer = "Franz Neumann"
    db_session.commit()
    after = client.get(url)

    assert info_of(before.content)["author"] == "Erika Muster, Hans Beispiel"
    assert info_of(after.content)["author"] == "Franz Neumann, Hans Beispiel"
    assert len(cached_parts(settings, group)) == 2


# --- API download ----------------------------------------------------------------------------


def api_headers(app: FastAPI, settings: Settings, user: User) -> dict[str, str]:
    """Builds the bearer header of a user for the fake identity provider.

    :param app: The app, its token check is pointed at the fake provider.
    :param settings: Settings of the app.
    :param user: User the token is issued for.
    :return: Header with the access token.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def test_api_download_defaults_to_the_stored_bytes(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    member: User,
    part: ScoreFile,
) -> None:
    """Without ``metadata`` the API sends exactly the stored bytes, so ``sha256`` stays true."""
    headers = api_headers(app, settings, member)

    response = client.get(
        f"/api/v1/g/beispiel/scores/{part.score_set_id}/files/{part.id}", headers=headers
    )

    assert response.status_code == 200
    assert response.content == stored_bytes(settings, part.score_set, part)


def test_api_download_with_metadata_carries_the_metadata(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    member: User,
    part: ScoreFile,
) -> None:
    """With ``?metadata=true`` the API delivers the copy with the data, after the stored bytes."""
    headers = api_headers(app, settings, member)
    original = stored_bytes(settings, part.score_set, part)

    response = client.get(
        f"/api/v1/g/beispiel/scores/{part.score_set_id}/files/{part.id}?metadata=true",
        headers=headers,
    )

    assert response.status_code == 200
    info = info_of(response.content)
    assert info["title"] == "Marsch Beispiel"
    assert info["author"] == "Erika Muster, Hans Beispiel"
    assert info["subject"] == "Marsch"
    assert info["keywords"] == f"{part.label}, Konzert, Fruehling, duration:185"
    assert response.content.startswith(original)
    assert response.content != original


def test_api_download_of_a_foreign_group_is_404(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    part: ScoreFile,
) -> None:
    """A user without membership gets 404, also with ``metadata=true``."""
    outsider = make_user(db_session, "Fremder")
    headers = api_headers(app, settings, outsider)

    response = client.get(
        f"/api/v1/g/beispiel/scores/{part.score_set_id}/files/{part.id}?metadata=true",
        headers=headers,
    )

    assert response.status_code == 404


# --- copy_with_metadata ----------------------------------------------------------------------


def test_copy_with_metadata_falls_back_to_a_plain_copy(tmp_path: Path) -> None:
    """A file PyMuPDF cannot open is delivered as stored and nothing is raised."""
    source = tmp_path / "broken.pdf"
    source.write_bytes(b"%PDF-1.4 broken")
    target = tmp_path / "copy.pdf"

    copy_with_metadata(source, target, PdfMetadata(title="Marsch Beispiel"))

    assert target.read_bytes() == b"%PDF-1.4 broken"
    assert not target.with_name("copy.pdf.full").exists()


def test_copy_with_metadata_leaves_an_encrypted_part_as_stored(tmp_path: Path) -> None:
    """A part with a password is delivered as stored, the metadata is skipped."""
    source = tmp_path / "locked.pdf"
    with pymupdf.open() as document:
        document.new_page()
        document.save(source, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    target = tmp_path / "copy.pdf"

    copy_with_metadata(source, target, PdfMetadata(title="Marsch Beispiel"))

    assert target.read_bytes() == source.read_bytes()
    assert not target.with_name("copy.pdf.full").exists()


def test_copy_with_metadata_falls_back_on_any_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error of PyMuPDF that is no RuntimeError still gives the plain copy and no leftover."""
    source = tmp_path / "part.pdf"
    with pymupdf.open() as document:
        document.new_page()
        document.save(source)
    target = tmp_path / "copy.pdf"

    def explode(self: pymupdf.Document, *args: object, **kwargs: object) -> None:
        """Stands in for ``saveIncr`` and fails with an unrelated error."""
        raise KeyError("boom")

    monkeypatch.setattr(pymupdf.Document, "saveIncr", explode)

    copy_with_metadata(source, target, PdfMetadata(title="Marsch Beispiel"))

    assert target.read_bytes() == source.read_bytes()
    assert not target.with_name("copy.pdf.full").exists()


def test_cached_file_leaves_nothing_behind_when_the_build_fails(tmp_path: Path) -> None:
    """The error of ``write`` propagates and no ``.part`` file stays in the directory."""
    target = tmp_path / "cache" / "abc.pdf"

    def write(path: Path) -> None:
        """Writes a start of the file, then fails."""
        path.write_bytes(b"half")
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        cached_file(target, write, timedelta(days=3))

    assert list(target.parent.iterdir()) == []


# --- Meine Mappe -----------------------------------------------------------------------------


def test_merged_folder_pdf_is_titled_with_the_setlist_name(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """The merged PDF names the setlist as title and keyword, and "Tutti" as creator."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download")

    assert response.status_code == 200
    info = info_of(response.content)
    assert info["title"] == "Frühjahrskonzert"
    assert info["keywords"] == "Frühjahrskonzert"
    assert info["creator"] == "Tutti"


def test_zip_entries_carry_the_metadata_of_their_part(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """Each PDF in the ZIP has the title, author and keywords of its own score set."""
    march = setlist.entries[0].score_set
    march.piece.composer = "Erika Muster"
    march.piece.genre = "Marsch"
    db_session.commit()
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download?format=zip")

    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert archive.namelist() == ["01_A-1_Marsch_Trompete in B 2.pdf"]
    info = info_of(archive.read(archive.namelist()[0]))
    assert info["title"] == "Marsch"
    assert info["author"] == "Erika Muster"
    assert info["subject"] == "Marsch"
    assert info["keywords"].split(", ")[0] == "Trompete in B 2"


def folder_zip_entry(content: bytes) -> bytes:
    """Reads the only PDF of a ZIP.

    :param content: Bytes of the archive.
    :return: Bytes of its single entry.
    """
    archive = zipfile.ZipFile(io.BytesIO(content))
    assert len(archive.namelist()) == 1
    return archive.read(archive.namelist()[0])


def test_api_folder_zip_defaults_to_the_stored_bytes(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """Without ``metadata`` the ZIP entry is the stored file."""
    headers = api_headers(app, settings, trumpeter)
    score_set = setlist.entries[0].score_set
    # The trumpeter of the fixture gets trumpet 2 of the march
    score_file = db_session.scalars(
        select(ScoreFile).where(
            ScoreFile.score_set_id == score_set.id, ScoreFile.stored_name == "Trompete_in_B-2.pdf"
        )
    ).one()

    response = client.get(
        f"/api/v1/g/beispiel/folder/{setlist.id}/download?format=zip", headers=headers
    )

    assert response.status_code == 200
    assert folder_zip_entry(response.content) == stored_bytes(settings, score_set, score_file)


def test_api_folder_zip_with_metadata_carries_the_part_metadata(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """With ``metadata=true`` the ZIP entry has title and author of its score set."""
    headers = api_headers(app, settings, trumpeter)
    march = setlist.entries[0].score_set
    march.piece.composer = "Erika Muster"
    db_session.commit()

    response = client.get(
        f"/api/v1/g/beispiel/folder/{setlist.id}/download?format=zip&metadata=true",
        headers=headers,
    )

    assert response.status_code == 200
    info = info_of(folder_zip_entry(response.content))
    assert info["title"] == "Marsch"
    assert info["author"] == "Erika Muster"


def test_folder_cache_key_zip_changes_with_the_composer_pdf_does_not(
    db_session: Session,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """A changed composer gives a new ZIP key; the merged PDF names only the setlist."""
    membership = db_session.scalar(select(Membership).where(Membership.user_id == trumpeter.id))
    plan = plan_folder(setlist, membership.instruments)
    zip_before = folder_cache_key(plan, "zip")
    pdf_before = folder_cache_key(plan, "pdf")

    setlist.entries[0].score_set.piece.composer = "Franz Neumann"
    db_session.commit()
    db_session.refresh(setlist)
    plan = plan_folder(setlist, membership.instruments)

    assert folder_cache_key(plan, "zip") != zip_before
    assert folder_cache_key(plan, "pdf") == pdf_before


@pytest.mark.parametrize("fmt", ["pdf", "zip"])
def test_folder_cache_key_without_metadata_differs(
    db_session: Session,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    fmt: str,
) -> None:
    """The folder without metadata has its own key, so it never reuses the copy with metadata."""
    membership = db_session.scalar(select(Membership).where(Membership.user_id == trumpeter.id))
    plan = plan_folder(setlist, membership.instruments)

    assert folder_cache_key(plan, fmt, metadata=False) != folder_cache_key(plan, fmt)


# --- ETag and Range --------------------------------------------------------------------------


def test_inline_view_answers_a_range_request_with_206(
    client: TestClient,
    settings: Settings,
    member: User,
    part: ScoreFile,
) -> None:
    """A ``Range`` request of the inline view gets 206 with exactly the requested bytes."""
    log_in(client, member, settings)
    url = f"/g/beispiel/scores/{part.score_set_id}/files/{part.id}?disposition=inline"
    full = client.get(url)

    response = client.get(url, headers={"Range": "bytes=0-9"})

    assert response.status_code == 206
    assert response.content == full.content[:10]
    assert response.headers["content-range"].startswith("bytes 0-9/")


def test_repeated_downloads_send_the_same_etag_and_if_range_resumes(
    client: TestClient,
    settings: Settings,
    member: User,
    part: ScoreFile,
) -> None:
    """The ETag is stable across downloads; ``If-Range`` with it resumes with 206."""
    log_in(client, member, settings)
    url = f"/g/beispiel/scores/{part.score_set_id}/files/{part.id}"

    first = client.get(url)
    second = client.get(url)
    etag = first.headers["etag"]
    resumed = client.get(url, headers={"Range": "bytes=5-", "If-Range": etag})
    stale = client.get(url, headers={"Range": "bytes=5-", "If-Range": '"other"'})

    assert etag.startswith('"') and etag == second.headers["etag"]
    assert resumed.status_code == 206
    assert resumed.content == first.content[5:]
    # A changed validator makes the server send the whole file again
    assert stale.status_code == 200
    assert stale.content == first.content
