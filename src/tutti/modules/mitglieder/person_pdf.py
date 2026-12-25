# SPDX-License-Identifier: AGPL-3.0-or-later
"""The master sheet of a person as an A4 PDF, and a collection of sheets (#723).

A sheet shows what the master sheet page shows to a reader of the card index: master data,
contacts with their sharing level, address, the running and past statuses, areas, functions,
instruments and the time that counts for honours. The memo only goes on it for a keeper
(``with_memo``). Bank data never do (#719), the file has no way to put them there. It draws in
the print design of the group like the "Laudatio-Spickzettel" (``honours_pdf.py``): letterhead
on the first page, one person after the other, each on a page of its own, the footer of the loan
slip with the day of drawing. The file decides nothing about rights: the routes check
``mitglieder.lesen`` and pass the sheets.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import pymupdf
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _, format_day, format_number
from tutti.labels.render import PT_PER_MM, wrap_all
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    Writer,
    draw_footers,
    draw_head,
)
from tutti.models import Group
from tutti.modules.mitglieder.people import PeriodRow, PersonSheet, person_sheet
from tutti.modules.mitglieder.people_routes import CONTACT_LABELS, SCOPE_LABELS, SHARING_LABELS
from tutti.print_design import heading_font_ttf, hex_to_rgb, logo_png

# Font sizes: the name, the section headings and the facts
NAME_SIZE = 16.0
HEADING_SIZE = 11.0
LINE_SIZE = 10.0
LINE_LEADING = 1.35
# Room below the name and between two sections, in points
NAME_GAP = 3 * PT_PER_MM
SECTION_GAP = 4 * PT_PER_MM
# Width of the label column in front of the facts
LABEL_WIDTH = 52 * PT_PER_MM
# Most people in one collection; the sheets of a club of this size fit a printer run
MAX_PEOPLE = 300


@dataclass(frozen=True)
class SheetPage:
    """What one person's page shows, as sections of label and text.

    :param name: First and last name for the heading.
    :param number: Member number.
    :param sections: Heading and facts (label, text) of each section; empty ones are left out.
    """

    name: str
    number: str
    sections: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]


@dataclass(frozen=True)
class SheetCollection:
    """The file to draw; it satisfies the ``Sheet`` protocol of the page writer of the loan slip.

    :param group_name: Name of the group for the letterhead.
    :param pages: One page (or more) per person, in order.
    :param on: The day of reckoning shown in the heading.
    :param logo: Logo of the group as PNG, ``None`` without one.
    :param color: Primary colour of the print design.
    :param heading_font: Heading font as TrueType, ``None`` for Inter.
    :param created_on: Day of drawing, for the footer.
    :param notes: Unused, the page writer of the slip asks for it.
    """

    group_name: str
    pages: tuple[SheetPage, ...]
    on: date
    logo: bytes | None = None
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    heading_font: bytes | None = None
    created_on: date = field(default_factory=today)
    notes: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        """Heading of the file.

        :return: ``Stammblatt`` for one person, ``Stammblätter`` for more; with the day.
        """
        label = _("Stammblatt") if len(self.pages) == 1 else _("Stammblätter")
        return f"{label} {format_day(self.on)}"


def _span(row: PeriodRow) -> str:
    """Writes the time of a period.

    :param row: A status, area or function period.
    :return: ``01.03.2010 – 31.12.2020`` or ``seit 01.03.2010`` for a running one, without a start
        day ``bis 31.12.2020`` or ``Beginn unbekannt``.
    """
    if row.valid_from is None:
        if row.valid_to is None:
            return _("Beginn unbekannt")
        return _("bis {end}").format(end=format_day(row.valid_to))
    if row.valid_to is None:
        return _("seit {day}").format(day=format_day(row.valid_from))
    return f"{format_day(row.valid_from)} – {format_day(row.valid_to)}"


def _periods(rows: Sequence[PeriodRow]) -> tuple[tuple[str, str], ...]:
    """Turns periods into facts, running ones first.

    :param rows: The periods of one kind.
    :return: One fact per period: its time as label and the name as text.
    """
    ordered = sorted(rows, key=lambda row: (not row.current, row.valid_from or date.min))
    # The time is the label and the name the text: names of areas are long, the label column is not
    return tuple((_span(row), row.name) for row in ordered)


def page_for(sheet: PersonSheet, with_memo: bool) -> SheetPage:
    """Builds the page of one person from the master sheet.

    :param sheet: The loaded sheet.
    :param with_memo: Whether the memo goes on the page (a keeper only).
    :return: The page; nothing of the bank data is read.
    """
    person = sheet.person
    data: list[tuple[str, str]] = [(_("Mitgliedsnummer"), person.member_number)]
    if person.salutation:
        data.append((_("Anrede"), person.salutation))
    if person.birth_name:
        data.append((_("Geburtsname"), person.birth_name))
    if person.birth_date:
        born = format_day(person.birth_date)
        if sheet.age is not None:
            born += " " + _("({age} Jahre)").format(age=sheet.age)
        data.append((_("Geboren"), born))
    if person.birth_place:
        data.append((_("Geburtsort"), person.birth_place))
    if person.marital_status:
        data.append((_("Familienstand"), person.marital_status))
    if person.wedding_date:
        data.append((_("Hochzeit"), format_day(person.wedding_date)))
    if person.occupation:
        data.append((_("Beruf"), person.occupation))
    town = " ".join(part for part in (person.postal_code, person.city) if part)
    address = ", ".join(
        part for part in (person.street, town, person.district, person.country) if part
    )
    if address:
        data.append((_("Anschrift"), address))
    if sheet.active_years.since is not None:
        active = _("seit {day}, {years} Jahre").format(
            day=format_day(sheet.active_years.since),
            years=format_number(sheet.active_years.total_years, 1),
        )
        if sheet.active_years.incomplete:
            active += " " + _("(ohne Zeiten mit unbekanntem Beginn)")
        data.append((_("Aktiv"), active))
    if person.remark:
        data.append((_("Bemerkung"), person.remark))
    contacts = tuple(
        (
            str(CONTACT_LABELS[contact.kind]),
            f"{contact.value} ({SCOPE_LABELS[contact.scope]}, {SHARING_LABELS[contact.sharing]})"
            + (f" – {contact.remark}" if contact.remark else ""),
        )
        for contact in sheet.contacts
    )
    instruments = tuple(
        (
            row.name,
            _("Rang {rank}").format(rank=row.rank) + ("" if row.current else " · " + _("beendet")),
        )
        for row in sheet.instruments
    )
    sections: list[tuple[str, tuple[tuple[str, str], ...]]] = [
        (_("Stammdaten"), tuple(data)),
        (_("Kontakte"), contacts),
        (_("Status"), _periods(sheet.statuses)),
        (_("Bereiche"), _periods(sheet.areas)),
        (_("Funktionen"), _periods(sheet.functions)),
        (_("Instrumente"), instruments),
    ]
    if with_memo and person.memo:
        sections.append((_("Notizen"), ((_("Notiz"), person.memo),)))
    return SheetPage(
        name=f"{person.first_name} {person.last_name}".strip(),
        number=person.member_number,
        sections=tuple((title, facts) for title, facts in sections if facts),
    )


def load_collection(
    db: Session,
    group: Group,
    store: FileStore,
    account_id: uuid.UUID,
    person_ids: Sequence[uuid.UUID],
    *,
    on: date | None = None,
    with_memo: bool = False,
) -> SheetCollection:
    """Loads the sheets of some people of the club.

    :param db: Database session.
    :param group: The group, for the letterhead.
    :param store: File store of the instance, for logo and heading font.
    :param account_id: The club; a person of another club raises 404.
    :param person_ids: The people in the order wanted, at most ``MAX_PEOPLE`` are taken.
    :param on: Day of reckoning, today when left out.
    :param with_memo: Whether the memos go on the pages.
    :return: The collection ready to draw.
    :raises RegisterPersonError: 404 for a person the club does not have.
    """
    day = on or today()
    pages = tuple(
        page_for(person_sheet(db, account_id, person_id, day), with_memo)
        for person_id in list(person_ids)[:MAX_PEOPLE]
    )
    return SheetCollection(
        group_name=group.name,
        pages=pages,
        on=day,
        logo=logo_png(store, group),
        color=hex_to_rgb(group.print_primary_color),
        heading_font=heading_font_ttf(store, group),
    )


def _lines(text: str) -> list[str]:
    """Breaks a text into lines of the text column; line breaks of the text stay.

    :param text: The text, may hold line breaks (memo, remark).
    :return: The lines, at least one.
    """
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        lines += wrap_all(paragraph, "regular", LINE_SIZE, CONTENT_WIDTH - LABEL_WIDTH) or [""]
    return lines


def _draw_person(writer: Writer, page: SheetPage, first: bool) -> None:
    """Draws one person, starting on a new page unless it is the first.

    :param writer: Position on the page.
    :param page: What to draw.
    :param first: Whether this is the first person (the head of the file is on that page).
    """
    if not first:
        writer.ensure(writer.bottom)
    writer.y += NAME_SIZE
    writer.text(MARGIN, page.name, "bold", NAME_SIZE, CONTENT_WIDTH, writer.color)
    writer.y += NAME_GAP
    for title, facts in page.sections:
        rows = [(label, _lines(text)) for label, text in facts]
        writer.ensure(HEADING_SIZE * 2 + LINE_SIZE * LINE_LEADING * 2)
        writer.y += SECTION_GAP / 2 + HEADING_SIZE
        writer.heading(MARGIN, title, HEADING_SIZE, CONTENT_WIDTH)
        writer.y += 2
        writer.rule()
        for label, lines in rows:
            for index, line in enumerate(lines):
                # Per line, so a text taller than a page continues on the next one
                writer.ensure(LINE_SIZE * LINE_LEADING * (2 if index == 0 else 1))
                writer.y += LINE_SIZE * LINE_LEADING
                if index == 0:
                    writer.text(MARGIN, label, "bold", LINE_SIZE, LABEL_WIDTH, GREY)
                writer.text(
                    MARGIN + LABEL_WIDTH, line, "regular", LINE_SIZE, CONTENT_WIDTH - LABEL_WIDTH
                )
        writer.y += SECTION_GAP / 2


def render_collection(collection: SheetCollection) -> bytes:
    """Draws the sheets into a PDF.

    :param collection: What ``load_collection`` returned.
    :return: The PDF file; a collection without people gets a page with a short note.
    """
    document = pymupdf.open()
    writer = Writer(document, collection)  # type: ignore[arg-type]
    draw_head(writer, collection)  # type: ignore[arg-type]
    if not collection.pages:
        writer.y += LINE_SIZE * 2
        writer.text(MARGIN, _("Keine Personen ausgewählt."), "regular", LINE_SIZE, CONTENT_WIDTH)
    for index, page in enumerate(collection.pages):
        _draw_person(writer, page, index == 0)
    draw_footers(document, collection)  # type: ignore[arg-type]
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
