# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the slips of the list to bring as A5 notes with PyMuPDF (#608).

Each slip is one A5 note with a front and a back, laid out by ``print_sheets.impose`` like the
info sheets (#607): two on A4 landscape with the backs swapped for printing on both sides, cut
marks in the middle, or one per A4 page.

- **Front:** the letterhead of the group (``print_design.draw_letterhead``) with the heading of
  the template, its picture in the middle and the text with the placeholders filled (thanks,
  where and from when to hand in, the request to fill in the back). A long text shrinks its font
  down to ``MIN_SIZE``.
- **Back:** the number as "Nr. 12" at the top right (a slip without number gets "Nr." and a line),
  "<Kategorie> von:" with the name (a line on a blank slip), the sort (or a line to fill in) and
  the hint of the pledge, then the ingredients to tick in two columns, those with a sort followed
  by "Sorte:" and a line, and "Weitere Zutaten" with two lines. Project, day and category stand
  small at the bottom, so a slip that
  got separated from its cake still finds its way.

No phone number is printed. Colours: the primary colour of the group for headings, the number and
the boxes, black text.
"""

from dataclasses import dataclass
from datetime import time

import pymupdf
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _
from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, measuring_font
from tutti.models import (
    Group,
    PlanningBringCategory,
    PlanningBringSlipTemplate,
    PlanningProject,
    PlanningShiftDay,
)
from tutti.modules.organisation.bring_slips import (
    CategorySlips,
    Ingredient,
    Slip,
    body_text,
    count_slips,
    first_name_of,
    ingredients_of,
    number_slips,
    template_picture,
    title_text,
)
from tutti.modules.organisation.info_sheet_pdf import GREY, Writer, weekday_day
from tutti.modules.organisation.service import PlanningError
from tutti.print_design import (
    BLACK,
    RGB,
    HeadLayout,
    PrintDesign,
    SheetFonts,
    draw_letterhead,
    load_print_design,
)
from tutti.print_sheets import A5_SIZE, MAX_LEAVES, Leaf, SheetFormat, impose

MARGIN = 10 * PT_PER_MM
HEAD = HeadLayout().scaled(0.62)
# Font sizes of the text of the front: start, smallest
START_SIZE = 10.0
MIN_SIZE = 7.0
SIZE_STEP = 0.5
# Largest picture on the front
IMAGE_WIDTH = 80 * PT_PER_MM
IMAGE_HEIGHT = 55 * PT_PER_MM
# The number at the top right of the back: font size, room kept free for it, line of a blank slip
NUMBER_SIZE = 15.0
NUMBER_RESERVE = 28 * PT_PER_MM
NUMBER_BLANK = 14 * PT_PER_MM
# Font sizes of the ingredients: start, smallest
LIST_SIZE = 9.5
LIST_MIN = 6.5
LINE_COLOR = (0.55, 0.55, 0.55)


@dataclass(frozen=True)
class SlipDrawingContext:
    """What every slip of a print shares.

    :param group: The group, for its name.
    :param project: The project, for ``{fest}`` and the footer.
    :param design: Logo, colour and heading font of the group.
    """

    group: Group
    project: PlanningProject
    design: PrintDesign

    @property
    def accent(self) -> RGB:
        """Colour of headings, number and boxes: the primary colour, dark grey instead of black.

        :return: RGB.
        """
        return self.design.color if self.design.color != BLACK else (0.25, 0.25, 0.25)


class SlipDrawing:
    """Draws the slips of one print, page after page, into an A5 document."""

    def __init__(self, context: SlipDrawingContext) -> None:
        """Starts an empty document.

        :param context: What every slip shares.
        """
        self.context = context
        self.document = pymupdf.open()
        self.fonts = SheetFonts(context.design.heading_font)
        self.width, self.height = A5_SIZE

    def new_page(self) -> pymupdf.Page:
        """Adds an A5 page with the fonts.

        :return: The page.
        """
        page = self.document.new_page(width=self.width, height=self.height)
        self.fonts.add_to(page)
        return page

    # --- Front -----------------------------------------------------------------------------

    def _front(
        self,
        page: pymupdf.Page | None,
        part: CategorySlips,
        slip: Slip,
        picture: bytes | None,
        size: float,
    ) -> float:
        """Writes the front of a slip, or measures it.

        :param page: The page, ``None`` to measure.
        :param part: Category, day and template.
        :param slip: The slip.
        :param picture: The picture of the template as PNG.
        :param size: Font size of the text.
        :return: The bottom of the content.
        """
        box = pymupdf.Rect(MARGIN, MARGIN, self.width - MARGIN, self.height - MARGIN)
        title = title_text(self.context.group, self.context.project, part, slip)
        if page is not None:
            top = draw_letterhead(
                page,
                self.fonts,
                box,
                group_name=self.context.group.name,
                title=title,
                design=self.context.design,
                layout=HEAD,
            )
        else:
            top = box.y0 + HEAD.height(self.context.design.logo is not None)
        y = top
        if picture:
            pixmap = pymupdf.Pixmap(picture)
            scale = min(IMAGE_WIDTH / pixmap.width, IMAGE_HEIGHT / pixmap.height)
            width, height = pixmap.width * scale, pixmap.height * scale
            if page is not None:
                left = box.x0 + (box.width - width) / 2
                page.insert_image(
                    pymupdf.Rect(left, y, left + width, y + height),
                    stream=picture,
                    keep_proportion=True,
                )
            y += height + size
        writer = Writer(page, self.fonts, box.x0, box.width, y, size)
        writer.lines(body_text(self.context.group, self.context.project, part, slip))
        return writer.y

    def front(self, part: CategorySlips, slip: Slip, picture: bytes | None) -> int:
        """Draws the front of a slip in the largest font that fits.

        :param part: Category, day and template.
        :param slip: The slip.
        :param picture: The picture of the template.
        :return: Number of the page.
        """
        size = START_SIZE
        while size > MIN_SIZE:
            if self._front(None, part, slip, picture, size) <= self.height - MARGIN:
                break
            size -= SIZE_STEP
        page = self.new_page()
        self._front(page, part, slip, picture, size)
        return page.number  # type: ignore[return-value]

    # --- Back ------------------------------------------------------------------------------

    def _rule_line(self, page: pymupdf.Page, left: float, right: float, y: float) -> None:
        """Draws a line to write on.

        :param page: The page.
        :param left: Start.
        :param right: End.
        :param y: Height.
        """
        if right - left > 4:
            page.draw_line((left, y), (right, y), color=LINE_COLOR, width=0.6)

    def _field(
        self, page: pymupdf.Page, y: float, label: str, value: str | None, right: float
    ) -> float:
        """Writes a label with its value, or with a line to fill in by hand.

        :param page: The page.
        :param y: Baseline.
        :param label: E.g. "Sorte:".
        :param value: The value, ``None`` for a line.
        :param right: Right end of the line.
        :return: The baseline used.
        """
        size = 10.0
        page.insert_text(
            (MARGIN, y), label, fontname=FONT_NAMES["regular"], fontsize=size, color=GREY
        )
        x = MARGIN + measuring_font("regular").text_length(label, fontsize=size) + 4
        if value:
            page.insert_text(
                (x, y),
                fit_text(value, "bold", size + 2, right - x),
                fontname=FONT_NAMES["bold"],
                fontsize=size + 2,
            )
        else:
            self._rule_line(page, x, right, y + 2)
        return y

    def _number(self, page: pymupdf.Page, number: int | None) -> None:
        """Writes "Nr. 12" at the top right of the back, in the colour of the headings.

        A blank slip (no number yet) gets "Nr." and a line to write the number on.

        :param page: The page.
        :param number: The number, ``None`` on a blank slip.
        """
        right = self.width - MARGIN
        baseline = MARGIN + NUMBER_SIZE
        if number is None:
            label = _("Nr.")
            width = measuring_font("bold").text_length(label, fontsize=NUMBER_SIZE)
            line_start = right - NUMBER_BLANK
            page.insert_text(
                (line_start - width - 2, baseline),
                label,
                fontname=FONT_NAMES["bold"],
                fontsize=NUMBER_SIZE,
                color=self.context.accent,
            )
            self._rule_line(page, line_start, right, baseline + 1.5)
            return
        text = _("Nr. {number}").format(number=number)
        width = measuring_font("bold").text_length(text, fontsize=NUMBER_SIZE)
        page.insert_text(
            (right - width, baseline),
            text,
            fontname=FONT_NAMES["bold"],
            fontsize=NUMBER_SIZE,
            color=self.context.accent,
        )

    def _ingredients(
        self, page: pymupdf.Page, top: float, bottom: float, ingredients: tuple[Ingredient, ...]
    ) -> None:
        """Writes the ingredients to tick in two columns, as large as the room allows.

        :param page: The page.
        :param top: Top of the room.
        :param bottom: Bottom of the room.
        :param ingredients: The ingredients in order, filled column by column.
        """
        if not ingredients:
            return
        rows = (len(ingredients) + 1) // 2
        size = LIST_SIZE
        while size > LIST_MIN and rows * size * 1.9 > bottom - top:
            size -= 0.25
        step = min(size * 1.9, (bottom - top) / rows)
        gap = 5 * PT_PER_MM
        column = (self.width - 2 * MARGIN - gap) / 2
        box = size * 0.95
        label = _("Sorte:")
        regular = measuring_font("regular")
        for index, each in enumerate(ingredients):
            left = MARGIN + (column + gap) * (index // rows)
            right = left + column
            baseline = top + step * (index % rows) + size
            page.draw_rect(
                pymupdf.Rect(left, baseline - box * 0.85, left + box, baseline + box * 0.15),
                color=self.context.accent,
                width=0.8,
            )
            x = left + box + size * 0.5
            name = fit_text(each.name, "regular", size, right - x)
            page.insert_text((x, baseline), name, fontname=FONT_NAMES["regular"], fontsize=size)
            if each.variety:
                x += regular.text_length(name, fontsize=size) + size * 0.6
                small = size * 0.85
                if right - x > regular.text_length(label, fontsize=small) + 15:
                    page.insert_text(
                        (x, baseline),
                        label,
                        fontname=FONT_NAMES["regular"],
                        fontsize=small,
                        color=GREY,
                    )
                    x += regular.text_length(label, fontsize=small) + 3
                    self._rule_line(page, x, right, baseline + 1.5)

    def back(self, part: CategorySlips, slip: Slip) -> int:
        """Draws the back of a slip.

        :param part: Category, day and template.
        :param slip: The slip.
        :return: Number of the page.
        """
        page = self.new_page()
        accent = self.context.accent
        self._number(page, slip.number)
        right = self.width - MARGIN - NUMBER_RESERVE
        heading = 15.0
        y = MARGIN + heading
        self.fonts.display(
            page,
            (MARGIN, y),
            _("{category} von:").format(category=part.category.name),
            heading,
            right - MARGIN,
            accent,
        )
        y += 9 * PT_PER_MM
        name_size = 14.0
        if slip.name:
            page.insert_text(
                (MARGIN, y),
                fit_text(slip.name, "bold", name_size, right - MARGIN),
                fontname=FONT_NAMES["bold"],
                fontsize=name_size,
            )
        else:
            self._rule_line(page, MARGIN, right, y + 2)
        y += 10 * PT_PER_MM
        full = self.width - MARGIN
        self._field(page, y, _("Sorte:"), slip.variety, full)
        if slip.hint:
            y += 7 * PT_PER_MM
            self._field(page, y, _("Hinweis:"), slip.hint, full)
        y += 6 * PT_PER_MM
        page.draw_line((MARGIN, y), (full, y), color=(0.75, 0.75, 0.75), width=0.5)
        y += heading + 2
        self.fonts.display(page, (MARGIN, y), _("Zutaten"), heading * 0.85, full - MARGIN, accent)
        y += 5 * PT_PER_MM
        page.insert_text(
            (MARGIN, y),
            _("Bitte ankreuzen, was drin ist."),
            fontname=FONT_NAMES["regular"],
            fontsize=8.5,
            color=GREY,
        )
        footer = self.height - MARGIN
        more_top = footer - 30 * PT_PER_MM
        self._ingredients(
            page, y + 3 * PT_PER_MM, more_top - 2 * PT_PER_MM, ingredients_of(part.template)
        )
        # "Weitere Zutaten" with two lines to write on
        y = more_top + 10.0
        page.insert_text(
            (MARGIN, y), _("Weitere Zutaten:"), fontname=FONT_NAMES["bold"], fontsize=10.0
        )
        self._rule_line(page, MARGIN, full, y + 8 * PT_PER_MM)
        self._rule_line(page, MARGIN, full, y + 16 * PT_PER_MM)
        info = " · ".join(
            each
            for each in (
                self.context.project.name,
                weekday_day(part.day.day),
                part.category.name,
                _("unsicher") if slip.tentative else "",
            )
            if each
        )
        page.insert_text(
            (MARGIN, footer),
            fit_text(info, "regular", 7.5, full - MARGIN),
            fontname=FONT_NAMES["regular"],
            fontsize=7.5,
            color=GREY,
        )
        return page.number  # type: ignore[return-value]


def render_slips(
    parts: list[CategorySlips],
    context: SlipDrawingContext,
    pictures: dict[object, bytes | None],
    *,
    sheet_format: SheetFormat = SheetFormat.A5_TWO_UP,
    duplex: bool = True,
) -> bytes:
    """Draws the slips of a print as a PDF; numbers must be given (``number_slips``).

    :param parts: Categories with their slips.
    :param context: Group, project and print design.
    :param pictures: Picture by template id.
    :param sheet_format: Two A5 on A4 landscape (default) or A4 single.
    :param duplex: Printed on both sides.
    :return: The PDF.
    """
    drawing = SlipDrawing(context)
    leaves = []
    for part in parts:
        picture = pictures.get(part.template.id)
        for slip in part.slips:
            leaves.append(Leaf(drawing.front(part, slip, picture), drawing.back(part, slip)))
    data = impose(drawing.document, leaves, sheet_format, duplex)
    drawing.document.close()
    return data


def slips_document(
    db: Session,
    store: FileStore,
    group: Group,
    project: PlanningProject,
    parts: list[CategorySlips],
    sheet_format: SheetFormat,
    duplex: bool,
) -> bytes:
    """Gives the numbers of a print and draws it in the print design of the group.

    The caller commits after this returns, so the numbers count as given once the PDF exists.

    :param db: Database session.
    :param store: Storage of the instance, for logo, heading font and pictures.
    :param group: The group.
    :param project: The project.
    :param parts: What ``bring_slips.pick_slips`` gathered.
    :param sheet_format: A5 two-up or A4.
    :param duplex: Printed on both sides.
    :return: The PDF.
    :raises PlanningError: without any slip, or for more slips than ``MAX_LEAVES``; nothing is
        numbered then.
    """
    total = count_slips(parts)
    if total == 0:
        raise PlanningError(_("Für diese Auswahl gibt es keinen Zettel."))
    if total > MAX_LEAVES:
        raise PlanningError(
            _(
                "So viele Zettel passen nicht in ein PDF (höchstens {limit}). "
                "Bitte nach Tag oder Kategorie drucken."
            ).format(limit=MAX_LEAVES)
        )
    number_slips(db, parts)
    pictures = {part.template.id: template_picture(store, part.template) for part in parts}
    context = SlipDrawingContext(group, project, load_print_design(store, group))
    return render_slips(parts, context, pictures, sheet_format=sheet_format, duplex=duplex)


def preview_pages(
    context: SlipDrawingContext, part: CategorySlips, slip: Slip, picture: bytes | None
) -> list[bytes]:
    """Renders front and back of one slip as PNG, for the setup page of a template.

    :param context: Group, project and print design.
    :param part: Category, day and template.
    :param slip: The slip shown.
    :param picture: Picture of the template.
    :return: PNG of the front and of the back.
    """
    drawing = SlipDrawing(context)
    pages = [drawing.front(part, slip, picture), drawing.back(part, slip)]
    zoom = pymupdf.Matrix(1.5, 1.5)
    result = [drawing.document[number].get_pixmap(matrix=zoom).tobytes("png") for number in pages]
    drawing.document.close()
    return result


def pdf_file_name(project: str) -> str:
    """Names the PDF for the download.

    :param project: Name of the project.
    :return: E.g. "Zettel Mitbringliste Sommerfest.pdf".
    """
    return _("Zettel Mitbringliste {project}").format(project=project) + ".pdf"


def sample_preview(
    store: FileStore, group: Group, template: PlanningBringSlipTemplate
) -> list[bytes]:
    """Renders front and back of a sample slip of a template, for its setup page.

    The sample is a pledge of "Maxi Beispiel" with number 1 for a festival today; place and time
    are examples, so the placeholders show what they become.

    :param store: Storage of the instance.
    :param group: The group.
    :param template: The template.
    :return: PNG of the front and of the back.
    """
    project = PlanningProject(name=_("Sommerfest"))
    category = PlanningBringCategory(
        name=template.name, drop_off_place=_("Kuchenstand"), drop_off_from=time(14, 0)
    )
    part = CategorySlips(category, PlanningShiftDay(day=today()), template)
    name = _("Maxi Beispiel")
    slip = Slip(1, name, first_name_of(name), _("Käsekuchen"))
    context = SlipDrawingContext(group, project, load_print_design(store, group))
    return preview_pages(context, part, slip, template_picture(store, template))
