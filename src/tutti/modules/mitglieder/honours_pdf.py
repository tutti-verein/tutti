# SPDX-License-Identifier: AGPL-3.0-or-later
"""The "Laudatio-Spickzettel" of the honours of a year as an A4 PDF (#717).

Whoever hands out the honours at a concert or a general meeting needs a few facts about each
person to speak about them: the name, the honour, the day the person joined, the years the rule
counted, the instruments and the functions with their time. ``load_sheet`` collects them for a
list of ``DueEntry`` with a handful of queries, ``render_sheet`` draws a block per person on A4
pages in the print design of the group (letterhead, heading font and primary colour, the page
writer and the footer of the loan slip). A block never breaks across two pages. The file decides
nothing about rights: the route checks ``mitglieder.lesen`` and the caller passes the entries.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _, format_day
from tutti.labels.render import PT_PER_MM, wrap_all
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    SIZES,
    Writer,
    draw_footers,
    draw_head,
)
from tutti.models import (
    Group,
    Instrument,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterValue,
)
from tutti.modules.mitglieder.honours import DueEntry, display_name
from tutti.print_design import heading_font_ttf, hex_to_rgb, logo_png

# Font sizes of a block: the name, the honour line and the facts below
NAME_SIZE = 14.0
LINE_SIZE = 10.0
# Room between two people, below the name and between two lines, in points
BLOCK_GAP = 6 * PT_PER_MM
NAME_GAP = 1.5 * PT_PER_MM
LINE_LEADING = 1.35
# Width of the label column ("Eintritt", "Funktionen") in front of the facts
LABEL_WIDTH = 30 * PT_PER_MM
# Functions listed per person at most; the sheet is a crib, not the full history
MAX_FUNCTIONS = 12


@dataclass(frozen=True)
class Person:
    """What the speaker reads about one person.

    :param name: First and last name.
    :param honour: Name of the honour.
    :param joined: First day of membership, ``None`` when unknown.
    :param years: Years the rule counts on the day of reckoning as text (``DueEntry.years_text``).
    :param instruments: Names of the instruments, main instrument first.
    :param functions: Functions with their time, e.g. ``Kassier (2010 – 2018)``, oldest first.
    """

    name: str
    honour: str
    joined: date | None
    years: str
    instruments: tuple[str, ...] = ()
    functions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Sheet:
    """The whole crib; it satisfies the ``Sheet`` protocol of the page writer of the loan slip.

    :param year: Year of the ceremony.
    :param group_name: Name of the group for the letterhead.
    :param people: One block each, in the order of the list.
    :param logo: Logo of the group as PNG, ``None`` without one.
    :param color: Primary colour of the print design.
    :param heading_font: Heading font as TrueType, ``None`` for Inter.
    :param created_on: Day of drawing, for the footer.
    :param notes: Unused, the page writer of the slip asks for it.
    """

    year: int
    group_name: str
    people: tuple[Person, ...]
    logo: bytes | None = None
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    heading_font: bytes | None = None
    created_on: date = field(default_factory=today)
    notes: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        """Heading of the sheet.

        :return: ``Laudatio-Spickzettel <year>``.
        """
        return _("Laudatio-Spickzettel {year}").format(year=self.year)


def _span(start: date | None, end: date | None) -> str:
    """Writes the time of a function as years.

    :param start: First day, ``None`` when it is not known.
    :param end: Last day, ``None`` while it runs.
    :return: ``2010 – 2018`` or ``seit 2019``, without a start ``bis 2018`` or nothing.
    """
    if start is None:
        return _("bis {end}").format(end=end.year) if end is not None else ""
    if end is None:
        return _("seit {year}").format(year=start.year)
    return f"{start.year} – {end.year}" if end.year != start.year else str(start.year)


def load_sheet(
    db: Session,
    group: Group,
    store: FileStore,
    year: int,
    entries: Sequence[DueEntry],
) -> Sheet:
    """Collects the facts for every entry with four queries.

    :param db: Database session.
    :param group: The group, for the letterhead.
    :param store: File store of the instance, for logo and heading font.
    :param year: Year of the ceremony.
    :param entries: The people and honours, as ``due_entries`` returned them.
    :return: The crib; a person with several honours appears once per honour.
    """
    ids = {entry.person.id for entry in entries}
    instruments: dict[uuid.UUID, list[str]] = defaultdict(list)
    functions: dict[uuid.UUID, list[tuple[date, str]]] = defaultdict(list)
    if ids:
        for person_id, name in db.execute(
            select(RegisterInstrument.person_id, Instrument.name)
            .join(Instrument, Instrument.id == RegisterInstrument.instrument_id)
            .where(RegisterInstrument.person_id.in_(ids))
            .order_by(RegisterInstrument.rank, Instrument.name)
        ):
            if name not in instruments[person_id]:
                instruments[person_id].append(name)
        for person_id, name, start, end in db.execute(
            select(
                RegisterFunctionPeriod.person_id,
                RegisterValue.name,
                RegisterFunctionPeriod.valid_from,
                RegisterFunctionPeriod.valid_to,
            )
            .join(RegisterValue, RegisterValue.id == RegisterFunctionPeriod.value_id)
            .where(RegisterFunctionPeriod.person_id.in_(ids))
        ):
            span = _span(start, end)
            functions[person_id].append((start or date.min, f"{name} ({span})" if span else name))
    people = tuple(
        Person(
            name=display_name(entry.person),
            honour=entry.honour.name,
            joined=entry.joined,
            years=entry.years_text,
            instruments=tuple(instruments.get(entry.person.id, ())),
            functions=tuple(text for _start, text in sorted(functions.get(entry.person.id, ())))[
                :MAX_FUNCTIONS
            ],
        )
        for entry in entries
    )
    return Sheet(
        year=year,
        group_name=group.name,
        people=people,
        logo=logo_png(store, group),
        color=hex_to_rgb(group.print_primary_color),
        heading_font=heading_font_ttf(store, group),
    )


def _facts(person: Person) -> list[tuple[str, str]]:
    """Lists the labelled lines of a block, empty ones left out.

    :param person: The person.
    :return: Pairs of label and text.
    """
    facts = [
        (_("Ehrung"), person.honour),
        (_("Eintritt"), format_day(person.joined) if person.joined else ""),
        (_("Jahre"), person.years),
        (_("Instrumente"), ", ".join(person.instruments)),
        (_("Funktionen"), "; ".join(person.functions)),
    ]
    return [(label, text) for label, text in facts if text]


def _block(writer: Writer, person: Person) -> None:
    """Draws one person: the name large, the facts below, a thin line after it.

    :param writer: Position on the page; a new page starts when the block does not fit.
    :param person: The person.
    """
    rows = [
        (label, wrap_all(text, "regular", LINE_SIZE, CONTENT_WIDTH - LABEL_WIDTH))
        for label, text in _facts(person)
    ]
    height = NAME_SIZE * LINE_LEADING + NAME_GAP
    height += sum(len(lines) for _label, lines in rows) * LINE_SIZE * LINE_LEADING + BLOCK_GAP
    writer.ensure(height)
    writer.y += NAME_SIZE
    writer.text(MARGIN, person.name, "bold", NAME_SIZE, CONTENT_WIDTH, writer.color)
    writer.y += NAME_GAP
    for label, lines in rows:
        for index, line in enumerate(lines):
            writer.y += LINE_SIZE * LINE_LEADING
            if index == 0:
                writer.text(MARGIN, label, "bold", LINE_SIZE, LABEL_WIDTH, GREY)
            writer.text(MARGIN + LABEL_WIDTH, line, "regular", LINE_SIZE, CONTENT_WIDTH)
    writer.y += BLOCK_GAP / 2
    writer.rule()
    writer.y += BLOCK_GAP / 2


def render_sheet(sheet: Sheet) -> bytes:
    """Draws the crib into a PDF.

    :param sheet: What ``load_sheet`` collected.
    :return: The PDF file; a list without people gets a page with a short note.
    """
    document = pymupdf.open()
    writer = Writer(document, sheet)  # type: ignore[arg-type]
    draw_head(writer, sheet)  # type: ignore[arg-type]
    if not sheet.people:
        writer.y += SIZES["text"]
        writer.text(
            MARGIN, _("Für dieses Jahr ist nichts fällig."), "regular", SIZES["text"], CONTENT_WIDTH
        )
    for person in sheet.people:
        _block(writer, person)
    draw_footers(document, sheet)  # type: ignore[arg-type]
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
