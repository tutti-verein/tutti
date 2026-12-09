# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the feedback of a project as a PDF in A4 portrait with PyMuPDF (#620).

The list to take into the meeting after an event: the project, the group, the day it was drawn
("Stand") and the number of entries at the top, then one block per entry as the evaluation shows
it (``feedback.export_rows``): a line with moment, author, phase, category, importance and status,
the text with the texts merged into it, and in grey the linked work package, task or shift and the
change of the template made from it. Long texts wrap, blocks continue on further pages, every page
carries its number. Fonts and shortening come from ``labels.render`` (Inter) like the schedule.
"""

from dataclasses import dataclass
from datetime import date

import pymupdf

from tutti.i18n import _, format_day, ngettext
from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, font_buffer, measuring_font
from tutti.modules.organisation.feedback import ExportRow

WIDTH = 210 * PT_PER_MM
HEIGHT = 297 * PT_PER_MM
MARGIN = 15 * PT_PER_MM
# Room at the top for title and facts, at the bottom for the page number
HEADER = 20 * PT_PER_MM
FOOTER = 12 * PT_PER_MM
SIZES = {"title": 15.0, "meta": 8.5, "head": 8.0, "text": 9.5, "small": 8.0}
LINE = 1.35
# Space between two entries
GAP = 4 * PT_PER_MM
# Pages at most, so a huge list cannot keep the server busy
MAX_PAGES = 200

BLACK = (0, 0, 0)
GREY = (0.4, 0.4, 0.4)
RULE = (0.82, 0.82, 0.82)


@dataclass(frozen=True)
class FeedbackPrint:
    """What the PDF shows.

    :param project_name: Name of the project.
    :param group_name: Name of the group.
    :param drawn_on: Day the PDF is drawn ("Stand").
    :param rows: Lines of ``feedback.export_rows`` in the order of the list.
    """

    project_name: str
    group_name: str
    drawn_on: date
    rows: list[ExportRow]


def wrap(text: str, weight: str, size: float, width: float) -> list[str]:
    """Breaks a text into lines that fit a width, keeping its own line breaks.

    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param size: Font size in points.
    :param width: Available width in points.
    :return: The lines; a word longer than the width is cut into pieces.
    """
    font = measuring_font(weight)
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if font.text_length(candidate, fontsize=size) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
            # A word wider than the line (a long link) is cut where it no longer fits
            while font.text_length(word, fontsize=size) > width and len(word) > 1:
                cut = len(word)
                while cut > 1 and font.text_length(word[:cut], fontsize=size) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


def head_line(row: ExportRow) -> str:
    """Writes the first line of an entry: moment, author, phase, category, importance, status.

    :param row: The entry.
    :return: The parts that are set, separated by a dot.
    """
    moment = f"{format_day(row.noted_at.date())} {row.noted_at.strftime('%H:%M')}"
    parts = [moment, row.author, row.phase, row.category, row.importance, row.status]
    return " · ".join(part for part in parts if part)


def _write(
    page: pymupdf.Page,
    y: float,
    text: str,
    size: float,
    weight: str = "regular",
    color: tuple[float, ...] = BLACK,
) -> None:
    """Writes one line of text at the left margin.

    :param page: The page.
    :param y: Baseline.
    :param text: The text, already fitted.
    :param size: Font size.
    :param weight: ``regular`` or ``bold``.
    :param color: Colour.
    """
    if text:
        page.insert_text((MARGIN, y), text, fontname=FONT_NAMES[weight], fontsize=size, color=color)


def _new_page(document: pymupdf.Document, sheet: FeedbackPrint) -> pymupdf.Page:
    """Adds a page with the fonts and the head.

    :param document: The PDF.
    :param sheet: What the PDF shows.
    :return: The page.
    """
    page = document.new_page(width=WIDTH, height=HEIGHT)
    for weight, name in FONT_NAMES.items():
        page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
    width = WIDTH - 2 * MARGIN
    title = _("Feedback: {name}").format(name=sheet.project_name)
    fitted = fit_text(title, "bold", SIZES["title"], width)
    _write(page, MARGIN + 5 * PT_PER_MM, fitted, SIZES["title"], "bold")
    count = ngettext("{num} Eintrag", "{num} Einträge", len(sheet.rows)).format(num=len(sheet.rows))
    facts = [sheet.group_name, _("Stand {day}").format(day=format_day(sheet.drawn_on)), count]
    _write(
        page,
        MARGIN + 10.5 * PT_PER_MM,
        fit_text(" · ".join(facts), "regular", SIZES["meta"], width),
        SIZES["meta"],
        color=GREY,
    )
    return page


def _block(row: ExportRow, width: float) -> list[tuple[str, float, str, tuple[float, ...]]]:
    """Lays out the lines of one entry.

    :param row: The entry.
    :param width: Width of the text column.
    :return: Text, size, weight and colour per line.
    """
    lines = [(fit_text(head_line(row), "bold", SIZES["head"], width), SIZES["head"], "bold", GREY)]
    body = wrap(row.text, "regular", SIZES["text"], width)
    lines += [(line, SIZES["text"], "regular", BLACK) for line in body]
    for extra in (row.link, row.applied):
        if extra:
            lines += [
                (line, SIZES["small"], "regular", GREY)
                for line in wrap(extra, "regular", SIZES["small"], width)
            ]
    return lines


def render_feedback(sheet: FeedbackPrint) -> bytes:
    """Draws the feedback of a project as a PDF.

    :param sheet: What to draw.
    :return: The PDF file; an empty list gets one page with a note.
    """
    document = pymupdf.open()
    page = _new_page(document, sheet)
    width = WIDTH - 2 * MARGIN
    top = MARGIN + HEADER
    bottom = HEIGHT - MARGIN - FOOTER
    y = top
    if not sheet.rows:
        _write(page, y + SIZES["text"], _("Noch kein Feedback."), SIZES["text"], color=GREY)
    for row in sheet.rows:
        lines = _block(row, width)
        height = sum(size * LINE for _text, size, _weight, _color in lines)
        # A block that fits on a fresh page moves there whole; a longer one is split
        if y + height > bottom and y > top and height <= bottom - top:
            if document.page_count >= MAX_PAGES:
                break
            page = _new_page(document, sheet)
            y = top
        for text, size, weight, color in lines:
            if y + size * LINE > bottom:
                if document.page_count >= MAX_PAGES:
                    break
                page = _new_page(document, sheet)
                y = top
            y += size * LINE
            _write(page, y - size * (LINE - 1), text, size, weight, color)
        y += GAP / 2
        page.draw_line((MARGIN, y), (WIDTH - MARGIN, y), color=RULE, width=0.5)
        y += GAP / 2
    count = document.page_count
    for number, each in enumerate(document, start=1):
        label = _("Seite {page} von {pages}").format(page=number, pages=count)
        each.insert_text(
            (MARGIN, HEIGHT - MARGIN),
            label,
            fontname=FONT_NAMES["regular"],
            fontsize=SIZES["small"],
            color=GREY,
        )
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
