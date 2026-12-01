# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws a loan slip (#340) as an A4 PDF with PyMuPDF, printed for the recipient to keep.

Layout from top to bottom: logo and name of the group, heading, the facts of the handover, the
list of objects (repeated head on every page), the notes, and a QR code with the page that takes
everything on the slip back (``Slip.return_url``). Nobody signs the slip.
Fonts and shortening come from ``labels.render`` (Inter from ``static/vendor/fonts``): text that
does not fit is wrapped or shortened with "…", it never runs over the edge. Every page has a
small footer with the day, and with the page number when there is more than one.
"""

from datetime import date

import pymupdf

from tutti.labels.render import FONT_NAMES, PT_PER_MM, draw_qr, fit_text, font_buffer, wrap_text
from tutti.loans.slip import Slip

# A4 portrait in points, margins of 18 mm
PAGE_WIDTH, PAGE_HEIGHT = 210 * PT_PER_MM, 297 * PT_PER_MM
MARGIN = 18 * PT_PER_MM
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
# Room kept free at the bottom of each page for the footer
FOOTER_SPACE = 12 * PT_PER_MM
# Edge of the QR code for the return, large enough for a phone at arm's length
QR_EDGE = 30 * PT_PER_MM
LOGO_HEIGHT = 16 * PT_PER_MM
BLACK = (0, 0, 0)
GREY = (0.4, 0.4, 0.4)
RULE = (0.7, 0.7, 0.7)
SIZES = {"group": 11.0, "title": 20.0, "text": 10.0, "small": 8.0}
# Share of the width per column: object, state at issue, planned return
COLUMNS = (0.58, 0.27, 0.15)
RETURN_HEADING = "Rückgabe"
RETURN_TEXT = (
    "Bitte bring diesen Schein zur Rückgabe mit. Wer die Sachen zurücknimmt, scannt den Code und "
    "sieht alles, was auf diesem Schein steht und noch nicht zurück ist."
)


def _day(value: date | None) -> str:
    """Formats a day for the slip.

    :param value: A date or ``None``.
    :return: ``DD.MM.YYYY``, ``offen`` for ``None``.
    """
    return value.strftime("%d.%m.%Y") if value is not None else "offen"


class _Writer:
    """Keeps the current page and position while the slip is drawn top to bottom."""

    def __init__(self, document: pymupdf.Document) -> None:
        """Starts the first page.

        :param document: Empty PDF document.
        """
        self.document = document
        self.page = self._new_page()
        self.y = MARGIN

    def _new_page(self) -> pymupdf.Page:
        """Adds a page with the fonts.

        :return: The new page.
        """
        page = self.document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        for weight, name in FONT_NAMES.items():
            page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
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
    writer = _Writer(document)
    _draw_head(writer, slip)
    _draw_facts(writer, slip)
    _draw_list(writer, slip)
    _draw_notes(writer, slip)
    _draw_return(writer, slip)
    _draw_footers(document, slip)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def _draw_head(writer: _Writer, slip: Slip) -> None:
    """Draws logo, group name and heading.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    text_x = MARGIN
    if slip.logo is not None:
        image = pymupdf.Pixmap(slip.logo)
        width = min(LOGO_HEIGHT * image.width / max(image.height, 1), 45 * PT_PER_MM)
        box = pymupdf.Rect(MARGIN, MARGIN, MARGIN + width, MARGIN + LOGO_HEIGHT)
        writer.page.insert_image(box, stream=slip.logo, keep_proportion=True)
        text_x = MARGIN + width + 5 * PT_PER_MM
        writer.y = MARGIN + LOGO_HEIGHT / 2 + SIZES["group"] / 3
    else:
        writer.y = MARGIN + SIZES["group"]
    writer.text(text_x, slip.group_name, "bold", SIZES["group"], PAGE_WIDTH - MARGIN - text_x)
    writer.y = max(writer.y, MARGIN + (LOGO_HEIGHT if slip.logo is not None else 0))
    writer.y += 10 * PT_PER_MM + SIZES["title"]
    writer.text(MARGIN, slip.title, "bold", SIZES["title"], CONTENT_WIDTH)
    writer.y += 8 * PT_PER_MM


def _draw_facts(writer: _Writer, slip: Slip) -> None:
    """Draws the facts of the handover as label and value, one per line.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    facts = [("Empfänger", slip.recipient)]
    if slip.contact:
        facts.append(("Kontakt", slip.contact))
    facts.append(("Ausgabe am", _day(slip.issued_on)))
    facts.append(("Zurück bis", "siehe Liste" if slip.mixed_due else _day(slip.due_on)))
    if slip.issued_by:
        facts.append(("Ausgegeben von", slip.issued_by))
    label_width = 38 * PT_PER_MM
    for label, value in facts:
        lines = wrap_text(value, "regular", SIZES["text"], CONTENT_WIDTH - label_width, 2)
        for index, line in enumerate(lines or [""]):
            if index == 0:
                writer.text(MARGIN, label, "bold", SIZES["text"], label_width)
            writer.text(MARGIN + label_width, line, "regular", SIZES["text"], CONTENT_WIDTH)
            writer.y += SIZES["text"] * 1.45
    writer.y += 5 * PT_PER_MM


def _column_edges() -> list[float]:
    """Returns the left edges of the columns of the list.

    :return: Three positions in points.
    """
    edges, x = [], MARGIN
    for share in COLUMNS:
        edges.append(x)
        x += CONTENT_WIDTH * share
    return edges


def _draw_list_head(writer: _Writer) -> None:
    """Draws the head of the list with a line below.

    :param writer: Position on the page.
    """
    edges = _column_edges()
    writer.y += SIZES["text"]
    for edge, share, title in zip(
        edges, COLUMNS, ("Gegenstand", "Zustand bei Ausgabe", "Zurück bis"), strict=True
    ):
        writer.text(edge, title, "bold", SIZES["text"], CONTENT_WIDTH * share - 6)
    writer.y += SIZES["text"] * 0.6
    writer.rule(GREY)
    writer.y += 2


def _draw_list(writer: _Writer, slip: Slip) -> None:
    """Draws the objects, two lines at most per column, the head again on every new page.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    edges = _column_edges()
    line_height = SIZES["text"] * 1.3
    writer.ensure(SIZES["text"] * 3 + line_height * 2)
    _draw_list_head(writer)
    for position, line in enumerate(slip.lines, start=1):
        texts = (f"{position}. {line.label}", line.condition or "–", _day(line.due_on))
        cells = [
            wrap_text(text, "regular", SIZES["text"], CONTENT_WIDTH * share - 6, 2)
            for text, share in zip(texts, COLUMNS, strict=True)
        ]
        height = line_height * max(1, *(len(cell) for cell in cells)) + 6
        if writer.ensure(height):
            _draw_list_head(writer)
        top = writer.y + 2
        for edge, share, cell in zip(edges, COLUMNS, cells, strict=True):
            writer.y = top
            for text in cell:
                writer.y += line_height
                writer.text(edge, text, "regular", SIZES["text"], CONTENT_WIDTH * share - 6)
        writer.y = top - 2 + height
        writer.rule()
    if slip.more:
        # The slip lists at most MAX_LINES objects; say plainly that more went out
        writer.ensure(line_height * 2)
        writer.y += line_height * 1.5
        writer.text(
            MARGIN,
            f"… und {slip.more} weitere, die hier nicht aufgeführt sind",
            "bold",
            SIZES["text"],
            CONTENT_WIDTH,
        )


def _draw_notes(writer: _Writer, slip: Slip) -> None:
    """Draws the notes of the loans below the list, six lines at most each.

    :param writer: Position on the page.
    :param slip: The slip.
    """
    if not slip.notes:
        return
    writer.y += 6 * PT_PER_MM
    writer.ensure(SIZES["text"] * 3)
    writer.y += SIZES["text"]
    writer.text(MARGIN, "Notiz", "bold", SIZES["text"], CONTENT_WIDTH)
    for note in slip.notes:
        for line in wrap_text(note, "regular", SIZES["text"], CONTENT_WIDTH, 6):
            writer.ensure(SIZES["text"] * 1.4)
            writer.y += SIZES["text"] * 1.4
            writer.text(MARGIN, line, "regular", SIZES["text"], CONTENT_WIDTH)


def _draw_return(writer: _Writer, slip: Slip) -> None:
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
    writer.text(text_x, RETURN_HEADING, "bold", SIZES["text"], text_width)
    for line in wrap_text(RETURN_TEXT, "regular", SIZES["text"], text_width, 6):
        writer.y += SIZES["text"] * 1.4
        writer.text(text_x, line, "regular", SIZES["text"], text_width)
    writer.y = top + QR_EDGE


def _draw_footers(document: pymupdf.Document, slip: Slip) -> None:
    """Writes the small footer with the day on every page, with the page number on several.

    :param document: The finished document.
    :param slip: The slip.
    """
    count = document.page_count
    for number, page in enumerate(document, start=1):
        footer = f"{slip.title} · {slip.group_name} · erstellt am {_day(slip.created_on)}"
        if count > 1:
            footer += f" · Seite {number} von {count}"
        page.insert_text(
            (MARGIN, PAGE_HEIGHT - MARGIN),
            fit_text(footer, "regular", SIZES["small"], CONTENT_WIDTH),
            fontname=FONT_NAMES["regular"],
            fontsize=SIZES["small"],
            color=GREY,
        )
