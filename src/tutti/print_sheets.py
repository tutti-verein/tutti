# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small printed sheets in A5: two on an A4 sheet, double-sided, with cut marks; and print icons.

Info sheets for helpers (#607) and the labels of a cake buffet (#608) are A5 notes a club cuts
from A4. A module draws each note as A5 portrait pages (front, and a back when it has one) into a
PyMuPDF document of its own, groups them into ``Leaf`` objects and lets ``impose`` lay them out:

- ``SheetFormat.A5_TWO_UP`` (the default): two A5 notes side by side on A4 landscape. Printed on
  both sides, the back of the left note must land behind the left note once the sheet is turned
  over its short edge; turning mirrors left and right, so the backs are placed swapped (the back
  of the right note on the left half). Without that every helper would hold the back of their
  neighbour. Short cut marks at the middle of the top and bottom edge show where to cut, on both
  sides of the sheet. Single-sided, front and back of a note stand next to each other.
- ``SheetFormat.A4``: one note per A4 portrait page, enlarged; double-sided the back follows its
  front, a missing back is an empty page so the next front starts on a new sheet.

``PRINTER_HINT`` is the sentence the print pages show for the printer settings.

``draw_icon`` draws a symbol of Bootstrap Icons (MIT, vendored under ``static/vendor``) as text
in an embedded subset of its font, so sheets show a pin for "Wo?", a clock for "Wann?" and so on
in any colour without images. ``add_icon_font`` embeds the subset in a page.
"""

import io
import logging
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path

import pymupdf
from fontTools import subset
from fontTools.ttLib import TTFont

from tutti.i18n import _l
from tutti.labels.render import PT_PER_MM

# Paper sizes in points
A5_SIZE = (148 * PT_PER_MM, 210 * PT_PER_MM)
A4_PORTRAIT = (210 * PT_PER_MM, 297 * PT_PER_MM)
A4_LANDSCAPE = (297 * PT_PER_MM, 210 * PT_PER_MM)
# Length of a cut mark from the paper edge inwards; printers leave about 4 mm unprinted, so the
# mark reaches past it
CUT_MARK = 7 * PT_PER_MM
CUT_COLOR = (0.45, 0.45, 0.45)
# Most notes in one PDF; a festival has a few hundred helpers
MAX_LEAVES = 1000
# Hint for the printer, shown next to the format choice of every print page using ``impose``
PRINTER_HINT = _l(
    "Beidseitig drucken mit „Wenden an der kurzen Kante“, Querformat, Größe 100 % "
    "(„Tatsächliche Größe“). Danach in der Mitte an den Schnittmarken schneiden."
)

ICON_FONT_FILE = (
    Path(__file__).resolve().parent
    / "static"
    / "vendor"
    / "bootstrap-icons"
    / "fonts"
    / "bootstrap-icons.woff2"
)
# Name of the icon font inside a PDF page
ICON_FONT = "nw-icons"
# Symbols of Bootstrap Icons the sheets use, by name, with their code point
ICONS = {
    "where": "",  # geo-alt-fill
    "when": "",  # clock-fill
    "what": "",  # clipboard-check-fill
    "team": "",  # people-fill
    "phone": "",  # telephone-fill
    "day": "",  # calendar-event-fill
    "bring": "",  # basket2-fill
    "lead": "",  # person-badge-fill
    "duty": "",  # star-fill
    "info": "",  # info-circle-fill
    "work": "",  # tools
}


class SheetFormat(StrEnum):
    """How A5 notes are laid out on paper."""

    A5_TWO_UP = "a5"
    A4 = "a4"


FORMAT_LABELS = {
    SheetFormat.A5_TWO_UP: _l("A5, zwei auf A4 quer"),
    SheetFormat.A4: _l("A4 einzeln"),
}


def format_of(value: str | None) -> SheetFormat:
    """Reads a format of a query or form, A5 two-up for anything unknown.

    :param value: ``a5`` or ``a4``.
    :return: The format.
    """
    try:
        return SheetFormat(value or SheetFormat.A5_TWO_UP.value)
    except ValueError:
        return SheetFormat.A5_TWO_UP


@dataclass(frozen=True)
class Leaf:
    """One A5 note: page numbers of its front and back in the document the module drew.

    :param front: Page of the front.
    :param back: Page of the back, ``None`` for a note printed on one side only.
    """

    front: int
    back: int | None = None


def _halves(size: tuple[float, float]) -> tuple[pymupdf.Rect, pymupdf.Rect]:
    """Splits an A4 landscape page into its left and right A5 half.

    :param size: Width and height of the page.
    :return: Left and right rectangle.
    """
    width, height = size
    middle = width / 2
    return pymupdf.Rect(0, 0, middle, height), pymupdf.Rect(middle, 0, width, height)


def _cut_marks(page: pymupdf.Page) -> None:
    """Draws the cut marks at the middle of the top and bottom edge of an A4 landscape page.

    :param page: The page.
    """
    middle = page.rect.width / 2
    height = page.rect.height
    page.draw_line((middle, 0), (middle, CUT_MARK), color=CUT_COLOR, width=0.6)
    page.draw_line((middle, height - CUT_MARK), (middle, height), color=CUT_COLOR, width=0.6)


def _place(page: pymupdf.Page, box: pymupdf.Rect, source: pymupdf.Document, number: int) -> None:
    """Places a page of the source into a box, scaled to fit.

    :param page: The target page.
    :param box: Where it goes.
    :param source: The document of the notes.
    :param number: Page number in the source.
    """
    page.show_pdf_page(box, source, number, keep_proportion=True)


def _two_up(
    target: pymupdf.Document, source: pymupdf.Document, leaves: list[Leaf], duplex: bool
) -> None:
    """Lays out notes two per A4 landscape sheet.

    :param target: The document to print.
    :param source: The document of the notes.
    :param leaves: The notes in order.
    :param duplex: Whether the sheet is printed on both sides (backs swapped left and right).
    """
    left, right = _halves(A4_LANDSCAPE)
    if duplex:
        for start in range(0, len(leaves), 2):
            first = leaves[start]
            second = leaves[start + 1] if start + 1 < len(leaves) else None
            front = target.new_page(width=A4_LANDSCAPE[0], height=A4_LANDSCAPE[1])
            _place(front, left, source, first.front)
            if second is not None:
                _place(front, right, source, second.front)
            _cut_marks(front)
            back = target.new_page(width=A4_LANDSCAPE[0], height=A4_LANDSCAPE[1])
            # Turned over the short edge, the right half lies behind the left one
            if first.back is not None:
                _place(back, right, source, first.back)
            if second is not None and second.back is not None:
                _place(back, left, source, second.back)
            _cut_marks(back)
        return
    pages = [number for leaf in leaves for number in (leaf.front, leaf.back) if number is not None]
    for start in range(0, len(pages), 2):
        sheet = target.new_page(width=A4_LANDSCAPE[0], height=A4_LANDSCAPE[1])
        _place(sheet, left, source, pages[start])
        if start + 1 < len(pages):
            _place(sheet, right, source, pages[start + 1])
        _cut_marks(sheet)


def _single(
    target: pymupdf.Document, source: pymupdf.Document, leaves: list[Leaf], duplex: bool
) -> None:
    """Lays out one note per A4 portrait page, enlarged.

    :param target: The document to print.
    :param source: The document of the notes.
    :param leaves: The notes in order.
    :param duplex: Whether every front gets its back (or an empty page) behind it.
    """
    box = pymupdf.Rect(0, 0, *A4_PORTRAIT)
    for leaf in leaves:
        page = target.new_page(width=A4_PORTRAIT[0], height=A4_PORTRAIT[1])
        _place(page, box, source, leaf.front)
        if leaf.back is not None:
            back = target.new_page(width=A4_PORTRAIT[0], height=A4_PORTRAIT[1])
            _place(back, box, source, leaf.back)
        elif duplex:
            target.new_page(width=A4_PORTRAIT[0], height=A4_PORTRAIT[1])


def impose(
    source: pymupdf.Document, leaves: list[Leaf], sheet_format: SheetFormat, duplex: bool
) -> bytes:
    """Lays out A5 notes on paper to print, with backs in the right place and cut marks.

    :param source: A5 portrait pages of the notes, drawn by the module.
    :param leaves: The notes in printing order, at most ``MAX_LEAVES``.
    :param sheet_format: Two on A4 landscape (default) or one per A4 page.
    :param duplex: Whether the paper is printed on both sides.
    :return: The PDF; one empty A4 page without notes.
    """
    target = pymupdf.open()
    leaves = leaves[:MAX_LEAVES]
    if sheet_format == SheetFormat.A4:
        _single(target, source, leaves, duplex)
    else:
        _two_up(target, source, leaves, duplex)
    if target.page_count == 0:
        target.new_page(width=A4_PORTRAIT[0], height=A4_PORTRAIT[1])
    data = target.tobytes(garbage=3, deflate=True)
    target.close()
    return data


@cache
def icon_font_buffer() -> bytes:
    """Cuts the symbols of ``ICONS`` out of the vendored Bootstrap Icons font.

    :return: A small TrueType font with only those glyphs.
    """
    # The vendored font has a few stray bytes in its glyph names; fontTools warns and reads on
    logging.getLogger("fontTools.ttLib.tables._p_o_s_t").setLevel(logging.ERROR)
    font = TTFont(str(ICON_FONT_FILE))
    options = subset.Options()
    options.notdef_outline = True
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=[ord(each) for each in ICONS.values()])
    subsetter.subset(font)
    font.flavor = None
    buffer = io.BytesIO()
    font.save(buffer)
    return buffer.getvalue()


def add_icon_font(page: pymupdf.Page) -> None:
    """Embeds the icon font in a page under ``ICON_FONT``.

    :param page: A new page.
    """
    page.insert_font(fontname=ICON_FONT, fontbuffer=icon_font_buffer())


def draw_icon(
    page: pymupdf.Page,
    point: tuple[float, float],
    name: str,
    size: float,
    color: tuple[float, float, float],
) -> None:
    """Draws a symbol of ``ICONS`` with its left edge and baseline at a point.

    :param page: The page, prepared with ``add_icon_font``.
    :param point: Left edge and baseline in points.
    :param name: Key of ``ICONS``.
    :param size: Size in points, about the height of a capital letter times 1.4.
    :param color: RGB from 0 to 1.
    """
    page.insert_text(point, ICONS[name], fontname=ICON_FONT, fontsize=size, color=color)
