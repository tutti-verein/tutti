# SPDX-License-Identifier: AGPL-3.0-or-later
"""Table of contents of a setlist or repertoire folder as an A4 PDF (#408).

Musicians put it in front of their folder, and the forScore export of a folder carries it as its
first item. Layout like the printed folders of the groups: the heading "Inhaltsverzeichnis" with
the name of the folder below and the logo of the group at the top right, then the pieces in two
columns, each category (heading of the setlist) as a title above a ruled box with one piece per
line, and at the bottom right "Stand <Monat Jahr>". The headings use the heading font of the
group when it has one, in its primary colour; everything else uses Inter like the loan slip.

Categories flow from the left column to the right one and on to the next page. A category that
does not fit the rest of a column starts in the next one; only one longer than a whole column is
split, going on with "(Fortsetzung)". A title is never left alone at the bottom of a column.
"""

import hashlib
import io
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

import pymupdf
from fontTools.ttLib import TTFont

from tutti.filestore import FileStore
from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, font_buffer, measuring_font
from tutti.loans.slip import logo_png
from tutti.models import Group, Setlist, SetlistEntryKind
from tutti.modules.noten.setlists.service import setlist_rows
from tutti.stats.charts import MONTH_LONG

logger = logging.getLogger(__name__)

TOC_TITLE = "Inhaltsverzeichnis"
# A4 portrait in points
PAGE_WIDTH, PAGE_HEIGHT = 210 * PT_PER_MM, 297 * PT_PER_MM
MARGIN = 15 * PT_PER_MM
COLUMN_GAP = 9 * PT_PER_MM
COLUMN_WIDTH = (PAGE_WIDTH - 2 * MARGIN - COLUMN_GAP) / 2
LOGO_HEIGHT = 16 * PT_PER_MM
LOGO_MAX_WIDTH = 45 * PT_PER_MM
# Room for the footer at the bottom of every page
FOOTER_SPACE = 7 * PT_PER_MM
# One line of the box: tall enough to find a piece quickly in a dim rehearsal room
ROW_HEIGHT = 6.8 * PT_PER_MM
TEXT_PADDING = 2.2 * PT_PER_MM
SECTION_TITLE_HEIGHT = 8.5 * PT_PER_MM
SECTION_GAP = 4 * PT_PER_MM
SIZES = {"title": 22.0, "subtitle": 11.0, "section": 13.0, "row": 10.5, "small": 8.5}
BLACK = (0, 0, 0)
GREY = (0.4, 0.4, 0.4)
RULE = (0.62, 0.62, 0.62)
# Every second line is shaded, so the eye stays on the line across the box
SHADE = (0.95, 0.95, 0.95)
HEADING_FONT = "nw-heading"
CONTINUED = " (Fortsetzung)"
# Raised when the layout changes, so cached folders and exports get the new table
LAYOUT_VERSION = 1


@dataclass(frozen=True)
class TocSection:
    """One category with its pieces.

    :param title: Text of the heading, ``None`` for the pieces before the first heading.
    :param pieces: Titles of the pieces in their order.
    """

    title: str | None
    pieces: tuple[str, ...]


@dataclass(frozen=True)
class TocAssets:
    """Files of the group the table embeds, read only when it is drawn.

    :param logo: Logo of the group as PNG, ``None`` without one.
    :param heading_font: Heading font of the group as TrueType, ``None`` for Inter.
    """

    logo: bytes | None = None
    heading_font: bytes | None = None


@dataclass(frozen=True)
class Toc:
    """Everything the table of contents shows.

    Logo and heading font are loaded by ``load_assets`` when the table is drawn, so a folder
    served from the cache does not read them; ``asset_names`` (their stored names, new with every
    upload) stand for them in the fingerprint.

    :param name: Name of the setlist or folder, below the heading.
    :param sections: Categories in their order, empty ones left out.
    :param as_of: Day the table was made; the footer shows its month.
    :param color: Primary colour of the group as RGB from 0 to 1.
    :param asset_names: Stored names of logo and heading font, ``None`` for none.
    :param load_assets: Reads logo and heading font.
    """

    name: str
    sections: tuple[TocSection, ...]
    as_of: date
    color: tuple[float, float, float] = BLACK
    asset_names: tuple[str | None, str | None] = (None, None)
    load_assets: Callable[[], TocAssets] = field(default=TocAssets, compare=False, repr=False)

    @property
    def title(self) -> str:
        """Names the table, e.g. as an item in forScore or a bookmark.

        :return: ``Inhaltsverzeichnis <name>``.
        """
        return f"{TOC_TITLE} {self.name}".strip()

    @property
    def file_name(self) -> str:
        """Names the PDF of the table, for a download or inside a folder or export.

        :return: ``Inhaltsverzeichnis <name>.pdf`` without characters a file system rejects.
        """
        safe = "".join(c if c.isalnum() or c in " -" else "-" for c in self.title).strip(" -")
        return f"{safe or TOC_TITLE}.pdf"

    def fingerprint(self) -> str:
        """Sums up everything that changes the drawn table, for cache keys.

        :return: Hex digest; the same within a month as long as nothing else changes.
        """
        content = [
            LAYOUT_VERSION,
            self.name,
            [[section.title, list(section.pieces)] for section in self.sections],
            [self.as_of.year, self.as_of.month],
            list(self.color),
            list(self.asset_names),
        ]
        return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()


def toc_sections(setlist: Setlist) -> tuple[TocSection, ...]:
    """Splits the rows of a setlist at its headings.

    :param setlist: Setlist with entries loaded; a played one shows its snapshot.
    :return: The categories with pieces; a heading without pieces is left out.
    """
    sections: list[TocSection] = []
    title: str | None = None
    pieces: list[str] = []
    for row in setlist_rows(setlist):
        if row.kind == SetlistEntryKind.HEADING:
            if pieces:
                sections.append(TocSection(title, tuple(pieces)))
            title, pieces = row.text, []
        else:
            pieces.append(row.title or "")
    if pieces:
        sections.append(TocSection(title, tuple(pieces)))
    return tuple(sections)


def hex_to_rgb(value: str) -> tuple[float, float, float]:
    """Converts a colour like ``#1c1917`` for PyMuPDF.

    :param value: Colour as stored in the print design of a group.
    :return: RGB from 0 to 1, black when the value is no colour.
    """
    try:
        return tuple(int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]
    except (ValueError, IndexError, TypeError):
        return BLACK


def heading_font_ttf(store: FileStore, group: Group) -> bytes | None:
    """Reads the heading font of a group and unpacks it to TrueType or OpenType for PyMuPDF.

    :param store: Storage of the instance.
    :param group: The group.
    :return: The font, ``None`` without one or when it cannot be read; then Inter is used.
    """
    if group.print_heading_font_path is None:
        return None
    # Imported here, groups.routes pulls in the web layer
    from tutti.groups.routes import group_asset_key

    try:
        with store.local_path(group_asset_key(group, group.print_heading_font_path)) as path:
            font = TTFont(path)
            font.flavor = None
            buffer = io.BytesIO()
            font.save(buffer)
    except Exception:  # fontTools raises many kinds of errors for broken files
        logger.warning("Heading font of group %s not readable for a table of contents", group.id)
        return None
    return buffer.getvalue()


def build_toc(store: FileStore, group: Group, setlist: Setlist, as_of: date) -> Toc:
    """Collects the content of the table of contents of a setlist.

    :param store: Storage of the instance, for logo and heading font.
    :param group: Group of the setlist.
    :param setlist: Setlist with entries, score sets and pieces loaded.
    :param as_of: Day the table is made.
    :return: The content; logo and font are read when it is drawn.
    """
    return Toc(
        name=setlist.name,
        sections=toc_sections(setlist),
        as_of=as_of,
        color=hex_to_rgb(group.print_primary_color),
        asset_names=(group.logo_path, group.print_heading_font_path),
        load_assets=lambda: TocAssets(logo_png(store, group), heading_font_ttf(store, group)),
    )


@lru_cache(maxsize=8)
def _heading_measure(buffer: bytes) -> pymupdf.Font | None:
    """Opens the heading font of a group for measuring text widths, cached per font.

    :param buffer: The font file.
    :return: The PyMuPDF font, ``None`` when PyMuPDF rejects a font that fontTools accepted.
    """
    try:
        return pymupdf.Font(fontbuffer=buffer)
    except Exception:  # PyMuPDF raises its own error classes (FzErrorLibrary) besides ValueError
        logger.warning("Heading font could not be opened for a table of contents")
        return None


class _Renderer:
    """Draws the table page by page, column by column."""

    def __init__(self, toc: Toc, assets: TocAssets) -> None:
        """Opens an empty document and starts the first page.

        :param toc: Content of the table.
        :param assets: Logo and heading font of the group.
        """
        self.toc = toc
        self.logo = assets.logo
        self.document = pymupdf.open()
        # Heading font of the group, dropped when PyMuPDF cannot open or embed it
        self.heading = (
            _heading_measure(assets.heading_font) if assets.heading_font is not None else None
        )
        self.heading_font = assets.heading_font if self.heading is not None else None
        self.column = 0
        self.top = 0.0
        self.y = 0.0
        self._new_page()

    def _new_page(self) -> None:
        """Adds a page with the fonts, the head and an empty left column."""
        self.page = self.document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        for weight, name in FONT_NAMES.items():
            self.page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
        if self.heading_font is not None:
            try:
                self.page.insert_font(fontname=HEADING_FONT, fontbuffer=self.heading_font)
            except Exception:  # PyMuPDF raises its own error classes besides ValueError
                # PyMuPDF rejects a few fonts that fontTools accepted; the headings use Inter then
                logger.warning("Heading font could not be embedded in a table of contents")
                self.heading_font = None
                self.heading = None
        self.top = self._draw_head() if self.document.page_count == 1 else MARGIN
        self.column = 0
        self.y = self.top

    @property
    def bottom(self) -> float:
        """Lowest point for a box on the page.

        :return: Position in points.
        """
        return PAGE_HEIGHT - MARGIN - FOOTER_SPACE

    @property
    def left(self) -> float:
        """Left edge of the current column.

        :return: Position in points.
        """
        return MARGIN + self.column * (COLUMN_WIDTH + COLUMN_GAP)

    def _next_column(self) -> None:
        """Moves to the right column, or to the left column of a new page."""
        if self.column == 0:
            self.column = 1
            self.y = self.top
        else:
            self._new_page()

    def _heading_text(self, x: float, y: float, text: str, size: float, width: float) -> float:
        """Writes a heading centred over a width, in the heading font when there is one.

        :param x: Left edge of the area.
        :param y: Baseline.
        :param text: The text.
        :param size: Font size.
        :param width: Width of the area.
        :return: Width of the written text in points.
        """
        if self.heading is not None:
            fitted = text
            if self.heading.text_length(text, fontsize=size) > width:
                while fitted and self.heading.text_length(fitted + "…", fontsize=size) > width:
                    fitted = fitted[:-1]
                fitted = fitted.rstrip() + "…"
            length = self.heading.text_length(fitted, fontsize=size)
            fontname = HEADING_FONT
        else:
            fitted = fit_text(text, "bold", size, width)
            length = measuring_font("bold").text_length(fitted, fontsize=size)
            fontname = FONT_NAMES["bold"]
        self.page.insert_text(
            (x + (width - length) / 2, y),
            fitted,
            fontname=fontname,
            fontsize=size,
            color=self.toc.color,
        )
        return length

    def _draw_head(self) -> float:
        """Draws heading, name and logo on the first page.

        :return: Top of the columns below the head.
        """
        logo_width = 0.0
        if self.logo is not None:
            image = pymupdf.Pixmap(self.logo)
            logo_width = min(LOGO_HEIGHT * image.width / max(image.height, 1), LOGO_MAX_WIDTH)
            box = pymupdf.Rect(
                PAGE_WIDTH - MARGIN - logo_width, MARGIN, PAGE_WIDTH - MARGIN, MARGIN + LOGO_HEIGHT
            )
            self.page.insert_image(box, stream=self.logo, keep_proportion=True)
        # Centred on the page, but never under the logo
        reserve = logo_width + 4 * PT_PER_MM if logo_width else 0.0
        width = PAGE_WIDTH - 2 * MARGIN - 2 * reserve
        baseline = MARGIN + LOGO_HEIGHT / 2 + SIZES["title"] / 3
        self._heading_text(MARGIN + reserve, baseline, TOC_TITLE, SIZES["title"], width)
        baseline += SIZES["subtitle"] * 1.9
        name = fit_text(self.toc.name, "regular", SIZES["subtitle"], width)
        length = measuring_font("regular").text_length(name, fontsize=SIZES["subtitle"])
        self.page.insert_text(
            (MARGIN + reserve + (width - length) / 2, baseline),
            name,
            fontname=FONT_NAMES["regular"],
            fontsize=SIZES["subtitle"],
            color=GREY,
        )
        return max(baseline, MARGIN + LOGO_HEIGHT) + 6 * PT_PER_MM

    def _draw_section_title(self, title: str) -> None:
        """Draws the title of a category, underlined, centred over the column.

        :param title: Text of the title.
        """
        baseline = self.y + SECTION_TITLE_HEIGHT - 2.6 * PT_PER_MM
        length = self._heading_text(self.left, baseline, title, SIZES["section"], COLUMN_WIDTH)
        start = self.left + (COLUMN_WIDTH - length) / 2
        self.page.draw_line(
            (start, baseline + 2), (start + length, baseline + 2), color=self.toc.color, width=0.8
        )
        self.y += SECTION_TITLE_HEIGHT

    def _draw_rows(self, pieces: list[str], first_index: int) -> None:
        """Draws one box of lines in the current column.

        :param pieces: Titles that fit the rest of the column.
        :param first_index: Index of the first one in its category, keeps the shading in step.
        """
        left, right = self.left, self.left + COLUMN_WIDTH
        for offset, title in enumerate(pieces):
            rect = pymupdf.Rect(left, self.y, right, self.y + ROW_HEIGHT)
            shaded = (first_index + offset) % 2 == 1
            self.page.draw_rect(rect, color=RULE, fill=SHADE if shaded else None, width=0.6)
            self.page.insert_text(
                (left + TEXT_PADDING, self.y + ROW_HEIGHT / 2 + SIZES["row"] / 3),
                fit_text(title, "regular", SIZES["row"], COLUMN_WIDTH - 2 * TEXT_PADDING),
                fontname=FONT_NAMES["regular"],
                fontsize=SIZES["row"],
                color=BLACK,
            )
            self.y += ROW_HEIGHT

    def draw_section(self, section: TocSection) -> None:
        """Draws one category, going on in the next column when it does not fit.

        :param section: The category.
        """
        pieces = list(section.pieces)
        index = 0
        title = section.title
        # A category that fits a whole column is not split: it starts in the next one instead
        height = (SECTION_TITLE_HEIGHT if title else 0.0) + len(pieces) * ROW_HEIGHT
        if self.y > self.top and self.y + height > self.bottom and self.top + height <= self.bottom:
            self._next_column()
        while index < len(pieces):
            title_height = SECTION_TITLE_HEIGHT if title else 0.0
            # A title needs at least one line below it in the same column
            if self.y > self.top and self.y + title_height + ROW_HEIGHT > self.bottom:
                self._next_column()
            if title:
                self._draw_section_title(title)
            room = max(1, int((self.bottom - self.y) // ROW_HEIGHT))
            chunk = pieces[index : index + room]
            self._draw_rows(chunk, index)
            index += len(chunk)
            if index < len(pieces):
                self._next_column()
                title = f"{section.title}{CONTINUED}" if section.title else None
        self.y += SECTION_GAP

    def finish(self) -> bytes:
        """Writes the footers and returns the PDF.

        :return: The PDF file.
        """
        stand = f"Stand {MONTH_LONG[self.toc.as_of.month - 1]} {self.toc.as_of.year}"
        count = self.document.page_count
        regular = measuring_font("regular")
        for number, page in enumerate(self.document, start=1):
            footer = stand if count == 1 else f"Seite {number} von {count} · {stand}"
            length = regular.text_length(footer, fontsize=SIZES["small"])
            page.insert_text(
                (PAGE_WIDTH - MARGIN - length, PAGE_HEIGHT - MARGIN),
                footer,
                fontname=FONT_NAMES["regular"],
                fontsize=SIZES["small"],
                color=GREY,
            )
        # Only the glyphs in use go into the file, a whole Inter weight is about 90 KB
        self.document.subset_fonts()
        data = self.document.tobytes(garbage=3, deflate=True)
        self.document.close()
        return data


def render_toc(toc: Toc) -> bytes:
    """Draws a table of contents into a PDF.

    :param toc: Content of the table.
    :return: The PDF file, one page or more; an empty setlist gives a page with the head only.
    """
    renderer = _Renderer(toc, toc.load_assets())
    for section in toc.sections:
        renderer.draw_section(section)
    return renderer.finish()
