# SPDX-License-Identifier: AGPL-3.0-or-later
"""Blank forms on paper that somebody fills in by hand (#1429), drawn as A4 PDF with PyMuPDF.

The modules bring the content, this file the look and what every form needs: ``PaperForm`` is the
sheet with the print design of the group, ``FormWriter`` draws from top to bottom (paragraphs,
lines to write on, boxes to tick, lines to sign) and ``finish`` adds the footer to every page.
Used by the declaration of joining with its SEPA mandate (``modules/mitglieder/joining_form_pdf``)
and the sheet for expenses (``modules/buchhaltung/expense_sheet_pdf``).

The letterhead comes from ``loans.slip_render.draw_head`` like that of the other sheets, but it
names the legal entity the form is for, not the group that prints it: a friends' association hands
out its own form. A text that does not fit runs on over the next page and is never cut.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import pymupdf

from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _
from tutti.labels.render import FONT_NAMES, PT_PER_MM, draw_qr, measuring_font, wrap_all
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    RULE,
    Writer,
    draw_head,
)
from tutti.models import Group
from tutti.print_design import heading_font_ttf, hex_to_rgb, logo_png

TEXT_SIZE = 10.0
SMALL_SIZE = 8.0
LEADING = 1.4
# Width of the labels beside the lines to write on, and the height of such a line
LABEL_WIDTH = 48 * PT_PER_MM
LINE_HEIGHT = 10 * PT_PER_MM
SIGN_SPACE = 15 * PT_PER_MM
GUTTER = 10 * PT_PER_MM
BOX = 3.6 * PT_PER_MM
QR_EDGE = 24 * PT_PER_MM
BESIDE_CODE_WIDTH = CONTENT_WIDTH - QR_EDGE - GUTTER / 2
# Height of the heading of a part
HEADING_HEIGHT = 12 * LEADING
# The footer: a blank line in its text starts the next column
FOOTER_COLUMNS = 3
FOOTER_LINES = 6
FOOTER_SIZE = 7.5
FOOTER_LEADING = 1.3


@dataclass(frozen=True)
class PaperForm:
    """A form with its design; it satisfies the ``Sheet`` protocol of the slip.

    :param title: Heading of the form.
    :param group_name: Name above the heading: the legal entity the form is for.
    :param footer: Text at the bottom of every page, see ``footer_columns``.
    :param as_of: Which version of the form this is, empty for none.
    :param logo: Logo of the group as PNG, ``None`` without one.
    :param color: Primary colour of the print design.
    :param heading_font: Heading font as TrueType, ``None`` for Inter.
    :param created_on: Unused, a blank form carries no day.
    :param notes: Unused, the page writer of the slip asks for it.
    """

    title: str
    group_name: str
    footer: str = ""
    as_of: str = ""
    logo: bytes | None = None
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    heading_font: bytes | None = None
    created_on: date = field(default_factory=today)
    notes: tuple[str, ...] = ()


def load_form(
    group: Group, store: FileStore, title: str, name: str, footer: str, as_of: str = ""
) -> PaperForm:
    """Adds the print design of the group to a form.

    :param group: The group that prints it.
    :param store: File store of the instance, for logo and heading font.
    :param title: Heading of the form.
    :param name: The legal entity the form is for.
    :param footer: Text of the footer.
    :param as_of: Which version of the form this is.
    :return: The form ready to draw.
    """
    return PaperForm(
        title=title,
        group_name=name,
        footer=footer,
        as_of=as_of,
        logo=logo_png(store, group),
        color=hex_to_rgb(group.print_primary_color),
        heading_font=heading_font_ttf(store, group),
    )


def tidy_text(text: str) -> str:
    """Evens out a text from a form field: line breaks of any system, no blanks at the line ends.

    :param text: As entered.
    :return: The text with ``\\n`` only and without empty lines around it.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def footer_columns(text: str) -> list[list[str]]:
    """Splits the text of a footer into its columns.

    :param text: Lines; a blank line starts the next column, what follows the last one stays in it.
    :return: Up to ``FOOTER_COLUMNS`` columns with their lines.
    """
    columns: list[list[str]] = []
    fresh = True
    for line in tidy_text(text).split("\n"):
        if not line.strip():
            fresh = True
            continue
        if fresh and len(columns) < FOOTER_COLUMNS:
            columns.append([])
        fresh = False
        columns[-1].append(line.strip())
    return columns


class FormWriter(Writer):
    """Draws a form from top to bottom and leaves room for the footer on every page."""

    def __init__(self, form: PaperForm) -> None:
        """Starts the document with the letterhead.

        :param form: The form.
        """
        columns = footer_columns(form.footer)
        width = (CONTENT_WIDTH - GUTTER * (FOOTER_COLUMNS - 1)) / FOOTER_COLUMNS
        self.footer = [
            [part for line in column for part in wrap_all(line, "regular", FOOTER_SIZE, width)][
                :FOOTER_LINES
            ]
            for column in columns
        ]
        rows = max((len(column) for column in self.footer), default=0)
        # One line for the version and the page number, the columns above it
        self.footer_height = FOOTER_SIZE * FOOTER_LEADING * (rows + 1) + 5 * PT_PER_MM
        self.form = form
        super().__init__(pymupdf.open(), form)  # type: ignore[arg-type]
        draw_head(self, form)  # type: ignore[arg-type]

    @property
    def bottom(self) -> float:
        """Lowest baseline for content on the page.

        :return: Position in points.
        """
        return PAGE_HEIGHT - MARGIN - self.footer_height

    def turn(self) -> None:
        """Starts the next page, for a part that stands on a page of its own."""
        self.page = self._new_page()
        self.y = MARGIN

    def space(self, millimetres: float) -> None:
        """Leaves some room.

        :param millimetres: How much.
        """
        self.y += millimetres * PT_PER_MM

    def paragraph(
        self,
        text: str,
        size: float = TEXT_SIZE,
        weight: str = "regular",
        width: float = CONTENT_WIDTH,
        color: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        """Writes a text in full; line breaks stay and a long line is wrapped.

        :param text: The text, nothing is drawn for an empty one.
        :param size: Font size.
        :param weight: ``regular`` or ``bold``.
        :param width: Available width.
        :param color: RGB from 0 to 1.
        """
        for line in tidy_text(text).split("\n") if text.strip() else []:
            for part in wrap_all(line, weight, size, width) or [""]:
                self.ensure(size * LEADING)
                self.y += size * LEADING
                self.text(MARGIN, part, weight, size, width + 1, color)

    def section(self, title: str, keep: float = 2 * TEXT_SIZE * LEADING) -> None:
        """Writes the heading of a part, never alone at the bottom of a page.

        :param title: The heading.
        :param keep: Height of what has to stand below it on the same page.
        """
        self.space(5)
        self.ensure(HEADING_HEIGHT + keep)
        self.y += HEADING_HEIGHT
        self.heading(MARGIN, title, 12, CONTENT_WIDTH)

    def blank(self, label: str, value: str = "") -> None:
        """Draws a line to write on with its label at the left.

        :param label: What belongs on it.
        :param value: What is known already and gets printed on the line.
        """
        labels = wrap_all(label, "regular", TEXT_SIZE, LABEL_WIDTH - 6)
        self.ensure(max(LINE_HEIGHT, len(labels) * TEXT_SIZE * 1.2 + 4))
        self.y += LINE_HEIGHT
        baseline = self.y
        self.y -= (len(labels) - 1) * TEXT_SIZE * 1.2
        for part in labels:
            self.text(MARGIN, part, "regular", TEXT_SIZE, LABEL_WIDTH)
            self.y += TEXT_SIZE * 1.2
        self.y = baseline
        left = MARGIN + LABEL_WIDTH
        if value:
            self.text(left, value, "bold", TEXT_SIZE, CONTENT_WIDTH - LABEL_WIDTH)
        self.page.draw_line((left, baseline + 2), (PAGE_WIDTH - MARGIN, baseline + 2), GREY, 0.6)

    def choices(self, label: str, options: Sequence[str]) -> None:
        """Draws boxes to tick in one row, with their label at the left.

        :param label: What is asked, empty for boxes from the left margin on.
        :param options: Text of each box.
        """
        self.ensure(LINE_HEIGHT)
        self.y += LINE_HEIGHT
        left = MARGIN
        if label:
            self.text(MARGIN, label, "regular", TEXT_SIZE, LABEL_WIDTH)
            left += LABEL_WIDTH
        for option in options:
            box = pymupdf.Rect(left, self.y - BOX + 1, left + BOX, self.y + 1)
            self.page.draw_rect(box, color=GREY, width=0.8)
            left += BOX + 5
            width = measuring_font("regular").text_length(option, fontsize=TEXT_SIZE)
            self.text(left, option, "regular", TEXT_SIZE, PAGE_WIDTH - MARGIN - left)
            left += width + 7 * PT_PER_MM

    def signatures(self, labels: Sequence[str]) -> None:
        """Draws lines to sign beside each other with their labels below, all on one page.

        :param labels: What belongs on each line.
        """
        width = (CONTENT_WIDTH - GUTTER * (len(labels) - 1)) / len(labels)
        wrapped = [wrap_all(label, "regular", SMALL_SIZE, width) for label in labels]
        height = max(len(lines) for lines in wrapped) * SMALL_SIZE * 1.3
        self.ensure(SIGN_SPACE + height)
        self.y += SIGN_SPACE
        baseline = self.y
        for column, lines in enumerate(wrapped):
            left = MARGIN + column * (width + GUTTER)
            self.page.draw_line((left, baseline), (left + width, baseline), GREY, 0.6)
            self.y = baseline + 1
            for line in lines:
                self.y += SMALL_SIZE * 1.3
                self.text(left, line, "regular", SMALL_SIZE, width + 1, GREY)
        self.y = baseline + height

    def _wrap_beside_code(self, text: str, url: str, size: float) -> tuple[list[str], list[str]]:
        """Breaks a text and the address below it into lines that leave room for the code.

        :param text: The text.
        :param url: Address behind the code.
        :param size: Font size.
        :return: Lines of the text and lines of the address.
        """
        lines = [
            part
            for line in tidy_text(text).split("\n")
            for part in wrap_all(line, "regular", size, BESIDE_CODE_WIDTH) or [""]
        ]
        return lines, wrap_all(url, "regular", size, BESIDE_CODE_WIDTH)

    def code_height(self, text: str, url: str, size: float = SMALL_SIZE) -> float:
        """Says what ``beside_code`` keeps together, for the heading above it.

        :param text: The text.
        :param url: Address behind the code, empty for none.
        :param size: Font size of the text.
        :return: Height in points, at most what a page holds below a heading. Without a code two
            lines, the text may run on then.
        """
        if not url:
            return 2 * size * LEADING
        lines, address = self._wrap_beside_code(text, url, size)
        height = max(QR_EDGE, (len(lines) + len(address) + 0.5) * size * LEADING)
        # 2 mm for the room a caller leaves below the heading
        return min(height, self.bottom - MARGIN - HEADING_HEIGHT - 2 * PT_PER_MM) + PT_PER_MM

    def beside_code(self, text: str, url: str, size: float = SMALL_SIZE) -> None:
        """Writes a text with a QR code and its address at the right, or only the text.

        :param text: The text.
        :param url: Address behind the code, empty for none.
        :param size: Font size of the text.
        """
        if not url:
            self.paragraph(text, size)
            return
        lines, address = self._wrap_beside_code(text, url, size)
        # Both together; only a text longer than a page is split and has its code at the start
        self.ensure(self.code_height(text, url, size) - PT_PER_MM)
        top, start = self.y, self.page
        left = PAGE_WIDTH - MARGIN - QR_EDGE
        draw_qr(self.page, pymupdf.Rect(left, top, left + QR_EDGE, top + QR_EDGE), url)
        self.paragraph("\n".join(lines), size, width=BESIDE_CODE_WIDTH)
        self.y += size * LEADING * 0.5
        self.paragraph("\n".join(address), size, width=BESIDE_CODE_WIDTH, color=GREY)
        if self.page is start:
            self.y = max(self.y, top + QR_EDGE)

    def rest_frame(self, lines: Sequence[str], least: float) -> None:
        """Draws a dashed frame down to the footer for something to glue on.

        :param lines: Hint at the top of the frame.
        :param least: Least height in points; with less room left it takes the next page.
        """
        self.ensure(least)
        box = pymupdf.Rect(MARGIN, self.y, PAGE_WIDTH - MARGIN, self.bottom)
        self.page.draw_rect(box, color=RULE, width=0.8, dashes="[4 3] 0")
        self.space(2)
        for line in lines:
            self.y += SMALL_SIZE * LEADING
            width = measuring_font("regular").text_length(line, fontsize=SMALL_SIZE)
            left = MARGIN + max(0.0, (CONTENT_WIDTH - width) / 2)
            self.text(left, line, "regular", SMALL_SIZE, CONTENT_WIDTH, GREY)
        self.y = box.y1

    def finish(self) -> bytes:
        """Writes the footer on every page and closes the document.

        :return: The PDF file.
        """
        count = self.document.page_count
        leading = FOOTER_SIZE * FOOTER_LEADING
        width = (CONTENT_WIDTH - GUTTER * (FOOTER_COLUMNS - 1)) / FOOTER_COLUMNS
        for number, page in enumerate(self.document, start=1):
            top = PAGE_HEIGHT - MARGIN - self.footer_height + 5 * PT_PER_MM
            if self.footer or self.form.as_of or count > 1:
                page.draw_line((MARGIN, top - 3), (PAGE_WIDTH - MARGIN, top - 3), RULE, 0.6)
            for column, lines in enumerate(self.footer):
                for row, line in enumerate(lines, start=1):
                    point = (MARGIN + column * (width + GUTTER), top + row * leading)
                    page.insert_text(
                        point,
                        line,
                        fontname=FONT_NAMES["regular"],
                        fontsize=FOOTER_SIZE,
                        color=GREY,
                    )
            parts = [_("Stand: {day}").format(day=self.form.as_of)] if self.form.as_of else []
            if count > 1:
                parts.append(_("Seite {number} von {count}").format(number=number, count=count))
            if number == 1 and count == 2:
                parts.append(_("bitte wenden"))
            line = " · ".join(parts)
            length = measuring_font("regular").text_length(line, fontsize=FOOTER_SIZE)
            page.insert_text(
                (PAGE_WIDTH - MARGIN - length, PAGE_HEIGHT - MARGIN),
                line,
                fontname=FONT_NAMES["regular"],
                fontsize=FOOTER_SIZE,
                color=GREY,
            )
        data: bytes = self.document.tobytes(garbage=3, deflate=True)
        self.document.close()
        return data
