# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table of contents in front of a repertoire folder (#408).

A Mappe (``SetlistKind.REPERTOIRE``) starts with its table of contents in the merged PDF, the ZIP,
the forScore export and the API; a normal setlist stays as it was. The cache keys of the folder
and the export follow the fingerprint of the table. PDFs are synthetic, clubs and titles are
invented (Beispielstadt).
"""

import io
import zipfile
from dataclasses import replace
from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import add_piece_entry, make_score_set
from tests.helpers import log_in
from tests.test_folder_forscore import headers_for, idp  # noqa: F401 - fixture and helper
from tests.test_my_folder import (  # noqa: F401 - pytest fixtures shared with the folder tests
    add_part,
    group,
    setlist,
    trumpeter,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.forscore import read_setlist_export
from tutti.models import Group, MemberInstrument, Membership, Setlist, SetlistKind, User
from tutti.modules.noten.folder.forscore import forscore_cache_key, plan_forscore
from tutti.modules.noten.folder.service import folder_cache_key, plan_folder
from tutti.modules.noten.setlists import toc as toc_module
from tutti.modules.noten.setlists.toc import Toc, TocSection, build_toc

TOC_TITLE = "Inhaltsverzeichnis"


@pytest.fixture
def mappe(db_session: Session, settings: Settings, group: Group) -> Setlist:  # noqa: F811
    """Builds a repertoire folder with two pieces, each with a trumpet 2 part.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :param group: Group of the test.
    :return: The folder "Standardmappe Beispielstadt".
    """
    folder = Setlist(group_id=group.id, name="Standardmappe Beispielstadt")
    folder.kind = SetlistKind.REPERTOIRE
    folder.type = None
    db_session.add(folder)
    db_session.commit()
    for title, pages in (("Frühlingsmarsch", 2), ("Abendlied", 3)):
        score_set = make_score_set(db_session, group, title)
        add_part(db_session, settings, score_set, "Trompete in B", 2, pages)
        add_piece_entry(db_session, folder, score_set)
    return folder


def page_texts(pdf: bytes) -> list[str]:
    """Reads the text of every page of a PDF.

    :param pdf: Content of the PDF.
    :return: Text per page.
    """
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return [page.get_text() for page in document]


def bookmarks(pdf: bytes) -> list[tuple[str, int]]:
    """Reads the top-level bookmarks of a PDF.

    :param pdf: Content of the PDF.
    :return: Title and page number (from 1) of each bookmark in order.
    """
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return [(title, page) for _, title, page in document.get_toc()]


def own_parts(db: Session, user: User) -> list[MemberInstrument]:
    """Loads the instruments of a member.

    :param db: Database session.
    :param user: The member.
    :return: Their instruments.
    """
    query = select(MemberInstrument).join(Membership).where(Membership.user_id == user.id)
    return list(db.scalars(query))


def toc_of(settings: Settings, group: Group, folder: Setlist, month: int = 12) -> Toc:  # noqa: F811
    """Builds the table of contents of a folder for a given month.

    :param settings: Settings of the test, for the file store.
    :param group: Group of the folder.
    :param folder: The folder.
    :param month: Month of "Stand".
    :return: The table.
    """
    return build_toc(file_store(settings), group, folder, date(2026, month, 1))


# --- web PDF ----------------------------------------------------------------------------------


def test_mappe_pdf_starts_with_the_table_of_contents(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
) -> None:
    """The merged PDF of a Mappe has the table first (own bookmark), then the parts in order."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{mappe.id}/download?format=pdf")

    assert response.status_code == 200
    texts = page_texts(response.content)
    assert TOC_TITLE in texts[0]
    assert "Frühlingsmarsch" in texts[0] and "Abendlied" in texts[0]
    # One table page, then 2 + 3 pages of parts
    assert len(texts) == 1 + 2 + 3
    marks = bookmarks(response.content)
    assert marks[0] == (f"{TOC_TITLE} Standardmappe Beispielstadt", 1)
    assert marks[1:] == [("1. Frühlingsmarsch", 2), ("2. Abendlied", 4)]


def test_concert_setlist_pdf_has_no_table_of_contents(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """A normal setlist is merged as before: no table page and no bookmark for it."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download?format=pdf")

    assert response.status_code == 200
    assert len(page_texts(response.content)) == 2
    assert all(TOC_TITLE not in text for text in page_texts(response.content))
    assert all(TOC_TITLE not in title for title, _ in bookmarks(response.content))


# --- ZIP --------------------------------------------------------------------------------------


def test_mappe_zip_starts_with_the_table_of_contents_pdf(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
) -> None:
    """The first ZIP entry of a Mappe is ``00_<table>.pdf`` and is a PDF with the table."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{mappe.id}/download?format=zip")

    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    first = archive.namelist()[0]
    assert first.startswith("00_") and first.endswith(".pdf")
    assert TOC_TITLE in first
    content = archive.read(first)
    assert content.startswith(b"%PDF")
    assert TOC_TITLE in page_texts(content)[0]
    assert len(archive.namelist()) == 3


def test_concert_setlist_zip_has_no_table_of_contents(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    """The ZIP of a normal setlist holds only numbered parts, none starting with ``00_``."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/download?format=zip")

    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert names == ["01_A-1_Marsch_Trompete in B 2.pdf"]


# --- forScore ---------------------------------------------------------------------------------


def test_mappe_forscore_with_pdfs_has_the_table_as_first_item_and_file(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
) -> None:
    """With PDFs the first line is the table and its PDF is the first file of the export."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{mappe.id}/forscore.4ss?pdfs=true")

    assert response.status_code == 200
    read = read_setlist_export(response.content, mappe.name)
    assert read.setlist.items[0].title == f"{TOC_TITLE} Standardmappe Beispielstadt"
    assert [i.title for i in read.setlist.items][1:] == [
        "Frühlingsmarsch – Trompete in B 2",
        "Abendlied – Trompete in B 2",
    ]
    assert len(read.files) == 3
    first = read.files[0]
    assert first.metadata.file_path == read.setlist.items[0].file_path
    assert TOC_TITLE in page_texts(first.pdf)[0]


def test_mappe_forscore_without_pdfs_has_the_table_line_only(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
) -> None:
    """Without PDFs the export still starts with the table's line and carries no files."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{mappe.id}/forscore.4ss?pdfs=false")

    assert response.status_code == 200
    read = read_setlist_export(response.content, mappe.name)
    assert read.files == ()
    assert read.setlist.items[0].title == f"{TOC_TITLE} Standardmappe Beispielstadt"
    assert len(read.setlist.items) == 3


@pytest.mark.parametrize("pdfs", ["true", "false"])
def test_concert_setlist_forscore_has_no_table_of_contents(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    pdfs: str,
) -> None:
    """The export of a normal setlist starts with its first part, with or without PDFs."""
    log_in(client, trumpeter, settings)

    response = client.get(f"/g/beispiel/folder/{setlist.id}/forscore.4ss?pdfs={pdfs}")

    read = read_setlist_export(response.content, setlist.name)
    assert all(TOC_TITLE not in i.title for i in read.setlist.items)
    assert read.setlist.items[0].title == "Marsch – Trompete in B 2"
    assert len(read.files) == (1 if pdfs == "true" else 0)


# --- cache keys -------------------------------------------------------------------------------


def test_folder_cache_key_follows_the_table_of_contents(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
) -> None:
    """The key differs with and without a table and when its fingerprint changes, and is stable
    for equal input."""
    own = own_parts(db_session, trumpeter)
    december = toc_of(settings, group, mappe, 12)
    january = toc_of(settings, group, mappe, 1)
    renamed = replace(december, sections=(TocSection(None, ("Anderer Titel", "Abendlied")),))

    def key(toc: Toc | None, fmt: str) -> str:
        return folder_cache_key(plan_folder(mappe, own, toc), fmt)

    for fmt in ("pdf", "zip"):
        assert key(december, fmt) == key(toc_of(settings, group, mappe, 12), fmt)
        assert key(december, fmt) != key(None, fmt)
        assert key(december, fmt) != key(january, fmt)
        assert key(december, fmt) != key(renamed, fmt)


def test_forscore_cache_key_follows_the_table_of_contents(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
) -> None:
    """The export key differs with and without a table and when its fingerprint changes, and is
    stable for equal input."""
    own = own_parts(db_session, trumpeter)
    december = toc_of(settings, group, mappe, 12)
    renamed = replace(december, sections=(TocSection(None, ("Anderer Titel", "Abendlied")),))

    def key(toc: Toc | None) -> str:
        return forscore_cache_key(plan_forscore(plan_folder(mappe, own, toc), group.name))

    assert key(december) == key(toc_of(settings, group, mappe, 12))
    assert key(december) != key(None)
    assert key(december) != key(toc_of(settings, group, mappe, 1))
    assert key(december) != key(renamed)


@pytest.fixture
def asset_loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Counts reads of logo and heading font while a table is drawn.

    :param monkeypatch: Pytest monkeypatch.
    :return: A list that gets one entry per read.
    """
    calls: list[str] = []
    monkeypatch.setattr(toc_module, "logo_png", lambda store, _group: calls.append("logo"))
    monkeypatch.setattr(toc_module, "heading_font_ttf", lambda store, _group: calls.append("font"))
    return calls


@pytest.mark.parametrize(
    "path",
    ["download?format=pdf", "download?format=zip", "forscore.4ss?pdfs=true"],
    ids=["pdf", "zip", "forscore"],
)
def test_cache_hit_of_a_mappe_does_not_load_assets_again(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
    asset_loads: list[str],
    path: str,
) -> None:
    """The first request draws the table and reads logo and font, the second one is served from
    the cache without reading them.

    :param path: Download or export under the folder URL.
    """
    log_in(client, trumpeter, settings)
    url = f"/g/beispiel/folder/{mappe.id}/{path}"

    assert client.get(url).status_code == 200
    assert sorted(asset_loads) == ["font", "logo"]
    asset_loads.clear()
    assert client.get(url).status_code == 200

    assert asset_loads == []


# --- API --------------------------------------------------------------------------------------


def test_api_mappe_download_starts_with_the_table_of_contents(
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
    trumpeter: User,  # noqa: F811
    mappe: Setlist,
    setlist: Setlist,  # noqa: F811
) -> None:
    """The API's merged PDF and ZIP of a Mappe start with the table, a normal setlist's do not."""
    headers = headers_for(idp, trumpeter)
    base = "/api/v1/g/beispiel/folder"

    merged = client.get(f"{base}/{mappe.id}/download", headers=headers)
    zipped = client.get(f"{base}/{mappe.id}/download?format=zip", headers=headers)
    concert = client.get(f"{base}/{setlist.id}/download", headers=headers)

    assert merged.status_code == zipped.status_code == concert.status_code == 200
    assert TOC_TITLE in page_texts(merged.content)[0]
    assert bookmarks(merged.content)[0][0].startswith(TOC_TITLE)
    assert zipfile.ZipFile(io.BytesIO(zipped.content)).namelist()[0].startswith("00_")
    assert all(TOC_TITLE not in text for text in page_texts(concert.content))
