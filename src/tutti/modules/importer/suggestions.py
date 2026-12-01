# SPDX-License-Identifier: AGPL-3.0-or-later
"""Suggestions for title, composer and arranger from the first page of an import.

Scores print these on top of the first page: a title line, "Komp.: …" and "Arr.: …" lines, often
on one line separated by a slash. The heuristic reads the header text of the score page (or of the
first page when there is no score), takes labeled lines for composer and arranger and the first
line that is neither a label, nor an instrument name, nor a page number for the title. The result
is a suggestion with a confidence, never saved without a person confirming it in the review. A hit
in the existing catalog is offered so the editor reuses a piece instead of creating a duplicate.

Only the catalog lookup touches the database.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from tutti.models import Piece
from tutti.modules.importer.assignment import Candidate, match_text
from tutti.modules.importer.recognition import PageText
from tutti.modules.noten.catalog.service import suggest_pieces

COMPOSER_LABEL = re.compile(
    r"^(?:text\s*(?:und|&)\s*)?"
    r"(?:komp(?:onist)?|musik|music|composer|composed by|von|by)\b\.?\s*[:.]?\s*(.+)$",
    re.IGNORECASE,
)
ARRANGER_LABEL = re.compile(
    r"^(?:arr(?:angement|angeur|anged by)?|bearb(?:eitung|eiter)?|arranger)\b\.?\s*[:.]?\s*(.+)$",
    re.IGNORECASE,
)
# A title line must hold letters; bare numbers, bars and page marks are no title
LETTERS = re.compile(r"[^\W\d_]{2,}")
PAGE_MARK = re.compile(r"^(?:seite|s\.|page|p\.)\s*\d+$", re.IGNORECASE)
SEPARATORS = re.compile(r"\s+[/|;·]\s+|\s{3,}")
INSTRUMENT_SCORE = 90
# Catalog hit: title must be this similar (0-100), a given composer must roughly agree
CATALOG_TITLE_SIMILARITY = 85
CATALOG_COMPOSER_SIMILARITY = 70

# A title next to labeled composer or arranger lines is likely right; a title alone is a guess
LABELED_CONFIDENCE = 0.9
TITLE_ONLY_CONFIDENCE = 0.7
LABELS_ONLY_CONFIDENCE = 0.6


@dataclass(frozen=True)
class Suggestion:
    """What the first page says about the piece.

    :param title: Suggested title, ``None`` when no line looked like one.
    :param composer: Suggested composer.
    :param arranger: Suggested arranger.
    :param confidence: 0 to 1, the lowest of the fields found; 0 when nothing was found.
    """

    title: str | None = None
    composer: str | None = None
    arranger: str | None = None
    confidence: float = 0.0


@dataclass(frozen=True)
class CatalogHit:
    """A piece of the catalog that probably is the one in the PDF.

    :param piece_id: Id of the piece.
    :param title: Its title.
    :param composer: Its composer.
    :param similarity: Similarity of the titles, 0 to 100.
    """

    piece_id: uuid.UUID
    title: str
    composer: str | None
    similarity: float


def clean_value(value: str) -> str | None:
    """Trims a label value; a trailing label for the other field is cut off.

    :param value: Text after a label.
    :return: The value, ``None`` when nothing is left.
    """
    text = value.strip(" \t:;-–—·|/")
    return text or None


def split_segments(line: str) -> list[str]:
    """Cuts a line at slashes, bars and wide gaps, so "Komp.: A / Arr.: B" yields two labeled parts.

    :param line: One header line.
    :return: Non-empty segments.
    """
    return [part.strip() for part in SEPARATORS.split(line) if part.strip()]


def suggest_metadata(lines: Sequence[str], candidates: Sequence[Candidate]) -> Suggestion:
    """Reads title, composer and arranger from the header lines of a page.

    :param lines: Header lines of the score page or the first page.
    :param candidates: Instruments, lines naming one are not a title.
    :return: The suggestion, empty (confidence 0) when nothing was recognized.
    """
    composer = arranger = title = None
    for line in lines:
        for segment in split_segments(line):
            found_arranger = ARRANGER_LABEL.match(segment)
            found_composer = COMPOSER_LABEL.match(segment)
            if found_arranger and arranger is None:
                arranger = clean_value(found_arranger[1])
            elif found_composer and composer is None:
                composer = clean_value(found_composer[1])
            elif found_arranger or found_composer:
                continue
            elif title is None and is_title_line(segment, candidates):
                title = segment.strip()
    found = [value for value in (title, composer, arranger) if value]
    if not found:
        return Suggestion()
    labeled = bool(composer or arranger)
    if title and labeled:
        confidence = LABELED_CONFIDENCE
    elif title:
        confidence = TITLE_ONLY_CONFIDENCE
    else:
        confidence = LABELS_ONLY_CONFIDENCE
    return Suggestion(title, composer, arranger, confidence)


def is_title_line(text: str, candidates: Sequence[Candidate]) -> bool:
    """Tells whether a header segment can be the title.

    :param text: One segment of a header line.
    :param candidates: Instruments; a segment that names one is the part name.
    :return: ``True`` for a line with letters that is no page mark and no instrument name.
    """
    if len(text) < 3 or not LETTERS.search(text) or PAGE_MARK.match(text):
        return False
    match = match_text([text], candidates)
    return not (match is not None and match.score >= INSTRUMENT_SCORE)


def source_lines(pages: Sequence[PageText], score_pages: Sequence[int]) -> list[str]:
    """Picks the header lines to read: the score page if there is one, else the first page.

    :param pages: Header text of all pages.
    :param score_pages: Page numbers assigned to the score, empty without one.
    :return: Lines of that page, empty for an empty import.
    """
    wanted = min(score_pages) if score_pages else 1
    page = next((p for p in pages if p.page_number == wanted), None)
    return page.text.splitlines() if page else []


def find_in_catalog(
    db: Session, suggestion: Suggestion, account_id: uuid.UUID
) -> CatalogHit | None:
    """Looks for the piece of a suggestion in the catalog.

    :param db: Database session.
    :param suggestion: Suggestion with a title.
    :param account_id: Account of the group, only its pieces and reference pieces are searched.
    :return: The best hit when title and, if both are known, composer agree; otherwise ``None``.
    """
    if not suggestion.title:
        return None
    best: CatalogHit | None = None
    for piece in suggest_pieces(db, suggestion.title, account_id):
        hit = _hit(piece, suggestion)
        if hit and (best is None or hit.similarity > best.similarity):
            best = hit
    return best


def _same_composer(piece: Piece, suggestion: Suggestion) -> bool:
    """Tells whether two composer names are roughly the same.

    :param piece: Piece of the catalog with a composer.
    :param suggestion: Suggestion with a composer.
    :return: ``True`` when the names are similar enough.
    """
    ratio = fuzz.ratio(piece.composer.lower(), suggestion.composer.lower())
    return ratio >= CATALOG_COMPOSER_SIMILARITY


def _hit(piece: Piece, suggestion: Suggestion) -> CatalogHit | None:
    """Judges one candidate piece.

    :param piece: Piece of the catalog.
    :param suggestion: What the page says.
    :return: A hit when similar enough, else ``None``.
    """
    similarity = fuzz.ratio(piece.title.lower(), (suggestion.title or "").lower())
    if similarity < CATALOG_TITLE_SIMILARITY:
        return None
    if suggestion.composer and piece.composer and not _same_composer(piece, suggestion):
        return None
    return CatalogHit(piece.id, piece.title, piece.composer, similarity)
