# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the measurement of the part recognition: table, judgement, report, synthetic PDFs."""

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from tests.test_import_recognition import fake_ocr, scan_pdf, text_pdf
from tutti.models import PageTextSource
from tutti.modules.importer.assignment import Candidate, assign_pages, load_candidates
from tutti.modules.importer.evaluation import (
    SCAN_FILE,
    TEXT_FILE,
    EvaluationError,
    Expectation,
    file_kind,
    format_report,
    judge,
    measure,
    parse_expectations,
    parse_pages,
)
from tutti.modules.importer.recognition import PageText


@pytest.fixture
def candidates(db_session: Session) -> list[Candidate]:
    """Loads the instruments of the base list.

    :param db_session: Database session of the test.
    :return: The candidates.
    """
    return load_candidates(db_session)


# --- the table -------------------------------------------------------------------------------


def test_pages_specifications() -> None:
    assert parse_pages("") == ()
    assert parse_pages("1-3") == (1, 2, 3)
    assert parse_pages("1,2, 5") == (1, 2, 5)
    assert parse_pages("2-3;7") == (2, 3, 7)


@pytest.mark.parametrize("text", ["0", "3-1", "a", "1-"])
def test_bad_page_specifications(text: str) -> None:
    with pytest.raises(ValueError):
        parse_pages(text)


def test_table_is_read_with_bom_and_optional_columns() -> None:
    text = "﻿datei;seiten;instrument;nummer\nsatz.pdf;1-2;Trompete;2\nsatz.pdf;;Posaune;\n"

    assert parse_expectations(text) == [
        Expectation("satz.pdf", (1, 2), "Trompete", 2),
        Expectation("satz.pdf", (), "Posaune", None),
    ]


def test_table_without_pages_and_number_columns_works() -> None:
    assert parse_expectations("datei;instrument\na.pdf;Tuba\n") == [
        Expectation("a.pdf", (), "Tuba", None)
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("seiten;nummer\n1;2\n", "Spalten fehlen"),
        ("datei;instrument\n;Tuba\n", "Zeile 2"),
        ("datei;instrument\na.pdf;\n", "Zeile 2"),
        ("datei;instrument;nummer\na.pdf;Tuba;zwei\n", "Zeile 2"),
        ("datei;seiten;instrument\na.pdf;x;Tuba\n", "Zeile 2"),
    ],
)
def test_unusable_tables_name_the_problem(text: str, message: str) -> None:
    with pytest.raises(EvaluationError, match=message):
        parse_expectations(text)


# --- judging ---------------------------------------------------------------------------------


def pages(*headers: str) -> list[PageText]:
    """Builds recognized pages from header texts.

    :param headers: Header text per page.
    :return: Pages with source text.
    """
    return [PageText(i + 1, h, PageTextSource.TEXT) for i, h in enumerate(headers)]


def test_file_kind_depends_on_the_source() -> None:
    assert file_kind(pages("A", "B")) == TEXT_FILE
    scanned = [PageText(1, "A", PageTextSource.TEXT), PageText(2, "B", PageTextSource.OCR)]
    assert file_kind(scanned) == SCAN_FILE


def test_hit_needs_instrument_and_number_on_every_expected_page(
    candidates: list[Candidate],
) -> None:
    assignments = assign_pages(pages("Trompete 1", "", "Trompete 2"), candidates)

    right = judge(Expectation("a.pdf", (1, 2), "Trompete", 1), assignments, TEXT_FILE, candidates)
    wrong_number = judge(
        Expectation("a.pdf", (1, 2), "Trompete", 2), assignments, TEXT_FILE, candidates
    )
    wrong_instrument = judge(
        Expectation("a.pdf", (3,), "Posaune", None), assignments, TEXT_FILE, candidates
    )
    spans_two_parts = judge(
        Expectation("a.pdf", (1, 2, 3), "Trompete", 1), assignments, TEXT_FILE, candidates
    )

    assert right.hit and right.sure
    assert not wrong_number.hit and wrong_number.found == "Trompete 1"
    assert not wrong_instrument.hit and not spans_two_parts.hit


def test_expected_number_may_be_left_out(candidates: list[Candidate]) -> None:
    assignments = assign_pages(pages("Trompete 2"), candidates)

    outcome = judge(Expectation("a.pdf", (), "Trompete", None), assignments, TEXT_FILE, candidates)

    assert outcome.hit


def test_empty_pages_mean_all_pages(candidates: list[Candidate]) -> None:
    assignments = assign_pages(pages("Posaune", "", ""), candidates)

    assert judge(Expectation("a.pdf", (), "Posaune", None), assignments, TEXT_FILE, candidates).hit


def test_unknown_instrument_and_missing_page_are_misses(candidates: list[Candidate]) -> None:
    assignments = assign_pages(pages("Posaune"), candidates)

    unknown = judge(Expectation("a.pdf", (1,), "Alphorn", None), assignments, TEXT_FILE, candidates)
    missing = judge(Expectation("a.pdf", (5,), "Posaune", None), assignments, TEXT_FILE, candidates)

    assert not unknown.hit and not missing.hit and missing.found == "Seite fehlt"


def test_a_wrong_result_flagged_unsure_is_not_a_silent_error(candidates: list[Candidate]) -> None:
    assignments = assign_pages(pages("Posuane"), candidates)  # a typo: found, but unsure

    outcome = judge(Expectation("a.pdf", (1,), "Tuba", None), assignments, TEXT_FILE, candidates)

    assert not outcome.hit and not outcome.sure


# --- measuring files and the report ----------------------------------------------------------


def test_measure_counts_by_instrument_and_kind(tmp_path: Path, candidates: list[Candidate]) -> None:
    text_pdf(tmp_path / "text.pdf", ["Trompete 1", "Seite 2 Notiz", "Posaune"])
    scan_pdf(tmp_path / "scan.pdf")
    expectations = [
        Expectation("text.pdf", (1, 2), "Trompete", 1),
        Expectation("text.pdf", (3,), "Posaune", None),
        Expectation("text.pdf", (3,), "Tuba", None),  # wrong on purpose, and it looked sure
        Expectation("scan.pdf", (), "Trompete", 2),  # the fake OCR reads "Trompete in B 2"
    ]
    problems: list[str] = []

    report = measure(tmp_path, expectations, candidates, ocr=fake_ocr, on_problem=problems.append)

    assert problems == []
    assert (report.overall.total, report.overall.hits) == (4, 3)
    assert report.by_kind[TEXT_FILE].total == 3 and report.by_kind[SCAN_FILE].hits == 1
    assert report.by_instrument["Posaune"].rate == 1.0
    assert [o.expectation.instrument for o in report.silent_errors] == ["Tuba"]


def test_missing_files_are_reported_and_skipped(
    tmp_path: Path, candidates: list[Candidate]
) -> None:
    problems: list[str] = []

    report = measure(
        tmp_path, [Expectation("weg.pdf", (), "Tuba", None)], candidates, on_problem=problems.append
    )

    assert report.overall.total == 0 and "weg.pdf" in problems[0]


def test_scans_without_tesseract_are_skipped(tmp_path: Path, candidates: list[Candidate]) -> None:
    from tutti.modules.importer.recognition import OcrUnavailableError

    scan_pdf(tmp_path / "scan.pdf")
    problems: list[str] = []

    def no_tesseract(png: bytes) -> str:
        raise OcrUnavailableError

    report = measure(
        tmp_path,
        [Expectation("scan.pdf", (), "Trompete", None)],
        candidates,
        ocr=no_tesseract,
        on_problem=problems.append,
    )

    assert report.overall.total == 0 and "Tesseract" in problems[0]


def test_report_shows_tables_and_silent_errors(tmp_path: Path, candidates: list[Candidate]) -> None:
    text_pdf(tmp_path / "text.pdf", ["Trompete 1", "Posaune"])
    report = measure(
        tmp_path,
        [
            Expectation("text.pdf", (1,), "Trompete", 1),
            Expectation("text.pdf", (2,), "Tuba", None),
        ],
        candidates,
    )

    text = format_report(report)

    assert "Nach Dateityp" in text and "Nach Stimme" in text and "Textebene" in text
    assert "Falsch, aber als sicher gemeldet: 1" in text
    assert "erwartet Tuba" in text and "gefunden Posaune" in text
    assert "50%" in text
