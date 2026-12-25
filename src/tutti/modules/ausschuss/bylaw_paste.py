# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns pasted plain text into the outline of a regulation (#752, "Einfügen statt abtippen").

The text comes from a PDF or Word file copied into a text field. ``parse_bylaw_text`` recognises
sections (``§ 1 Name``, ``§ 1 – Name``, ``§1. Name``, the heading on the next line, ``§ 8a``),
paragraphs (``(1) …``, ``1. …`` at the start of a line inside a section) and lists (``a) …``,
``- …``, ``• …``, kept as a Markdown list inside the paragraph). Lines torn by hard breaks are
joined; a hyphenation (``Mit-`` + ``glied``) is closed only when the next word starts in lower case
and is no coordination (``Vorstands- und``). Page numbers and running headers are not guessed:
they stay in the text, the preview shows them to the person who corrects it.

The result is a proposal. It comes with warnings (missing section numbers, doubled numbers, text
before the first section, sections without text) and nothing here touches the database or knows
HTTP; the outline is stored later by ``bylaws.replace_outline``. No PDF or Word parser.
"""

import re
from dataclasses import dataclass, field

from tutti.i18n import _
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput
from tutti.parts import is_number

# Longest pasted text in characters
MAX_PASTE = 500_000
# Longest heading that still counts as a heading, in characters
MAX_HEADING_LENGTH = 100
# Longest text of a paragraph header line that still counts as a heading after the number
MAX_INLINE_HEADING = 100
# Longest text before the first section that a warning quotes
PREVIEW_LENGTH = 60

# "§ 8a Name", "§1. Name", "§ 1 – Name"; group 1 the number, group 2 the rest of the line
_SECTION = re.compile(r"^§\s*(\d{1,3}[a-z]?)(?![\w§])\s*[.:\-–—]?\s*(.*)$")
# Words after a number that make "§ 5 Abs. 2 gilt …" a sentence and not a heading
_REFERENCE_WORDS = re.compile(
    r"^(abs|absatz|satz|nr|ziffer|buchst|und|oder|bis|sowie|i\.|iv|gilt)\b", re.IGNORECASE
)
# "(1) text" and "1. text": a numbered paragraph
_PARAGRAPH = re.compile(r"^(?:\((\d{1,3}[a-z]?)\)|(\d{1,3})\.)\s+(\S.*)$")
# "a) text", "(a) text", "- text", "• text": an item of a list
_ITEM = re.compile(r"^(?:([a-z]\)|\([a-z]\))\s+|[-•–*]\s+)(\S.*)$")
# End of a sentence: the next unmarked line after a blank one starts a new paragraph
_SENTENCE_END = re.compile(r"[.:;!?]$")
# A word that continues a coordination after a hyphen: "Vorstands- und Ausschussmitglieder"
_COORDINATION = re.compile(r"^(und|oder|bzw|sowie|bis|noch)\b")
# A lower case letter, the only kind of letter a torn hyphenated word is closed with
_LOWER_LETTER = re.compile(r"[a-zäöüß]")


@dataclass
class ParsedBylaw:
    """What ``parse_bylaw_text`` found.

    ``sections`` is the proposed outline, ``warnings`` the German hints for the person who
    corrects it, ``ignored`` the text before the first section that was left out.
    """

    sections: list[SectionInput] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ignored: str = ""


@dataclass
class _Paragraph:
    """A paragraph while reading: number and units (text pieces and list items) in order."""

    number: str | None
    # [kind, lines], kind "text" or "item"; the lines are joined once in ``text``
    units: list[list] = field(default_factory=list)

    def text(self) -> str:
        """Builds the Markdown text of the paragraph.

        :return: Text pieces separated by a blank line, list items one per line.
        """
        parts: list[list[str]] = []
        previous = ""
        for kind, lines in self.units:
            content = _joined_lines(lines)
            if parts and kind == "item" and previous == "item":
                parts[-1].append(f"- {content}")
            else:
                parts.append([f"- {content}" if kind == "item" else content])
            previous = kind
        return "\n\n".join("\n".join(each) for each in parts)


@dataclass
class _Section:
    """A section while reading."""

    number: str
    heading: str | None
    paragraphs: list[_Paragraph] = field(default_factory=list)


def _normal(text: str) -> list[str]:
    """Cleans the pasted text and splits it into lines without surrounding blanks.

    :param text: Pasted text.
    :return: Lines; blank lines stay as empty strings.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("­", "")
    text = text.replace(" ", " ").replace("\f", "\n").replace("\t", " ")
    return [re.sub(r" {2,}", " ", line).strip() for line in text.split("\n")]


def _joined_lines(lines: list[str]) -> str:
    """Joins torn lines to one text in linear time.

    :param lines: The lines of one text piece, none empty.
    :return: The lines with a space between them, without when a hyphenated word is clearly torn.
    """
    pieces: list[str] = []
    for line in lines:
        if not pieces:
            pieces.append(line)
            continue
        last = pieces[-1]
        torn = len(last) >= 2 and last[-1] == "-" and _LOWER_LETTER.match(last[-2])
        if torn and _LOWER_LETTER.match(line) and not _COORDINATION.match(line):
            pieces[-1] = last[:-1]
            pieces.append(line)
        else:
            pieces.append(f" {line}")
    return "".join(pieces)


def _section_header(line: str) -> tuple[str, str] | None:
    """Recognises the line of a section.

    :param line: A line without surrounding blanks.
    :return: Number and the rest of the line, ``None`` when the line is no section.
    """
    match = _SECTION.match(line)
    if match is None:
        return None
    number, rest = match.group(1), match.group(2).strip()
    if rest and (
        len(rest) > MAX_INLINE_HEADING
        or rest[-1] in ",;"
        or _REFERENCE_WORDS.match(rest)
        or (rest.endswith(".") and len(rest.split()) > 6)
    ):
        return None
    return number, rest


def _base_number(number: str) -> int:
    """Reads the numeric part of a section number.

    :param number: ``8`` or ``8a``.
    :return: ``8``.
    """
    return int(re.match(r"\d+", number).group())  # type: ignore[union-attr]


def _check_numbers(sections: list[_Section], warnings: list[str]) -> None:
    """Adds warnings about missing, doubled and empty sections and missing paragraph numbers.

    :param sections: What was read.
    :param warnings: List the hints go to.
    """
    seen: set[str] = set()
    last_base = 0
    for section in sections:
        if section.number in seen:
            warnings.append(_("§ {number} kommt doppelt vor.").format(number=section.number))
        seen.add(section.number)
        base = _base_number(section.number)
        if base > last_base + 1 and last_base:
            missing = [str(each) for each in range(last_base + 1, base)]
            if len(missing) <= 3:
                for number in missing:
                    warnings.append(_("§ {number} fehlt.").format(number=number))
            else:
                warnings.append(
                    _("§ {first} bis § {last} fehlen.").format(first=missing[0], last=missing[-1])
                )
        elif base < last_base:
            warnings.append(
                _("Nummernsprung: § {number} steht nach § {before}.").format(
                    number=section.number, before=last_base
                )
            )
        last_base = max(last_base, base)
        if not section.paragraphs:
            warnings.append(_("§ {number} hat keinen Text.").format(number=section.number))
        numbers = [each.number for each in section.paragraphs if each.number]
        plain = [int(each) for each in numbers if is_number(each)]
        for expected, found in enumerate(plain, start=1):
            if found != expected:
                warnings.append(
                    _("§ {section}: Absatz ({number}) fehlt oder steht an anderer Stelle.").format(
                        section=section.number, number=expected
                    )
                )
                break


def parse_bylaw_text(text: str) -> ParsedBylaw:
    """Turns pasted text into an outline proposal.

    :param text: Plain text copied from a PDF or Word file.
    :return: Sections with paragraphs, warnings and the text before the first section.
    """
    sections: list[_Section] = []
    ignored: list[str] = []
    current: _Section | None = None
    paragraph: _Paragraph | None = None
    awaiting_heading = False
    after_blank = False

    for line in _normal(text):
        if not line:
            after_blank = True
            continue
        header = _section_header(line)
        if header is not None:
            current = _Section(header[0], header[1] or None)
            sections.append(current)
            paragraph = None
            awaiting_heading = not header[1]
            after_blank = False
            continue
        if current is None:
            ignored.append(line)
            continue
        paragraph_match = _PARAGRAPH.match(line)
        item_match = _ITEM.match(line)
        if awaiting_heading:
            awaiting_heading = False
            if (
                paragraph_match is None
                and item_match is None
                and len(line) <= MAX_HEADING_LENGTH
                and not _SENTENCE_END.search(line)
            ):
                current.heading = line
                after_blank = False
                continue
        if paragraph_match is not None:
            number = paragraph_match.group(1) or paragraph_match.group(2)
            paragraph = _Paragraph(number, [["text", [paragraph_match.group(3)]]])
            current.paragraphs.append(paragraph)
        elif item_match is not None:
            if paragraph is None:
                paragraph = _Paragraph(None)
                current.paragraphs.append(paragraph)
            marker = item_match.group(1)
            content = item_match.group(2)
            paragraph.units.append(["item", [f"{marker} {content}" if marker else content]])
        elif paragraph is None or (
            after_blank
            and paragraph.units
            and (_SENTENCE_END.search(paragraph.units[-1][1][-1]) or line[0].isupper())
        ):
            paragraph = _Paragraph(None, [["text", [line]]])
            current.paragraphs.append(paragraph)
        else:
            paragraph.units[-1][1].append(line)
        after_blank = False

    warnings: list[str] = []
    if ignored:
        quote = " ".join(ignored)
        if len(quote) > PREVIEW_LENGTH:
            quote = quote[:PREVIEW_LENGTH].rstrip() + " …"
        warnings.append(
            _("Text vor dem ersten § wurde nicht übernommen: „{text}“").format(text=quote)
        )
    if not sections:
        warnings.append(_("Es wurde kein Paragraph (§) erkannt."))
    _check_numbers(sections, warnings)
    return ParsedBylaw(
        sections=[
            SectionInput(
                section.number,
                section.heading,
                [ParagraphInput(each.text(), each.number) for each in section.paragraphs],
            )
            for section in sections
        ],
        warnings=warnings,
        ignored="\n".join(ignored),
    )
