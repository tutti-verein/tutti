# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measures how well the part recognition works against a table of expected results.

Synthetic tests only show that the code runs. Whether the recognition holds up on real archive PDFs
(with a text layer and as scans) is measured with ``scripts/measure_import.py``, which uses this
module: it reads a table with the expected parts of each PDF, runs the same recognition and
assignment as the import assistant and counts the hits per instrument and per kind of file.

The table is CSV with semicolons and the columns ``datei`` (file name), ``seiten`` (``1-3``,
``1,2,5`` or empty for all pages), ``instrument`` (name or synonym) and ``nummer`` (empty when the
part has no number). Real scores and the table are copyrighted or private and never belong in the
repository; the script reads them from a folder outside of it.

A hit needs the right instrument and, when the table gives a number, the right number on every
expected page. The report also separates sure from unsure results: a wrong result that was flagged
as unsure is cheap (the review catches it), a wrong result that looked sure is the one to fix.
"""

import csv
import io
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tutti.models import PageTextSource
from tutti.modules.importer.assignment import (
    Candidate,
    PageAssignment,
    assign_pages,
    normalize,
)
from tutti.modules.importer.recognition import (
    OcrFunction,
    OcrUnavailableError,
    PageText,
    read_document,
    run_tesseract,
)

TEXT_FILE = "Textebene"
SCAN_FILE = "Scan"


class EvaluationError(ValueError):
    """The table of expected results is unusable; the message names the row."""


@dataclass(frozen=True)
class Expectation:
    """One expected part of one file.

    :param filename: Name of the PDF.
    :param pages: Expected 1-based pages, empty for all pages of the file.
    :param instrument: Instrument name or synonym as written in the table.
    :param part_number: Expected part number, ``None`` when the part has none.
    """

    filename: str
    pages: tuple[int, ...]
    instrument: str
    part_number: int | None


@dataclass(frozen=True)
class Outcome:
    """The result for one expectation.

    :param expectation: What was expected.
    :param file_kind: ``Textebene`` or ``Scan``.
    :param hit: Whether the assignment matched on every expected page.
    :param sure: Whether none of the expected pages was flagged uncertain.
    :param found: What was assigned to the first expected page, for the error list.
    """

    expectation: Expectation
    file_kind: str
    hit: bool
    sure: bool
    found: str


@dataclass
class Tally:
    """Counts for one group of outcomes (an instrument or a kind of file)."""

    total: int = 0
    hits: int = 0
    sure_hits: int = 0
    unsure_hits: int = 0
    sure_misses: int = 0
    unsure_misses: int = 0

    def add(self, outcome: Outcome) -> None:
        """Counts one outcome.

        :param outcome: The result to count.
        """
        self.total += 1
        if outcome.hit:
            self.hits += 1
            if outcome.sure:
                self.sure_hits += 1
            else:
                self.unsure_hits += 1
        elif outcome.sure:
            self.sure_misses += 1
        else:
            self.unsure_misses += 1

    @property
    def rate(self) -> float:
        """Share of hits.

        :return: 0 to 1, 0 for an empty group.
        """
        return self.hits / self.total if self.total else 0.0


@dataclass
class EvaluationReport:
    """All outcomes with their counts by instrument and by kind of file."""

    outcomes: list[Outcome] = field(default_factory=list)
    by_instrument: dict[str, Tally] = field(default_factory=lambda: defaultdict(Tally))
    by_kind: dict[str, Tally] = field(default_factory=lambda: defaultdict(Tally))
    overall: Tally = field(default_factory=Tally)

    def add(self, outcome: Outcome) -> None:
        """Adds an outcome to every count.

        :param outcome: The result to add.
        """
        self.outcomes.append(outcome)
        self.by_instrument[outcome.expectation.instrument].add(outcome)
        self.by_kind[outcome.file_kind].add(outcome)
        self.overall.add(outcome)

    @property
    def silent_errors(self) -> list[Outcome]:
        """The misses that looked sure, the ones the review would not catch.

        :return: Wrong outcomes without an uncertainty flag.
        """
        return [o for o in self.outcomes if not o.hit and o.sure]


def parse_pages(text: str) -> tuple[int, ...]:
    """Reads a page specification like ``1-3`` or ``1,2,5``.

    :param text: Cell of the table, empty for all pages.
    :return: Sorted page numbers, empty for all pages.
    :raises ValueError: For anything that is no page list.
    """
    pages: set[int] = set()
    for chunk in filter(None, (part.strip() for part in text.replace(";", ",").split(","))):
        low, dash, high = chunk.partition("-")
        first, last = int(low), int(high if dash else low)
        if first < 1 or last < first:
            raise ValueError(chunk)
        pages.update(range(first, last + 1))
    return tuple(sorted(pages))


def parse_expectations(text: str) -> list[Expectation]:
    """Reads the table of expected results.

    :param text: CSV content with semicolons and the header ``datei;seiten;instrument;nummer``.
    :return: The expectations in file order.
    :raises EvaluationError: For missing columns, empty file or instrument, or a bad page list or
        number; the message names the row.
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";")
    missing = {"datei", "instrument"} - set(reader.fieldnames or [])
    if missing:
        raise EvaluationError(f"Spalten fehlen: {', '.join(sorted(missing))}")
    expectations = []
    for number, row in enumerate(reader, start=2):
        filename = (row.get("datei") or "").strip()
        instrument = (row.get("instrument") or "").strip()
        if not filename or not instrument:
            raise EvaluationError(f"Zeile {number}: datei und instrument sind Pflicht")
        try:
            pages = parse_pages(row.get("seiten") or "")
            part = (row.get("nummer") or "").strip()
            part_number = int(part) if part else None
        except ValueError as error:
            raise EvaluationError(f"Zeile {number}: ungültige Seiten oder Nummer") from error
        expectations.append(Expectation(filename, pages, instrument, part_number))
    return expectations


def file_kind(pages: Sequence[PageText]) -> str:
    """Tells whether a file was read from its text layer or needed OCR.

    :param pages: Header text of all pages of the file.
    :return: ``Textebene`` when every page came from a text layer, otherwise ``Scan``.
    """
    return TEXT_FILE if all(p.source is PageTextSource.TEXT for p in pages) else SCAN_FILE


def find_candidate(name: str, candidates: Sequence[Candidate]) -> Candidate | None:
    """Looks up an instrument by name or synonym, ignoring case and accents.

    :param name: Name as written in the table.
    :param candidates: The instrument list.
    :return: The instrument, ``None`` when it is unknown.
    """
    wanted = normalize(name)
    return next((c for c in candidates if wanted in {normalize(c.name), *c.aliases}), None)


def judge(
    expectation: Expectation,
    assignments: Sequence[PageAssignment],
    kind: str,
    candidates: Sequence[Candidate],
) -> Outcome:
    """Compares the assignment of a file with one expectation.

    :param expectation: What was expected.
    :param assignments: Assignment of every page of the file.
    :param kind: ``Textebene`` or ``Scan``.
    :param candidates: The instrument list.
    :return: The outcome; an unknown instrument in the table never counts as a hit.
    """
    expected = find_candidate(expectation.instrument, candidates)
    wanted_pages = expectation.pages or tuple(a.page_number for a in assignments)
    by_page = {a.page_number: a for a in assignments}
    chosen = [by_page[p] for p in wanted_pages if p in by_page]
    hit = bool(expected) and bool(chosen) and len(chosen) == len(wanted_pages)
    for assignment in chosen:
        right_instrument = (
            expected is not None and assignment.instrument_id == expected.instrument_id
        )
        right_number = (
            expectation.part_number is None or assignment.part_number == expectation.part_number
        )
        hit = hit and right_instrument and right_number
    sure = bool(chosen) and not any(a.uncertain for a in chosen)
    first = chosen[0] if chosen else None
    names: Mapping[object, str] = {c.instrument_id: c.name for c in candidates}
    found = (
        f"{names.get(first.instrument_id, 'nichts')} {first.part_number or ''}".strip()
        if first
        else "Seite fehlt"
    )
    return Outcome(expectation, kind, hit, sure, found)


def format_report(report: EvaluationReport) -> str:
    """Renders the report as text for the terminal.

    :param report: The finished report.
    :return: Tables per kind of file and per instrument, then the silent errors.
    """

    def row(label: str, tally: Tally) -> str:
        """Formats one line of a table.

        :param label: Name of the group.
        :param tally: Its counts.
        :return: The line.
        """
        return (
            f"{label:<28} {tally.total:>5} {tally.rate:>7.0%} "
            f"{tally.sure_hits:>10} {tally.unsure_hits:>12} "
            f"{tally.sure_misses:>12} {tally.unsure_misses:>14}"
        )

    head = (
        f"{'':<28} {'Soll':>5} {'Treffer':>7} {'sicher ok':>10} {'unsicher ok':>12} "
        f"{'sicher FALSCH':>12} {'unsicher falsch':>14}"
    )
    lines = ["Nach Dateityp", head]
    lines += [row(kind, tally) for kind, tally in sorted(report.by_kind.items())]
    lines += ["", "Nach Stimme", head]
    lines += [row(name, tally) for name, tally in sorted(report.by_instrument.items())]
    lines += ["", row("Gesamt", report.overall)]
    silent = report.silent_errors
    lines += ["", f"Falsch, aber als sicher gemeldet: {len(silent)}"]
    lines += [
        f"  {o.expectation.filename} S. {','.join(map(str, o.expectation.pages)) or 'alle'}: "
        f"erwartet {o.expectation.instrument} {o.expectation.part_number or ''}, "
        f"gefunden {o.found}"
        for o in silent
    ]
    return "\n".join(lines)


def measure(
    folder: Path,
    expectations: Sequence[Expectation],
    candidates: Sequence[Candidate],
    ocr: OcrFunction = run_tesseract,
    on_problem: Callable[[str], None] | None = None,
) -> EvaluationReport:
    """Runs recognition and assignment on every PDF of the table and judges the results.

    A file that is missing, or that needs OCR while Tesseract is not installed, is reported through
    ``on_problem`` and left out of the counts.

    :param folder: Folder with the PDFs.
    :param expectations: The expected parts.
    :param candidates: The instrument list.
    :param ocr: Function that reads a PNG, Tesseract by default.
    :param on_problem: Called with a message for a file that could not be measured.
    :return: The report.
    """
    report = EvaluationReport()
    for filename in dict.fromkeys(e.filename for e in expectations):
        path = folder / filename
        if not path.is_file():
            if on_problem:
                on_problem(f"Datei fehlt: {path}")
            continue
        try:
            pages = read_document(str(path), ocr)
        except OcrUnavailableError:
            if on_problem:
                on_problem(f"Übersprungen (braucht Tesseract): {filename}")
            continue
        assignments = assign_pages(pages, candidates, filename)
        kind = file_kind(pages)
        for expectation in (e for e in expectations if e.filename == filename):
            report.add(judge(expectation, assignments, kind, candidates))
    return report
