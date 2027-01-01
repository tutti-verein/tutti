# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws a letter of the committee as an A4 PDF for a window envelope (#1433).

The layout follows DIN 5008 (form B): the address stands in the window of a DIN long envelope,
small marks at the edge show where to fold and punch, place and day stand above the subject. The
head is the letterhead of the print design of the group (``print_design.draw_letterhead``) with the
name of the group as its title, the footer the columns of the settings (``letter_setup.py``). The
text is Markdown, drawn by the parts of the minutes (``pdf_render.Drawing``).

Every recipient gets a letter of their own, all in one document. ``render`` also says how many pages
each has, so a single one can be taken out of the stored file later (``pages_of``). Without a
recipient it is a plain sheet: no address, and a salutation only if the letter has one.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import pymupdf

from tutti.i18n import _
from tutti.labels.render import FONT_NAMES, PT_PER_MM, measuring_font, wrap_all
from tutti.loans.slip_render import GREY, MARGIN, PAGE_HEIGHT, PAGE_WIDTH, RULE, Writer
from tutti.modules.ausschuss.letter_texts import escaped, fill, recipient_values
from tutti.modules.ausschuss.pdf_render import (
    AGENDA,
    BODY,
    LEADING,
    LIST_INDENT,
    Content,
    Drawing,
    PdfSheet,
    RenderOptions,
)
from tutti.modules.ausschuss.pdf_text import RGB, Piece, Run, markdown_blocks
from tutti.paper_form import FOOTER_COLUMNS, FOOTER_LEADING, FOOTER_SIZE, footer_columns
from tutti.print_design import BLACK, HeadLayout, PrintDesign, draw_letterhead

# Edges of the text (DIN 5008: 25 mm left, 20 mm right)
LEFT = 25 * PT_PER_MM
WIDTH = PAGE_WIDTH - LEFT - 20 * PT_PER_MM
HEAD_TOP = 14 * PT_PER_MM
# The window: the field for the address reaches from 45 to 90 mm and is 85 mm wide, with 5 mm of
# air at the left of the text
WINDOW_TOP = 45 * PT_PER_MM
WINDOW_BOTTOM = 90 * PT_PER_MM
WINDOW_WIDTH = 80 * PT_PER_MM
# Where the first line of the address belongs when it is short
ADDRESS_TOP = 62.7 * PT_PER_MM
DATE_LINE = 97 * PT_PER_MM
# Marks at the left edge: fold, punch, fold
MARKS = ((105.0, 5.0), (148.5, 7.0), (210.0, 5.0))
TEXT_SIZE = 10.5
ADDRESS_SIZE = 10.0
SENDER_SIZE = 7.0
# Smallest size of a long sender, below that it breaks into a second line
SENDER_MIN = 5.5
SIGN_SPACE = 14 * PT_PER_MM
GUTTER = 8 * PT_PER_MM
# The name of the group alone, where other sheets have their title
HEAD = HeadLayout(group_size=0.0, title_gap=0.0, after=8 * PT_PER_MM)

# Pages of all letters together: they are drawn within a request, about 15 a second
MAX_PAGES = 150


class TooManyPages(ValueError):
    """The letters of all recipients together have more than ``MAX_PAGES`` pages."""


@dataclass(frozen=True)
class LetterRecipient:
    """Who a letter goes to.

    :param name: First line of the address.
    :param contact_person: Second line, ``None`` for none.
    :param address: The other lines.
    :param salutation: Whole line, ``None`` takes the one of the letter.
    """

    name: str
    contact_person: str | None = None
    address: str | None = None
    salutation: str | None = None


@dataclass(frozen=True)
class LetterSheet:
    """Everything a letter is drawn from.

    :param group_name: Title of the letterhead.
    :param design: Print design of the group.
    :param subject: Subject, may hold placeholders of the recipient like the other texts.
    :param body: Markdown.
    :param dateline: Place and day, e.g. "Beispielstadt, 04.03.2027".
    :param salutation: For recipients without their own, ``None`` for the general one.
    :param closing: E.g. "Mit freundlichen Grüßen".
    :param signer: Name below the signature.
    :param signer_role: Office below the name.
    :param sender: Small line above the address.
    :param footer: Footer, see ``paper_form.footer_columns``.
    :param recipients: Whom it goes to, empty for a plain sheet.
    """

    group_name: str
    design: PrintDesign
    subject: str
    body: str
    dateline: str
    salutation: str | None = None
    closing: str | None = None
    signer: str | None = None
    signer_role: str | None = None
    sender: str = ""
    footer: str = ""
    recipients: tuple[LetterRecipient, ...] = ()


def salutation_for(
    letter: str | None, own: str | None, values: dict[str, str] | None
) -> str | None:
    """Chooses the salutation of one letter.

    :param letter: Salutation of the letter, may hold placeholders.
    :param own: Salutation of the recipient, ``None`` without one.
    :param values: ``recipient_values``, ``None`` for a sheet without a recipient.
    :return: The line; "Sehr geehrte Damen und Herren," when nothing better is known, for example
        for "Liebe {ansprechperson}," without a person. ``None`` for a sheet that has none.
    """
    text = own or letter
    if values is None:
        return text
    if text:
        filled = fill(text, values)
        if "{ansprechperson}" not in (filled or ""):
            return filled
    return _("Sehr geehrte Damen und Herren,")


class LetterWriter(Writer):
    """Page writer that leaves room for the footer of the letter."""

    # Set once the footer is measured, before anything is written
    footer_height = 0.0

    def _new_page(self) -> pymupdf.Page:
        """Adds a page with the fonts.

        :return: The new page.
        :raises TooManyPages: beyond ``MAX_PAGES``.
        """
        if self.document.page_count >= MAX_PAGES:
            raise TooManyPages
        return super()._new_page()

    @property
    def bottom(self) -> float:
        """Lowest baseline for content on the page.

        :return: Position in points.
        """
        return PAGE_HEIGHT - 12 * PT_PER_MM - self.footer_height

    def turn(self) -> None:
        """Starts a page for the next letter."""
        self.page = self._new_page()
        self.y = MARGIN


class LetterDrawing(Drawing):
    """Draws the letters of all recipients into one document."""

    def __init__(self, sheet: LetterSheet) -> None:
        """Starts the document without a page of its own content.

        :param sheet: The letter.
        """
        head = PdfSheet(
            title=sheet.subject,
            group_name=sheet.group_name,
            logo=sheet.design.logo,
            created_on=None,  # type: ignore[arg-type]  # only the footer of other sheets reads it
            color=sheet.design.color,
            heading_font=sheet.design.heading_font,
        )
        super().__init__(Content(AGENDA, {}, head, RenderOptions()))
        self.sheet = sheet
        self.document = pymupdf.open()
        self.writer: LetterWriter = LetterWriter(self.document, head)
        width = (WIDTH - GUTTER * (FOOTER_COLUMNS - 1)) / FOOTER_COLUMNS
        self.footer = [
            [part for line in column for part in wrap_all(line, "regular", FOOTER_SIZE, width)]
            for column in footer_columns(sheet.footer)
        ]
        rows = max((len(column) for column in self.footer), default=0)
        self.writer.footer_height = FOOTER_SIZE * FOOTER_LEADING * (rows + 1) + 6 * PT_PER_MM

    def draw(self) -> tuple[bytes, list[int]]:
        """Draws every letter and closes the document.

        :return: The PDF file and the number of pages of each letter in order.
        """
        counts: list[int] = []
        for number, recipient in enumerate(self.sheet.recipients or (None,)):
            if number:
                self.writer.turn()
            first = self.document.page_count - 1
            self.letter(recipient)
            counts.append(self.document.page_count - first)
        self.footers(counts)
        data: bytes = self.document.tobytes(garbage=3, deflate=True)
        self.document.close()
        return data, counts

    def line(self, pieces: Sequence[Piece], x: float, size: float, color: RGB) -> None:
        """Draws the pieces of a line, neighbours of one style together.

        Word by word a hundred letters took many seconds, PyMuPDF does a lot around every call.

        :param pieces: The pieces with their offset.
        :param x: Left edge of the line.
        :param size: Font size.
        :param color: Colour of pieces without their own.
        """
        joined: list[Piece] = []
        for piece in pieces:
            if joined and joined[-1][1:4] == piece[1:4]:
                joined[-1] = joined[-1]._replace(text=joined[-1].text + piece.text)
            else:
                joined.append(piece)
        super().line(joined, x, size, color)

    def text_blocks(
        self, text: str | None, x: float, width: float, size: float = BODY, color: RGB = BLACK
    ) -> None:
        """Writes the Markdown text with the room between paragraphs that suits a letter.

        :param text: The Markdown source.
        :param x: Left edge.
        :param width: Available width.
        :param size: Font size.
        :param color: Colour of the text.
        """
        blocks = markdown_blocks(text)
        for number, block in enumerate(blocks):
            item = block.kind == "item"
            if number and not (item and blocks[number - 1].kind == "item"):
                self.writer.y += size * 0.6
            indent = LIST_INDENT * (block.depth + (1 if item else 0))
            self.paragraph(
                block.runs,
                x + indent,
                width - indent,
                size,
                color,
                bullet=block.bullet,
                keep=2,
                keep_end=2,
            )

    def letter(self, recipient: LetterRecipient | None) -> None:
        """Draws the letter of one recipient.

        :param recipient: Whom it goes to, ``None`` for a plain sheet.
        """
        sheet, writer = self.sheet, self.writer
        box = pymupdf.Rect(LEFT, HEAD_TOP, LEFT + WIDTH, PAGE_HEIGHT)
        below = draw_letterhead(
            writer.page,
            writer.fonts,
            box,
            group_name="",
            title=sheet.group_name,
            design=PrintDesign(logo=sheet.design.logo, color=writer.color),
            layout=HEAD,
        )
        values: dict[str, str] | None = None
        if recipient is None:
            writer.y = below
        else:
            values = recipient_values(recipient.name, recipient.contact_person)
            self.window(recipient)
            writer.y = DATE_LINE
        filled = values or {}
        self.dateline()
        writer.y += 9 * PT_PER_MM - TEXT_SIZE * LEADING
        self.paragraph(
            (Run(fill(sheet.subject, filled) or "", True),), LEFT, WIDTH, TEXT_SIZE + 0.5
        )
        writer.y += 6 * PT_PER_MM
        greeting = salutation_for(
            sheet.salutation, recipient.salutation if recipient else None, values
        )
        if greeting:
            self.paragraph((Run(greeting),), LEFT, WIDTH, TEXT_SIZE)
            writer.y += TEXT_SIZE * 0.6
        self.text_blocks(fill(sheet.body, escaped(filled)), LEFT, WIDTH, TEXT_SIZE)
        self.sign(filled)

    def window(self, recipient: LetterRecipient) -> None:
        """Draws the address into the window, the sender above it and the marks at the edge.

        A long address starts higher; it is set smaller when it would leave the window even so.

        :param recipient: Whom the letter goes to.
        """
        writer = self.writer
        entered = [
            recipient.name,
            recipient.contact_person or "",
            *((recipient.address or "").split("\n")),
        ]
        size = ADDRESS_SIZE
        room = WINDOW_BOTTOM - WINDOW_TOP - SENDER_SIZE * 2
        while True:
            lines = [
                part
                for line in entered
                if line
                for part in wrap_all(line, "regular", size, WINDOW_WIDTH)
            ]
            leading = size * 1.22
            if len(lines) * leading <= room or size <= 6:
                break
            size -= 0.5
        top = min(ADDRESS_TOP, WINDOW_BOTTOM - len(lines) * leading)
        if self.sheet.sender:
            self.sender_line(self.sheet.sender, top - 5)
            line = top - 2.5
            writer.page.draw_line((LEFT, line), (LEFT + WINDOW_WIDTH, line), RULE, 0.4)
        writer.y = top
        for part in lines:
            writer.y += leading
            writer.text(LEFT, part, "regular", size, WINDOW_WIDTH + 1)
        for height, length in MARKS:
            y = height * PT_PER_MM
            writer.page.draw_line((4 * PT_PER_MM, y), ((4 + length) * PT_PER_MM, y), RULE, 0.5)

    def sender_line(self, sender: str, bottom: float) -> None:
        """Writes the sender above the address: smaller when it is long, then in several lines.

        :param sender: The sender.
        :param bottom: Baseline of the last line.
        """
        size = SENDER_SIZE
        lines = wrap_all(sender, "regular", size, WINDOW_WIDTH)
        while len(lines) > 1 and size > SENDER_MIN:
            size -= 0.5
            lines = wrap_all(sender, "regular", size, WINDOW_WIDTH)
        for left, line in zip(reversed(range(len(lines))), lines, strict=True):
            self.writer.y = bottom - left * size * 1.15
            self.writer.text(LEFT, line, "regular", size, WINDOW_WIDTH + 1, GREY)

    def dateline(self) -> None:
        """Writes place and day at the right edge."""
        writer = self.writer
        writer.y += TEXT_SIZE
        length = measuring_font("regular").text_length(self.sheet.dateline, fontsize=TEXT_SIZE)
        writer.text(
            max(LEFT, LEFT + WIDTH - length), self.sheet.dateline, "regular", TEXT_SIZE, WIDTH + 1
        )

    def sign(self, values: dict[str, str]) -> None:
        """Writes the closing, leaves room to sign and names who signs, all on one page.

        :param values: Values of the recipient for the placeholders.
        """
        sheet, writer = self.sheet, self.writer
        names = [each for each in (sheet.signer, sheet.signer_role) if each]
        if not sheet.closing and not names:
            return
        leading = TEXT_SIZE * LEADING
        writer.y += TEXT_SIZE * 0.8
        writer.ensure(leading * (1 + len(names)) + (SIGN_SPACE if names else 0))
        if sheet.closing:
            self.paragraph((Run(fill(sheet.closing, values) or ""),), LEFT, WIDTH, TEXT_SIZE)
        if names:
            writer.y += SIGN_SPACE
        for name in names:
            self.paragraph((Run(name),), LEFT, WIDTH, TEXT_SIZE)

    def footers(self, counts: Sequence[int]) -> None:
        """Writes the footer on every page, with the page number in letters of several pages.

        :param counts: Pages of each letter.
        """
        leading = FOOTER_SIZE * FOOTER_LEADING
        width = (WIDTH - GUTTER * (FOOTER_COLUMNS - 1)) / FOOTER_COLUMNS
        numbers = [(number, count) for count in counts for number in range(1, count + 1)]
        top = PAGE_HEIGHT - 12 * PT_PER_MM - self.writer.footer_height + 5 * PT_PER_MM
        for page, (number, count) in zip(self.document, numbers, strict=True):
            if self.footer:
                page.draw_line((LEFT, top), (LEFT + WIDTH, top), RULE, 0.6)
            for column, lines in enumerate(self.footer):
                for row, line in enumerate(lines, start=1):
                    page.insert_text(
                        (LEFT + column * (width + GUTTER), top + 3 + row * leading),
                        line,
                        fontname=FONT_NAMES["regular"],
                        fontsize=FOOTER_SIZE,
                        color=GREY,
                    )
            if count > 1:
                text = _("Seite {number} von {count}").format(number=number, count=count)
                length = measuring_font("regular").text_length(text, fontsize=FOOTER_SIZE)
                page.insert_text(
                    (LEFT + WIDTH - length, PAGE_HEIGHT - 10 * PT_PER_MM),
                    text,
                    fontname=FONT_NAMES["regular"],
                    fontsize=FOOTER_SIZE,
                    color=GREY,
                )


def render(sheet: LetterSheet) -> tuple[bytes, list[int]]:
    """Draws a letter for every recipient.

    :param sheet: The letter.
    :return: The PDF file and the number of pages of each letter, one entry for a plain sheet.
    :raises TooManyPages: when all letters together are too long.
    """
    return LetterDrawing(sheet).draw()


def pages_of(content: bytes, first: int, count: int) -> bytes:
    """Takes the letter of one recipient out of the stored PDF.

    :param content: The PDF with the letters of all recipients.
    :param first: Its first page, from 0.
    :param count: Its number of pages.
    :return: A PDF with these pages only.
    """
    with pymupdf.open(stream=content, filetype="pdf") as document:
        document.select(list(range(first, min(first + count, document.page_count))))
        data: bytes = document.tobytes(garbage=3, deflate=True)
    return data
