# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a member reads of the regulations (#752, part 3): visibility, anchors and word diff.

The reading pages, the comparison and the PDFs of the regulations share the rules written here, so
none of them can show more than another:

- Everybody who may read the regulations (``access.can_read_bylaws``) sees the versions in force
  and the superseded ones. Drafts and adopted versions, and regulations that have none of the
  public versions yet, are for ``ausschuss.vorlagen`` only; for everybody else they do not exist
  (``LookupError``, the pages answer 404).
- A section gets the anchor ``p8`` (``p8a`` for "8a"), a paragraph ``p8_5``; a paragraph without a
  number is counted among the unnumbered ones of its section (``p8__1``). The anchors follow the
  numbers of the text, not the place, so a link into a regulation survives a re-ordering.
- ``word_diff`` marks what changed inside a paragraph, word by word. It works on the Markdown
  source and returns plain pieces; escaping is the business of the page (autoescaping) or of the
  PDF, which draws text only.

Nothing here knows HTTP; the service ``bylaws`` does the loading and comparing.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from enum import StrEnum

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.i18n import _l
from tutti.models import BylawStatus, CommitteeBylaw, CommitteeBylawVersion
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.access import can_maintain_bylaws, can_read_bylaws
from tutti.modules.ausschuss.bylaws import Change, SectionChange, SectionView

# Characters that may stay in an anchor; everything else becomes a hyphen
_ANCHOR_UNSAFE = re.compile(r"[^0-9A-Za-z]+")
# Words, runs of blanks and single other characters: the units of the word diff
_TOKENS = re.compile(r"\w+|\s+|[^\w\s]", re.UNICODE)
# Longest text the word diff compares as such; a longer one is shown as removed and added whole,
# because the comparison grows with the square of the number of words
MAX_DIFF_TOKENS = 4000
# Names of the kinds of change in the comparison, in the page and in the PDF
CHANGE_LABELS = {
    Change.ADDED: _l("hinzugefügt"),
    Change.CHANGED: _l("geändert"),
    Change.REMOVED: _l("entfallen"),
    Change.MOVED: _l("verschoben"),
    Change.UNCHANGED: _l("unverändert"),
}


class DiffOp(StrEnum):
    """What a piece of a word diff is."""

    SAME = "same"
    ADDED = "added"
    REMOVED = "removed"


@dataclass(frozen=True)
class DiffPiece:
    """A piece of text of a word diff."""

    op: DiffOp
    text: str


@dataclass(frozen=True)
class ReadParagraph:
    """A paragraph of the reading page with its anchor."""

    anchor: str
    number: str | None
    text: str


@dataclass(frozen=True)
class ReadSection:
    """A section of the reading page with its anchor and paragraphs."""

    anchor: str
    number: str
    heading: str | None
    paragraphs: list[ReadParagraph]


# --- Anchors ---------------------------------------------------------------------------------


def _safe(number: str) -> str:
    """Turns a number into the characters an anchor may hold.

    :param number: Number of a section or paragraph as entered.
    :return: Letters and digits; other runs become one hyphen, trimmed at both ends. Never an
        underscore: that is the separator between section and paragraph, so the anchor of
        paragraph 5 of § 8 (``p8_5``) cannot meet the one of a section "8-5" (``p8-5``).
    """
    return _ANCHOR_UNSAFE.sub("-", number).strip("-") or "x"


def section_anchor(number: str) -> str:
    """Names the anchor of a section.

    :param number: Number of the section ("8", "8a").
    :return: ``p8``, ``p8a``.
    """
    return f"p{_safe(number)}"


def paragraph_anchor(section_number: str, paragraph_number: str) -> str:
    """Names the anchor of a numbered paragraph.

    :param section_number: Number of the section ("8").
    :param paragraph_number: Number of the paragraph ("5").
    :return: ``p8_5``.
    """
    return f"{section_anchor(section_number)}_{_safe(paragraph_number)}"


def read_outline(outline: list[SectionView]) -> list[ReadSection]:
    """Gives the sections and paragraphs of a version their anchors.

    :param outline: The stored outline.
    :return: The same outline with ``p8`` and ``p8_5`` anchors; a paragraph without a number
        counts among the unnumbered ones of its section (``p8__1``).
    """
    result = []
    for section in outline:
        base = section_anchor(section.number)
        unnumbered = 0
        paragraphs = []
        for paragraph in section.paragraphs:
            if paragraph.number is not None:
                anchor = paragraph_anchor(section.number, paragraph.number)
            else:
                unnumbered += 1
                anchor = f"{base}__{unnumbered}"
            paragraphs.append(ReadParagraph(anchor, paragraph.number, paragraph.text))
        result.append(ReadSection(base, section.number, section.heading, paragraphs))
    return result


# --- Visibility ------------------------------------------------------------------------------


def statuses_for(ctx: GroupContext) -> tuple[BylawStatus, ...] | None:
    """Tells which statuses of versions the caller may see.

    :param ctx: Group context of the request.
    :return: ``None`` (all) for ``ausschuss.vorlagen``, else the public ones.
    """
    return None if can_maintain_bylaws(ctx) else bylaws.PUBLIC_STATUSES


def readable_bylaws(db: Session, ctx: GroupContext) -> list[CommitteeBylaw]:
    """Lists the regulations the caller may read, the statute first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: All regulations of the group for ``ausschuss.vorlagen``, else those with at least one
        version in force or superseded.
    """
    if not can_read_bylaws(ctx):
        return []
    found = bylaws.list_bylaws(db, ctx.group.id)
    if can_maintain_bylaws(ctx):
        return found
    return [each for each in found if bylaws.list_versions(db, each, bylaws.PUBLIC_STATUSES)]


def readable_bylaw(db: Session, ctx: GroupContext, bylaw_id: uuid.UUID) -> CommitteeBylaw:
    """Loads a regulation of the group the caller may read.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param bylaw_id: Id from the path.
    :return: The regulation.
    :raises LookupError: for one of another group and, without ``ausschuss.vorlagen``, for one
        without a version in force or superseded.
    """
    bylaw = bylaws.bylaw_in_group(db, ctx.group, bylaw_id)
    if not can_maintain_bylaws(ctx) and not bylaws.list_versions(db, bylaw, bylaws.PUBLIC_STATUSES):
        raise LookupError(bylaw_id)
    return bylaw


def readable_version(
    db: Session, ctx: GroupContext, bylaw: CommitteeBylaw, version_id: uuid.UUID
) -> CommitteeBylawVersion:
    """Loads a version of a regulation the caller may read.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param bylaw: The regulation.
    :param version_id: Id from the path or the query.
    :return: The version.
    :raises LookupError: for one of another regulation and, without ``ausschuss.vorlagen``, for a
        draft or an adopted one.
    """
    version = bylaws.version_of(db, bylaw, version_id)
    if version.status not in bylaws.PUBLIC_STATUSES and not can_maintain_bylaws(ctx):
        raise LookupError(version_id)
    return version


def versions_for(
    db: Session, ctx: GroupContext, bylaw: CommitteeBylaw
) -> list[CommitteeBylawVersion]:
    """Lists the versions of a regulation the caller may see, the newest first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param bylaw: The regulation.
    :return: Versions in force and superseded; for ``ausschuss.vorlagen`` drafts and adopted ones
        as well.
    """
    return bylaws.list_versions(db, bylaw, statuses_for(ctx))


def default_version(
    db: Session, ctx: GroupContext, bylaw: CommitteeBylaw, at: date | None
) -> CommitteeBylawVersion:
    """Picks the version a reading page shows when none is named.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param bylaw: The regulation.
    :param at: A day (``?at=``) to show what applied then; ``None`` for what applies now.
    :return: The version that applied on ``at``; without a day the one that applies today, or the
        newest public one while none does.
    :raises LookupError: when no version applied on that day or none is public.
    """
    if at is not None:
        found = bylaws.version_at(db, bylaw, at)
        if found is None:
            raise LookupError(at)
        return found
    public = bylaws.list_versions(db, bylaw, bylaws.PUBLIC_STATUSES)
    in_force = bylaws.applying_version(public, today())
    if in_force is not None:
        return in_force
    if public:
        return bylaws.upcoming_version(public, today()) or public[0]
    # Only a maintainer gets here (``readable_bylaw``): the newest of what exists
    every = versions_for(db, ctx, bylaw)
    if every:
        return every[0]
    raise LookupError(bylaw.id)


def version_in_force(db: Session, bylaw: CommitteeBylaw) -> CommitteeBylawVersion:
    """Finds the version that applies today, the one "Aktuelle Fassung" stands for.

    :param db: Database session.
    :param bylaw: The regulation.
    :return: The version; it is public, every reader may see it.
    :raises LookupError: while none applies (the pages answer 404).
    """
    found = bylaws.applying_version(
        bylaws.list_versions(db, bylaw, bylaws.PUBLIC_STATUSES), today()
    )
    if found is None:
        raise LookupError(bylaw.id)
    return found


def default_pair(
    db: Session, ctx: GroupContext, bylaw: CommitteeBylaw
) -> tuple[CommitteeBylawVersion, CommitteeBylawVersion] | None:
    """Picks the two versions a comparison shows when none are named.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param bylaw: The regulation.
    :return: For ``ausschuss.vorlagen`` with a draft (or an adopted version) the one in force
        against it; else the one before the one in force against the one in force. ``None``
        while there are not two versions to compare.
    """
    public = bylaws.list_versions(db, bylaw, bylaws.PUBLIC_STATUSES)
    if can_maintain_bylaws(ctx):
        coming = [
            each
            for each in bylaws.list_versions(db, bylaw)
            if each.status in (BylawStatus.DRAFT, BylawStatus.ADOPTED)
        ]
        if coming and public:
            return public[0], coming[0]
    if len(public) >= 2:
        return public[1], public[0]
    return None


# --- Word diff -------------------------------------------------------------------------------


def _tokens(text: str) -> list[str]:
    """Cuts a text into words, blanks and single other characters.

    :param text: Markdown source.
    :return: The pieces; joining them gives the text back.
    """
    return _TOKENS.findall(text.replace("\r\n", "\n"))


def word_diff(before: str | None, after: str | None) -> list[DiffPiece]:
    """Compares two texts word by word.

    :param before: The earlier text, ``None`` for a paragraph that did not exist.
    :param after: The later text, ``None`` for a paragraph that is gone.
    :return: Pieces in reading order: unchanged text, text added and text removed; neighbours of
        the same kind are joined. A text without a counterpart is one piece.
    """
    old = _tokens(before or "")
    new = _tokens(after or "")
    if before is None:
        return [DiffPiece(DiffOp.ADDED, after)] if after else []
    if after is None:
        return [DiffPiece(DiffOp.REMOVED, before)] if before else []
    if len(old) + len(new) > MAX_DIFF_TOKENS:
        return [DiffPiece(DiffOp.REMOVED, before), DiffPiece(DiffOp.ADDED, after)]
    pieces: list[DiffPiece] = []

    def add(op: DiffOp, tokens: list[str]) -> None:
        """Appends tokens, joined with a neighbour of the same kind.

        :param op: Kind of the piece.
        :param tokens: Words and blanks.
        """
        text = "".join(tokens)
        if not text:
            return
        if pieces and pieces[-1].op == op:
            pieces[-1] = DiffPiece(op, pieces[-1].text + text)
        else:
            pieces.append(DiffPiece(op, text))

    for tag, a1, a2, b1, b2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            add(DiffOp.SAME, old[a1:a2])
            continue
        add(DiffOp.REMOVED, old[a1:a2])
        add(DiffOp.ADDED, new[b1:b2])
    return pieces


def spaced(pieces: list[DiffPiece]) -> list[DiffPiece]:
    """Puts a blank between removed text and the text added right behind it, for showing only.

    A replaced word is shown as the old text, then the new one; without a blank "20" and "24"
    would read as "2024". The blank is an unmarked piece, so the pieces of ``word_diff`` stay as
    they are for everything that rebuilds a text from them.

    :param pieces: The pieces of ``word_diff``.
    :return: The pieces with a blank between a removed and an added piece that touch.
    """
    result: list[DiffPiece] = []
    for piece in pieces:
        if (
            result
            and result[-1].op == DiffOp.REMOVED
            and piece.op == DiffOp.ADDED
            and not result[-1].text[-1:].isspace()
            and not piece.text[:1].isspace()
        ):
            result.append(DiffPiece(DiffOp.SAME, " "))
        result.append(piece)
    return result


# --- Comparison for the page -----------------------------------------------------------------


@dataclass(frozen=True)
class CompareParagraph:
    """A paragraph of the comparison page with its word diff."""

    number: str | None
    change: Change
    pieces: list[DiffPiece]


@dataclass(frozen=True)
class CompareSection:
    """A section of the comparison page: its heading as a word diff and the paragraphs shown."""

    number: str
    change: Change
    heading: list[DiffPiece]
    paragraphs: list[CompareParagraph]
    anchor: str = ""


def compare_view(changes: list[SectionChange], only_changes: bool) -> list[CompareSection]:
    """Prepares the result of ``bylaws.compare`` for the page.

    :param changes: What the comparison found.
    :param only_changes: Leave out sections and paragraphs that did not change.
    :return: The sections in order, each with its heading and paragraphs as word diffs; a
        paragraph that only moved shows its text without marks.
    """
    result = []
    for section in changes:
        if only_changes and section.change == Change.UNCHANGED:
            continue
        heading = spaced(word_diff(section.heading_before, section.heading_after))
        if section.change in (Change.MOVED, Change.UNCHANGED):
            heading = spaced(word_diff(section.heading_after, section.heading_after))
        paragraphs = [
            CompareParagraph(
                each.number,
                each.change,
                spaced(
                    word_diff(each.after, each.after)
                    if each.change in (Change.MOVED, Change.UNCHANGED)
                    else word_diff(each.before, each.after)
                ),
            )
            for each in section.paragraphs
            if not (only_changes and each.change == Change.UNCHANGED)
        ]
        result.append(
            CompareSection(
                section.number, section.change, heading, paragraphs, section_anchor(section.number)
            )
        )
    return result
