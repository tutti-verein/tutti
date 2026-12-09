# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the info sheets of the helpers of a project as A5 notes with PyMuPDF (#607).

Each person gets one A5 note, laid out by ``print_sheets.impose``: two on A4 landscape with the
backs swapped for printing on both sides (default), or one per A4 page.

- **Front:** the letterhead of the group (``print_design.draw_letterhead``) with "Infozettel
  <Projekt>", the name of the person large (to hand the notes out), the greeting with the picture
  of the project beside it, "Zum Einteilungsplan", the hints for set-up, tear-down and food with
  the table of those days, and thanks and sender at the bottom. Empty texts leave their section
  out; a front that does not fit shrinks its font down to ``MIN_SIZE``.
- **Back:** "Deine Einsätze". A single duty fills the page with four fields as on the old paper
  sheet: "Wo?", "Wann?", "Was?" and "Wer ist dabei?", each with a symbol and its heading in the
  heading font of the group. Several duties move together as a list, a block per duty with the
  same symbols; what does not fit continues on another note. Below: what the person brings
  ("Mitbringen") and "Fragen?" with the contact of the project, the only phone number on the
  sheet.

Colours: the primary colour of the group for headings and symbols, black text, so the sheet reads
the same on a black-and-white printer.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf
from babel.dates import format_date
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _, babel_locale, format_day
from tutti.labels.render import FONT_NAMES, PT_PER_MM, measuring_font, wrap_all
from tutti.models import Group, PlanningAttachment, PlanningProject, ShiftDayKind
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.info_sheets import (
    PersonSheet,
    SheetDuty,
    SheetSet,
    own_sheets,
    sheet_image,
    sheet_set,
)
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shifts import my_duties
from tutti.print_design import (
    BLACK,
    RGB,
    HeadLayout,
    PrintDesign,
    SheetFonts,
    draw_letterhead,
    load_print_design,
    picture_png,
)
from tutti.print_sheets import (
    A5_SIZE,
    MAX_LEAVES,
    Leaf,
    SheetFormat,
    add_icon_font,
    draw_icon,
    impose,
)

MARGIN = 10 * PT_PER_MM
# Letterhead of an A5 note: the loan slip's, scaled to the smaller paper
HEAD = HeadLayout().scaled(0.62)
# Font sizes of the running text: start, smallest before the front is cut
START_SIZE = 9.0
MIN_SIZE = 6.5
SIZE_STEP = 0.5
LEADING = 1.3
GREY = (0.38, 0.38, 0.38)
RULE = (0.75, 0.75, 0.75)
# Widest and highest picture beside the greeting
IMAGE_WIDTH = 38 * PT_PER_MM
IMAGE_HEIGHT = 30 * PT_PER_MM
# Pages of one person at most; eight duties fill about two backs
MAX_BACKS = 6


@dataclass(frozen=True)
class NoteSheet:
    """What every note of a print shares.

    :param group: The group, for its name in the letterhead and the placeholders.
    :param design: Logo, colour and heading font of the group.
    :param image: Picture of the project as PNG/JPEG bytes, ``None`` without.
    """

    group: Group
    design: PrintDesign
    image: bytes | None = None

    @property
    def accent(self) -> RGB:
        """Colour of headings and symbols: the primary colour, dark grey instead of black.

        :return: RGB.
        """
        return self.design.color if self.design.color != BLACK else (0.25, 0.25, 0.25)


def weekday_day(day: object) -> str:
    """Writes a day with its weekday, e.g. "Samstag, 04.07.2027".

    :param day: The day.
    :return: The text.
    """
    weekday = format_date(day, "EEEE", locale=babel_locale())  # type: ignore[arg-type]
    return f"{weekday}, {format_day(day)}"  # type: ignore[arg-type]


class Writer:
    """Writes flowing text onto a page, or only measures it.

    :param page: The page, ``None`` to measure only.
    :param fonts: Fonts of the document.
    :param left: Left edge of the text.
    :param width: Width of the text.
    :param y: Current top, moved down by every line.
    :param size: Font size of the running text.
    """

    def __init__(
        self,
        page: pymupdf.Page | None,
        fonts: SheetFonts,
        left: float,
        width: float,
        y: float,
        size: float,
    ) -> None:
        """Starts at a point.

        :param page: The page, ``None`` to measure only.
        :param fonts: Fonts of the document.
        :param left: Left edge.
        :param width: Width.
        :param y: Top.
        :param size: Font size of the running text.
        """
        self.page = page
        self.fonts = fonts
        self.left = left
        self.width = width
        self.y = y
        self.size = size

    def lines(
        self,
        text: str,
        weight: str = "regular",
        size: float | None = None,
        color: RGB = BLACK,
        indent: float = 0,
    ) -> None:
        """Writes a text of several paragraphs, wrapped to the width.

        :param text: The text; line breaks start new lines.
        :param weight: ``regular`` or ``bold``.
        :param size: Font size, the running size without one.
        :param color: RGB.
        :param indent: Room left of the text.
        """
        size = size or self.size
        for paragraph in text.split("\n"):
            wrapped = wrap_all(paragraph, weight, size, self.width - indent) or [""]
            for line in wrapped:
                self.y += size * LEADING
                if self.page is not None and line:
                    self.page.insert_text(
                        (self.left + indent, self.y - size * (LEADING - 1)),
                        line,
                        fontname=FONT_NAMES[weight],
                        fontsize=size,
                        color=color,
                    )

    def heading(self, text: str, color: RGB, size: float | None = None, icon: str = "") -> None:
        """Writes a heading in the heading font of the group, with a symbol in front.

        :param text: The heading.
        :param color: RGB, usually the primary colour.
        :param size: Font size, a bit above the running size without one.
        :param icon: Key of ``print_sheets.ICONS``, empty for none.
        """
        size = size or self.size * 1.35
        self.y += self.size * 0.5 + size
        x = self.left
        if icon:
            if self.page is not None:
                draw_icon(self.page, (x, self.y), icon, size * 0.95, color)
            x += size * 1.35
        if self.page is not None:
            self.fonts.display(
                self.page, (x, self.y), text, size, self.left + self.width - x, color
            )
        self.y += size * 0.25

    def gap(self, factor: float = 0.6) -> None:
        """Leaves a little room.

        :param factor: Room relative to the running font size.
        """
        self.y += self.size * factor

    def rule(self) -> None:
        """Draws a thin line across the width."""
        self.y += self.size * 0.5
        if self.page is not None:
            self.page.draw_line(
                (self.left, self.y), (self.left + self.width, self.y), color=RULE, width=0.5
            )
        self.y += self.size * 0.2


class Drawing:
    """Draws the notes of one print, page after page, into an A5 document."""

    def __init__(self, sheets: SheetSet, note: NoteSheet) -> None:
        """Starts an empty document.

        :param sheets: The sheets of the project.
        :param note: What every note shares.
        """
        self.sheets = sheets
        self.note = note
        self.document = pymupdf.open()
        self.fonts = SheetFonts(note.design.heading_font)
        self.width, self.height = A5_SIZE

    def new_page(self) -> pymupdf.Page:
        """Adds an A5 page with the fonts.

        :return: The page.
        """
        page = self.document.new_page(width=self.width, height=self.height)
        self.fonts.add_to(page)
        add_icon_font(page)
        return page

    # --- Front ---------------------------------------------------------------------------

    def _front(self, page: pymupdf.Page | None, person: PersonSheet, size: float) -> float:
        """Writes the front of a person, or measures it.

        :param page: The page, ``None`` to measure.
        :param person: The person.
        :param size: Font size of the running text.
        :return: The bottom of the content above the closing text.
        """
        group = self.note.group
        accent = self.note.accent
        box = pymupdf.Rect(MARGIN, MARGIN, self.width - MARGIN, self.height - MARGIN)
        if page is not None:
            top = draw_letterhead(
                page,
                self.fonts,
                box,
                group_name=group.name,
                title=_("Infozettel {project}").format(project=self.sheets.project.name),
                design=self.note.design,
                layout=HEAD,
            )
        else:
            top = box.y0 + HEAD.height(self.note.design.logo is not None)
        name_size = size * 2.1
        writer = Writer(page, self.fonts, box.x0, box.width, top - size * 0.4, size)
        writer.y += name_size
        if page is not None:
            self.fonts.display(page, (box.x0, writer.y), person.name, name_size, box.width, BLACK)
        writer.gap(0.4)
        intro = self.sheets.text(group, person, "intro")
        if intro or self.note.image:
            image_top = writer.y + size * 0.4
            text_width = box.width
            image_bottom = image_top
            if self.note.image:
                pixmap = pymupdf.Pixmap(self.note.image)
                scale = min(IMAGE_WIDTH / pixmap.width, IMAGE_HEIGHT / pixmap.height)
                image_width, image_height = pixmap.width * scale, pixmap.height * scale
                if page is not None:
                    page.insert_image(
                        pymupdf.Rect(
                            box.x1 - image_width,
                            image_top,
                            box.x1,
                            image_top + image_height,
                        ),
                        stream=self.note.image,
                        keep_proportion=True,
                    )
                text_width = box.width - image_width - 4 * PT_PER_MM
                image_bottom = image_top + image_height
            writer.width = text_width
            writer.lines(intro)
            writer.width = box.width
            writer.y = max(writer.y, image_bottom)
        plan_note = self.sheets.text(group, person, "plan_note")
        if plan_note:
            writer.heading(_("Zum Einteilungsplan"), accent, icon="info")
            writer.lines(plan_note)
        work_note = self.sheets.text(group, person, "work_note")
        if work_note or self.sheets.setup_days:
            writer.heading(_("Auf- und Abbau"), accent, icon="work")
            if work_note:
                writer.lines(work_note)
            self._setup_table(writer)
        return writer.y

    def _setup_table(self, writer: Writer) -> None:
        """Writes the days of set-up and tear-down: day, earliest start, what happens.

        :param writer: The writer of the front.
        """
        if not self.sheets.setup_days:
            return
        writer.gap(0.3)
        size = writer.size
        # Measured on the days themselves: an English date is longer than a German one
        days = [
            format_date(row.day, "EEE", locale=babel_locale()) + ", " + format_day(row.day)
            for row in self.sheets.setup_days
        ]
        bold = measuring_font("bold")
        day_width = max(bold.text_length(day, fontsize=size) for day in days) + size
        time_width = measuring_font("regular").text_length(_("ab 00:00"), fontsize=size) + size
        for row, day in zip(self.sheets.setup_days, days, strict=True):
            kind = _("Aufbau") if row.kind == ShiftDayKind.SETUP else _("Abbau")
            start = _("ab {time}").format(time=row.starts.strftime("%H:%M")) if row.starts else ""
            what = f"{kind}: {row.title}" if row.title else kind
            top = writer.y
            writer.y += size * LEADING
            baseline = writer.y - size * (LEADING - 1)
            if writer.page is not None:
                writer.page.insert_text(
                    (writer.left, baseline), day, fontname=FONT_NAMES["bold"], fontsize=size
                )
                writer.page.insert_text(
                    (writer.left + day_width, baseline),
                    start,
                    fontname=FONT_NAMES["regular"],
                    fontsize=size,
                )
            writer.y = top
            Writer(
                writer.page,
                self.fonts,
                writer.left + day_width + time_width,
                writer.width - day_width - time_width,
                top,
                size,
            ).lines(what)
            wrapped = wrap_all(what, "regular", size, writer.width - day_width - time_width)
            writer.y = top + max(len(wrapped), 1) * size * LEADING

    def _closing(self, page: pymupdf.Page | None, person: PersonSheet, size: float) -> float:
        """Writes thanks and sender at the bottom of the front, or measures them.

        :param page: The page, ``None`` to measure.
        :param person: The person.
        :param size: Font size.
        :return: Height of the closing text.
        """
        text = self.sheets.text(self.note.group, person, "closing")
        if not text:
            return 0.0
        width = self.width - 2 * MARGIN
        measure = Writer(None, self.fonts, MARGIN, width, 0, size)
        measure.lines(text, "bold")
        height = measure.y
        if page is not None:
            Writer(page, self.fonts, MARGIN, width, self.height - MARGIN - height, size).lines(
                text, "bold", color=self.note.accent
            )
        return height + size

    def front(self, person: PersonSheet) -> int:
        """Draws the front of a person in the largest font that fits.

        :param person: The person.
        :return: Number of the page.
        """
        size = START_SIZE
        while size > MIN_SIZE:
            bottom = self._front(None, person, size) + self._closing(None, person, size)
            if bottom <= self.height - MARGIN:
                break
            size -= SIZE_STEP
        page = self.new_page()
        self._front(page, person, size)
        self._closing(page, person, size)
        return page.number  # type: ignore[return-value]

    # --- Back ----------------------------------------------------------------------------

    def _back_head(self, page: pymupdf.Page | None, person: PersonSheet, more: bool) -> float:
        """Writes the head of a back: "Deine Einsätze" and the name.

        :param page: The page, ``None`` to measure.
        :param person: The person.
        :param more: A continued back.
        :return: The top of the content.
        """
        size = 15.0
        y = MARGIN + size
        title = _("Deine Einsätze") + (" · " + _("Fortsetzung") if more else "")
        if page is not None:
            name_width = measuring_font("regular").text_length(person.name, fontsize=9)
            self.fonts.display(
                page,
                (MARGIN, y),
                title,
                size,
                self.width - 2 * MARGIN - name_width - 6,
                self.note.accent,
                underline=True,
            )
            page.insert_text(
                (self.width - MARGIN - name_width, y),
                person.name,
                fontname=FONT_NAMES["regular"],
                fontsize=9,
                color=GREY,
            )
        return y + size * 0.6

    def _field(
        self, writer: Writer, icon: str, label: str, value: str, extra: str = "", big: float = 0
    ) -> None:
        """Writes one field of a duty: symbol and heading, then the value.

        :param writer: The writer.
        :param icon: Key of ``print_sheets.ICONS``.
        :param label: Heading, e.g. "Wo?".
        :param value: The value, bold.
        :param extra: Smaller line below, e.g. the hint of the area.
        :param big: Font size of the value, the running size without one.
        """
        writer.heading(label, self.note.accent, icon=icon)
        indent = writer.size * 1.35 * 1.35 if big else 0
        writer.lines(value or "–", "bold", size=big or None, indent=indent)
        if extra:
            writer.lines(extra, indent=indent, color=GREY)

    def _single(self, writer: Writer, duty: SheetDuty) -> None:
        """Writes the only duty of a person in four large fields.

        :param writer: The writer, with the large running size.
        :param duty: The duty.
        """
        big = writer.size * 1.45
        self._field(writer, "where", _("Wo?"), duty.where, duty.hint, big)
        when = weekday_day(duty.day) + (f"\n{duty.when}" if duty.when else "")
        self._field(writer, "when", _("Wann?"), when, big=big)
        what = duty.what + (" (" + _("vorläufig") + ")" if duty.tentative else "")
        leads = _("Verantwortlich: {names}").format(names=", ".join(duty.leads))
        self._field(writer, "what", _("Was?"), what, leads if duty.leads else "", big)
        if self.sheets.values.show_team and not duty.duty:
            self._field(
                writer,
                "team",
                _("Wer ist dabei?"),
                ", ".join(duty.team) or _("Nur du"),
                big=big,
            )

    def _block(self, writer: Writer, duty: SheetDuty) -> None:
        """Writes one duty of several as a compact block.

        :param writer: The writer.
        :param duty: The duty.
        """
        size = writer.size
        when = weekday_day(duty.day) + (f" · {duty.when}" if duty.when else "")
        if duty.tentative:
            when += " (" + _("vorläufig") + ")"
        writer.heading(when, self.note.accent, size=size * 1.25, icon="when")
        indent = size * 1.25 * 1.35
        rows: list[tuple[str, str, str]] = [("what", duty.what, "bold")]
        if duty.where or duty.hint:
            rows.append(("where", " · ".join(each for each in (duty.where, duty.hint) if each), ""))
        if duty.leads:
            rows.append(
                ("lead", _("Verantwortlich: {names}").format(names=", ".join(duty.leads)), "")
            )
        # A shift without others leaves the line out, "nur du" on every block only crowds the list
        if self.sheets.values.show_team and duty.team:
            rows.append(("team", _("Dabei: {names}").format(names=", ".join(duty.team)), ""))
        for icon, text, weight in rows:
            top = writer.y
            writer.lines(text, weight or "regular", indent=indent)
            if writer.page is not None:
                draw_icon(
                    writer.page,
                    (writer.left + size * 0.2, top + size * LEADING - size * (LEADING - 1)),
                    icon,
                    size * 0.9,
                    GREY,
                )

    def _footer(self, page: pymupdf.Page | None, person: PersonSheet) -> float:
        """Writes the pledges and "Fragen?" at the bottom of the first back, or measures them.

        :param page: The page, ``None`` to measure.
        :param person: The person.
        :return: Height used from the bottom margin up.
        """
        size = START_SIZE
        width = self.width - 2 * MARGIN
        measure = Writer(None, self.fonts, MARGIN, width, 0, size)
        self._footer_content(measure, person)
        height = measure.y
        if page is not None and height:
            writer = Writer(page, self.fonts, MARGIN, width, self.height - MARGIN - height, size)
            self._footer_content(writer, person)
        return height

    def _footer_content(self, writer: Writer, person: PersonSheet) -> None:
        """Writes pledges and contact.

        :param writer: The writer.
        :param person: The person.
        """
        values = self.sheets.values
        if person.pledges:
            writer.rule()
            writer.heading(_("Mitbringen"), self.note.accent, icon="bring")
            writer.lines("\n".join(person.pledges))
        if values.contact_name:
            writer.rule()
            writer.heading(_("Fragen?"), self.note.accent, icon="phone")
            contact = values.contact_name
            if values.contact_phone:
                contact += f", {values.contact_phone}"
            writer.lines(contact, "bold")

    def backs(self, person: PersonSheet) -> list[int]:
        """Draws the backs of a person: four fields for one duty, else a list over pages.

        :param person: The person.
        :return: Numbers of the pages.
        """
        footer = self._footer(None, person)
        bottom = self.height - MARGIN - footer
        width = self.width - 2 * MARGIN
        duties = list(person.duties)
        if len(duties) == 1:
            top = self._back_head(None, person, False)
            measure = Writer(None, self.fonts, MARGIN, width, top, 11.0)
            self._single(measure, duties[0])
            if measure.y <= bottom:
                page = self.new_page()
                writer = Writer(
                    page, self.fonts, MARGIN, width, self._back_head(page, person, False), 11.0
                )
                self._single(writer, duties[0])
                self._footer(page, person)
                return [page.number]  # type: ignore[list-item]
        pages: list[int] = []
        size = START_SIZE
        while duties and len(pages) < MAX_BACKS:
            page = self.new_page()
            first = not pages
            writer = Writer(
                page, self.fonts, MARGIN, width, self._back_head(page, person, not first), size
            )
            limit = bottom if first else self.height - MARGIN
            placed = 0
            for duty in duties:
                measure = Writer(None, self.fonts, MARGIN, width, writer.y, size)
                self._block(measure, duty)
                if placed and measure.y > limit:
                    break
                self._block(writer, duty)
                placed += 1
            duties = duties[placed:]
            if first:
                self._footer(page, person)
            pages.append(page.number)  # type: ignore[arg-type]
        if not pages:
            page = self.new_page()
            self._back_head(page, person, False)
            self._footer(page, person)
            pages.append(page.number)  # type: ignore[arg-type]
        return pages


def _leaves(front: int, backs: list[int]) -> list[Leaf]:
    """Groups the pages of one person into notes: front with the first back, then pairs.

    :param front: Page of the front.
    :param backs: Pages of the backs.
    :return: The notes of the person.
    """
    leaves = [Leaf(front, backs[0] if backs else None)]
    rest = backs[1:]
    for start in range(0, len(rest), 2):
        leaves.append(Leaf(rest[start], rest[start + 1] if start + 1 < len(rest) else None))
    return leaves


def render_info_sheets(
    sheets: SheetSet,
    people: list[PersonSheet],
    group: Group,
    *,
    sheet_format: SheetFormat = SheetFormat.A5_TWO_UP,
    duplex: bool = True,
    design: PrintDesign | None = None,
    image: bytes | None = None,
) -> bytes:
    """Draws the info sheets of some people as a PDF to print.

    :param sheets: The sheets of the project.
    :param people: The people to print, in order.
    :param group: The group.
    :param sheet_format: Two A5 on A4 landscape (default) or A4 single.
    :param duplex: Printed on both sides.
    :param design: Logo, colour and heading font of the group; ``None`` for none.
    :param image: Picture of the project as PNG or JPEG, ``None`` without.
    :return: The PDF.
    :raises PlanningError: for more notes than ``MAX_LEAVES``.
    """
    drawing = Drawing(sheets, NoteSheet(group, design or PrintDesign(), image))
    leaves: list[Leaf] = []
    for person in people:
        front = drawing.front(person)
        leaves.extend(_leaves(front, drawing.backs(person)))
        if len(leaves) > MAX_LEAVES:
            drawing.document.close()
            # Refused rather than cut: a cut print would still count as printed for everybody
            raise PlanningError(
                _(
                    "So viele Zettel passen nicht in ein PDF (höchstens {limit}). "
                    "Bitte nach Tag oder Bereich drucken."
                ).format(limit=MAX_LEAVES)
            )
    data = impose(drawing.document, leaves, sheet_format, duplex)
    drawing.document.close()
    return data


def preview_pages(
    sheets: SheetSet,
    person: PersonSheet,
    group: Group,
    design: PrintDesign,
    image: bytes | None,
    zoom: float = 1.5,
) -> list[bytes]:
    """Renders front and first back of one person as PNG, for the setup page.

    :param sheets: The sheets of the project.
    :param person: The person shown.
    :param group: The group.
    :param design: The print design.
    :param image: Picture of the project.
    :param zoom: Pixels per point.
    :return: PNG of the front and of the back.
    """
    drawing = Drawing(sheets, NoteSheet(group, design, image))
    pages = [drawing.front(person), drawing.backs(person)[0]]
    result = [
        drawing.document[number].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
        for number in pages
    ]
    drawing.document.close()
    return result


def image_bytes(store: FileStore, document: PlanningAttachment | None) -> bytes | None:
    """Reads the picture of the project for the front, as a small PNG.

    :param store: Storage of the instance.
    :param document: The photo, ``None`` without one.
    :return: The PNG, ``None`` without picture or when it cannot be read.
    """
    if document is None:
        return None
    return picture_png(store, file_key(document))


def document_for(
    store: FileStore,
    group: Group,
    sheets: SheetSet,
    people: list[PersonSheet],
    sheet_format: SheetFormat,
    duplex: bool,
    load_image: Callable[[], PlanningAttachment | None],
) -> bytes:
    """Draws the info sheets in the print design of the group, for the pages and the API.

    :param store: Storage of the instance, for logo, heading font and picture.
    :param group: The group.
    :param sheets: The sheets of the project.
    :param people: The people to print.
    :param sheet_format: A5 two-up or A4.
    :param duplex: Printed on both sides.
    :param load_image: Gives the photo of the project, if any.
    :return: The PDF.
    """
    return render_info_sheets(
        sheets,
        people,
        group,
        sheet_format=sheet_format,
        duplex=duplex,
        design=load_print_design(store, group),
        image=image_bytes(store, load_image()),
    )


def pdf_file_name(project: str, people: list[PersonSheet]) -> str:
    """Names the PDF for the download, with the name of the person when it holds one.

    :param project: Name of the project.
    :param people: The printed people.
    :return: E.g. "Infozettel Sommerfest.pdf".
    """
    suffix = f" {people[0].name}" if len(people) == 1 else ""
    return _("Infozettel {project}").format(project=project) + f"{suffix} {today().isoformat()}.pdf"


def own_document(
    db: Session,
    store: FileStore,
    ctx: GroupContext,
    project_id: uuid.UUID | None,
    sheet_format: SheetFormat,
    duplex: bool,
) -> tuple[bytes, str] | None:
    """Draws the own info sheet of the member asking, for "Meine Aufgaben" and the apps.

    :param db: Database session.
    :param store: Storage of the instance.
    :param ctx: Group context of a member.
    :param project_id: The project, ``None`` for every project not over in which the member has
        a shift or duty from today on.
    :param sheet_format: A5 two-up or A4.
    :param duplex: Printed on both sides.
    :return: PDF and file name, ``None`` when the member has no sheet there (or no membership).
    """
    if not ctx.is_member:
        return None
    if project_id is None:
        projects = list({entry.project.id: entry.project for entry in my_duties(db, ctx)}.values())
    else:
        project = db.get(PlanningProject, project_id)
        if project is None or project.group_id != ctx.group.id:
            return None
        projects = [project]
    target = pymupdf.open()
    names = []
    for project in projects:
        sheets = sheet_set(db, ctx.group, project)
        mine = own_sheets(db, ctx.group, sheets, ctx.membership.id)
        if not mine:
            continue
        image = sheet_image(db, sheets)
        data = document_for(
            store, ctx.group, sheets, mine, sheet_format, duplex, lambda image=image: image
        )
        with pymupdf.open(stream=data, filetype="pdf") as part:
            target.insert_pdf(part)
        names.append(project.name)
    if not names:
        target.close()
        return None
    data = target.tobytes(garbage=3, deflate=True)
    target.close()
    name = _("Infozettel {project}").format(project=names[0] if len(names) == 1 else ctx.group.name)
    return data, f"{name}.pdf"
