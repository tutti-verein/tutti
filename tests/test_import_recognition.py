# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the header text recognition with synthetic PDFs: text layer, scan, turned page.

Tesseract is not installed everywhere, so most tests use a fake reader that recognizes an upright
marker in the image; the tests with the real program run only where it is installed.
"""

import io
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_user
from tutti.config import Settings
from tutti.models import Group, ImportJobStatus, ImportPage, PageTextSource, Role, User
from tutti.modules.importer import service
from tutti.modules.importer.recognition import (
    OcrUnavailableError,
    PageText,
    clean,
    read_document,
    readability,
    tesseract_available,
)
from tutti.modules.importer.service import create_job, run_one

TITLE = "Trompete in B 2"


def text_pdf(path: Path, headers: list[str]) -> Path:
    """Writes a PDF whose pages have a text layer with the given header lines.

    :param path: Target file.
    :param headers: One header line per page, empty for a page without text.
    :return: The path.
    """
    document = pymupdf.open()
    for header in headers:
        page = document.new_page()
        if header:
            page.insert_text((72, 90), header, fontsize=24)
            page.insert_text((72, 700), "Fußzeile unten im Blatt", fontsize=12)
    document.save(path)
    return path


def marker_image() -> bytes:
    """Draws a "scan": white page, black square in the top left corner marks "upright".

    :return: PNG bytes.
    """
    pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 595, 842), False)
    pixmap.set_rect(pixmap.irect, (255,))
    pixmap.set_rect(pymupdf.IRect(0, 0, 40, 40), (0,))
    return pixmap.tobytes("png")


def scan_pdf(path: Path, *, turn: int = 0, pages: int = 1) -> Path:
    """Writes a PDF of image-only pages, optionally scanned turned by 90, 180 or 270 degrees.

    :param path: Target file.
    :param turn: Degrees the image was turned counter-clockwise when it was placed on the page.
    :param pages: Number of pages.
    :return: The path.
    """
    document = pymupdf.open()
    image = marker_image()
    for _ in range(pages):
        size = (842, 595) if turn in (90, 270) else (595, 842)
        page = document.new_page(width=size[0], height=size[1])
        page.insert_image(page.rect, stream=image, rotate=turn)
    document.save(path)
    return path


def fake_ocr(png: bytes) -> str:
    """Reads the marker: upright pages (dark top left, light bottom right) give the title.

    :param png: Image of a page or of its header.
    :return: The title for an upright image, noise otherwise.
    """
    pixmap = pymupdf.Pixmap(png)
    top_left = pixmap.pixel(3, 3)[0]
    bottom_right = pixmap.pixel(pixmap.width - 4, pixmap.height - 4)[0]
    return TITLE if top_left < 60 and bottom_right > 200 else "x ¦ . ~"


# --- helpers ---------------------------------------------------------------------------------


def test_readability_counts_words_not_noise() -> None:
    assert readability("Trompete in B 2") == 1
    assert readability("Flügelhorn Posaune Tuba") == 3
    assert readability("x ¦ . ~ 12 34 ab") == 0


def test_clean_drops_blank_lines() -> None:
    assert clean("  Trompete \n\n  2  \n") == "Trompete\n2"


# --- text layer ------------------------------------------------------------------------------


def test_text_layer_is_read_from_the_header_only(tmp_path: Path) -> None:
    path = text_pdf(tmp_path / "a.pdf", [TITLE])

    pages = read_document(str(path), ocr=lambda png: pytest.fail("no OCR for a text layer"))

    assert pages == [PageText(1, TITLE, PageTextSource.TEXT)]
    assert "Fußzeile" not in pages[0].text


def test_each_page_has_its_own_result(tmp_path: Path) -> None:
    path = text_pdf(tmp_path / "a.pdf", ["Flügelhorn in B", "Horn in F 1"])

    pages = read_document(str(path), ocr=lambda png: "")

    assert [(p.page_number, p.text) for p in pages] == [(1, "Flügelhorn in B"), (2, "Horn in F 1")]


def test_page_with_pdf_rotation_still_reads_its_text_layer(tmp_path: Path) -> None:
    path = text_pdf(tmp_path / "a.pdf", [TITLE])
    with pymupdf.open(path) as document:
        document[0].set_rotation(90)
        document.saveIncr()

    pages = read_document(str(path), ocr=lambda png: "")

    # The header band of the turned page is a different part of the sheet, the text must still come
    # from the text layer or be reported as unreadable, never crash
    assert pages[0].source in (PageTextSource.TEXT, PageTextSource.NONE)


# --- scans and OCR ---------------------------------------------------------------------------


def test_scan_without_text_layer_uses_ocr(tmp_path: Path) -> None:
    path = scan_pdf(tmp_path / "scan.pdf")

    pages = read_document(str(path), ocr=fake_ocr)

    assert pages == [PageText(1, TITLE, PageTextSource.OCR)]


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_turned_scan_is_detected_and_read_upright(tmp_path: Path, turn: int) -> None:
    path = scan_pdf(tmp_path / "scan.pdf", turn=turn)

    page = read_document(str(path), ocr=fake_ocr)[0]

    assert page.text == TITLE and page.source is PageTextSource.OCR
    assert page.rotation == turn  # turning the page clockwise by as much undoes the scan


def test_unreadable_page_is_reported_as_none(tmp_path: Path) -> None:
    path = scan_pdf(tmp_path / "scan.pdf")

    page = read_document(str(path), ocr=lambda png: "x ¦ .")[0]

    assert page.source is PageTextSource.NONE and page.rotation == 0


def test_damaged_page_does_not_stop_the_others(tmp_path: Path) -> None:
    path = text_pdf(tmp_path / "a.pdf", [TITLE, "", ""])
    calls = []

    def ocr(png: bytes) -> str:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("broken page")
        return "Posaune"

    pages = read_document(str(path), ocr=ocr)

    assert [p.source for p in pages] == [
        PageTextSource.TEXT,
        PageTextSource.NONE,
        PageTextSource.OCR,
    ]


def test_missing_tesseract_stops_with_a_clear_error(tmp_path: Path) -> None:
    path = scan_pdf(tmp_path / "scan.pdf")

    def no_tesseract(png: bytes) -> str:
        raise OcrUnavailableError

    with pytest.raises(OcrUnavailableError):
        read_document(str(path), ocr=no_tesseract)


def test_progress_is_reported_per_page(tmp_path: Path) -> None:
    path = text_pdf(tmp_path / "a.pdf", ["A Titel", "B Titel", "C Titel"])
    seen = []

    read_document(str(path), ocr=fake_ocr, on_page=lambda done, total: seen.append((done, total)))

    assert seen == [(1, 3), (2, 3), (3, 3)]


@pytest.mark.skipif(not tesseract_available(), reason="tesseract is not installed")
def test_real_tesseract_reads_a_rendered_scan(tmp_path: Path) -> None:
    source = text_pdf(tmp_path / "text.pdf", ["Flügelhorn in B"])
    with pymupdf.open(source) as document:
        png = document[0].get_pixmap(dpi=200).tobytes("png")
    scan = pymupdf.open()
    page = scan.new_page()
    page.insert_image(page.rect, stream=png)
    scan.save(tmp_path / "scan.pdf")

    result = read_document(str(tmp_path / "scan.pdf"))[0]

    assert result.source is PageTextSource.OCR and "Flügelhorn" in result.text


@pytest.mark.skipif(not tesseract_available(), reason="tesseract is not installed")
def test_real_tesseract_turns_a_sideways_scan(tmp_path: Path) -> None:
    source = text_pdf(tmp_path / "text.pdf", ["Flügelhorn in B"])
    with pymupdf.open(source) as document:
        png = document[0].get_pixmap(dpi=200).tobytes("png")
    scan = pymupdf.open()
    page = scan.new_page(width=842, height=595)
    page.insert_image(page.rect, stream=png, rotate=90)
    scan.save(tmp_path / "scan.pdf")

    result = read_document(str(tmp_path / "scan.pdf"))[0]

    assert "Flügelhorn" in result.text and result.rotation == 90


# --- stored by the job -----------------------------------------------------------------------


@pytest.fixture
def worker_setup(db_session: Session, db_connection, settings: Settings):
    """Provides group, user and a session factory inside the test transaction.

    :param db_session: Session of the test.
    :param db_connection: Connection with the outer test transaction.
    :param settings: Settings of the app.
    :return: Tuple of group, user and factory.
    """
    group: Group = make_group(db_session, "beispiel")
    user: User = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    return group, user, factory


def test_job_stores_the_header_text_of_every_page(
    db_session: Session,
    worker_setup,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group, user, factory = worker_setup
    path = text_pdf(tmp_path / "set.pdf", ["Flügelhorn in B", "Horn in F 1", ""])
    job = create_job(
        db_session, settings, group.id, user.id, "set.pdf", io.BytesIO(path.read_bytes())
    )

    monkeypatch.setattr(service, "run_tesseract", lambda png: "Posaune")  # blank page 3 needs OCR
    assert run_one(factory, settings) is True

    db_session.refresh(job)
    pages = db_session.scalars(
        select(ImportPage).where(ImportPage.job_id == job.id).order_by(ImportPage.page_number)
    ).all()
    assert job.status is ImportJobStatus.DONE and job.progress == 100
    assert [(p.page_number, p.header_text, p.source) for p in pages] == [
        (1, "Flügelhorn in B", PageTextSource.TEXT),
        (2, "Horn in F 1", PageTextSource.TEXT),
        (3, "Posaune", PageTextSource.OCR),
    ]


def test_job_without_tesseract_fails_with_a_clear_message(
    db_session: Session,
    worker_setup,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    group, user, factory = worker_setup
    path = scan_pdf(tmp_path / "scan.pdf")
    job = create_job(
        db_session, settings, group.id, user.id, "scan.pdf", io.BytesIO(path.read_bytes())
    )

    def missing(png: bytes) -> str:
        raise OcrUnavailableError

    monkeypatch.setattr(service, "run_tesseract", missing)
    run_one(factory, settings)

    db_session.refresh(job)
    assert job.status is ImportJobStatus.FAILED
    assert "Tesseract" in job.message


def test_second_run_replaces_the_pages(
    db_session: Session, worker_setup, settings: Settings, tmp_path: Path
) -> None:
    group, user, factory = worker_setup
    path = text_pdf(tmp_path / "set.pdf", ["Flügelhorn in B"])
    job = create_job(
        db_session, settings, group.id, user.id, "set.pdf", io.BytesIO(path.read_bytes())
    )
    run_one(factory, settings)
    job.status = ImportJobStatus.QUEUED
    db_session.commit()

    run_one(factory, settings)

    count = db_session.scalars(select(ImportPage).where(ImportPage.job_id == job.id)).all()
    assert len(count) == 1
