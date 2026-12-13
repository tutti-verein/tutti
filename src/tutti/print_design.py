# SPDX-License-Identifier: AGPL-3.0-or-later
"""Print design of a group for PDFs drawn with PyMuPDF: logo, heading font, primary colour, head.

A group sets a logo, a heading font and a primary colour on its print design page. Every PDF a
group prints reads them through this module, so every printed sheet of a group looks alike: the
table of contents of a setlist (``modules/noten/setlists/toc.py``), the sheets of the loans (slip,
receipt, combined slip in ``loans/slip_render.py``) and the shift plan of a project
(``modules/organisation/shift_pdf.py``, #606). Later sheets (info sheets #607, cake labels #608,
protocols #599) build on the same parts; A5 notes two on an A4 sheet are laid out by
``print_sheets``:

- ``load_print_design`` reads everything a sheet needs once per drawing (``PrintDesign``).
- ``SheetFonts`` embeds Inter and the heading font in each page and writes lines in the heading
  font, falling back to bold Inter.
- ``draw_letterhead`` draws the head like a letterhead into any box of a page: logo at the top
  right, the group name and the title in the heading font, the title in the primary colour with a
  line below. ``HeadLayout`` sets its sizes; ``HeadLayout.scaled`` shrinks or grows it for a
  smaller head (a crowded shift plan) or another paper (an A5 half of an A4 sheet, A3).

The logo is never drawn from an SVG as uploaded (decision of 08.12.2026, #606): an SVG is uploaded
unchecked and MuPDF would resolve its file and URL references. Since #681 an SVG logo gets a
print PNG next to it in the file store (``<logo name>.print.png``, see ``print_logo_name``): the
upload creates it, an older SVG logo gets it on the first drawing (``ensure_print_logo``), and
replacing or removing the logo deletes it. A failed conversion leaves ``<logo name>.print.failed``
so it is not retried; the marker holds ``PRINT_CHECK_VERSION``, and one from an older check is
ignored so a logo the check now accepts gets its PNG (#832). Embedded raster images (``data:``)
of an SVG logo are left out of the print PNG. It is
made by ``tutti.svg_logo``, which cleans the SVG (no entities, scripts or external references)
before MuPDF draws it. PNG, JPEG and WebP are
read with Pillow, limited to their parsers and a pixel count, and converted to a small PNG. When an
SVG cannot be converted, sheets go without logo and the settings page says so. A font that
fontTools or PyMuPDF cannot handle is dropped with a warning; the sheet then uses Inter like a
group without a heading font. The heading font is read on every drawing.
"""

import io
import logging
from dataclasses import dataclass, replace
from functools import lru_cache

import pymupdf
from fontTools.ttLib import TTFont
from PIL import Image, UnidentifiedImageError

from tutti.filestore import FileStore
from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, font_buffer, measuring_font
from tutti.models import Group
from tutti.svg_logo import UnprintableSvg, rasterize_svg

logger = logging.getLogger(__name__)

RGB = tuple[float, float, float]
BLACK: RGB = (0, 0, 0)
# Name of the heading font inside a PDF page
HEADING_FONT = "nw-heading"
# Logos are drawn at most this many pixels on the long edge, enough for 25 mm at 300 dpi
LOGO_EDGE = 600
# Content of the ``.print.failed`` marker: the version of the SVG check that refused the logo.
# Raise it whenever the check changes so that logos it refused before may now pass (a marker with
# another content is ignored and the conversion tried again). 2: DOCTYPE lines allowed (#832).
PRINT_CHECK_VERSION = b"2"
# Formats of a logo that end up on a printed sheet directly; an SVG goes through its print PNG
LOGO_FORMATS = ("png", "jpg", "webp")
# Pillow parsers allowed to read a logo, matching the formats above
LOGO_PARSERS = ("PNG", "JPEG", "WEBP")
# Most pixels of a logo before it is left out, an upload of 2 MB can still unpack to far more
LOGO_MAX_PIXELS = 25_000_000


def hex_to_rgb(value: str | None) -> RGB:
    """Converts a colour like ``#1c1917`` for PyMuPDF.

    :param value: Colour as stored in the print design of a group.
    :return: RGB from 0 to 1, black when the value is no colour.
    """
    try:
        return tuple(int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[index,return-value]
    except (ValueError, IndexError, TypeError):
        return BLACK


def picture_png(store: FileStore, key: str, edge: int = LOGO_EDGE) -> bytes | None:
    """Reads a picture of the file store and converts it to a small PNG for a printed sheet.

    Only the parsers of PNG, JPEG and WebP read the file, and its size is checked before the
    pixels are decoded; logos and the pictures of info sheets (#607) go through here.

    :param store: Storage of the instance.
    :param key: Key of the file.
    :param edge: Most pixels on the long edge.
    :return: The PNG, ``None`` when the file cannot be read or has too many pixels; a sheet
        without picture is still a valid sheet.
    """
    try:
        with store.local_path(key) as path, Image.open(path, formats=LOGO_PARSERS) as opened:
            if opened.width * opened.height > LOGO_MAX_PIXELS:
                logger.warning("Picture %s too large for a printed sheet", key)
                return None
            opened.thumbnail((edge, edge))
            image = opened.convert("RGBA")
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        logger.warning("Picture %s not readable for a printed sheet", key)
        return None
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def print_logo_name(logo_name: str) -> str:
    """Names the print PNG of an SVG logo.

    :param logo_name: Stored file name of the logo, e.g. ``logo-<uuid>.svg``.
    :return: File name ``logo-<uuid>.print.png`` in the group directory.
    """
    return f"{logo_name.rsplit('.', 1)[0]}.print.png"


def print_failed_name(logo_name: str) -> str:
    """Names the marker that remembers a failed conversion of an SVG logo.

    :param logo_name: Stored file name of the logo, e.g. ``logo-<uuid>.svg``.
    :return: File name ``logo-<uuid>.print.failed`` in the group directory.
    """
    return f"{logo_name.rsplit('.', 1)[0]}.print.failed"


def print_conversion_failed(store: FileStore, group: Group) -> bool:
    """Tells whether the SVG logo of a group was refused by the current SVG check.

    A marker written by an older check (other content, e.g. the empty ones from before #832)
    does not count, so ``ensure_print_logo`` tries again.

    :param store: Storage of the instance.
    :param group: The group; it must have a logo.
    :return: ``True`` when a marker of the current ``PRINT_CHECK_VERSION`` exists.
    """
    assert group.logo_path is not None
    key = f"{group.id}/{print_failed_name(group.logo_path)}"
    # The size check is cheap and keeps the common case (no marker) free of a download from S3;
    # the content is read only for an existing marker, which is rare.
    if store.size(key) is None:
        return False
    try:
        with store.local_path(key) as path:
            return path.read_bytes() == PRINT_CHECK_VERSION
    except OSError:
        # Unreadable or vanished marker: treat it like an obsolete one and try again
        return False


def is_svg_logo(group: Group) -> bool:
    """Tells whether the logo of a group is an SVG.

    :param group: The group.
    :return: ``True`` when it has an SVG logo.
    """
    return group.logo_path is not None and group.logo_path.endswith(".svg")


def ensure_print_logo(store: FileStore, group: Group) -> bool:
    """Makes sure an SVG logo has its print PNG, creating it when it is missing.

    Called on upload and, for logos uploaded before #681, on the first drawing. A conversion that
    fails for the SVG itself (unsafe, broken, too large) leaves a marker file
    (``print_failed_name``, content ``PRINT_CHECK_VERSION``) so neither a drawing nor the settings
    page tries again; only a new upload (which deletes the marker) or a marker of an older check
    does. A failing store is no verdict on the SVG: it is
    logged, leaves no marker and is retried next time. The PNG is a few KB; its storage is booked
    by ``refresh_storage`` on upload and by the nightly reconcile for older logos, the drawing
    path has no database session.

    :param store: Storage of the instance.
    :param group: The group.
    :return: ``True`` when the print PNG exists afterwards; ``False`` for a logo that is no SVG, an
        SVG that cannot be converted or a store that cannot be reached.
    """
    if group.logo_path is None or not is_svg_logo(group):
        return False
    # Imported here, groups.routes pulls in the web layer
    from tutti.groups.design import MAX_LOGO_BYTES
    from tutti.groups.routes import group_asset_key

    target = group_asset_key(group, print_logo_name(group.logo_path))
    marker = group_asset_key(group, print_failed_name(group.logo_path))
    try:
        if store.size(target) is not None:
            return True
        if print_conversion_failed(store, group):
            return False
        try:
            with (
                store.local_path(group_asset_key(group, group.logo_path)) as path,
                path.open("rb") as handle,
            ):
                content = handle.read(MAX_LOGO_BYTES + 1)
            if len(content) > MAX_LOGO_BYTES:
                raise UnprintableSvg("SVG too large")
            store.write_bytes(target, rasterize_svg(content, LOGO_EDGE))
            try:
                # A marker of an older check is obsolete now
                store.delete(marker)
            # The PNG exists and is checked first, so a stale marker left behind is harmless
            except Exception:
                logger.warning("Old print marker of group %s not deleted", group.id, exc_info=True)
        except UnprintableSvg as error:
            logger.warning("SVG logo of group %s cannot be printed: %s", group.id, error)
            store.write_bytes(marker, PRINT_CHECK_VERSION)
            return False
    except Exception:  # store errors (OSError, botocore ClientError) must not break a PDF
        logger.warning("SVG logo of group %s not converted, store failed", group.id, exc_info=True)
        return False
    return True


def logo_png(store: FileStore, group: Group) -> bytes | None:
    """Reads the logo of a group and converts it to a small PNG for a printed sheet.

    An SVG logo is read from its print PNG, made on first need (``ensure_print_logo``).

    :param store: Storage of the instance.
    :param group: The group.
    :return: The PNG, ``None`` without logo or when the file cannot be read, has too many pixels
        or is an SVG that cannot be converted; a sheet without logo is still a valid sheet.
    """
    if group.logo_path is None:
        return None
    # Imported here, groups.routes pulls in the web layer
    from tutti.groups.routes import group_asset_key

    if is_svg_logo(group):
        if not ensure_print_logo(store, group):
            return None
        return picture_png(store, group_asset_key(group, print_logo_name(group.logo_path)))
    if group.logo_path.rsplit(".", 1)[-1] not in LOGO_FORMATS:
        return None
    return picture_png(store, group_asset_key(group, group.logo_path))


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
        logger.warning("Heading font of group %s not readable for a printed sheet", group.id)
        return None
    return buffer.getvalue()


@dataclass(frozen=True)
class PrintDesign:
    """What a printed sheet takes from the print design of its group.

    The default is a sheet without design: no logo, black, Inter.

    :param logo: Logo as PNG from ``logo_png``, ``None`` without one or when it cannot be printed.
    :param color: Primary colour (``Group.print_primary_color``) for title, line and accents.
    :param heading_font: Heading font as TrueType from ``heading_font_ttf``, ``None`` for Inter.
    """

    logo: bytes | None = None
    color: RGB = BLACK
    heading_font: bytes | None = None


def load_print_design(store: FileStore, group: Group) -> PrintDesign:
    """Reads logo, primary colour and heading font of a group for one drawing.

    :param store: Storage of the instance.
    :param group: The group.
    :return: The design; parts that cannot be read are left out.
    """
    return PrintDesign(
        logo=logo_png(store, group),
        color=hex_to_rgb(group.print_primary_color),
        heading_font=heading_font_ttf(store, group),
    )


@lru_cache(maxsize=8)
def heading_measure(buffer: bytes) -> pymupdf.Font | None:
    """Opens a heading font for measuring text widths, cached per font.

    :param buffer: The font file.
    :return: The PyMuPDF font, ``None`` when PyMuPDF rejects a font that fontTools accepted.
    """
    try:
        return pymupdf.Font(fontbuffer=buffer)
    except Exception:  # PyMuPDF raises its own error classes (FzErrorLibrary) besides ValueError
        logger.warning("Heading font could not be opened for a printed sheet")
        return None


def fit_heading(measure: pymupdf.Font, text: str, size: float, width: float) -> str:
    """Shortens a text in the heading font with "…" until it fits a width.

    :param measure: The heading font from ``heading_measure``.
    :param text: The text.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The text, shortened when it is too wide.
    """
    if measure.text_length(text, fontsize=size) <= width:
        return text
    fitted = text
    while fitted and measure.text_length(fitted + "…", fontsize=size) > width:
        fitted = fitted[:-1]
    return fitted.rstrip() + "…"


def embed_heading_font(page: pymupdf.Page, buffer: bytes) -> bool:
    """Embeds the heading font in a page under ``HEADING_FONT``.

    :param page: The page.
    :param buffer: The font file.
    :return: ``False`` when PyMuPDF rejects the font; the caller falls back to Inter.
    """
    try:
        page.insert_font(fontname=HEADING_FONT, fontbuffer=buffer)
    except Exception:  # PyMuPDF raises its own error classes besides ValueError
        logger.warning("Heading font could not be embedded in a printed sheet")
        return False
    return True


class SheetFonts:
    """The fonts of one printed document: Inter and, when usable, the heading font of the group.

    Make one per document and call ``add_to`` on every new page. When PyMuPDF rejects the heading
    font on a page, it is dropped for the rest of the document and every later line in the
    heading font is bold Inter.
    """

    def __init__(self, heading_font: bytes | None) -> None:
        """Opens the heading font for measuring.

        :param heading_font: The font from ``PrintDesign.heading_font``, ``None`` for Inter.
        """
        self.measure = heading_measure(heading_font) if heading_font is not None else None
        self.buffer = heading_font if self.measure is not None else None

    @property
    def has_heading_font(self) -> bool:
        """Tells whether lines in the heading font use the font of the group.

        :return: ``False`` when they fall back to bold Inter.
        """
        return self.buffer is not None

    def add_to(self, page: pymupdf.Page) -> None:
        """Embeds Inter (``FONT_NAMES``) and the heading font (``HEADING_FONT``) in a page.

        :param page: A new page.
        """
        for weight, name in FONT_NAMES.items():
            page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
        # PyMuPDF rejects a few fonts that fontTools accepted; the head uses Inter then
        if self.buffer is not None and not embed_heading_font(page, self.buffer):
            self.buffer = None
            self.measure = None

    def heading_width(self, text: str, size: float) -> float:
        """Measures a text in the heading font, or in bold Inter without one.

        :param text: The text.
        :param size: Font size in points.
        :return: Width in points.
        """
        if self.measure is not None:
            return self.measure.text_length(text, fontsize=size)
        return measuring_font("bold").text_length(text, fontsize=size)

    def display(
        self,
        page: pymupdf.Page,
        point: tuple[float, float],
        text: str,
        size: float,
        width: float,
        color: RGB = BLACK,
        underline: bool = False,
    ) -> float:
        """Writes a line in the heading font of the group, bold Inter without one.

        :param page: The page, prepared with ``add_to``.
        :param point: Left edge and baseline in points.
        :param text: The text, shortened with "…" to the width.
        :param size: Font size in points.
        :param width: Available width in points.
        :param color: RGB from 0 to 1.
        :param underline: Whether a thin line in the same colour runs under the text.
        :return: Width of the written text in points.
        """
        x, y = point
        if self.measure is not None:
            fitted = fit_heading(self.measure, text, size, width)
            length = self.measure.text_length(fitted, fontsize=size)
            fontname = HEADING_FONT
        else:
            fitted = fit_text(text, "bold", size, width)
            length = measuring_font("bold").text_length(fitted, fontsize=size)
            fontname = FONT_NAMES["bold"]
        if fitted:
            page.insert_text((x, y), fitted, fontname=fontname, fontsize=size, color=color)
        if underline:
            line_y = y + size * 0.3
            page.draw_line((x, line_y), (x + length, line_y), color=color, width=1.0)
        return length


@dataclass(frozen=True)
class HeadLayout:
    """Sizes of the letterhead, in points; the default is the head of the A4 loan slip.

    :param group_size: Font size of the group name.
    :param title_size: Font size of the title.
    :param title_gap: Room between the baseline of the name and the top of the title.
    :param logo_height: Height of the logo.
    :param logo_max_width: Widest logo; a wider one is scaled down.
    :param logo_gap: Room between the text and the logo.
    :param after: Room below the line under the title, up to the content.
    """

    group_size: float = 13.0
    title_size: float = 20.0
    title_gap: float = 6 * PT_PER_MM
    logo_height: float = 16 * PT_PER_MM
    logo_max_width: float = 45 * PT_PER_MM
    logo_gap: float = 6 * PT_PER_MM
    after: float = 9.5 * PT_PER_MM

    def scaled(self, factor: float) -> "HeadLayout":
        """Shrinks or grows every size by a factor, e.g. 0.7 for an A5 half, 1.4 for A3.

        :param factor: The factor.
        :return: The new layout.
        """
        return replace(
            self,
            group_size=self.group_size * factor,
            title_size=self.title_size * factor,
            title_gap=self.title_gap * factor,
            logo_height=self.logo_height * factor,
            logo_max_width=self.logo_max_width * factor,
            logo_gap=self.logo_gap * factor,
            after=self.after * factor,
        )

    def height(self, with_logo: bool) -> float:
        """Tells how far the head reaches down from the top of its box, the room after included.

        :param with_logo: Whether a logo is drawn.
        :return: Height in points.
        """
        text = self.group_size + self.title_gap + self.title_size
        return max(text, self.logo_height if with_logo else 0) + self.after


def draw_letterhead(
    page: pymupdf.Page,
    fonts: SheetFonts,
    box: pymupdf.Rect,
    *,
    group_name: str,
    title: str,
    design: PrintDesign,
    layout: HeadLayout | None = None,
) -> float:
    """Draws the head of a printed sheet like the letterhead of a group, into a box of a page.

    The logo stands at the top right of the box, at most ``layout.logo_height`` high and
    ``layout.logo_max_width`` wide. Left of it, from the top of the box: the group name in the
    heading font in black, below it the title in the heading font in the primary colour with a
    thin line under it. Both texts stop short of the logo and are shortened with "…" rather than
    run into it. Without a design the head is bold Inter in black.

    The box can be any part of a page: the whole width inside the margins of an A4 or A3 sheet,
    the upper or lower half of an A4 sheet for two A5 notes, one cell of a grid of cards. Only its
    left, right and top edges are used; the head needs ``layout.height(...)`` points of it.

    :param page: The page, prepared with ``fonts.add_to``.
    :param fonts: Fonts of the document.
    :param box: Where the head may go, in points.
    :param group_name: Name of the group, first line.
    :param title: Title of the sheet, second line.
    :param design: Logo and primary colour of the group.
    :param layout: Sizes, ``HeadLayout()`` (the A4 loan slip) without one.
    :return: The top of the content below the head (after ``layout.after``).
    """
    layout = layout or HeadLayout()
    reserve = 0.0
    if design.logo is not None:
        image = pymupdf.Pixmap(design.logo)
        width = min(layout.logo_height * image.width / max(image.height, 1), layout.logo_max_width)
        logo_box = pymupdf.Rect(box.x1 - width, box.y0, box.x1, box.y0 + layout.logo_height)
        page.insert_image(logo_box, stream=design.logo, keep_proportion=True)
        reserve = width + layout.logo_gap
    text_width = box.width - reserve
    y = box.y0 + layout.group_size
    fonts.display(page, (box.x0, y), group_name, layout.group_size, text_width, BLACK)
    y += layout.title_gap + layout.title_size
    fonts.display(
        page, (box.x0, y), title, layout.title_size, text_width, design.color, underline=True
    )
    y = max(y, box.y0 + (layout.logo_height if design.logo is not None else 0))
    return y + layout.after
