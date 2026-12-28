# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws labels into a PDF with PyMuPDF: QR code on the left, number and text on the right, the
Tutti sign in the bottom right corner (#1342).

The QR code is drawn as vector rectangles, so it stays sharp on every printer. The text uses Inter
from ``static/vendor/fonts`` (stored as WOFF2 subsets for the browser, merged and unpacked to
TrueType for the PDF once per process); text that does not fit is shortened with "…", it never
runs over the edge.
"""

import io
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pymupdf
from fontTools.merge import Merger

from tutti.i18n import _
from tutti.labels.layouts import LabelLayout
from tutti.links.qr import SIGN_RATIO, qr_matrix, sign_png

# Points per millimetre, the unit of PDF pages
PT_PER_MM = 72 / 25.4
# Most labels in one PDF; a whole archive in one go would block a worker for long
MAX_LABELS = 1000
FONT_DIR = Path(__file__).resolve().parent.parent / "static" / "vendor" / "fonts"
# Latin and Latin Extended subsets of Inter, merged: umlauts and ß, but also ř, č, ł or ő of
# composers such as Dvořák or Janáček
FONT_FILES = {
    "regular": ("inter-latin-400-normal.woff2", "inter-latin-ext-400-normal.woff2"),
    "bold": ("inter-latin-700-normal.woff2", "inter-latin-ext-700-normal.woff2"),
}
# Font names inside the PDF
FONT_NAMES = {"regular": "nw-inter", "bold": "nw-inter-bold"}
# Text colours: black for the content, grey for the group name at the bottom
BLACK = (0, 0, 0)
GREY = (0.35, 0.35, 0.35)
# Outline of the label cells in the preview, never in the PDF to print
OUTLINE = (0.75, 0.75, 0.75)
# Height of the Tutti sign in millimetres. It tells a member at a glance that the code belongs to
# the app; on low labels it shrinks with the text, but not below the given share
SIGN_HEIGHT = 4.7
SIGN_MIN_SCALE = 0.75
# White space between the text and the sign in points
SIGN_GAP = 3.0


@dataclass(frozen=True)
class Label:
    """Content of one label.

    :param url: Full address of the short link, encoded in the QR code.
    :param title: Name of the object.
    :param number: Archive or inventory number, printed large; empty without one.
    :param lines: Further lines, most important first; those that do not fit are left out.
    :param footer: Small line at the bottom, usually the name of the group.
    """

    url: str
    title: str
    number: str = ""
    lines: tuple[str, ...] = ()
    footer: str = ""


@cache
def font_buffer(weight: str) -> bytes:
    """Merges the vendored WOFF2 subsets of a weight into one TrueType font for PyMuPDF.

    :param weight: ``regular`` or ``bold``.
    :return: The font as TrueType bytes.
    """
    font = Merger().merge([str(FONT_DIR / name) for name in FONT_FILES[weight]])
    font.flavor = None
    buffer = io.BytesIO()
    font.save(buffer)
    return buffer.getvalue()


class MeasuringFont(pymupdf.Font):
    """A PyMuPDF font whose ``text_length`` remembers the advance of every character.

    ``pymupdf.Font.text_length`` looks up the glyph of each character through several SWIG calls,
    about 20 µs a character. The layout of a PDF measures the same few thousand characters again
    and again (every font size, every wrapping attempt), which made a dense shift plan take half
    a minute (#781). The advance of a character does not depend on the size, so it is looked up
    once; the sum and the multiplication by the size run in the same order as in PyMuPDF, the
    widths are identical to its own.

    The cache grows with every new character, per instance. It is bounded by the characters
    actually used (a few thousand at most, a few MB in the worst case).
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Opens the font and starts with no known advances.

        :param args: Arguments of ``pymupdf.Font``.
        :param kwargs: Keyword arguments of ``pymupdf.Font``.
        """
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._advances: dict[str, float] = {}

    def text_length(self, text: str, fontsize: float = 11, **options: object) -> float:  # type: ignore[override]
        """Measures a text like ``pymupdf.Font.text_length``, with remembered advances.

        :param text: The text.
        :param fontsize: Font size in points.
        :param options: Further arguments of PyMuPDF (language, small caps ...); with any of them
            the text is measured by PyMuPDF itself.
        :return: Width in points.
        :raises TypeError: When ``text`` is not a string.
        """
        if options or not isinstance(text, str):
            return super().text_length(text, fontsize=fontsize, **options)  # type: ignore[arg-type]
        advances = self._advances
        total = 0
        for character in text:
            advance = advances.get(character)
            if advance is None:
                advance = advances[character] = super().text_length(character, fontsize=1)
            total += advance
        return total * fontsize


def keep_balanced(page: pymupdf.Page) -> pymupdf.Page:
    """Stops PyMuPDF from recounting the whole page every time something is drawn on it.

    Before each ``insert_text`` or ``draw_rect`` PyMuPDF counts the ``q``/``Q`` pairs of the
    complete content of the page to be sure it is balanced, and every call adds a stream, so a
    page with thousands of drawings took longer with each one (quadratic; a dense shift plan or a
    long agenda spent a quarter of its time in it, #781). What PyMuPDF itself draws is balanced,
    so the count is only needed once: the first ``wrap_contents`` below is for content the page may
    already have. Call this on a new
    page before drawing, and draw on it only with PyMuPDF's own methods or balanced content.

    :param page: A page of a document being built.
    :return: The same page.
    """
    page.wrap_contents()
    page.wrap_contents = lambda: None  # type: ignore[method-assign]
    return page


@cache
def measuring_font(weight: str) -> pymupdf.Font:
    """Returns the font for measuring text widths.

    :param weight: ``regular`` or ``bold``.
    :return: The font, a ``MeasuringFont``.
    """
    return MeasuringFont(fontbuffer=font_buffer(weight))


def fit_text(text: str, weight: str, size: float, width: float) -> str:
    """Shortens a text with "…" until it fits a width.

    Keeps the longest start of the text that fits together with "…", found by binary search
    over its length. The width of a start never shrinks when a character is added (glyph
    advances are not negative), so the search finds the same cut as dropping one character
    after the other, but measures about log(n) times instead of n times; with long texts that
    took minutes (#567).

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The text, shortened if needed, empty when not even one character and "…" fit.
    """
    font = measuring_font(weight)
    if font.text_length(text, fontsize=size) <= width:
        return text
    # Invariant: the start of length ``low`` fits with "…" (0 stands for "none fits"), every
    # start longer than ``high`` does not; the whole text does not fit even without "…"
    low, high = 0, len(text) - 1
    while low < high:
        middle = (low + high + 1) // 2
        if font.text_length(text[:middle] + "…", fontsize=size) <= width:
            low = middle
        else:
            high = middle - 1
    return f"{text[:low].rstrip()}…" if low else ""


def wrap_text(text: str, weight: str, size: float, width: float, max_lines: int) -> list[str]:
    """Breaks a text into lines at spaces; the last line is shortened when text remains.

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param width: Available width in points.
    :param max_lines: Most lines.
    :return: The lines, at most ``max_lines``.
    """
    font = measuring_font(weight)
    lines: list[str] = []
    words = text.split()
    while words and len(lines) < max_lines:
        line = words.pop(0)
        while words and font.text_length(f"{line} {words[0]}", fontsize=size) <= width:
            line = f"{line} {words.pop(0)}"
        if words and len(lines) == max_lines - 1:
            line = f"{line} {' '.join(words)}"
            words = []
        lines.append(fit_text(line, weight, size, width))
    return lines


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


def render_labels(
    labels: list[Label], layout: LabelLayout, start: int = 1, *, outlines: bool = False
) -> bytes:
    """Draws labels into a PDF.

    :param labels: Labels in print order.
    :param layout: Format of the sheet or roll.
    :param start: Position of the first label on the first sheet, from 1, for sheets that are
        partly used; ignored for rolls.
    :param outlines: Draw the edges of every cell, for the preview.
    :return: The PDF file.
    :raises ValueError: Without labels, with more than ``MAX_LABELS`` or a start outside the sheet.
    """
    if not labels:
        raise ValueError(_("Keine Einträge ausgewählt."))
    if len(labels) > MAX_LABELS:
        raise ValueError(_("Höchstens {max} Etiketten auf einmal.").format(max=MAX_LABELS))
    if not 1 <= start <= layout.per_page:
        raise ValueError(
            _("Die Startposition liegt zwischen 1 und {max}.").format(max=layout.per_page)
        )
    offset = start - 1 if layout.is_sheet else 0
    document = pymupdf.open()
    page = None
    # Reference of the sign inside the PDF: stored once, shown on every label
    sign = 0
    for index, label in enumerate(labels):
        position = (index + offset) % layout.per_page
        if page is None or position == 0:
            page = keep_balanced(
                document.new_page(
                    width=layout.page_width * PT_PER_MM, height=layout.page_height * PT_PER_MM
                )
            )
            for weight, name in FONT_NAMES.items():
                page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
            if outlines:
                _outline_cells(page, layout)
        sign = _draw_label(page, layout, _cell(layout, position), label, sign)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def preview_png(labels: list[Label], layout: LabelLayout, start: int = 1) -> bytes:
    """Draws the first page of the labels as PNG, with the edges of the cells.

    :param labels: Labels in print order; only those of the first page are drawn.
    :param layout: Format of the sheet or roll.
    :param start: Position of the first label on the first sheet.
    :return: The PNG file.
    :raises ValueError: As ``render_labels``.
    """
    first_page = labels[: max(1, layout.per_page - (start - 1 if layout.is_sheet else 0))]
    document = pymupdf.open("pdf", render_labels(first_page, layout, start, outlines=True))
    # About 600 pixels across for A4, sharper for small roll labels
    zoom = max(1.0, 600 / (layout.page_width * PT_PER_MM))
    pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    data = pixmap.tobytes("png")
    document.close()
    return data


def _cell(layout: LabelLayout, position: int) -> pymupdf.Rect:
    """Returns the area of a label on its page.

    :param layout: Format of the sheet.
    :param position: Position on the page from 0, row by row.
    :return: The rectangle in points.
    """
    column, row = position % layout.columns, position // layout.columns
    left = layout.margin_left + column * (layout.label_width + layout.gap_x)
    top = layout.margin_top + row * (layout.label_height + layout.gap_y)
    return pymupdf.Rect(
        left * PT_PER_MM,
        top * PT_PER_MM,
        (left + layout.label_width) * PT_PER_MM,
        (top + layout.label_height) * PT_PER_MM,
    )


def _outline_cells(page: pymupdf.Page, layout: LabelLayout) -> None:
    """Draws the edges of every cell of a page.

    :param page: The page.
    :param layout: Format of the sheet.
    """
    for position in range(layout.per_page):
        page.draw_rect(_cell(layout, position), color=OUTLINE, width=0.5)


def _draw_label(
    page: pymupdf.Page, layout: LabelLayout, cell: pymupdf.Rect, label: Label, sign: int
) -> int:
    """Draws one label: QR code on the left, text on the right, the Tutti sign in the corner.

    The code itself stays without the sign, small codes need every module. Number and title keep
    the full width; only what stands beside the sign is shortened to the room left of it.

    :param page: The page.
    :param layout: Format, decides the font sizes.
    :param cell: Area of the label.
    :param label: Content.
    :param sign: Reference of the sign in the PDF, 0 before the first label.
    :return: Reference of the sign for the next label.
    """
    pad = min(cell.height, cell.width) * 0.08
    qr_edge = min(cell.height - 2 * pad, cell.width * 0.5)
    draw_qr(
        page,
        pymupdf.Rect(
            cell.x0 + pad, cell.y0 + pad, cell.x0 + pad + qr_edge, cell.y0 + pad + qr_edge
        ),
        label.url,
    )
    text = pymupdf.Rect(cell.x0 + 2 * pad + qr_edge, cell.y0 + pad, cell.x1 - pad, cell.y1 - pad)
    # Font sizes follow the height of the label: about 20 mm high labels get small text
    scale = min(1.0, layout.label_height / 37.0)
    sizes = {"number": 13 * scale, "title": 8.5 * scale, "line": 7 * scale, "footer": 5.5 * scale}
    sign_height = SIGN_HEIGHT * PT_PER_MM * max(scale, SIGN_MIN_SCALE)
    # Down to the descenders of the footer, whose baseline is the edge of the text
    bottom = text.y1 + sizes["footer"] * 0.2
    corner = pymupdf.Rect(text.x1 - sign_height * SIGN_RATIO, bottom - sign_height, text.x1, bottom)
    if sign:
        page.insert_image(corner, xref=sign)
    else:
        sign = page.insert_image(corner, stream=sign_png())
    beside = corner.x0 - SIGN_GAP - text.x0
    y = text.y0
    if label.number:
        y += sizes["number"]
        _write(
            page,
            text.x0,
            y,
            fit_text(label.number, "bold", sizes["number"], text.width),
            "bold",
            sizes["number"],
        )
        y += sizes["number"] * 0.3
    footer_height = sizes["footer"] * 1.3 if label.footer else 0
    for line in wrap_text(
        label.title, "bold" if not label.number else "regular", sizes["title"], text.width, 2
    ):
        if y + sizes["title"] * 1.2 > text.y1 - footer_height:
            break
        y += sizes["title"] * 1.2
        _write(page, text.x0, y, line, "bold" if not label.number else "regular", sizes["title"])
    for line in label.lines:
        if y + sizes["line"] * 1.25 > text.y1 - footer_height:
            break
        y += sizes["line"] * 1.25
        _write(
            page,
            text.x0,
            y,
            # The descenders of the line reach about a quarter of its size below the baseline
            fit_text(
                line,
                "regular",
                sizes["line"],
                beside if y + sizes["line"] * 0.25 > corner.y0 else text.width,
            ),
            "regular",
            sizes["line"],
        )
    if label.footer:
        # A long name of the group breaks beside the sign when the lines above leave the room
        step = sizes["footer"] * 1.2
        room = 2 if y + sizes["line"] * 0.25 + sizes["footer"] <= text.y1 - step else 1
        footer = wrap_text(label.footer, "regular", sizes["footer"], beside, room)
        for index, line in enumerate(footer, start=1 - len(footer)):
            _write(page, text.x0, text.y1 + index * step, line, "regular", sizes["footer"], GREY)
    return sign


def _write(
    page: pymupdf.Page,
    x: float,
    baseline: float,
    text: str,
    weight: str,
    size: float,
    color: tuple[float, float, float] = BLACK,
) -> None:
    """Writes one line of text.

    :param page: The page.
    :param x: Left edge in points.
    :param baseline: Baseline in points.
    :param text: The text, already fitted.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param color: RGB from 0 to 1.
    """
    if text:
        page.insert_text(
            (x, baseline), text, fontname=FONT_NAMES[weight], fontsize=size, color=color
        )


def draw_qr(page: pymupdf.Page, box: pymupdf.Rect, url: str) -> None:
    """Draws a QR code as rectangles, with a quiet zone of two modules inside the box.

    Runs of dark modules in a row become one rectangle, which keeps the PDF small.

    :param page: The page.
    :param box: Square area of the code including the quiet zone.
    :param url: Content of the code.
    """
    matrix = qr_matrix(url)
    quiet = 2
    module = box.width / (len(matrix) + 2 * quiet)
    shape = page.new_shape()
    for row_index, row in enumerate(matrix):
        y = box.y0 + (row_index + quiet) * module
        column = 0
        while column < len(row):
            if not row[column]:
                column += 1
                continue
            run = column
            while run < len(row) and row[run]:
                run += 1
            x = box.x0 + (column + quiet) * module
            # A hair wider than the module, so no white seams show between neighbours
            shape.draw_rect(
                pymupdf.Rect(x, y, x + (run - column) * module + 0.05, y + module + 0.05)
            )
            column = run
    shape.finish(color=None, fill=BLACK, width=0)
    shape.commit()
