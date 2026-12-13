# SPDX-License-Identifier: AGPL-3.0-or-later
"""Assigns the pages of an import to parts (instrument and part number) and groups them.

The input is the header text of each page (see ``recognition``), the instrument list with its
synonyms and, as a weak extra hint, the file name. Every page gets the instrument whose name or
synonym is most similar to a line of the header (``rapidfuzz``), plus a part number recognized from
"2", "2.", "II" or "1./2." around the name. Pages without a header of their own belong to the part
before them, so a part of several pages needs its name only once. Pages in a row with the same
instrument and number form one part.

The tuning (#282) comes from a synonym that carries one ("Klarinette in B" names the clarinet in
B), otherwise from "in B" right after the name or a spelling like "Bb" or "Es" right before it.
Pages of one part share it, a continuation page takes the tuning of the part before.

Every assignment carries a confidence between 0 and 1. Below ``CONFIDENCE_THRESHOLD`` it counts as
uncertain, which is what the vision fallback and the review mask work on. The thresholds and the
synonyms are meant to be tuned once real scores have been measured (issue "Trefferquote").

Nothing here touches the database except ``load_candidates``; the service stores the result.
"""

import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz import fuzz
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.groups.service import slugify
from tutti.models import Instrument, InstrumentSynonym
from tutti.modules.importer.recognition import PageText
from tutti.parts import known_tuning

# Score (0-100) from which a name counts as found at all, and from which it counts as sure
MATCH_THRESHOLD = 72
CONFIDENCE_THRESHOLD = 0.9
# Two instruments this close in score are a tie; the assignment is flagged, not guessed
AMBIGUITY_MARGIN = 4
# A page that only continues the part before it is less sure than one with its own header
INHERIT_FACTOR = 0.9
AMBIGUITY_PENALTY = 0.15
FILENAME_FACTOR = 0.8
# Only the first lines of a header can hold the part name; deeper lines are title or composer
HEADER_LINES = 6
MAX_PART_NUMBER = 9

ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
# A number after these words is a page or piece number, not a part number
NON_PART_WORDS = {"s", "seite", "page", "p", "pg", "nr", "no", "nummer", "op", "opus"}
# "Seite 2/3", "S. 2/3", "Page 2 of 3" (word first) or "2 von 3" (no word needed)
CONTINUATION_MARK = re.compile(
    r"(?:\b(?:seite|page|s|p)\.?\s*(?P<page>\d{1,2})\s*/\s*(?P<total>\d{1,2})\b)"
    r"|(?:\b(?P<page_of>\d{1,2})\s*(?:von|of)\s*(?P<total_of>\d{1,2})\b)",
    re.IGNORECASE,
)
MAX_PARTS_PAGES = 9
# Spellings of a tuning that count before an instrument name ("Bb Trompete", "Es-Klarinette");
# "des", "as", "ges" and "ab" stay out, they are ordinary German or English words
TUNING_PREFIXES = {"es", "bb", "eb", "db", "gb"}
# ASCII only: Unicode case folding would let "i" match the dotless "ı" or "İ", which ROMAN lacks
NUMBER_TOKEN = re.compile(r"^(?:([1-9])\.?|(i{1,3}|iv)\.?)$", re.IGNORECASE | re.ASCII)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Candidate:
    """An instrument as the matching sees it.

    :param instrument_id: Id of the instrument.
    :param name: Name of the instrument.
    :param is_score: Whether it is the score (no part numbers).
    :param aliases: Name and synonyms, each normalized to lower case words without accents.
    :param tunings: Tuning each alias implies (synonyms like "Klarinette in B"), by alias.
    """

    instrument_id: uuid.UUID
    name: str
    is_score: bool
    aliases: tuple[str, ...]
    tunings: tuple[tuple[str, str], ...] = ()

    def tuning_of(self, alias: str) -> str | None:
        """Names the tuning an alias implies.

        :param alias: One of ``aliases``.
        :return: The tuning, ``None`` when the alias implies none.
        """
        return dict(self.tunings).get(alias)


@dataclass(frozen=True)
class Match:
    """The best instrument for a piece of text.

    :param candidate: The instrument.
    :param score: Similarity 0-100 of the best alias.
    :param part_number: Recognized number or ``None``.
    :param ambiguous: Whether another instrument scored almost as well.
    :param tuning: Recognized tuning or ``None`` (#282).
    """

    candidate: Candidate
    score: float
    part_number: int | None
    ambiguous: bool
    tuning: str | None = None


@dataclass(frozen=True)
class PageAssignment:
    """The part a page was assigned to.

    :param page_number: 1-based page number.
    :param instrument_id: Instrument, ``None`` when nothing matched.
    :param part_number: Part number, ``None`` for none or for scores.
    :param confidence: 0 to 1.
    :param origin: ``header`` (matched on the page), ``inherited`` (continues the part before),
        ``filename`` (only the file name helped) or ``none``.
    :param tuning: Tuning of the part, ``None`` for none or unknown (#282).
    """

    page_number: int
    instrument_id: uuid.UUID | None
    part_number: int | None
    confidence: float
    origin: str
    tuning: str | None = None

    @property
    def uncertain(self) -> bool:
        """Tells whether a person should look at this page.

        :return: ``True`` without instrument or below the confidence threshold.
        """
        return self.instrument_id is None or self.confidence < CONFIDENCE_THRESHOLD


@dataclass
class PartGroup:
    """Pages in a row that belong to one part."""

    instrument_id: uuid.UUID | None
    part_number: int | None
    pages: list[int] = field(default_factory=list)
    confidence: float = 1.0
    tuning: str | None = None

    @property
    def uncertain(self) -> bool:
        """Tells whether a person should look at this part.

        :return: ``True`` without instrument or below the confidence threshold.
        """
        return self.instrument_id is None or self.confidence < CONFIDENCE_THRESHOLD


def normalize(text: str) -> str:
    """Reduces text to lower case words without accents or punctuation.

    :param text: Header line or instrument name.
    :return: Words separated by single spaces, ``Flügelhorn in B`` becomes ``fluegelhorn in b``.
    """
    return slugify(text).replace("-", " ")


def load_candidates(db: Session, account_id: uuid.UUID | None = None) -> list[Candidate]:
    """Reads the instrument list with the synonyms that count for an account.

    :param db: Database session.
    :param account_id: Account whose own synonyms count besides the standard ones, ``None`` for
        the standard synonyms only.
    :return: One candidate per instrument, in the order of a score.
    """
    counts = InstrumentSynonym.account_id.is_(None)
    if account_id is not None:
        counts = or_(counts, InstrumentSynonym.account_id == account_id)
    instruments = db.scalars(select(Instrument).order_by(Instrument.sort_order)).all()
    # Read apart from the relationship: a collection another request loaded into this session
    # would still hold the synonyms of a different account
    synonyms: dict[uuid.UUID, list[tuple[str, str | None]]] = {}
    for instrument_id, synonym, tuning in db.execute(
        select(InstrumentSynonym.instrument_id, InstrumentSynonym.synonym, InstrumentSynonym.tuning)
        .where(counts)
        .order_by(InstrumentSynonym.synonym)
    ):
        synonyms.setdefault(instrument_id, []).append((synonym, tuning))
    candidates = []
    for instrument in instruments:
        spellings = [(instrument.name, None), *synonyms.get(instrument.id, [])]
        aliases = tuple(dict.fromkeys(normalize(s) for s, _ in spellings if normalize(s)))
        tunings = tuple(
            dict.fromkeys(
                (normalize(s), tuning)
                for s, tuning in spellings
                if tuning and normalize(s) and not instrument.is_score
            )
        )
        candidates.append(
            Candidate(instrument.id, instrument.name, instrument.is_score, aliases, tunings)
        )
    return candidates


def split_numbering(line: str) -> tuple[str, list[tuple[int, int]]]:
    """Separates part numbers from a line, keeping their position.

    Numbers count when they stand alone ("2", "2.", "II"); after "S.", "Seite" or "Nr" they are page
    or piece numbers and stay out. A "1./2." pair yields both numbers.

    :param line: One header line.
    :return: The line without the numbers (normalized) and pairs of number and word position.
    """
    words = re.sub(r"(\d)\s*[./]+\s*(?=\d)", r"\1 ", line).split()
    kept: list[str] = []
    numbers: list[tuple[int, int]] = []
    previous = ""
    for word in words:
        token = word.strip(",;:()[]")
        found = NUMBER_TOKEN.match(token)
        if found and previous not in NON_PART_WORDS:
            value = int(found[1]) if found[1] else ROMAN.get(found[2].lower())
            if value is not None:
                numbers.append((value, len(kept)))
                previous = normalize(token)
                continue
        kept.append(token)
        previous = normalize(token)
    return normalize(" ".join(kept)), numbers


def tuning_near(words: Sequence[str], start: int, width: int) -> str | None:
    """Finds a tuning written in or next to an instrument name in a header line.

    "in" and a tuning inside or right after the name count ("Trompete in B", "Trp. in C"), and a
    spelling from ``TUNING_PREFIXES`` as the first word of the name or right before it ("Bb
    Trompete", "Es-Klarinette"). Other words before the name are left alone: "des", "as" or "ab"
    are too often ordinary words ("Lied des Trompeters"), a single letter an initial.

    :param words: Normalized words of the line without part numbers.
    :param start: Position of the first word of the name.
    :param width: Number of words of the name.
    :return: The German tuning, ``None`` when none stands there.
    """
    end = start + width
    for index in range(start, min(end + 1, len(words) - 1)):
        if words[index] == "in":
            found = known_tuning(words[index + 1])
            if found:
                return found
    for index in (start, start - 1):
        if 0 <= index < len(words) and words[index] in TUNING_PREFIXES:
            return known_tuning(words[index])
    return None


def best_alias_score(line: str, candidate: Candidate) -> tuple[float, int]:
    """Scores how well a line contains a name of the instrument.

    Every window of as many words as the alias (one more or less) is compared with the alias, so a
    name in the middle of a longer line still counts, and "Horn" does not match "Flügelhorn".

    :param line: Normalized header line without part numbers.
    :param candidate: Instrument to score.
    :return: Best similarity 0-100 and the word position where the best window starts.
    """
    score, position, _, _ = best_alias(line, candidate)
    return score, position


def best_alias(line: str, candidate: Candidate) -> tuple[float, int, str, int]:
    """Finds the alias of an instrument that a line contains best, with where it stands.

    :param line: Normalized header line without part numbers.
    :param candidate: Instrument to score.
    :return: Best similarity 0-100, start position and width of the window, and the alias.
    """
    words = line.split()
    best, position, found, found_width = 0.0, 0, "", 0
    for alias in candidate.aliases:
        size = len(alias.split())
        for width in {max(1, size - 1), size, size + 1}:
            for start in range(max(1, len(words) - width + 1)):
                window = " ".join(words[start : start + width])
                score = fuzz.ratio(window, alias)
                if score > best:
                    best, position, found, found_width = score, start, alias, width
    return best, position, found, found_width


def match_text(lines: Sequence[str], candidates: Sequence[Candidate]) -> Match | None:
    """Finds the instrument named in the first lines of a header.

    :param lines: Header lines, best first.
    :param candidates: Instruments to choose from.
    :return: The best match, ``None`` when no name is similar enough.
    """
    scored: list[tuple[float, Candidate, int | None, str | None]] = []
    for raw in lines[:HEADER_LINES]:
        # "B♭" and "E♭" would lose the flat sign in normalize and become single letters
        line, numbers = split_numbering(raw.replace("♭", "b"))
        if not line:
            continue
        for candidate in candidates:
            score, position, alias, width = best_alias(line, candidate)
            if score < MATCH_THRESHOLD:
                continue
            tuning = None
            if not candidate.is_score:
                # What the line says wins; a synonym's tuning only fills in when it says nothing,
                # a learned "Bb Klar." must not turn "Eb Klar." into a clarinet in B
                tuning = tuning_near(line.split(), position, width) or candidate.tuning_of(alias)
            number = None
            if numbers and not candidate.is_score:
                # The number nearest to the name belongs to it
                number = min(numbers, key=lambda n: abs(n[1] - position))[0]
                number = number if number <= MAX_PART_NUMBER else None
            scored.append((score, candidate, number, tuning))
    if not scored:
        return None
    # Among equal scores the instrument with the longer alias list entry wins (more specific name)
    scored.sort(key=lambda s: (-s[0], -len(s[1].aliases[0])))
    top_score, top, number, tuning = scored[0]
    rivals = [s for s in scored[1:] if s[1].instrument_id != top.instrument_id]
    ambiguous = bool(rivals) and top_score - rivals[0][0] <= AMBIGUITY_MARGIN
    return Match(top, top_score, number, ambiguous, tuning)


def marks_continuation(text: str) -> bool:
    """Tells whether a header says "page 2 of 3" of its part.

    Only forms with a total count and a page of at least 2 count ("Seite 2/3", "S. 2/3",
    "2 von 3", "page 2 of 3"). A bare "Seite 14" is the page number of the whole PDF, and "1/2"
    or "2/3" without a word before it is a combined part ("Trompete 2/3").

    :param text: Header text of the page.
    :return: ``True`` when the page announces itself as a later page of a part.
    """
    for found in CONTINUATION_MARK.finditer(text):
        page = int(found["page"] or found["page_of"])
        total = int(found["total"] or found["total_of"])
        if 2 <= page <= total <= MAX_PARTS_PAGES:
            return True
    return False


def previous_tuning(previous: PageAssignment | None) -> str | None:
    """Reads the tuning of the page before, if there is one.

    :param previous: Assignment of the page before, ``None`` on the first page.
    :return: Its tuning.
    """
    return previous.tuning if previous is not None else None


def assign_page(
    page: PageText,
    previous: PageAssignment | None,
    hint: Match | None,
    candidates: Sequence[Candidate],
) -> PageAssignment:
    """Assigns one page, looking at the page before it and the hint from the file name.

    :param page: Header text of the page.
    :param previous: Assignment of the page before, ``None`` for the first page.
    :param hint: Match of the file name, ``None`` without one.
    :param candidates: Instruments to choose from.
    :return: The assignment of the page.
    """
    match = match_text(page.text.splitlines(), candidates)
    has_previous = previous is not None and previous.instrument_id is not None
    if match is not None and has_previous and marks_continuation(page.text):
        # "Seite 2/3" says this page continues a part. An unsure or equal header match is
        # more likely a title that resembles an instrument than the start of a new part.
        same = match.candidate.instrument_id == previous.instrument_id
        if same or match.ambiguous or match.score / 100 < CONFIDENCE_THRESHOLD:
            match = None
    if match is not None:
        confidence = match.score / 100 - (AMBIGUITY_PENALTY if match.ambiguous else 0)
        if hint and hint.candidate.instrument_id == match.candidate.instrument_id:
            confidence = min(1.0, confidence + 0.05)  # the file name agrees
        number = match.part_number
        same_tuning = match.tuning is None or match.tuning == previous_tuning(previous)
        if (
            number is None
            and has_previous
            and previous.instrument_id == match.candidate.instrument_id
            and same_tuning
        ):
            # The number stands on the first page only; a repeated name keeps the part whole
            number = previous.part_number
        tuning = match.tuning
        if (
            tuning is None
            and has_previous
            and previous.instrument_id == match.candidate.instrument_id
            and previous.part_number == number
        ):
            # Likewise the tuning: "Trompete 1" after "Trompete 1 in B" is the same part
            tuning = previous.tuning
        current = PageAssignment(
            page.page_number,
            match.candidate.instrument_id,
            number,
            round(max(0.0, confidence), 3),
            "header",
            tuning,
        )
    elif previous is not None and previous.instrument_id is not None:
        current = PageAssignment(
            page.page_number,
            previous.instrument_id,
            previous.part_number,
            round(previous.confidence * INHERIT_FACTOR, 3),
            "inherited",
            previous.tuning,
        )
    elif hint is not None:
        current = PageAssignment(
            page.page_number,
            hint.candidate.instrument_id,
            hint.part_number,
            round(hint.score / 100 * FILENAME_FACTOR, 3),
            "filename",
            hint.tuning,
        )
    else:
        current = PageAssignment(page.page_number, None, None, 0.0, "none")
    return current


def assign_pages(
    pages: Sequence[PageText], candidates: Sequence[Candidate], filename: str = ""
) -> list[PageAssignment]:
    """Assigns every page to an instrument and part number.

    :param pages: Header text per page, in page order.
    :param candidates: Instruments to choose from.
    :param filename: Name of the PDF, used only for pages that nothing else explains.
    :return: One assignment per page.
    """
    hint = None
    if filename:
        try:
            hint = match_text([Path(filename).stem.replace("_", " ")], candidates)
        except Exception:
            # An odd file name only loses its hint, it must not fail the whole job
            logger.exception("File name could not be matched, assigning without its hint")
    results: list[PageAssignment] = []
    previous: PageAssignment | None = None
    for page in pages:
        try:
            current = assign_page(page, previous, hint, candidates)
        except Exception:
            # One odd page must not fail the whole job, it stays unassigned for the review
            logger.exception("Page %s could not be assigned, left for review", page.page_number)
            current = PageAssignment(page.page_number, None, None, 0.0, "none")
        results.append(current)
        previous = current
    return results


def group_parts(assignments: Sequence[PageAssignment]) -> list[PartGroup]:
    """Joins pages in a row with the same instrument, tuning and part number into parts.

    :param assignments: Assignments in page order.
    :return: Parts in page order; their confidence is the lowest of their pages.
    """
    groups: list[PartGroup] = []
    for assignment in assignments:
        last = groups[-1] if groups else None
        same = (
            last is not None
            and last.instrument_id == assignment.instrument_id
            and last.part_number == assignment.part_number
            and last.tuning == assignment.tuning
            and assignment.instrument_id is not None
        )
        if same:
            last.pages.append(assignment.page_number)
            last.confidence = min(last.confidence, assignment.confidence)
        else:
            groups.append(
                PartGroup(
                    assignment.instrument_id,
                    assignment.part_number,
                    [assignment.page_number],
                    assignment.confidence,
                    assignment.tuning,
                )
            )
    return groups
