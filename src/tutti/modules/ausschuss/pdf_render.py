# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the agenda and the minutes of a committee meeting as an A4 PDF with PyMuPDF (#599).

The layout takes the print design of the group like the loan slip: the letterhead with logo,
group name and title in the heading font and the primary colour (``loans.slip_render.draw_head``),
the page writer, the lines to sign and the footer with the page number are the ones of the slip.
This file adds what a meeting needs:

- the facts of the meeting (day and time, place, online link, chair, who keeps the minutes) and
  the attendance (minutes) or the invitation of the line-up (agenda);
- numbered rubrics with their items (``1.1``, ``1.2``, ...), each with its preparation and, in the
  minutes, its result; Markdown becomes paragraphs, lists, bold and italic (``pdf_text``). The
  people responsible for the tasks of an item are bold in the primary colour;
- the building blocks (dates and birthdays, #596) of a rubric, if the snapshot holds them;
- at the end of the minutes the table of all tasks and decisions, then "Zurückgestellt" and
  "Gewünschte Themen" (#598), and, on request, lines to sign;
- the watermark "Entwurf" behind every page of minutes that are not closed and "Nicht unterzeichnet"
  while they wait for signatures; signatures are drawn at the lines to sign (#756) with name, role,
  time and, at the end, the checksum.

``render`` works on the plain document ``minutes.minutes`` returns, already free of confidential
entries where the reader may not see them: this file decides nothing about rights.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pymupdf
from babel.dates import format_date

from tutti.clock import to_local
from tutti.i18n import N_, _, babel_locale, format_moment, format_money
from tutti.i18n import format_day as localized_day
from tutti.labels.render import FONT_NAMES, PT_PER_MM, measuring_font, wrap_all
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    RULE,
    SIGN_GUTTER,
    SIGN_ROW_GAP,
    SIGN_SPACE,
    SIZES,
    Writer,
    draw_footers,
    draw_head,
)
from tutti.models import CommitteeTaskStatus, DecisionResult
from tutti.modules.ausschuss.assembly_views import elections_names
from tutti.modules.ausschuss.pdf_text import (
    RGB,
    Piece,
    Run,
    markdown_blocks,
    wrap_runs,
)
from tutti.modules.ausschuss.quorum import (
    DEFAULT_SIGNATURE_LINES,
    MAJORITY_LABELS,
    SIGNATURE_ROLE_LABELS,
)
from tutti.modules.ausschuss.signature_drawing import (
    ARGUMENTS,
    drawing_bounds,
    drawing_commands,
)
from tutti.modules.ausschuss.tasks import TASK_STATUS_LABELS
from tutti.print_design import BLACK
from tutti.project_links.kinds import ProjectStand

AGENDA = "agenda"
MINUTES = "minutes"
# Font sizes: text of the items, small print, heading of a rubric, title of the meeting
BODY = 10.0
SMALL = 8.5
RUBRIC_SIZE = 13.0
TITLE_SIZE = 15.0
# Line height relative to the font size
LEADING = 1.38
# Width of the column with the number of an item, and the indent of a level of a list
NUMBER_WIDTH = 30.0
LIST_INDENT = 14.0
# Label column of the facts: the longest label ("Anwesende Stimmberechtigte", bold 9 pt)
# measures 47.1 mm and 6 pt stay free beside it, so 50 mm keeps every word whole
FACT_LABEL_WIDTH = 50 * PT_PER_MM
# Slant of italic text, which Inter has no cut for
SLANT = -0.2
# Colours: the mark of confidential items, the watermark
CONFIDENTIAL_RGB = (0.62, 0.1, 0.1)
WATERMARK_RGB = (0.86, 0.86, 0.86)
WATERMARK_SIZE = 110.0
# Longest the watermark may be along its diagonal, in points; a longer word is set smaller
WATERMARK_LENGTH = 760.0
# Texts of the sheet are marked and translated while it is drawn
TASKS_HEADING = N_("Aufgaben")
DECISIONS_HEADING = N_("Beschlüsse")
DEFERRED_HEADING = N_("Zurückgestellt")
WANTED_HEADING = N_("Gewünschte Themen")
ELECTIONS_HEADING = N_("Wahlen")


@dataclass(frozen=True)
class Cell:
    """A cell of a table.

    :param text: The text, wrapped in the column; ``\\n`` starts a new line.
    :param bold: Bold weight.
    :param color: Colour, ``None`` for black.
    """

    text: str
    bold: bool = False
    color: RGB | None = None


@dataclass(frozen=True)
class PdfSheet:
    """What the head and the footer read: the ``Sheet`` of the slip for a meeting.

    :param title: Heading of the sheet ("Tagesordnung" or "Protokoll").
    :param group_name: Name of the group.
    :param logo: Logo as PNG, ``None`` without one.
    :param created_on: Day the sheet is drawn.
    :param color: Primary colour of the group.
    :param heading_font: Heading font as TrueType, ``None`` for bold Inter.
    :param notes: Not used by the committee PDF; part of the ``Sheet`` interface.
    """

    title: str
    group_name: str
    logo: bytes | None
    created_on: date
    color: RGB
    heading_font: bytes | None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PdfSignature:
    """A valid signature under the minutes, as the lines to sign print it (#756).

    :param role: ``chair``, ``minutes`` or ``other``.
    :param label: German label of the line.
    :param person: Who signed.
    :param signed_at: When, as stored (UTC).
    :param drawn: Whether it was drawn; ``False`` for a plain confirmation.
    :param drawing: The checked path to draw into the line; empty prints no drawing (the mail, an
        assistant, a confirmation).
    :param on_device_name: Whose device it was signed on ("am Gerät von …"), ``None`` otherwise.
    :param snapshot_sha256: Checksum of the snapshot that was signed.
    """

    role: str
    label: str
    person: str
    signed_at: datetime
    drawn: bool
    drawing: str
    on_device_name: str | None
    snapshot_sha256: str


@dataclass(frozen=True)
class RenderOptions:
    """The layout choices of one PDF.

    :param hide_empty: Leave out rubrics without content.
    :param omit_preparation: Leave out the preparation of the items.
    :param signature_lines: Add lines for the signatures at the end of the minutes; which lines
        and in which order the rules of the meeting say (``meeting.rules.signature_lines``, #754).
    :param draft: Draw the watermark "Entwurf".
    :param unsigned: Draw the watermark "Nicht unterzeichnet": the minutes wait for signatures.
    :param confidential: The PDF holds confidential items: mark them and warn on the first page.
    """

    hide_empty: bool = False
    omit_preparation: bool = False
    signature_lines: bool = False
    draft: bool = False
    unsigned: bool = False
    confidential: bool = False


@dataclass
class Content:
    """Everything one PDF is drawn from.

    :param kind: ``agenda`` or ``minutes``.
    :param document: The minutes as ``minutes.minutes`` returns them.
    :param sheet: Head and footer.
    :param options: Layout choices.
    :param invited: Names of the attendance list for the invitation of an agenda.
    :param signatures: The valid signatures of minutes in ``signing`` or ``final`` (#756).
    """

    kind: str
    document: dict[str, Any]
    sheet: PdfSheet
    options: RenderOptions
    invited: Sequence[str] = field(default_factory=list)
    signatures: Sequence[PdfSignature] = field(default_factory=list)


def stand_summary(snapshot: dict[str, Any] | None) -> str:
    """Writes the state of a project taken over in one line, e.g. "Getränke 12/15; 3 von 5 …".

    :param snapshot: ``status_snapshot`` of a link, ``None`` when no state was taken over.
    :return: The progress of the checklists, the tasks done and the next milestone; empty without a
        state or for a layout that cannot be read.
    """
    if not snapshot:
        return ""
    try:
        stand = ProjectStand.from_json(snapshot)
    except (KeyError, TypeError, ValueError, AttributeError):
        return ""
    parts = [f"{each.name} {each.checked}/{each.total}" for each in stand.checklists]
    if stand.tasks_total:
        parts.append(
            _("{done} von {total} Aufgaben erledigt").format(
                done=stand.tasks_done, total=stand.tasks_total
            )
        )
    if stand.next_milestones:
        milestone = stand.next_milestones[0]
        parts.append(
            _("nächster Meilenstein {name} ({day})").format(
                name=milestone.name, day=localized_day(milestone.due_on)
            )
        )
    return "; ".join(parts)


def _day(value: str | None) -> date | None:
    """Reads a day of the snapshot.

    :param value: ISO text, may be ``None``.
    :return: The day, ``None`` without one.
    """
    return date.fromisoformat(value[:10]) if value else None


def _clock(value: str | None) -> str:
    """Cuts a time of the snapshot to hours and minutes.

    :param value: ``HH:MM:SS`` or ``None``.
    :return: ``HH:MM``, empty without a time.
    """
    return value[:5] if value else ""


def _meeting_time(meeting: dict[str, Any]) -> str:
    """Writes the day and the time of the meeting.

    :param meeting: The ``meeting`` part of the document.
    :return: E.g. "Mittwoch, 12.05.2027, 19:30–21:30 Uhr".
    """
    day = _day(meeting["day"])
    text = ""
    if day is not None:
        text = f"{format_date(day, 'EEEE', locale=babel_locale())}, {localized_day(day)}"
    start, end = _clock(meeting.get("starts_at")), _clock(meeting.get("ends_at"))
    if start:
        times = f"{start}–{end}" if end else start
        text += ", " + _("{times} Uhr").format(times=times)
    return text


def _money(value: str | None) -> str:
    """Formats an amount of a decision.

    :param value: Decimal as text, ``None`` without an amount.
    :return: The amount with the euro sign, empty without one.
    """
    return format_money(Decimal(value)) if value else ""


class Drawing:
    """Draws one PDF top to bottom on pages of the slip writer."""

    def __init__(self, content: Content) -> None:
        """Starts the first page.

        :param content: What to draw.
        """
        self.content = content
        self.options = content.options
        self.document = pymupdf.open()
        self.writer = Writer(self.document, content.sheet)
        self.accent = content.sheet.color
        self.labels: dict[str, str] = {}
        self.tasks_of: dict[str, list[dict[str, Any]]] = {}
        self.links_of: dict[str, list[dict[str, Any]]] = {}

    # --- Primitives -------------------------------------------------------------------------

    def new_page(self) -> None:
        """Starts a new page."""
        self.writer.ensure(PAGE_HEIGHT)

    def gap(self, points: float) -> None:
        """Leaves room, never at the top of a page.

        :param points: Height.
        """
        if self.writer.y > MARGIN:
            self.writer.y += points

    def line(
        self,
        pieces: Sequence[Piece],
        x: float,
        size: float,
        color: RGB,
    ) -> None:
        """Draws the pieces of one line on the current baseline.

        :param pieces: The pieces with their offset.
        :param x: Left edge of the line.
        :param size: Font size.
        :param color: Colour of pieces without their own.
        """
        page = self.writer.page
        for piece in pieces:
            if not piece.text.strip():
                continue
            point = (x + piece.x, self.writer.y)
            morph = (pymupdf.Point(*point), pymupdf.Matrix(1, 0, SLANT, 1, 0, 0))
            page.insert_text(
                point,
                piece.text,
                fontname=FONT_NAMES["bold" if piece.bold else "regular"],
                fontsize=size,
                color=piece.color or color,
                morph=morph if piece.italic else None,
            )

    def paragraph(
        self,
        runs: tuple[Run, ...],
        x: float,
        width: float,
        size: float = BODY,
        color: RGB = BLACK,
        bullet: str = "",
        keep: int = 1,
        keep_end: int = 1,
    ) -> None:
        """Writes wrapped text, over as many pages as it needs.

        :param runs: The text in pieces of one style.
        :param x: Left edge.
        :param width: Available width.
        :param size: Font size.
        :param color: Colour of the text.
        :param bullet: Mark at the first line, drawn left of ``x``.
        :param keep: Lines that stay together at the start (the paragraph moves on when they do
            not fit).
        :param keep_end: Lines that stay together at the end, so a page does not start with the
            last line of a paragraph alone (a widow); ``1`` allows it.
        """
        lines = wrap_runs(runs, size, width)
        leading = size * LEADING
        for number, pieces in enumerate(lines):
            if number == 0:
                self.writer.ensure(leading * min(keep, len(lines)))
            elif keep_end > 1 and number == len(lines) - keep_end and number >= keep:
                self.writer.ensure(leading * keep_end)
            else:
                self.writer.ensure(leading)
            self.writer.y += leading
            if number == 0 and bullet:
                self.writer.text(
                    x - 12 - max(0, len(bullet) - 1) * 3, bullet, "regular", size, 20, color
                )
            self.line(pieces, x, size, color)

    def text_blocks(
        self, text: str | None, x: float, width: float, size: float = BODY, color: RGB = BLACK
    ) -> None:
        """Writes a Markdown text as paragraphs, lists and headings.

        :param text: The Markdown source.
        :param x: Left edge.
        :param width: Available width.
        :param size: Font size.
        :param color: Colour of the text.
        """
        for block in markdown_blocks(text):
            indent = LIST_INDENT * (block.depth + (1 if block.kind == "item" else 0))
            self.paragraph(
                block.runs, x + indent, width - indent, size, color, bullet=block.bullet, keep=2
            )
            self.writer.y += size * (0.25 if block.kind == "item" else 0.5)

    def label(self, text: str, x: float) -> None:
        """Writes a small grey label above a block of text.

        :param text: The label.
        :param x: Left edge.
        """
        self.writer.ensure(SMALL * LEADING * 3)
        self.writer.y += SMALL * LEADING
        self.writer.text(x, text, "bold", SMALL, CONTENT_WIDTH, GREY)

    def heading(self, text: str, size: float = RUBRIC_SIZE) -> None:
        """Writes a heading in the heading font of the group with a thin line below.

        :param text: The heading.
        :param size: Font size.
        """
        self.writer.ensure(size * 5)
        self.gap(size * 1.1)
        self.writer.y += size
        self.writer.display(text, size, CONTENT_WIDTH, self.accent)
        self.writer.y += 4
        self.writer.rule(self.accent)
        self.writer.y += 2

    # --- Facts and attendance -----------------------------------------------------------------

    def fact(self, label: str, value: str, color: RGB = BLACK, bold: bool = False) -> None:
        """Writes a fact: a label on the left, the wrapped value beside it.

        :param label: The label.
        :param value: The value; nothing is written for an empty one.
        :param color: Colour of the value.
        :param bold: Bold weight of the value.
        """
        if not value:
            return
        x = MARGIN + FACT_LABEL_WIDTH
        label_size = SMALL + 0.5
        # The label wraps inside its column instead of being cut off ("Anwesende Stimmberechtigte")
        label_lines = wrap_runs((Run(label, True),), label_size, FACT_LABEL_WIDTH - 6)
        lines = wrap_runs((Run(value, bold),), BODY, CONTENT_WIDTH - FACT_LABEL_WIDTH)
        self.writer.ensure(BODY * LEADING * min(2, max(len(lines), len(label_lines))))
        for number in range(max(len(lines), len(label_lines))):
            if number:
                self.writer.ensure(BODY * LEADING)
            self.writer.y += BODY * LEADING
            if number < len(label_lines):
                self.line(label_lines[number], MARGIN, label_size, GREY)
            if number < len(lines):
                self.line(lines[number], x, BODY, color)

    def head_block(self) -> None:
        """Draws the letterhead, the title of the meeting and the facts."""
        content = self.content
        meeting = content.document["meeting"]
        draw_head(self.writer, content.sheet)
        if self.options.confidential:
            self.writer.y -= 3
            self.paragraph(
                (
                    Run(
                        _("Vollständige Fassung mit vertraulichen Punkten, nicht weitergeben."),
                        True,
                    ),
                ),
                MARGIN,
                CONTENT_WIDTH,
                SMALL + 0.5,
                CONFIDENTIAL_RGB,
            )
            self.writer.y += 4
        self.writer.y += TITLE_SIZE
        self.writer.text(
            MARGIN,
            meeting["title"]
            or (_("Mitgliederversammlung") if self.assembly else _("Ausschusssitzung")),
            "bold",
            TITLE_SIZE,
            CONTENT_WIDTH,
        )
        self.writer.y += 8
        self.fact(_("Termin"), _meeting_time(meeting))
        self.fact(_("Ort"), meeting.get("location") or "")
        self.fact(_("Online"), meeting.get("online_url") or "")
        if self.assembly:
            self.fact(_("Einberufung"), self.convening())
        self.fact(
            _("Versammlungsleitung") if self.assembly else _("Sitzungsleitung"),
            meeting.get("chair") or "",
        )
        self.fact(_("Protokoll"), meeting.get("minutes_by") or "")
        if meeting.get("imported"):
            self.fact(_("Übernommen"), _("Protokoll aus der Zeit vor Tutti"))
        if content.kind == AGENDA:
            self.fact(_("Eingeladen"), ", ".join(content.invited))
        elif self.assembly:
            self.heads()
            self.quorum()
        else:
            self.attendance()
            self.quorum()

    @property
    def assembly(self) -> bool:
        """Tells whether the document is the minutes of a general meeting (#755).

        :return: ``True`` for the kind ``general_assembly``.
        """
        return self.content.document["meeting"].get("kind") == "general_assembly"

    def convening(self) -> str:
        """Writes how a general meeting was called: ordinary or extraordinary, day and form.

        :return: E.g. "ordentlich, eingeladen am 28.04.2027 (Amtsblatt)".
        """
        details = self.content.document["meeting"].get("assembly") or {}
        text = _("außerordentlich") if details.get("extraordinary") else _("ordentlich")
        published = _day(details.get("published_on"))
        if published is not None:
            text += ", " + _("eingeladen am {day}").format(day=localized_day(published))
            if details.get("notice_form"):
                text += f" ({details['notice_form']})"
        return text

    def heads(self) -> None:
        """Writes the number of people entitled to vote and of guests instead of a list of names."""
        details = self.content.document["meeting"].get("assembly") or {}
        if details.get("voters_present") is not None:
            self.fact(_("Anwesende Stimmberechtigte"), str(details["voters_present"]))
        if details.get("guests") is not None:
            self.fact(_("Gäste"), str(details["guests"]))

    def quorum(self) -> None:
        """Writes whether the committee was quorate, as it was found when the minutes were closed.

        Nothing is written for minutes without a quorum (taken over, or closed before #754).
        """
        quorum = self.content.document["meeting"].get("quorum")
        if not quorum:
            return
        counted = _("{present} von {members}").format(
            present=quorum["present"], members=quorum["members"]
        )
        if self.assembly:
            # A general meeting counts heads: "x von x" would say nothing
            counted = _("{present} Stimmberechtigte").format(present=quorum["present"])
        if quorum["mode"] == "any" and self.assembly:
            text = _("festgestellt, ohne Rücksicht auf die Zahl")
        elif quorum["mode"] == "any":
            text = _("festgestellt, ohne Rücksicht auf die Zahl ({counted})").format(
                counted=counted
            )
        elif quorum["met"]:
            text = _("festgestellt ({counted})").format(counted=counted)
        else:
            text = _("nicht festgestellt ({counted}, nötig {required})").format(
                counted=counted, required=quorum["required"]
            )
        self.fact(_("Beschlussfähig"), text, BLACK if quorum["met"] else CONFIDENTIAL_RGB, True)

    def attendance(self) -> None:
        """Writes who took part, by kind: present, online, excused, guests, absent."""
        groups = (
            ("present", _("Anwesend")),
            ("online", _("Online")),
            ("excused", _("Entschuldigt")),
            ("guest", _("Gäste")),
            ("absent", _("Abwesend")),
        )
        people = self.content.document["attendance"]
        for status, label in groups:
            names = [
                entry["name"] for entry in people if entry["status"] == status and entry["name"]
            ]
            self.fact(label, ", ".join(names))

    # --- Rubrics and items --------------------------------------------------------------------

    def numbering(self) -> None:
        """Works out the shown rubrics, the numbers of their items and the tasks of each item."""
        document = self.content.document
        for task in document["tasks"]:
            if task.get("item_id"):
                self.tasks_of.setdefault(str(task["item_id"]), []).append(task)
        for link in document.get("links", []):
            self.links_of.setdefault(str(link["item_id"]), []).append(link)
        self.shown = [section for section in document["sections"] if not self._hidden(section)]
        for rubric, section in enumerate(self.shown, start=1):
            for index, item in enumerate(section["items"], start=1):
                self.labels[str(item["id"])] = f"{rubric}.{index}"

    def _has_blocks(self, section: dict[str, Any]) -> bool:
        """Tells whether the building blocks of a rubric show something.

        :param section: The rubric.
        :return: ``True`` with dates or birthdays in a block the rubric holds.
        """
        document = self.content.document
        return bool(
            ("appointments" in section["blocks"] and document["appointments"])
            or ("birthdays" in section["blocks"] and document["birthdays"])
        )

    def _shows_elections(self, section: dict[str, Any]) -> bool:
        """Tells whether an empty rubric is the point "Wahlen" whose results follow below.

        :param section: The rubric.
        :return: ``True`` in the minutes of a general meeting with election results.
        """
        if self.content.kind != MINUTES or not self.assembly:
            return False
        if not self.content.document.get("elections"):
            return False
        return section["name"].lower() in elections_names()

    def _hidden(self, section: dict[str, Any]) -> bool:
        """Tells whether a rubric is left out for being empty.

        :param section: The rubric.
        :return: ``True`` with the option on and neither items nor blocks to show.
        """
        return self.options.hide_empty and not section["items"] and not self._has_blocks(section)

    def rubric(self, number: int, section: dict[str, Any]) -> None:
        """Draws a rubric with its items and blocks.

        :param number: Number of the rubric, from 1.
        :param section: The rubric.
        """
        self.heading(f"{number}  {section['name']}")
        for item in section["items"]:
            self.item(item)
        if "appointments" in section["blocks"]:
            self.appointments()
        if "birthdays" in section["blocks"]:
            self.birthdays()
        if not section["items"] and not self._has_blocks(section):
            self.writer.y += BODY * LEADING
            if self._shows_elections(section):
                self.writer.text(
                    MARGIN + NUMBER_WIDTH,
                    _("Die Ergebnisse stehen im Abschnitt „Wahlen“ weiter unten."),
                    "regular",
                    BODY,
                    CONTENT_WIDTH - NUMBER_WIDTH,
                    GREY,
                )
            else:
                self.writer.text(MARGIN + NUMBER_WIDTH, "–", "regular", BODY, 20, GREY)

    def item(self, item: dict[str, Any]) -> None:
        """Draws an item: number and title, preparation, result and its tasks.

        :param item: The item with its ``preparation`` and ``result``.
        """
        x = MARGIN + NUMBER_WIDTH
        width = CONTENT_WIDTH - NUMBER_WIDTH
        self.writer.ensure(BODY * LEADING * 4)
        self.gap(BODY * 0.7)
        number = self.labels[str(item["id"])]
        title_lines = wrap_runs((Run(item["title"], True),), BODY + 0.5, width)
        for index, pieces in enumerate(title_lines):
            self.writer.ensure(BODY * LEADING)
            self.writer.y += (BODY + 0.5) * LEADING
            if index == 0:
                self.writer.text(MARGIN, number, "bold", BODY + 0.5, NUMBER_WIDTH, self.accent)
            self.line(pieces, x, BODY + 0.5, BLACK)
        if item.get("confidential"):
            self.writer.y += SMALL * LEADING
            self.writer.text(
                x, _("vertraulich").upper(), "bold", SMALL - 1, width, CONFIDENTIAL_RGB
            )
        if item.get("preparation") and not self.options.omit_preparation:
            self.label(_("Vorbereitung"), x)
            self.text_blocks(item["preparation"], x, width, BODY - 0.5, (0.25, 0.25, 0.25))
        if self.content.kind == MINUTES:
            if item.get("result"):
                self.label(_("Ergebnis"), x)
                self.text_blocks(item["result"], x, width)
            if item.get("outcome") == "deferred":
                self.writer.y += BODY * LEADING
                self.writer.text(x, _("Zurückgestellt"), "bold", BODY, width, self.accent)
            self.item_projects(str(item["id"]), x, width)
        self.item_tasks(str(item["id"]), x, width)

    def item_projects(self, item_id: str, x: float, width: float) -> None:
        """Lists the projects of an item with the state that was taken over (#772).

        The text taken over stands in the result already; this shows which project it is about and
        the progress at the time, as the snapshot holds it.

        :param item_id: Id of the item.
        :param x: Left edge.
        :param width: Available width.
        """
        found = self.links_of.get(item_id, [])
        if not found:
            return
        self.label(_("Projekte"), x)
        for link in found:
            runs = [Run(str(link.get("label") or ""), True)]
            if link.get("taken_at"):
                taken = _day(str(link["taken_at"])[:10])
                if taken is not None:
                    runs.append(
                        Run(" (" + _("Stand vom {day}").format(day=localized_day(taken)) + ")")
                    )
            summary = stand_summary(link.get("status_snapshot"))
            if summary:
                runs.append(Run(": " + summary))
            self.paragraph(tuple(runs), x + LIST_INDENT, width - LIST_INDENT, bullet="•")
            self.writer.y += 1.5

    def item_tasks(self, item_id: str, x: float, width: float) -> None:
        """Lists the tasks of an item, the people responsible bold in the primary colour.

        :param item_id: Id of the item.
        :param x: Left edge.
        :param width: Available width.
        """
        found = self.tasks_of.get(item_id, [])
        if not found:
            return
        self.label(_(TASKS_HEADING), x)
        for task in found:
            runs: list[Run] = []
            names = self.people(task)
            if names:
                runs.append(Run(names, True, False, self.accent))
                runs.append(Run(": "))
            runs.append(Run(task["title"]))
            due = _day(task.get("due_on"))
            if due is not None:
                runs.append(Run(" (" + _("bis {day}").format(day=localized_day(due)) + ")"))
            self.paragraph(tuple(runs), x + LIST_INDENT, width - LIST_INDENT, bullet="•")
            self.writer.y += 1.5

    @staticmethod
    def people(task: dict[str, Any]) -> str:
        """Writes the people responsible for a task.

        :param task: The task with its ``assignees``.
        :return: Names separated by commas, "?" behind a tentative one.
        """
        return ", ".join(
            f"{each['name']}{' ?' if each.get('tentative') else ''}"
            for each in task.get("assignees", [])
            if each.get("name")
        )

    # --- Building blocks ----------------------------------------------------------------------

    def appointments(self) -> None:
        """Lists the dates of the building block "Termine und Einladungen"."""
        rows = self.content.document["appointments"]
        if not rows:
            return
        x = MARGIN + NUMBER_WIDTH
        self.label(_("Termine und Einladungen"), x)
        for row in rows:
            day, end = _day(row.get("starts_on")), _day(row.get("ends_on"))
            when = localized_day(day) if day else ""
            if end and end != day:
                when += f" – {localized_day(end)}"
            start = _clock(row.get("starts_at"))
            if start:
                when += f", {start}"
            status = _appointment_status(row.get("status"))
            parts = [part for part in (when, row.get("location"), row.get("host"), status) if part]
            runs = (Run(row["title"], True), Run("  " + " · ".join(parts)))
            self.paragraph(
                runs, x + LIST_INDENT, CONTENT_WIDTH - NUMBER_WIDTH - LIST_INDENT, bullet="•"
            )

    def birthdays(self) -> None:
        """Lists the birthdays of the building block "Geburtstage"."""
        rows = self.content.document["birthdays"]
        if not rows:
            return
        x = MARGIN + NUMBER_WIDTH
        self.label(_("Geburtstage"), x)
        for row in rows:
            day = _day(row.get("day"))
            parts = [
                localized_day(day) if day else "",
                _("{age} Jahre").format(age=row["age"]) if row.get("age") else "",
                _money(row.get("gift_amount"))
                and _("Geschenk {amount}").format(amount=_money(row.get("gift_amount"))),
            ]
            runs = (
                Run(row["name"], True),
                Run("  " + " · ".join(part for part in parts if part)),
            )
            self.paragraph(
                runs, x + LIST_INDENT, CONTENT_WIDTH - NUMBER_WIDTH - LIST_INDENT, bullet="•"
            )

    # --- Tables -------------------------------------------------------------------------------

    def table(
        self,
        headings: Sequence[str],
        shares: Sequence[float],
        rows: Sequence[Sequence[Cell]],
        size: float = 9.0,
    ) -> None:
        """Draws a table, the head again on every page; long cells run on over pages.

        :param headings: Title of each column.
        :param shares: Share of the content width of each column.
        :param rows: The rows, one ``Cell`` per column.
        :param size: Font size.
        """
        edges, x = [], MARGIN
        for share in shares:
            edges.append(x)
            x += CONTENT_WIDTH * share
        leading = size * 1.3

        def draw_head() -> None:
            self.writer.y += size
            for edge, share, title in zip(edges, shares, headings, strict=True):
                self.writer.text(edge, title, "bold", size, CONTENT_WIDTH * share - 6, GREY)
            self.writer.y += size * 0.5
            self.writer.rule(GREY)
            self.writer.y += 2

        self.writer.ensure(leading * 4)
        draw_head()
        for row in rows:
            cells = [
                wrap_runs(
                    (Run(cell.text, cell.bold, False, cell.color),), size, CONTENT_WIDTH * share - 8
                )
                for cell, share in zip(row, shares, strict=True)
            ]
            total = max(1, *(len(lines) for lines in cells))
            start = 0
            while start < total:
                room = int((self.writer.bottom - self.writer.y - 4) // leading)
                if room < min(total - start, 2):
                    self.new_page()
                    draw_head()
                    continue
                take = min(total - start, room)
                top = self.writer.y
                for edge, lines in zip(edges, cells, strict=True):
                    for offset, pieces in enumerate(lines[start : start + take]):
                        self.writer.y = top + (offset + 1) * leading
                        self.line(pieces, edge, size, BLACK)
                self.writer.y = top + take * leading
                start += take
                if start < total:
                    self.new_page()
                    draw_head()
            self.writer.y += 4
            self.writer.rule(RULE)

    def task_table(self) -> None:
        """Draws the table of all tasks: title, item, people, deadline and status."""
        tasks = self.content.document["tasks"]
        if not tasks:
            return
        self.heading(_(TASKS_HEADING))
        rows = []
        for task in tasks:
            status = CommitteeTaskStatus(task["status"])
            due = _day(task.get("due_on"))
            rows.append(
                [
                    Cell(task["title"]),
                    Cell(self.labels.get(str(task.get("item_id")), "")),
                    Cell(self.people(task), True, self.accent),
                    Cell(localized_day(due) if due else "–"),
                    Cell(str(TASK_STATUS_LABELS[status])),
                ]
            )
        self.table(
            [_("Aufgabe"), _("Punkt"), _("Personen"), _("Frist"), _("Status")],
            (0.36, 0.08, 0.27, 0.14, 0.15),
            rows,
        )

    def election_table(self) -> None:
        """Draws the results of the elections of a general meeting: office, candidates with votes,
        the elected person and whether they accepted (#755).
        """
        elections = self.content.document.get("elections") or []
        if not elections:
            return
        self.heading(_(ELECTIONS_HEADING))
        answers = {True: _("Ja"), False: _("Nein"), None: _("offen")}
        rows = []
        for election in elections:
            candidates = [
                f"{each['name']}" + ("" if each.get("votes") is None else f" ({each['votes']})")
                for each in election["candidates"]
            ]
            elected = [each["name"] for each in election["candidates"] if each.get("elected")]
            office = election["office"]
            if election.get("by_election"):
                office += "\n" + _("Ersatzwahl")
            start = _day(election.get("term_starts_on"))
            if start is not None:
                office += "\n" + _("Amtszeit ab {day}").format(day=localized_day(start))
            rows.append(
                [
                    Cell(office, True),
                    Cell("\n".join(candidates) or "–"),
                    Cell(", ".join(elected) or "–", True, self.accent),
                    Cell(str(answers[election.get("accepted")])),
                ]
            )
        self.table(
            [_("Amt"), _("Kandidaten (Stimmen)"), _("Gewählt"), _("Angenommen")],
            (0.28, 0.34, 0.24, 0.14),
            rows,
        )

    def decision_table(self) -> None:
        """Draws the table of the decisions: number, item, text, result, votes and amount."""
        decisions = self.content.document["decisions"]
        if not decisions:
            return
        self.heading(_(DECISIONS_HEADING))
        results = {
            DecisionResult.ACCEPTED: _("Angenommen"),
            DecisionResult.REJECTED: _("Abgelehnt"),
        }
        rows = []
        for decision in decisions:
            text = decision["text"]
            if decision.get("condition"):
                text += "\n" + _("Bedingung: {condition}").format(condition=decision["condition"])
            notes = self.decision_notes(decision)
            if notes:
                text += "\n" + notes
            votes = [decision.get(key) for key in ("votes_yes", "votes_no", "votes_abstain")]
            rows.append(
                [
                    Cell(decision.get("number") or "", True),
                    Cell(self.labels.get(str(decision.get("item_id")), "")),
                    Cell(text),
                    Cell(str(results[DecisionResult(decision["result"])])),
                    Cell(" / ".join("–" if vote is None else str(vote) for vote in votes)),
                    Cell(_money(decision.get("amount"))),
                ]
            )
        self.table(
            [
                _("Nr."),
                _("Punkt"),
                _("Beschluss"),
                _("Ergebnis"),
                _("Ja / Nein / Enth."),
                _("Betrag"),
            ],
            (0.13, 0.07, 0.32, 0.14, 0.18, 0.16),
            rows,
        )

    @staticmethod
    def decision_notes(decision: dict[str, Any]) -> str:
        """Names how a decision was reached: the majority, the deciding vote, a missing quorum.

        :param decision: The decision of the snapshot; old snapshots lack the fields.
        :return: One line, empty when there is nothing to note (a simple majority without a
            deciding vote, quorate or unknown).
        """
        notes = []
        if decision.get("kind") == "discharge":
            body = decision.get("discharge_body")
            notes.append(_("Entlastung: {body}").format(body=body) if body else _("Entlastung"))
        if decision.get("kind") == "bylaw_change":
            notes.append(
                _("Satzungsänderung")
                + (", " + _("angekündigt") if decision.get("announced") else "")
            )
        majority = decision.get("majority")
        counted = decision.get("votes_yes") is not None or decision.get("votes_no") is not None
        # Snapshots closed before #754 carry no majority: nothing is claimed for them
        if majority is not None and (majority != "simple" or counted):
            notes.append(_("Mehrheit: {majority}").format(majority=MAJORITY_LABELS[majority]))
        casting = decision.get("casting_vote") or {}
        if casting.get("used"):
            results = {
                DecisionResult.ACCEPTED: _("angenommen"),
                DecisionResult.REJECTED: _("abgelehnt"),
            }
            notes.append(
                _("Stichentscheid der Leitung: {result}").format(
                    result=results[DecisionResult(casting["result"])]
                )
            )
        if decision.get("quorate") is False:
            notes.append(_("Gremium nicht beschlussfähig"))
        return " · ".join(str(note) for note in notes)

    def topic_list(self, heading: str, topics: list[dict[str, Any]]) -> None:
        """Lists topics of the store: title, rubric, who asked and the wished day.

        :param heading: Heading of the list.
        :param topics: The topics; nothing is drawn without any.
        """
        if not topics:
            return
        self.heading(heading)
        width = CONTENT_WIDTH - LIST_INDENT
        for topic in topics:
            wanted = _day(topic.get("wanted_for"))
            parts = [
                topic.get("rubric") or "",
                _("von {name}").format(name=topic["requested_by"])
                if topic.get("requested_by")
                else "",
                _("gewünscht für {day}").format(day=localized_day(wanted)) if wanted else "",
            ]
            runs = (
                Run(topic["title"], True),
                Run("  " + " · ".join(p for p in parts if p), False, False, GREY),
            )
            self.paragraph(runs, MARGIN + LIST_INDENT, width, bullet="•", keep=2)
            if topic.get("description"):
                self.text_blocks(topic["description"], MARGIN + LIST_INDENT, width, SMALL + 0.5)

    def signatures(self) -> None:
        """Draws the lines to sign that the rules of the meeting name, two to a row.

        The roles come from ``meeting.rules.signature_lines`` of the snapshot (#754); minutes
        without rules (closed before #754) get the chair and the keeper of the minutes. The name
        under a line is the chair or the keeper where the role says so. A line that was signed
        (#756) holds the drawing, and below it the name, the time and where it was signed; a line
        without a signature stays empty as before. The block stays together on one page.
        """
        meeting = self.content.document["meeting"]
        configured = (meeting.get("rules") or {}).get("signature_lines")
        roles = list(DEFAULT_SIGNATURE_LINES) if configured is None else configured
        names = {"chair": meeting.get("chair"), "minutes": meeting.get("minutes_by")}
        signed = {each.role: each for each in self.content.signatures if each.role != "other"}
        width = (CONTENT_WIDTH - SIGN_GUTTER) / 2
        cells: list[tuple[list[str], PdfSignature | None]] = []
        for role in roles:
            label = _(SIGNATURE_ROLE_LABELS[role])
            if self.assembly and role == "chair":
                label = _("Versammlungsleitung")
            signature = signed.get(role)
            name = signature.person if signature else names.get(role)
            lines = wrap_all(
                f"{label}: {name}" if name else label, "regular", SIZES["small"], width
            )
            if signature:
                lines += self.signature_details(signature, width)
            cells.append((lines, signature))
        if not cells:
            return
        rows = [cells[start : start + 2] for start in range(0, len(cells), 2)]
        leading = SIZES["small"] * 1.3
        height = SIZES["text"] + sum(
            SIGN_SPACE + max(len(lines) for lines, _signature in row) * leading + SIGN_ROW_GAP
            for row in rows
        )
        self.writer.y += 10 * PT_PER_MM
        self.writer.ensure(height)
        self.writer.y += SIZES["text"]
        self.writer.heading(MARGIN, _("Unterschriften"), SIZES["text"], CONTENT_WIDTH)
        for row in rows:
            self.writer.y += SIGN_SPACE
            baseline = self.writer.y
            for column, (lines, signature) in enumerate(row):
                left = MARGIN + column * (width + SIGN_GUTTER)
                if signature is not None and signature.drawing:
                    draw_signature_path(
                        self.writer.page,
                        signature.drawing,
                        pymupdf.Rect(left, baseline - SIGN_SPACE + 2, left + width, baseline - 2),
                    )
                self.writer.page.draw_line(
                    (left, baseline), (left + width, baseline), color=GREY, width=0.6
                )
                self.writer.y = baseline
                for line in lines:
                    self.writer.y += leading
                    self.writer.text(left, line, "regular", SIZES["small"], width, GREY)
            self.writer.y = baseline + max(len(lines) for lines, _signature in row) * leading
            self.writer.y += SIGN_ROW_GAP
        self.signature_note()

    @staticmethod
    def signature_details(signature: PdfSignature, width: float) -> list[str]:
        """Words the lines under a signature: when it was given, on whose device, how.

        :param signature: The signature.
        :param width: Width of the column.
        :return: Wrapped lines for the small print under the line.
        """
        parts = [
            _("unterzeichnet am {when}").format(when=format_moment(to_local(signature.signed_at)))
        ]
        if signature.on_device_name:
            parts.append(_("am Gerät von {name}").format(name=signature.on_device_name))
        if not signature.drawn:
            parts.append(_("bestätigt ohne Zeichnung"))
        return wrap_all(", ".join(parts), "regular", SIZES["small"], width)

    def signature_note(self) -> None:
        """Writes the note under the lines: who signed when, and the checksum of the snapshot.

        Nothing without a signature. The checksum is the one every signature carries; the
        verification page of the meeting compares it with the stored minutes.
        """
        given = [each for each in self.content.signatures if each.role != "other"]
        if not given:
            return
        people = "; ".join(
            _("{name} ({label}) am {when}").format(
                name=each.person, label=each.label, when=format_moment(to_local(each.signed_at))
            )
            for each in given
        )
        text = _("Unterzeichnet von {people}. Prüfsumme (SHA-256): {checksum}").format(
            people=people, checksum=given[0].snapshot_sha256
        )
        self.gap(6)
        self.paragraph((Run(text, False, False, GREY),), MARGIN, CONTENT_WIDTH, SMALL, GREY, keep=2)

    # --- The whole sheet ----------------------------------------------------------------------

    def draw(self) -> bytes:
        """Draws the whole PDF.

        :return: The PDF file.
        """
        self.numbering()
        self.head_block()
        for number, section in enumerate(self.shown, start=1):
            self.rubric(number, section)
        if self.content.kind == MINUTES:
            self.task_table()
            if self.assembly:
                self.election_table()
            self.decision_table()
            document = self.content.document
            self.topic_list(_(DEFERRED_HEADING), document["deferred_topics"])
            self.topic_list(_(WANTED_HEADING), document["wanted_topics"])
            if self.options.signature_lines or self.content.signatures:
                self.signatures()
        draw_footers(self.document, self.content.sheet)
        if self.options.draft or self.options.unsigned:
            self.watermark()
        self.document.set_metadata(
            {"title": f"{self.content.sheet.title}: {self.content.document['meeting']['title']}"}
        )
        data = self.document.tobytes(garbage=3, deflate=True)
        self.document.close()
        return data

    def watermark_text(self) -> str:
        """Names the word of the watermark; the regulations (#752) draw their own.

        :return: The word, ``Entwurf`` for minutes that are not closed, ``Nicht unterzeichnet`` for
            minutes that wait for signatures.
        """
        return _("Nicht unterzeichnet") if self.options.unsigned else _("Entwurf")

    def watermark(self) -> None:
        """Writes the watermark large and slanted behind the text of every page."""
        text = self.watermark_text().upper()
        # A long word is set smaller so it still fits along the diagonal of the page
        size = min(
            WATERMARK_SIZE,
            WATERMARK_SIZE
            * WATERMARK_LENGTH
            / measuring_font("bold").text_length(text, fontsize=WATERMARK_SIZE),
        )
        length = measuring_font("bold").text_length(text, fontsize=size)
        centre = pymupdf.Point(PAGE_WIDTH / 2, PAGE_HEIGHT / 2)
        start = pymupdf.Point(centre.x - length / 2, centre.y + size * 0.35)
        for page in self.document:
            page.insert_text(
                start,
                text,
                fontname=FONT_NAMES["bold"],
                fontsize=size,
                color=WATERMARK_RGB,
                morph=(centre, pymupdf.Matrix(45)),
                overlay=False,
            )


def draw_signature_path(page: pymupdf.Page, path: str, rect: pymupdf.Rect) -> None:
    """Draws a stored signature, scaled to fit a rectangle.

    The drawing is the checked path of ``signature_drawing`` (``M L C Q Z`` only); it is drawn as
    lines and curves in black and never interpreted as anything else.

    :param page: The page.
    :param path: A path ``checked_drawing`` returned.
    :param rect: The space of the line; the drawing is centred in it and keeps its proportions.
    """
    left, top, width, height = drawing_bounds(path)
    scale = min(rect.width / width, rect.height / height)
    offset_x = rect.x0 + (rect.width - width * scale) / 2
    offset_y = rect.y0 + (rect.height - height * scale) / 2

    def point(x: float, y: float) -> pymupdf.Point:
        return pymupdf.Point(offset_x + (x - left) * scale, offset_y + (y - top) * scale)

    shape = page.new_shape()
    current: pymupdf.Point | None = None
    start: pymupdf.Point | None = None
    for command, numbers in drawing_commands(path):
        if command == "Z":
            if current is not None and start is not None:
                shape.draw_line(current, start)
                current = start
            continue
        size = ARGUMENTS[command]
        for index in range(0, len(numbers) - size + 1, size):
            group = numbers[index : index + size]
            points = [point(group[each], group[each + 1]) for each in range(0, size, 2)]
            if command == "M" and index == 0:
                current = start = points[0]
            elif command in ("M", "L") and current is not None:
                shape.draw_line(current, points[0])
                current = points[0]
            elif command == "C" and current is not None:
                shape.draw_bezier(current, points[0], points[1], points[2])
                current = points[2]
            elif command == "Q" and current is not None:
                # A quadratic curve as the cubic with the same shape
                first = current + (points[0] - current) * (2 / 3)
                second = points[1] + (points[0] - points[1]) * (2 / 3)
                shape.draw_bezier(current, first, second, points[1])
                current = points[1]
    shape.finish(color=BLACK, fill=None, width=1.1, lineCap=1, lineJoin=1, closePath=False)
    shape.commit()


def _appointment_status(value: str | None) -> str:
    """Names the status of an appointment.

    :param value: Status as stored.
    :return: The label, empty without a status.
    """
    from tutti.models import AppointmentStatus
    from tutti.modules.ausschuss.appointments import STATUS_LABELS

    return str(STATUS_LABELS[AppointmentStatus(value)]) if value else ""


def render(content: Content) -> bytes:
    """Draws the agenda or the minutes into a PDF.

    :param content: The document, the sheet and the choices.
    :return: The PDF file.
    """
    return Drawing(content).draw()
