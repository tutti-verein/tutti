# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws a loan slip (#340) as an A4 PDF with PyMuPDF, printed for the recipient to keep.

Layout from top to bottom: the letterhead in the print design of the group (``draw_head``: logo at
the top right, name and heading in its heading font, heading in its primary colour), the facts of
the handover, the list of objects (repeated head on every page; below a label, smaller, the facts
that identify the piece, ``SlipLine.details``), the notes, the loan terms of the group (#419,
``Slip.terms``), when the group wants them the lines to sign (#420, ``Slip.signatures``), and a QR
code with the page that takes everything on the slip back (``Slip.return_url``). The terms are
printed small and in full: paragraphs and ``# `` headings are wrapped and run on over as many pages
as they need, a word wider than the page is broken. The block to sign is never split: the
confirmation and every line stand on one page, a new one when the rest of the page is too short.
Fonts and shortening come from ``labels.render`` (Inter from ``static/vendor/fonts``): text that
does not fit is wrapped or shortened with "…", it never runs over the edge. Every page has a small
footer with the day, and with the page number when there is more than one.

The receipt of a return (#423, ``receipt_render``) and the combined slip of a person (#434,
``statement_render``) are laid out the same way and draw with the public parts of this module:
``Writer``, ``draw_head``, ``draw_facts``, ``draw_table``, ``draw_notes``, ``draw_terms``,
``signature_labels``, ``draw_signature_block`` and ``draw_footers``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import pymupdf

from tutti.i18n import N_, _
from tutti.i18n import format_day as localized_day
from tutti.labels.render import (
    FONT_NAMES,
    PT_PER_MM,
    draw_qr,
    fit_text,
    font_buffer,
    measuring_font,
    wrap_text,
)
from tutti.loans.slip import Slip, SlipTerms
from tutti.loans.terms import terms_blocks
from tutti.print_design import BLACK, HEADING_FONT, embed_heading_font, fit_heading, heading_measure

# A4 portrait in points, margins of 18 mm
PAGE_WIDTH, PAGE_HEIGHT = 210 * PT_PER_MM, 297 * PT_PER_MM
MARGIN = 18 * PT_PER_MM
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
# Room kept free at the bottom of each page for the footer
FOOTER_SPACE = 12 * PT_PER_MM
# Edge of the QR code for the return, large enough for a phone at arm's length
QR_EDGE = 30 * PT_PER_MM
LOGO_HEIGHT = 16 * PT_PER_MM
LOGO_MAX_WIDTH = 45 * PT_PER_MM
# Width of the labels of the facts (Empfänger, Ausgabe am, …)
FACT_LABEL_WIDTH = 38 * PT_PER_MM
GREY = (0.4, 0.4, 0.4)
RULE = (0.7, 0.7, 0.7)
SIZES = {"group": 13.0, "title": 20.0, "text": 10.0, "small": 8.0, "terms": 8.5}
# Share of the width per column: object, state at issue, planned return
COLUMNS = (0.58, 0.27, 0.15)
# German texts of the sheet are marked with ``N_`` and translated when the page is drawn
LIST_HEADINGS = (N_("Gegenstand"), N_("Zustand bei Ausgabe"), N_("Zurück bis"))
RETURN_HEADING = N_("Rückgabe")
TERMS_HEADING = N_("Leihbedingungen")
# Line height of the terms relative to their size, and the space between two paragraphs
TERMS_LEADING = 1.35
PARAGRAPH_GAP = 0.6
# Extra room above a heading in the text, in lines, and below the heading of a scope, in sizes
HEADING_SPACE = 0.3
TITLE_GAP = 0.4
# Heading of the block to sign (#420), above the confirmation from ``Slip.confirmation``
SIGNATURE_HEADING = N_("Empfangsbestätigung")
# Labels below the lines to sign, in rows of two: place and date beside the recipient, the issuer
# below (beside the guardian when that line is on)
PLACE_LABEL = N_("Ort, Datum")
RECIPIENT_LABEL = N_("Unterschrift Empfänger")
ISSUER_LABEL = N_("Unterschrift Ausgebender")
GUARDIAN_LABEL = N_("Unterschrift Erziehungsberechtigte/r (bei Minderjährigen)")
# Room above each line to write on, space between the two columns and below each row
SIGN_SPACE = 14 * PT_PER_MM
SIGN_GUTTER = 12 * PT_PER_MM
SIGN_ROW_GAP = 3 * PT_PER_MM
# Line height of the confirmation and of the labels, relative to their sizes
SENTENCE_LEADING = 1.4
LABEL_LEADING = 1.3
RETURN_TEXT = N_(
    "Bitte bring diesen Schein zur Rückgabe mit. Wer die Sachen zurücknimmt, scannt den Code und "
    "sieht alles, was auf diesem Schein steht und noch nicht zurück ist."
)


class Sheet(Protocol):
    """What the head, the notes and the footer of a printed sheet read (a slip, a receipt)."""

    @property
    def title(self) -> str:
        """Heading of the sheet."""
        ...

    @property
    def group_name(self) -> str:
        """Name of the lending group."""
        ...

    @property
    def logo(self) -> bytes | None:
        """Logo of the group as PNG, ``None`` without one."""
        ...

    @property
    def notes(self) -> tuple[str, ...]:
        """Notes of the loans, each once."""
        ...

    @property
    def created_on(self) -> date:
        """Day the sheet is drawn."""
        ...

    @property
    def color(self) -> tuple[float, float, float]:
        """Primary colour of the print design of the group, black without one."""
        ...

    @property
    def heading_font(self) -> bytes | None:
        """Heading font of the print design as TrueType, ``None`` without one."""
        ...


@dataclass(frozen=True)
class TableRow:
    """One row of a list on a printed sheet.

    :param cells: Text of each column, as many as the list has columns.
    :param details: Small grey text below the first cell, empty for none.
    """

    cells: tuple[str, ...]
    details: str = ""


def format_day(value: date | None) -> str:
    """Formats a day for a printed sheet.

    :param value: A date or ``None``.
    :return: The day as the language writes it (``DD.MM.YYYY`` in German), ``offen`` (translated)
        for ``None``.
    """
    return localized_day(value) if value is not None else _("offen")


class Writer:
    """Keeps the current page and position while a sheet is drawn top to bottom."""

    def __init__(self, document: pymupdf.Document, sheet: Sheet | None = None) -> None:
        """Starts the first page.

        :param document: Empty PDF document.
        :param sheet: The sheet, for the print design of the group (heading font and primary
            colour); without one the sheet is plain black Inter.
        """
        self.document = document
        self.color = sheet.color if sheet is not None else BLACK
        font = sheet.heading_font if sheet is not None else None
        # Heading font of the group, dropped when PyMuPDF cannot open or embed it
        self.heading_measure = heading_measure(font) if font is not None else None
        self.heading_font = font if self.heading_measure is not None else None
        self.page = self._new_page()
        self.y = MARGIN

    def _new_page(self) -> pymupdf.Page:
        """Adds a page with the fonts.

        :return: The new page.
        """
        page = self.document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        for weight, name in FONT_NAMES.items():
            page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
        # PyMuPDF rejects a few fonts that fontTools accepted; the title uses Inter then
        if self.heading_font is not None and not embed_heading_font(page, self.heading_font):
            self.heading_font = None
            self.heading_measure = None
        return page

    @property
    def bottom(self) -> float:
        """Lowest baseline for content on the page.

        :return: Position in points.
        """
        return PAGE_HEIGHT - MARGIN - FOOTER_SPACE

    def ensure(self, height: float) -> bool:
        """Starts a new page when the next block does not fit.

        :param height: Height of the block in points.
        :return: ``True`` when a new page was started.
        """
        if self.y + height <= self.bottom:
            return False
        self.page = self._new_page()
        self.y = MARGIN
        return True

    def text(
        self,
        x: float,
        text: str,
        weight: str,
        size: float,
        width: float,
        color: tuple[float, float, float] = BLACK,
    ) -> None:
        """Writes one line on the current baseline, shortened to a width.

        :param x: Left edge in points.
        :param text: The text.
        :param weight: ``regular`` or ``bold``.
        :param size: Font size in points.
        :param width: Available width in points.
        :param color: RGB from 0 to 1.
        """
        fitted = fit_text(text, weight, size, width)
        if fitted:
            self.page.insert_text(
                (x, self.y), fitted, fontname=FONT_NAMES[weight], fontsize=size, color=color
            )

    def heading(self, x: float, text: str, size: float, width: float) -> None:
        """Writes a block heading on the current baseline: bold Inter in the primary colour.

        :param x: Left edge in points.
        :param text: The text.
        :param size: Font size in points.
        :param width: Available width in points.
        """
        self.text(x, text, "bold", size, width, self.color)

    def display(
        self,
        text: str,
        size: float,
        width: float,
        color: tuple[float, float, float],
        underline: bool = False,
    ) -> None:
        """Writes a line of the head in the heading font of the group, at the left margin.

        Without a usable heading font the line is bold Inter.

        :param text: The text, shortened with "…" to the width.
        :param size: Font size in points.
        :param width: Available width in points.
        :param color: RGB from 0 to 1.
        :param underline: Whether a thin line in the same colour runs under the text.
        """
        if self.heading_measure is not None:
            fitted = fit_heading(self.heading_measure, text, size, width)
            length = self.heading_measure.text_length(fitted, fontsize=size)
            self.page.insert_text(
                (MARGIN, self.y), fitted, fontname=HEADING_FONT, fontsize=size, color=color
            )
        else:
            fitted = fit_text(text, "bold", size, width)
            length = measuring_font("bold").text_length(fitted, fontsize=size)
            self.text(MARGIN, fitted, "bold", size, width, color)
        if underline:
            line_y = self.y + size * 0.3
            self.page.draw_line((MARGIN, line_y), (MARGIN + length, line_y), color=color, width=1.0)

    def rule(self, color: tuple[float, float, float] = RULE) -> None:
        """Draws a thin line across the content at the current position.

        :param color: RGB from 0 to 1.
        """
        self.page.draw_line((MARGIN, self.y), (PAGE_WIDTH - MARGIN, self.y), color=color, width=0.6)


def render_slip(slip: Slip) -> bytes:
    """Draws a slip into a PDF.

    :param slip: Content of the slip.
    :return: The PDF file.
    """
    document = pymupdf.open()
    writer = Writer(document, slip)
    draw_head(writer, slip)
    _draw_facts(writer, slip)
    _draw_list(writer, slip)
    draw_notes(writer, slip)
    _draw_terms(writer, slip)
    _draw_signatures(writer, slip)
    _draw_return(writer, slip)
    draw_footers(document, slip)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def draw_head(writer: Writer, sheet: Sheet) -> None:
    """Draws the head like the letterhead of a group: logo at the top right, name and heading left.

    Name and heading use the heading font of the group, the heading also its primary colour and a
    line below, like the categories of the table of contents of a setlist. Both stop short of the
    logo.

    :param writer: Position on the page.
    :param sheet: The slip, the receipt or another sheet.
    """
    reserve = 0.0
    if sheet.logo is not None:
        image = pymupdf.Pixmap(sheet.logo)
        width = min(LOGO_HEIGHT * image.width / max(image.height, 1), LOGO_MAX_WIDTH)
        right = PAGE_WIDTH - MARGIN
        box = pymupdf.Rect(right - width, MARGIN, right, MARGIN + LOGO_HEIGHT)
        writer.page.insert_image(box, stream=sheet.logo, keep_proportion=True)
        reserve = width + 6 * PT_PER_MM
    text_width = CONTENT_WIDTH - reserve
    writer.y = MARGIN + SIZES["group"]
    writer.display(sheet.group_name, SIZES["group"], text_width, BLACK)
    writer.y += 6 * PT_PER_MM + SIZES["title"]
    writer.display(sheet.title, SIZES["title"], text_width, writer.color, underline=True)
    writer.y = max(writer.y, MARGIN + (LOGO_HEIGHT if sheet.logo is not None else 0))
    # Room below the line under the heading
    writer.y += 9.5 * PT_PER_MM


def _draw_facts(writer: Writer, slip: Slip) -> None:
    """Draws the facts of the handover.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    facts = [(_("Empfänger"), slip.recipient)]
    if slip.contact:
        facts.append((_("Kontakt"), slip.contact))
    facts.append((_("Ausgabe am"), format_day(slip.issued_on)))
    facts.append((_("Zurück bis"), _("siehe Liste") if slip.mixed_due else format_day(slip.due_on)))
    if slip.issued_by:
        facts.append((_("Ausgegeben von"), slip.issued_by))
    draw_facts(writer, facts)


def draw_facts(
    writer: Writer, facts: Sequence[tuple[str, str]], label_width: float = FACT_LABEL_WIDTH
) -> None:
    """Draws facts as label and value, one per line, a long value on two lines at most.

    :param writer: Position on the page.
    :param facts: Label and value of each fact, in order.
    :param label_width: Width of the column of the labels in points, longer labels are shortened.
    """
    for label, value in facts:
        lines = wrap_text(value, "regular", SIZES["text"], CONTENT_WIDTH - label_width, 2)
        for index, line in enumerate(lines or [""]):
            if index == 0:
                writer.text(MARGIN, label, "bold", SIZES["text"], label_width)
            writer.text(MARGIN + label_width, line, "regular", SIZES["text"], CONTENT_WIDTH)
            writer.y += SIZES["text"] * 1.45
    writer.y += 5 * PT_PER_MM


def _column_edges(shares: Sequence[float]) -> list[float]:
    """Returns the left edges of the columns of a list.

    :param shares: Share of the content width of each column.
    :return: One position in points per column.
    """
    edges, x = [], MARGIN
    for share in shares:
        edges.append(x)
        x += CONTENT_WIDTH * share
    return edges


def _draw_table_head(writer: Writer, headings: Sequence[str], shares: Sequence[float]) -> None:
    """Draws the head of a list with a line below.

    :param writer: Position on the page.
    :param headings: Title of each column.
    :param shares: Share of the content width of each column.
    """
    writer.y += SIZES["text"]
    for edge, share, title in zip(_column_edges(shares), shares, headings, strict=True):
        writer.text(edge, title, "bold", SIZES["text"], CONTENT_WIDTH * share - 6)
    writer.y += SIZES["text"] * 0.6
    writer.rule(GREY)
    writer.y += 2


def table_start_height() -> float:
    """Height of the head of a list with its tallest first row.

    :return: Points; a heading above a list keeps this much room below it, so neither the
        heading nor the head of the list ends a page alone.
    """
    return SIZES["text"] * 3 + SIZES["text"] * 1.3 * 2 + SIZES["small"] * 1.3 * 2


def draw_table(
    writer: Writer,
    headings: Sequence[str],
    shares: Sequence[float],
    rows: Sequence[TableRow],
    more: int = 0,
) -> None:
    """Draws a list, two lines at most per cell, the head again on every new page.

    The details of a row (``TableRow.details``) follow the first cell, smaller and grey, two lines
    at most; the row grows by their height.

    :param writer: Position on the page.
    :param headings: Title of each column, two or more.
    :param shares: Share of the content width of each column.
    :param rows: The rows.
    :param more: Rows left out beyond ``MAX_LINES``, named in one line below the list.
    """
    edges = _column_edges(shares)
    line_height = SIZES["text"] * 1.3
    detail_height = SIZES["small"] * 1.3
    first_width = CONTENT_WIDTH * shares[0] - 6
    # Room for the head and the tallest row, so the head never stands alone at the bottom
    writer.ensure(table_start_height())
    _draw_table_head(writer, headings, shares)
    for row in rows:
        cells = [
            wrap_text(text, "regular", SIZES["text"], CONTENT_WIDTH * share - 6, 2)
            for text, share in zip(row.cells, shares, strict=True)
        ]
        details = wrap_text(row.details, "regular", SIZES["small"], first_width, 2)
        first = line_height * max(1, len(cells[0])) + detail_height * len(details)
        rest = line_height * max(1, *(len(cell) for cell in cells[1:]))
        height = max(first, rest) + 6
        if writer.ensure(height):
            _draw_table_head(writer, headings, shares)
        top = writer.y + 2
        for column, (edge, share, cell) in enumerate(zip(edges, shares, cells, strict=True)):
            writer.y = top
            for text in cell:
                writer.y += line_height
                writer.text(edge, text, "regular", SIZES["text"], CONTENT_WIDTH * share - 6)
            if column == 0:
                for text in details:
                    writer.y += detail_height
                    writer.text(edge, text, "regular", SIZES["small"], first_width, GREY)
        writer.y = top - 2 + height
        writer.rule()
    if more:
        # A sheet lists at most MAX_LINES objects; say plainly that there are more
        writer.ensure(line_height * 2)
        writer.y += line_height * 1.5
        writer.text(
            MARGIN,
            _("… und {more} weitere, die hier nicht aufgeführt sind").format(more=more),
            "bold",
            SIZES["text"],
            CONTENT_WIDTH,
        )


def _draw_list(writer: Writer, slip: Slip) -> None:
    """Draws the objects of the slip with their state at issue and planned return.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    rows = [
        TableRow(
            (f"{position}. {line.label}", line.condition or "–", format_day(line.due_on)),
            line.details,
        )
        for position, line in enumerate(slip.lines, start=1)
    ]
    draw_table(writer, tuple(_(heading) for heading in LIST_HEADINGS), COLUMNS, rows, slip.more)


def draw_notes(writer: Writer, sheet: Sheet) -> None:
    """Draws the notes of the loans below the list, six lines at most each.

    :param writer: Position on the page.
    :param sheet: The slip, the receipt or another sheet.
    """
    if not sheet.notes:
        return
    writer.y += 6 * PT_PER_MM
    writer.ensure(SIZES["text"] * 3)
    writer.y += SIZES["text"]
    writer.heading(MARGIN, _("Notiz"), SIZES["text"], CONTENT_WIDTH)
    for note in sheet.notes:
        for line in wrap_text(note, "regular", SIZES["text"], CONTENT_WIDTH, 6):
            writer.ensure(SIZES["text"] * 1.4)
            writer.y += SIZES["text"] * 1.4
            writer.text(MARGIN, line, "regular", SIZES["text"], CONTENT_WIDTH)


def terms_lines(text: str) -> list[tuple[str, str]]:
    """Splits the plain text of loan terms into what the slip draws, line by line.

    The rules come from ``terms.terms_blocks``, which the pages use as well (#437).

    :param text: Text as stored: blank lines separate paragraphs, single line breaks stay, a line
        starting with ``# `` is a heading.
    :return: Pairs of ``heading``, ``line`` or ``gap`` (between paragraphs, empty text) and the
        text, without the prefix of a heading.
    """
    parts: list[tuple[str, str]] = []
    for block in terms_blocks(text):
        if block.gap_before:
            parts.append(("gap", ""))
        if block.kind == "heading":
            parts.append(("heading", block.text))
        else:
            parts.extend(("line", line) for line in block.lines)
    return parts


def wrap_all(text: str, weight: str, size: float, width: float) -> list[str]:
    """Breaks a text into lines of a width without shortening anything.

    Lines break at spaces; a word wider than the width (a long address) is broken where it
    reaches the edge.

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The lines, every word of the text in them.
    """
    font = measuring_font(weight)
    space = font.text_length(" ", fontsize=size)
    lines: list[str] = []
    current, current_width = "", 0.0
    for word in text.split():
        word_width = font.text_length(word, fontsize=size)
        if current and current_width + space + word_width <= width:
            current, current_width = f"{current} {word}", current_width + space + word_width
            continue
        if current:
            lines.append(current)
        current, current_width = word, word_width
        if word_width > width:
            # Broken letter by letter, the rest starts the next line
            pieces, piece, piece_width = [], "", 0.0
            for letter in word:
                letter_width = font.text_length(letter, fontsize=size)
                if piece and piece_width + letter_width > width:
                    pieces.append(piece)
                    piece, piece_width = "", 0.0
                piece, piece_width = piece + letter, piece_width + letter_width
            lines.extend(pieces)
            current, current_width = piece, font.text_length(piece, fontsize=size)
    if current:
        lines.append(current)
    return lines


def _terms_heading(terms: SlipTerms, several: bool) -> str:
    """Names the block of one scope.

    :param terms: The terms of the scope.
    :param several: Whether the slip has terms of more than one scope.
    :return: ``Leihbedingungen`` alone, with several scopes ``Leihbedingungen – Instrumente``.
    """
    heading = _(TERMS_HEADING)
    return f"{heading} – {terms.label}" if several else heading


def _keep_height(parts: list[tuple[str, str]], wrapped: list[list[str]], index: int) -> float:
    """Measures the start of a part of the terms that must not end a page on its own.

    A heading keeps all its wrapped lines and the first line of the text below it (unless a new
    paragraph follows); a paragraph line keeps its first two wrapped lines together.

    :param parts: The parts from ``terms_lines``.
    :param wrapped: The wrapped lines of each part, empty for a gap.
    :param index: Position of the part.
    :return: Height in points, the room before a heading included.
    """
    leading = SIZES["terms"] * TERMS_LEADING
    kind = parts[index][0]
    if kind == "gap":
        return 0.0
    if kind == "line":
        return leading * min(2, len(wrapped[index]))
    height = leading * (HEADING_SPACE + len(wrapped[index]))
    if index + 1 < len(parts) and parts[index + 1][0] != "gap":
        height += leading
    return height


def _draw_terms(writer: Writer, slip: Slip) -> None:
    """Draws the loan terms of the slip below its list.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    draw_terms(writer, slip.terms)


def draw_terms(writer: Writer, all_terms: Sequence[SlipTerms]) -> None:
    """Draws loan terms below a list, each scope with its heading, small and in full.

    Every line checks the room left, so a long text runs on over the next pages. Neither the
    heading of a scope nor a ``# `` heading in the text ends a page alone: each starts a new page
    unless its first text line (``_keep_height``) fits below it.

    :param writer: Position on the page.
    :param all_terms: Terms of each scope, each once, in the order to print them; nothing is
        drawn for none.
    """
    size = SIZES["terms"]
    leading = size * TERMS_LEADING
    several = len(all_terms) > 1
    for terms in all_terms:
        parts = terms_lines(terms.text)
        wrapped = [
            wrap_all(content, _terms_weight(kind), size, CONTENT_WIDTH) if kind != "gap" else []
            for kind, content in parts
        ]
        writer.y += 8 * PT_PER_MM
        first = _keep_height(parts, wrapped, 0) if parts else 0.0
        writer.ensure(SIZES["text"] + size * TITLE_GAP + first)
        writer.y += SIZES["text"]
        writer.heading(MARGIN, _terms_heading(terms, several), SIZES["text"], CONTENT_WIDTH)
        writer.y += size * TITLE_GAP
        for index, (kind, _content) in enumerate(parts):
            if kind == "gap":
                writer.y += leading * PARAGRAPH_GAP
                continue
            if kind == "heading":
                writer.ensure(_keep_height(parts, wrapped, index))
                writer.y += leading * HEADING_SPACE
            for line in wrapped[index]:
                writer.ensure(leading)
                writer.y += leading
                writer.text(MARGIN, line, _terms_weight(kind), size, CONTENT_WIDTH)


def _terms_weight(kind: str) -> str:
    """Picks the weight of a part of the terms.

    :param kind: ``heading`` or ``line``.
    :return: ``bold`` for a heading, ``regular`` otherwise.
    """
    return "bold" if kind == "heading" else "regular"


def signature_rows(slip: Slip) -> list[tuple[str, ...]]:
    """Lists the labels of the lines to sign, row by row.

    :param slip: The slip.
    :return: Rows of one or two labels, empty when the group prints no lines to sign; the guardian
        line only together with the others.
    """
    if not slip.signatures:
        return []
    return signature_labels(guardian_line=slip.guardian_line)


def signature_labels(*, guardian_line: bool) -> list[tuple[str, ...]]:
    """Lists the labels of the lines recipient and issuer sign, row by row.

    :param guardian_line: Whether a line for a parent or guardian follows beside the issuer.
    :return: Place and date beside the recipient, below them the issuer (and the guardian).
    """
    second = (ISSUER_LABEL, GUARDIAN_LABEL) if guardian_line else (ISSUER_LABEL,)
    return [
        (_(PLACE_LABEL), _(RECIPIENT_LABEL)),
        tuple(_(label) for label in second),
    ]


def _sign_column_width() -> float:
    """Width of one of the two columns of lines to sign.

    :return: Width in points.
    """
    return (CONTENT_WIDTH - SIGN_GUTTER) / 2


def _signature_layout(
    confirmation: str, labels: Sequence[tuple[str, ...]]
) -> tuple[list[str], list[list[list[str]]], float]:
    """Wraps the confirmation and the labels and measures the whole block.

    :param confirmation: The sentence above the lines.
    :param labels: Rows of one or two labels below the lines.
    :return: Lines of the confirmation, the wrapped labels of each row, and the height of the
        block from the heading to the last label, in points.
    """
    sentence = wrap_all(confirmation, "regular", SIZES["text"], CONTENT_WIDTH)
    width = _sign_column_width()
    rows = [[wrap_all(label, "regular", SIZES["small"], width) for label in row] for row in labels]
    height = SIZES["text"] + len(sentence) * SIZES["text"] * SENTENCE_LEADING
    for row in rows:
        tallest = max(len(lines) for lines in row)
        height += SIGN_SPACE + tallest * SIZES["small"] * LABEL_LEADING + SIGN_ROW_GAP
    return sentence, rows, height


def _draw_signatures(writer: Writer, slip: Slip) -> None:
    """Draws the confirmation of receipt and the lines to sign, nothing without ``signatures``.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    if slip.signatures:
        draw_signature_block(writer, _(SIGNATURE_HEADING), slip.confirmation, signature_rows(slip))


def draw_signature_block(
    writer: Writer, heading: str, confirmation: str, labels: Sequence[tuple[str, ...]]
) -> None:
    """Draws a confirmation and lines to sign, the whole block on one page.

    Each line to sign is a thin rule with its label small and grey below it; two lines share a
    row.

    :param writer: Position on the page.
    :param heading: Heading of the block.
    :param confirmation: The sentence the lines sign.
    :param labels: Rows of one or two labels, one line to sign each.
    """
    sentence, rows, height = _signature_layout(confirmation, labels)
    writer.y += 10 * PT_PER_MM
    writer.ensure(height)
    writer.y += SIZES["text"]
    writer.heading(MARGIN, heading, SIZES["text"], CONTENT_WIDTH)
    for line in sentence:
        writer.y += SIZES["text"] * SENTENCE_LEADING
        writer.text(MARGIN, line, "regular", SIZES["text"], CONTENT_WIDTH)
    width = _sign_column_width()
    for row in rows:
        writer.y += SIGN_SPACE
        baseline = writer.y
        for column, lines in enumerate(row):
            left = MARGIN + column * (width + SIGN_GUTTER)
            writer.page.draw_line((left, baseline), (left + width, baseline), color=GREY, width=0.6)
            writer.y = baseline
            for line in lines:
                writer.y += SIZES["small"] * LABEL_LEADING
                writer.text(left, line, "regular", SIZES["small"], width, GREY)
        tallest = max(len(lines) for lines in row)
        writer.y = baseline + tallest * SIZES["small"] * LABEL_LEADING + SIGN_ROW_GAP


def _draw_return(writer: Writer, slip: Slip) -> None:
    """Draws the QR code of the return with a short explanation beside it, never split over pages.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    writer.y += 10 * PT_PER_MM
    writer.ensure(QR_EDGE)
    top = writer.y
    draw_qr(
        writer.page, pymupdf.Rect(MARGIN, top, MARGIN + QR_EDGE, top + QR_EDGE), slip.return_url
    )
    text_x = MARGIN + QR_EDGE + 6 * PT_PER_MM
    text_width = CONTENT_WIDTH - QR_EDGE - 6 * PT_PER_MM
    writer.y = top + 4 * PT_PER_MM + SIZES["text"]
    writer.heading(text_x, _(RETURN_HEADING), SIZES["text"], text_width)
    for line in wrap_text(_(RETURN_TEXT), "regular", SIZES["text"], text_width, 6):
        writer.y += SIZES["text"] * 1.4
        writer.text(text_x, line, "regular", SIZES["text"], text_width)
    writer.y = top + QR_EDGE


def draw_footers(document: pymupdf.Document, sheet: Sheet) -> None:
    """Writes the small footer with the day on every page, with the page number on several.

    :param document: The finished document.
    :param sheet: The slip, the receipt or another sheet.
    """
    count = document.page_count
    for number, page in enumerate(document, start=1):
        footer = " · ".join(
            (
                str(sheet.title),
                sheet.group_name,
                _("erstellt am {day}").format(day=format_day(sheet.created_on)),
            )
        )
        if count > 1:
            footer += " · " + _("Seite {number} von {count}").format(number=number, count=count)
        page.insert_text(
            (MARGIN, PAGE_HEIGHT - MARGIN),
            fit_text(footer, "regular", SIZES["small"], CONTENT_WIDTH),
            fontname=FONT_NAMES["regular"],
            fontsize=SIZES["small"],
            color=GREY,
        )
