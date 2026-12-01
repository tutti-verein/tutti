# SPDX-License-Identifier: AGPL-3.0-or-later
"""Text of the page header, from the text layer of a PDF or by OCR for scans.

The assignment of parts to instruments (a later step) works on the top of each page, where a part
says "Trompete 2" or "Flügelhorn in B". This module delivers exactly that text. PDFs with a text
layer are read directly. For scans PyMuPDF renders only the top band at 300 dpi and Tesseract
(German) reads that crop; OCRmyPDF would process whole documents and is not needed. A scan that
came in turned is detected by trying the four turns and keeping the one that reads best, and the
header is then read in that orientation.

Tesseract is called as a program, so the Dockerfile installs ``tesseract-ocr-deu``; ``ocr`` can be
swapped in tests. Nothing here talks to the database, ``process`` in the service stores results.
"""

import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf

from tutti.models import PageTextSource

# Share of the page height that counts as header; parts print the instrument in the top band
HEADER_FRACTION = 0.25
HEADER_DPI = 300
# Rotation probes read the whole page at a lower resolution, they only have to compare
PROBE_DPI = 120
ROTATIONS = (0, 90, 180, 270)
MIN_READABLE_WORDS = 1
OCR_LANGUAGE = "deu"
OCR_TIMEOUT_SECONDS = 60
WORD = re.compile(r"[^\W\d_]{3,}")

logger = logging.getLogger(__name__)

OcrFunction = Callable[[bytes], str]


@dataclass(frozen=True)
class PageText:
    """The header text of one page.

    :param page_number: 1-based page number.
    :param text: Text of the header region, lines separated by newlines, empty when unreadable.
    :param source: Text layer, OCR or nothing.
    :param rotation: Degrees the page had to be turned to read it (0 for text layers).
    """

    page_number: int
    text: str
    source: PageTextSource
    rotation: int = 0


class OcrUnavailableError(RuntimeError):
    """Tesseract is not installed, so scans cannot be read."""


def tesseract_available() -> bool:
    """Tells whether the ``tesseract`` program can be found.

    :return: ``True`` when it is on the path.
    """
    return shutil.which("tesseract") is not None


def run_tesseract(png: bytes) -> str:
    """Reads an image with Tesseract in German.

    :param png: Image as PNG.
    :return: Recognized text.
    :raises OcrUnavailableError: When Tesseract is not installed.
    :raises subprocess.SubprocessError: When Tesseract fails or takes too long.
    """
    if not tesseract_available():
        raise OcrUnavailableError("tesseract is not installed")
    result = subprocess.run(  # noqa: S603 - fixed arguments, the image comes through stdin
        ["tesseract", "stdin", "stdout", "-l", OCR_LANGUAGE, "--psm", "6"],
        input=png,
        capture_output=True,
        timeout=OCR_TIMEOUT_SECONDS,
        check=True,
    )
    return result.stdout.decode("utf-8", errors="replace")


def readability(text: str) -> int:
    """Scores how much real text a string holds: the number of words of three letters or more.

    Turned or unreadable pages give OCR noise of single characters; real text gives words.

    :param text: Recognized text.
    :return: Number of words.
    """
    return len(WORD.findall(text))


def clean(text: str) -> str:
    """Trims lines and drops empty ones.

    :param text: Raw text.
    :return: Non-empty lines joined by newlines.
    """
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def header_rect(page: pymupdf.Page) -> pymupdf.Rect:
    """Returns the top band of a page as seen by a reader.

    :param page: The page (its rotation is already applied to ``page.rect``).
    :return: Rectangle of the header.
    """
    rect = page.rect
    return pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * HEADER_FRACTION)


def render_png(page: pymupdf.Page, dpi: int, clip: pymupdf.Rect | None = None) -> bytes:
    """Renders a page or a part of it to PNG, in gray to keep the image small.

    :param page: Page to render.
    :param dpi: Resolution.
    :param clip: Part of the page, the whole page when ``None``.
    :return: PNG bytes.
    """
    pixmap = page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY)
    return pixmap.tobytes("png")


def text_layer_header(page: pymupdf.Page) -> str:
    """Reads the header region from the text layer.

    :param page: The page.
    :return: Text of the header, empty for pages without a text layer.
    """
    return clean(page.get_text("text", clip=header_rect(page)))


def best_rotation(page: pymupdf.Page, ocr: OcrFunction) -> int:
    """Finds the turn that makes the page readable by trying all four.

    :param page: Page that did not read well as it is.
    :param ocr: Function that reads a PNG.
    :return: Degrees to turn the page clockwise: 0, 90, 180 or 270.
    """
    base = page.rotation
    best, best_score = 0, -1
    for turn in ROTATIONS:
        page.set_rotation((base + turn) % 360)
        score = readability(ocr(render_png(page, PROBE_DPI)))
        if score > best_score:
            best, best_score = turn, score
    page.set_rotation(base)
    return best


def read_page(page: pymupdf.Page, page_number: int, ocr: OcrFunction = run_tesseract) -> PageText:
    """Reads the header of one page: text layer first, OCR for scans, turning if needed.

    :param page: The page, its rotation may be changed temporarily.
    :param page_number: 1-based number of the page.
    :param ocr: Function that reads a PNG, Tesseract by default.
    :return: The header text with its source.
    :raises OcrUnavailableError: When the page needs OCR and Tesseract is missing.
    """
    layer = text_layer_header(page)
    if readability(layer) >= MIN_READABLE_WORDS:
        return PageText(page_number, layer, PageTextSource.TEXT)

    text = clean(ocr(render_png(page, HEADER_DPI, header_rect(page))))
    if readability(text) >= MIN_READABLE_WORDS:
        return PageText(page_number, text, PageTextSource.OCR)

    turn = best_rotation(page, ocr)
    if turn == 0:
        return PageText(page_number, text, PageTextSource.NONE)
    base = page.rotation
    page.set_rotation((base + turn) % 360)
    try:
        turned = clean(ocr(render_png(page, HEADER_DPI, header_rect(page))))
    finally:
        page.set_rotation(base)
    source = PageTextSource.OCR if readability(turned) else PageTextSource.NONE
    return PageText(page_number, turned, source, turn)


def read_document(
    path: str,
    ocr: OcrFunction = run_tesseract,
    on_page: Callable[[int, int], None] | None = None,
) -> list[PageText]:
    """Reads the headers of all pages of a PDF.

    A page that cannot be read at all (damaged content, OCR error) counts as "no text" and does not
    stop the others, the review shows it for manual assignment. A missing Tesseract does stop,
    because every scan would fail the same way.

    :param path: Path of the PDF.
    :param ocr: Function that reads a PNG, Tesseract by default.
    :param on_page: Called with the number of pages done and the total after every page.
    :return: One entry per page, in page order.
    :raises OcrUnavailableError: When a page needs OCR and Tesseract is missing.
    """
    results: list[PageText] = []
    with pymupdf.open(path) as document:
        total = document.page_count
        for index, page in enumerate(document):
            try:
                results.append(read_page(page, index + 1, ocr))
            except (OcrUnavailableError, KeyboardInterrupt):
                raise
            except Exception:  # noqa: BLE001 - one damaged page must not lose the whole file
                logger.warning("Page %s could not be read", index + 1, exc_info=True)
                results.append(PageText(index + 1, "", PageTextSource.NONE))
            if on_page:
                on_page(index + 1, total)
    return results
