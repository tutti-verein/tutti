# SPDX-License-Identifier: AGPL-3.0-or-later
"""Print design of a group for PDFs drawn with PyMuPDF: heading font and primary colour.

A group sets a logo, a heading font and a primary colour on its print design page. The table of
contents of a setlist (``modules/noten/setlists/toc.py``) and the sheets of the loans (slip,
receipt, combined slip in ``loans/slip_render.py``) read them through this module, so every
printed sheet of a group looks alike. The logo is read by ``loans.slip.logo_png``.

A font that fontTools or PyMuPDF cannot handle is dropped with a warning; the sheet then uses
Inter like a group without a heading font. Nothing is stored, the font is read on every drawing.
"""

import io
import logging
from functools import lru_cache

import pymupdf
from fontTools.ttLib import TTFont

from tutti.filestore import FileStore
from tutti.models import Group

logger = logging.getLogger(__name__)

BLACK = (0, 0, 0)
# Name of the heading font inside a PDF page
HEADING_FONT = "nw-heading"


def hex_to_rgb(value: str | None) -> tuple[float, float, float]:
    """Converts a colour like ``#1c1917`` for PyMuPDF.

    :param value: Colour as stored in the print design of a group.
    :return: RGB from 0 to 1, black when the value is no colour.
    """
    try:
        return tuple(int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[index,return-value]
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
        logger.warning("Heading font of group %s not readable for a printed sheet", group.id)
        return None
    return buffer.getvalue()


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
