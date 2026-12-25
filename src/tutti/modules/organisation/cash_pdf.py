# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the sheet of a cash register (#698) as an A4 PDF in the print design of the group.

One layout for three moments: before anything is counted it is a sheet to fill in by hand (the
fallback without a phone), later it shows what was entered so far, and once the register is closed
it is the count protocol the bookkeeping gets as its receipt. From top to bottom: the letterhead,
what the register is, a table with the pieces of every note and coin for the change, what was
taken out and the end, the result beside its split into the kinds of income, the expenses, who
counted when and confirmed in the app, and lines to sign. A usual register fits on one page.
Long names at the top are wrapped, never shortened (#1263); what no longer fits then moves on to
the next page, the table of pieces always as a whole.

The protocol of a closed register carries the receipts of its expenses behind it, each picture on
a page of its own, so the treasurer has everything in one document.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pymupdf
from sqlalchemy.orm import Session

from tutti.clock import to_local, today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import N_, _, format_moment, format_money, format_money_grouped
from tutti.labels.render import PT_PER_MM, wrap_all, wrap_text
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    FOOTER_SPACE,
    GREY,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    SIZES,
    Writer,
    draw_footers,
    draw_head,
    draw_rule,
    draw_signature_block,
    write_right,
)
from tutti.models import (
    CashCountKind,
    CashRegisterStatus,
    Group,
    PlanningCashCount,
    PlanningCashRegister,
    PlanningProject,
    PlanningShiftArea,
)
from tutti.modules.organisation.cash import (
    COUNT_LABELS,
    DENOMINATIONS,
    ZERO,
    CashResult,
    files_of,
    result_of,
    shares,
)
from tutti.modules.organisation.documents import file_key
from tutti.print_design import load_print_design

logger = logging.getLogger(__name__)

SMALL = SIZES["small"] + 0.5
ROW = 12.4
# Closer rows when the sheet would not fit one page otherwise
SHORT_ROW = 11.2
# Room to write by hand
BLANK_ROW = 15.5
SHORT_BLANK_ROW = 14.0
GUTTER = 8 * PT_PER_MM
# Line height within a wrapped name at the top, relative to its size
FACT_LEADING = 1.25
# Counts of a kind as columns of the table: the note or coin, then pieces and sum of each
COLUMNS = (0.13, 0.12, 0.17, 0.12, 0.17, 0.12, 0.17)
COUNTED = (CashCountKind.FLOAT, CashCountKind.SKIM, CashCountKind.FINAL)
# What the people signing the sheet confirm
CONFIRMATION = N_("Die Zählung stimmt mit dem Bargeld in der Kasse überein.")
SIGNERS = (
    (N_("Gezählt von"), N_("Gezählt von")),
    (N_("Geprüft von (an der Zählung nicht beteiligt)"), N_("Ort, Datum")),
)


@dataclass(frozen=True)
class Receipt:
    """The receipt of an expense.

    :param caption: What it is for.
    :param content: The file.
    :param content_type: Its media type.
    """

    caption: str
    content: bytes
    content_type: str


@dataclass(frozen=True)
class CashSheet:
    """Everything the PDF of a register shows; head and footer read it like a slip."""

    title: str
    group_name: str
    created_on: date
    logo: bytes | None
    color: tuple[float, float, float]
    heading_font: bytes | None
    facts: tuple[tuple[str, str], ...]
    counts: tuple[PlanningCashCount, ...]
    result: CashResult
    shares: tuple[tuple[str, Decimal | None], ...]
    expenses: tuple[tuple[str, Decimal], ...]
    basis: str
    confirmations: tuple[str, ...]
    receipts: tuple[Receipt, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def blank(self) -> bool:
        """Tells whether the sheet is to be filled in by hand.

        :return: Whether nothing but the change is known yet.
        """
        return all(count.kind == CashCountKind.FLOAT for count in self.counts)

    def of(self, kind: CashCountKind) -> list[PlanningCashCount]:
        """Lists the counts of a kind.

        :param kind: Change, taken out or end.
        :return: The counts.
        """
        return [count for count in self.counts if count.kind == kind]


def denomination_label(value: int) -> str:
    """Names a note or coin.

    :param value: Its value in cents.
    :return: ``50 €`` or ``20 Cent``.
    """
    if value >= 100:
        return _("{value} €").format(value=value // 100)
    return _("{value} Cent").format(value=value)


def load_sheet(
    db: Session,
    group: Group,
    settings: Settings,
    register: PlanningCashRegister,
    *,
    receipts: bool = False,
) -> CashSheet:
    """Collects what the sheet of a register shows.

    :param db: Database session.
    :param group: Group of the register.
    :param settings: Settings naming the file store.
    :param register: The register with its parts.
    :param receipts: Whether the receipts of the expenses follow the sheet.
    :return: The sheet.
    """
    store = file_store(settings)
    design = load_print_design(store, group)
    project = db.get_one(PlanningProject, register.project_id)
    area = db.get(PlanningShiftArea, register.area_id) if register.area_id else None
    closed = register.status == CashRegisterStatus.CLOSED
    facts = [(_("Kasse"), register.name), (_("Projekt"), project.name)]
    if area is not None:
        facts.append((_("Bereich"), area.name))
    if register.people:
        facts.append((_("Verantwortlich"), ", ".join(each.name for each in register.people)))
    if closed:
        title = _("Kassenabrechnung")
    elif all(count.kind == CashCountKind.FLOAT for count in register.counts):
        # Filled in by hand where nobody has the app at the till
        title = _("Zählblatt")
    else:
        title = _("Kassenabrechnung (vorläufig)")
    sheet = CashSheet(
        title=title,
        group_name=group.name,
        created_on=today(),
        logo=design.logo,
        color=design.color,
        heading_font=design.heading_font,
        facts=tuple(facts),
        counts=tuple(register.counts),
        result=result_of(register),
        shares=tuple(
            (line.text, share) for line, share in zip(register.lines, shares(register), strict=True)
        ),
        expenses=tuple((each.text, each.amount) for each in register.expenses),
        basis=register.split_basis or "",
        confirmations=tuple(
            _("{name}, {moment}").format(
                name=each.name, moment=format_moment(to_local(each.confirmed_at))
            )
            for each in register.confirmations
        )
        if closed
        else (),
    )
    if not receipts:
        return sheet
    files, found = files_of(db, [register]), []
    for expense in register.expenses:
        file = files.get(expense.receipt_id) if expense.receipt_id else None
        if file is None:
            continue
        try:
            with store.local_path(file_key(file)) as path:
                content = path.read_bytes()
        except FileNotFoundError:
            logger.warning("Receipt %s of a cash register is missing", file.id)
            continue
        found.append(
            Receipt(f"{expense.text}, {format_money(expense.amount)}", content, file.content_type)
        )
    return CashSheet(**{**vars(sheet), "receipts": tuple(found)})


def render_sheet(sheet: CashSheet) -> bytes:
    """Draws a register into a PDF, on one page before its receipts whenever that is possible.

    :param sheet: What it shows.
    :return: The PDF file.
    """
    document = _draw(sheet)
    if document.page_count > 1:
        document.close()
        document = _draw(sheet, short=True)
    draw_footers(document, sheet)
    for receipt in sheet.receipts:
        _append(document, sheet, receipt)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def _draw(sheet: CashSheet, short: bool = False) -> pymupdf.Document:
    """Draws the sheet itself.

    :param sheet: What it shows.
    :param short: Leave out the notes and coins nobody had and move everything closer together; a
        sheet to fill in by hand keeps all of them.
    :return: The open document.
    """
    document = pymupdf.open()
    writer = Writer(document, sheet)
    draw_head(writer, sheet)
    _draw_facts(writer, sheet)
    _draw_pieces(writer, sheet, short)
    _draw_result(writer, sheet)
    _draw_expenses(writer, sheet)
    _draw_people(writer, sheet)
    if short:
        writer.y -= 6 * PT_PER_MM
    draw_signature_block(
        writer, _("Unterschriften"), _(CONFIRMATION), [tuple(_(s) for s in row) for row in SIGNERS]
    )
    return document


def _draw_facts(writer: Writer, sheet: CashSheet) -> None:
    """Draws what the register is, two facts side by side, long ones on as many lines as needed.

    The next pair begins below the longer of the two.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    half, size = CONTENT_WIDTH / 2, SIZES["text"]
    width = half - 90
    for index in range(0, len(sheet.facts), 2):
        pair = [
            (label, wrap_all(value, "regular", size, width))
            for label, value in sheet.facts[index : index + 2]
        ]
        for number in range(max(len(lines) for _label, lines in pair)):
            if number:
                writer.y += size * FACT_LEADING
            if writer.ensure(0):
                writer.y += size
            for column, (label, lines) in enumerate(pair):
                left = MARGIN + column * half
                if number == 0:
                    writer.text(left, label, "bold", size, 78)
                if number < len(lines):
                    # A point more than wrapped for: rounding must not shorten a full line
                    writer.text(left + 82, lines[number], "regular", size, width + 1)
        writer.y += size * 1.5
    writer.y += 2 * PT_PER_MM


def _row(writer: Writer, cells: Sequence[str], weight: str = "regular") -> None:
    """Writes a row of the table of pieces, everything but the first column at the right.

    :param writer: Position on the page.
    :param cells: Text of the columns.
    :param weight: ``regular`` or ``bold``.
    """
    left = MARGIN
    for index, (share, text) in enumerate(zip(COLUMNS, cells, strict=True)):
        width = CONTENT_WIDTH * share
        if index == 0:
            writer.text(left, text, weight, SMALL, width)
        else:
            write_right(writer, left + width - 6, text, weight, width - 8)
        left += width


def _draw_pieces(writer: Writer, sheet: CashSheet, short: bool) -> None:
    """Draws the table of notes and coins with the sum of each kind of count, all on one page.

    :param writer: Position on the page.
    :param sheet: The sheet.
    :param short: Closer rows, without the notes and coins nobody had unless the sheet is blank.
    """
    pieces = {
        kind: {
            value: sum(count.pieces.get(str(value), 0) for count in sheet.of(kind))
            for value in DENOMINATIONS
        }
        for kind in COUNTED
    }
    shown_values = [
        value
        for value in DENOMINATIONS
        if not short or sheet.blank or any(pieces[kind][value] for kind in COUNTED)
    ]
    if sheet.blank:
        row_height = SHORT_BLANK_ROW if short else BLANK_ROW
    else:
        row_height = SHORT_ROW if short else ROW
    # Heading, column names and the sum around the rows
    writer.ensure(SMALL + ROW + len(shown_values) * row_height + ROW + 2)
    writer.y += SMALL
    left = MARGIN + CONTENT_WIDTH * COLUMNS[0]
    for kind in COUNTED:
        width = CONTENT_WIDTH * (COLUMNS[1] + COLUMNS[2])
        write_right(
            writer, left + width - 6, str(COUNT_LABELS[kind]), "bold", width - 8, SIZES["text"]
        )
        left += width
    writer.y += ROW
    _row(writer, ("", *(_("Anzahl"), _("Betrag")) * len(COUNTED)), "bold")
    draw_rule(writer)
    for value in shown_values:
        writer.y += row_height
        cells = [denomination_label(value)]
        for kind in COUNTED:
            number = pieces[kind][value]
            shown = format_money_grouped(Decimal(value * number) / 100)
            cells += [str(number), shown] if number else ["", ""]
        _row(writer, cells)
        draw_rule(writer)
    writer.y += ROW + 2
    sums = [_("Summe")]
    for kind in COUNTED:
        counts = sheet.of(kind)
        total = sum((count.amount for count in counts), ZERO)
        sums += ["", format_money_grouped(total) if counts else ""]
    _row(writer, sums, "bold")
    writer.y += 5 * PT_PER_MM


def _draw_result(writer: Writer, sheet: CashSheet) -> None:
    """Draws the result at the left and its split at the right.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    result, known = sheet.result, bool(sheet.of(CashCountKind.FINAL))
    left_rows = [
        (_("Endstand und Abschöpfungen"), result.counted if known else None, "regular"),
        (_("abzüglich Wechselgeld"), result.start if sheet.of(CashCountKind.FLOAT) else None, ""),
        (_("Überschuss der Kasse"), result.earned if known else None, "bold"),
        (_("zuzüglich Ausgaben"), None if sheet.blank else result.expenses, ""),
        (_("Einnahmen"), result.income if known else None, "bold"),
    ]
    right_rows = [(text, share, "") for text, share in sheet.shares]
    width = (CONTENT_WIDTH - GUTTER) / 2
    basis = wrap_text(sheet.basis, "regular", SMALL, width, 3) if sheet.basis else []
    height = ROW * (max(len(left_rows), len(right_rows) + len(basis)) + 2) + 6
    writer.ensure(height)
    top = writer.y
    bottoms = []
    for column, (heading, rows) in enumerate(
        ((_("Ergebnis"), left_rows), (_("Aufteilung der Einnahmen"), right_rows))
    ):
        writer.y, left = top + SIZES["text"], MARGIN + column * (width + GUTTER)
        writer.heading(left, heading, SIZES["text"], width)
        writer.y += 3
        for text, amount, weight in rows:
            writer.y += BLANK_ROW if sheet.blank else ROW + 1
            weight = weight or "regular"
            writer.text(left, text, weight, SMALL, width - 80)
            if amount is not None:
                write_right(writer, left + width, format_money_grouped(amount), weight, 78)
            draw_rule(writer, left, width)
        if column:
            for text in basis:
                writer.y += ROW
                writer.text(left, text, "regular", SMALL, width, GREY)
        bottoms.append(writer.y)
    writer.y = max(bottoms) + 4 * PT_PER_MM


def _draw_expenses(writer: Writer, sheet: CashSheet) -> None:
    """Lists what was paid out of the register, in two columns.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    if not sheet.expenses:
        return
    writer.ensure(ROW * 3)
    writer.y += SIZES["text"]
    writer.heading(MARGIN, _("Ausgaben aus der Kasse"), SIZES["text"], CONTENT_WIDTH)
    writer.y += 2
    width = (CONTENT_WIDTH - GUTTER) / 2
    for index in range(0, len(sheet.expenses), 2):
        if writer.ensure(ROW):
            writer.y += SMALL
        writer.y += ROW
        for column, (text, amount) in enumerate(sheet.expenses[index : index + 2]):
            left = MARGIN + column * (width + GUTTER)
            writer.text(left, text, "regular", SMALL, width - 80)
            write_right(writer, left + width, format_money_grouped(amount), "regular", 78)
    writer.y += 4 * PT_PER_MM


def _draw_people(writer: Writer, sheet: CashSheet) -> None:
    """Writes who counted when and who confirmed the figures in the app.

    :param writer: Position on the page.
    :param sheet: The sheet.
    """
    for count in sheet.counts:
        parts = [
            str(COUNT_LABELS[count.kind]),
            format_moment(to_local(count.counted_at)),
            format_money_grouped(count.amount),
        ]
        if count.people:
            names = ", ".join(each.name for each in count.people)
            parts.append(_("gezählt von {names}").format(names=names))
        if count.note:
            parts.append(count.note)
        write_small(writer, " · ".join(parts))
    if sheet.confirmations:
        names = "; ".join(sheet.confirmations)
        write_small(writer, _("In der App bestätigt: {names}").format(names=names))


def write_small(writer: Writer, text: str) -> None:
    """Writes a small paragraph, two lines at most.

    :param writer: Position on the page.
    :param text: The text.
    """
    for line in wrap_text(text, "regular", SMALL, CONTENT_WIDTH, 2):
        writer.ensure(ROW)
        writer.y += ROW
        writer.text(MARGIN, line, "regular", SMALL, CONTENT_WIDTH)


def _append(document: pymupdf.Document, sheet: CashSheet, receipt: Receipt) -> None:
    """Adds a receipt behind the sheet: a PDF as it is, a picture on a page with its caption.

    :param document: The document.
    :param sheet: The sheet, for the fonts.
    :param receipt: The receipt.
    """
    try:
        if receipt.content_type == "application/pdf":
            with pymupdf.open(stream=receipt.content, filetype="pdf") as other:
                document.insert_pdf(other)
            return
        writer = Writer(document, sheet)
        writer.y += SIZES["text"]
        writer.heading(MARGIN, receipt.caption, SIZES["text"], CONTENT_WIDTH)
        box = pymupdf.Rect(
            MARGIN, writer.y + 10, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - MARGIN - FOOTER_SPACE
        )
        writer.page.insert_image(box, stream=receipt.content)
    except Exception:  # noqa: BLE001  (MuPDF raises its own types; the count is what matters)
        logger.exception("A receipt of a cash register could not be added to its sheet")
