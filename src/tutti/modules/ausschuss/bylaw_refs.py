# SPDX-License-Identifier: AGPL-3.0-or-later
"""References to the regulations in the texts of the committee (#752, part 4).

A text of an agenda item, a decision or a topic may say "§ 8 Abs. 5", "§ 8a", "§ 8 Absatz 5" or
name a regulation ("§ 3 GO", "§ 3 Geschäftsordnung"); without a name the statute is meant. When
a page renders such a text, the reference becomes a link to
``/committee/satzung/{id}?at=<day>#p8_5`` that shows the version that applied on that day: the
day of the meeting for items and decisions, today for a topic that belongs to no meeting. The
link names a day and no version, so the minutes of a closed meeting keep pointing at the text
that applied then, whatever versions came later (versions in force and superseded ones never
change). The snapshot of the minutes stores the Markdown as typed and holds no link, so its
checksum does not depend on the regulations.

A reference only becomes a link when the regulation exists, a version of it applied on the day
and the section occurs in that version; a paragraph that does not occur falls back to the
section. Everything else stays text as typed. A reader who may not read the regulations gets no
link at all. The PDF of the minutes shows the references as text: a printed or mailed page has no
use for a link that needs a login.

``BylawLinks`` is made once per page and loads the regulations, the version of each day and the
section numbers of each version on first use and only once each, never per reference.
"""

import re
import uuid
from collections.abc import Callable, Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.markdown_text import TextLinker
from tutti.models import (
    BylawKind,
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.access import can_read_bylaws
from tutti.modules.ausschuss.bylaw_read import paragraph_anchor, section_anchor

# "§ 8", "§ 8a", "§ 8 Abs. 5", "§ 8 Absatz 5", then optionally which regulation. The lookahead keeps
# a reference from ending inside a word ("§ 8 Absatzes" is no "Absatz 5").
_REFERENCE = re.compile(
    r"§\s?(?P<section>\d{1,3}[a-z]?)(?![\w§])"
    r"(?:\s+(?i:Abs\.|Absatz)\s?(?P<paragraph>\d{1,3}[a-z]?)(?![\w]))?"
    r"(?:\s+(?P<regulation>(?i:GO|GeschO|Geschäftsordnung|JO|Jugendordnung|BO|Beitragsordnung"
    r"|Satzung))(?![\w]))?"
)
# Which regulation a name stands for, in lower case; the statute is the default
_KIND_OF_NAME = {
    "satzung": BylawKind.STATUTE,
    "go": BylawKind.PROCEDURE,
    "gescho": BylawKind.PROCEDURE,
    "geschäftsordnung": BylawKind.PROCEDURE,
    "jo": BylawKind.YOUTH,
    "jugendordnung": BylawKind.YOUTH,
    "bo": BylawKind.FEES,
    "beitragsordnung": BylawKind.FEES,
}
# "§" followed by a plain space and a digit; the space becomes a no-break space so a line never
# ends between the sign and its number
_SECTION_SPACE = re.compile(r"§ (?=\d)")
# Section number -> numbers of its paragraphs, in lower case
_Outline = dict[str, set[str]]


def tie_section_signs(text: str) -> str:
    """Puts a no-break space between "§" and its number, so a reference does not wrap in between.

    :param text: Plain text.
    :return: The text with the spaces after "§" replaced; the same text when there is no "§".
    """
    return _SECTION_SPACE.sub("§\u00a0", text) if "§" in text else text


class BylawLinks:
    """Makes the references on one page clickable for one reader.

    :param db: Database session of the request.
    :param ctx: Group context of the reader.
    """

    def __init__(self, db: Session, ctx: GroupContext) -> None:
        self._db = db
        self._slug = ctx.group.slug
        self._group_id = ctx.group.id
        self._allowed = can_read_bylaws(ctx)
        self._by_kind: dict[BylawKind, CommitteeBylaw] | None = None
        self._version_of: dict[tuple[uuid.UUID, date], uuid.UUID | None] = {}
        self._outlines: dict[uuid.UUID, _Outline] = {}
        self._linkers: dict[date, TextLinker] = {}

    def linker_for(self, day: date | None) -> TextLinker | None:
        """Gives the linker for the texts of one day.

        :param day: The day of the meeting; ``None`` for today.
        :return: The linker; ``None`` for a reader who may not read the regulations.
        """
        if not self._allowed:
            return None
        key = day or today()
        if key not in self._linkers:
            self._linkers[key] = self._linker(key)
        return self._linkers[key]

    def _linker(self, day: date) -> Callable[[str], Sequence[tuple[str, str | None]]]:
        """Builds the function that splits a text at its references.

        :param day: The day the references are read at.
        :return: Function from a text to pieces of text and, for a reference, its link target.
        """

        def split(text: str) -> list[tuple[str, str | None]]:
            """Splits a text into pieces, the references that resolve carrying their target.

            :param text: Plain text.
            :return: The pieces in order; they add up to the text.
            """
            if "§" not in text:
                return [(text, None)]
            text = tie_section_signs(text)
            pieces: list[tuple[str, str | None]] = []
            position = 0
            for match in _REFERENCE.finditer(text):
                target = self._target(match, day)
                if target is None:
                    continue
                if match.start() > position:
                    pieces.append((text[position : match.start()], None))
                pieces.append((match.group(0), target))
                position = match.end()
            if position < len(text):
                pieces.append((text[position:], None))
            return pieces

        return split

    def _regulations(self) -> dict[BylawKind, CommitteeBylaw]:
        """Loads the regulations of the group once; the first of each kind counts.

        :return: Regulation by kind.
        """
        if self._by_kind is None:
            self._by_kind = {}
            for bylaw in bylaws.list_bylaws(self._db, self._group_id):
                self._by_kind.setdefault(bylaw.kind, bylaw)
        return self._by_kind

    def _outline(self, bylaw: CommitteeBylaw, day: date) -> _Outline | None:
        """Reads which sections and paragraphs the version of a day has, once for each version.

        :param bylaw: The regulation.
        :param day: The day.
        :return: Section numbers with their paragraph numbers; ``None`` when no version applied.
        """
        key = (bylaw.id, day)
        if key not in self._version_of:
            version = bylaws.version_at(self._db, bylaw, day)
            self._version_of[key] = version.id if version else None
        version_id = self._version_of[key]
        if version_id is None:
            return None
        if version_id not in self._outlines:
            outline: _Outline = {}
            rows = self._db.execute(
                select(CommitteeBylawSection.number, CommitteeBylawParagraph.number)
                .select_from(CommitteeBylawSection)
                .outerjoin(
                    CommitteeBylawParagraph,
                    CommitteeBylawParagraph.section_id == CommitteeBylawSection.id,
                )
                .where(CommitteeBylawSection.version_id == version_id)
            )
            for section, paragraph in rows:
                numbers = outline.setdefault(section, set())
                if paragraph:
                    numbers.add(paragraph.lower())
            self._outlines[version_id] = outline
        return self._outlines[version_id]

    def _target(self, match: re.Match[str], day: date) -> str | None:
        """Resolves one reference to the link target.

        :param match: A match of the reference pattern.
        :param day: The day the reference is read at.
        :return: Path below the web root with the day and the anchor; ``None`` when the
            regulation, a version of that day or the section is missing.
        """
        name = (match.group("regulation") or "satzung").lower()
        bylaw = self._regulations().get(_KIND_OF_NAME[name])
        if bylaw is None:
            return None
        outline = self._outline(bylaw, day)
        if outline is None:
            return None
        section = next((each for each in outline if each.lower() == match.group("section")), None)
        if section is None:
            return None
        paragraph = match.group("paragraph")
        anchor = section_anchor(section)
        if paragraph and paragraph.lower() in outline[section]:
            anchor = paragraph_anchor(section, paragraph)
        return f"/g/{self._slug}/committee/satzung/{bylaw.id}?at={day.isoformat()}#{anchor}"
