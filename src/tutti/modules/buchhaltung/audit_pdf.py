# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the report of an audit (Prüfbericht, #704) as an A4 PDF in the print design of the group.

What the auditors take to the general assembly: period and auditors, how much they looked at, what
the books look like, the money accounts beside the bank, every question and objection with what
became of it, the recommendation, and lines to sign. Before the audit is closed the same sheet is
a preview and says so.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import pymupdf

from tutti.clock import to_local, today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import _, format_day, format_money_grouped, ngettext
from tutti.labels.render import PT_PER_MM, wrap_all
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    SIZES,
    Writer,
    draw_facts,
    draw_footers,
    draw_head,
    draw_signature_block,
)
from tutti.models import AccountingAudit, AccountingAuditMark, AuditAdvice, AuditMarkState, Group
from tutti.modules.buchhaltung.audit_texts import (
    NOTE_KINDS,
    CheckLine,
    advice_text,
    check_lines,
    sample_text,
)
from tutti.modules.buchhaltung.audit_view import MarkFigures, MoneyRow, PeriodCheck
from tutti.modules.buchhaltung.audits import notes_of
from tutti.modules.buchhaltung.books import report_name
from tutti.modules.buchhaltung.report_pdf import (
    ROW,
    SMALL,
    ReportSheet,
    draw_columns,
    draw_row,
    money,
)
from tutti.modules.buchhaltung.tax import ZERO
from tutti.print_design import load_print_design

# Name, books, day of the statement, statement, difference
MONEY = (0.32, 0.17, 0.17, 0.17, 0.17)
# Width of the name of a check beside its text
TOPIC_WIDTH = 48 * PT_PER_MM
INDENT = 10


@dataclass(frozen=True)
class AuditReport:
    """What the report of an audit says.

    :param audit: The audit, with fiscal year and samples.
    :param check: The checks of the period.
    :param figures: How much the auditors looked at.
    :param talked: Entries with a question or an objection.
    :param advice: The recommendation, ``None`` in a preview.
    :param findings: What the auditors write themselves.
    :param created_at: Moment of the report.
    """

    audit: AccountingAudit
    check: PeriodCheck
    figures: MarkFigures
    talked: Sequence[AccountingAuditMark]
    advice: AuditAdvice | None
    findings: str
    created_at: datetime


def _title(writer: Writer, text: str) -> None:
    """Writes the heading of a section, never alone at the end of a page.

    :param writer: Position on the page.
    :param text: The heading.
    """
    writer.ensure(ROW * 3 + SIZES["text"] + 4 * PT_PER_MM)
    writer.y += SIZES["text"] + 4 * PT_PER_MM
    writer.heading(MARGIN, text, SIZES["text"] + 1, CONTENT_WIDTH)


def _paragraph(
    writer: Writer, text: str, weight: str = "regular", indent: float = 0, grey: bool = False
) -> None:
    """Writes a text on as many lines and pages as it needs, line breaks kept.

    :param writer: Position on the page.
    :param text: The text.
    :param weight: ``regular`` or ``bold``.
    :param indent: Moves it to the right.
    :param grey: Whether it is less important.
    """
    width = CONTENT_WIDTH - indent
    for part in text.splitlines():
        for line in wrap_all(part, weight, SMALL, width) or [""]:
            writer.ensure(ROW)
            writer.y += ROW
            color = {"color": GREY} if grey else {}
            writer.text(MARGIN + indent, line, weight, SMALL, width, **color)


def _draw_scope(writer: Writer, report: AuditReport) -> None:
    """Draws how much the auditors looked at.

    :param writer: Position on the page.
    :param report: The report.
    """
    check, figures = report.check, report.figures
    _title(writer, _("Umfang der Prüfung"))
    booked = ngettext(
        "Im Zeitraum ist %(num)s Buchung gebucht: Einnahmen %(income)s, Ausgaben %(expenses)s.",
        "Im Zeitraum sind %(num)s Buchungen gebucht: Einnahmen %(income)s, Ausgaben %(expenses)s.",
        check.entries,
    ) % {
        "num": check.entries,
        "income": format_money_grouped(check.sums.income),
        "expenses": format_money_grouped(check.sums.expenses),
    }
    _paragraph(writer, booked)
    for sample in report.audit.samples:
        day = format_day(to_local(sample.created_at).date())
        text = _("Stichprobe vom {day}: {sample}.").format(day=day, sample=sample_text(sample))
        _paragraph(writer, text)
    seen = ngettext(
        "Geprüft wurde %(num)s Buchung mit einem Umsatz von %(amount)s.",
        "Geprüft wurden %(num)s Buchungen mit einem Umsatz von zusammen %(amount)s.",
        figures.checked,
    ) % {"num": figures.checked, "amount": format_money_grouped(figures.checked_amount or ZERO)}
    _paragraph(writer, seen, "bold")
    if figures.to_check:
        text = ngettext(
            "%(num)s gezogene Buchung wurde nicht geprüft oder danach geändert.",
            "%(num)s gezogene Buchungen wurden nicht geprüft oder danach geändert.",
            figures.to_check,
        ) % {"num": figures.to_check}
        _paragraph(writer, text, "bold")


def _draw_checks(writer: Writer, lines: Sequence[CheckLine]) -> None:
    """Draws what the books of the period look like.

    :param writer: Position on the page.
    :param lines: One line per topic.
    """
    _title(writer, _("Stand der Bücher"))
    width = CONTENT_WIDTH - TOPIC_WIDTH
    for line in lines:
        rows = wrap_all(line.text, "regular", SMALL, width)
        writer.ensure(ROW * min(len(rows), 4))
        for index, text in enumerate(rows):
            writer.ensure(ROW)
            writer.y += ROW
            if index == 0:
                writer.text(MARGIN, line.title, "bold", SMALL, TOPIC_WIDTH - 4)
            writer.text(MARGIN + TOPIC_WIDTH, text, "regular", SMALL, width)


def _draw_money(writer: Writer, rows: Sequence[MoneyRow], last: str) -> None:
    """Draws the money accounts at the end of the period beside the bank.

    :param writer: Position on the page.
    :param rows: The money accounts.
    :param last: Last day of the period, as text.
    """
    names = (
        _("Bücher {day}").format(day=last),
        _("Auszug vom"),
        _("Auszug"),
        _("Unterschied"),
    )
    draw_columns(writer, _("Geldkonten"), MONEY, names, min(len(rows), 4))
    for row in rows:
        check = row.check
        known = check is not None and check.balance_on is not None
        cells = (
            row.money.name,
            money(row.balance),
            format_day(check.balance_on) if known else "–",
            money(check.balance) if known else "–",
            money(check.difference) if known else "–",
        )
        writer.ensure(ROW)
        draw_row(writer, MONEY, cells, rule=True)
    if any(row.check is not None and row.check.difference for row in rows):
        _paragraph(
            writer,
            _(
                "Der Unterschied vergleicht den Auszug mit den Büchern am Tag des Auszugs. Er "
                "entsteht zum Beispiel, wenn ein Umsatz noch nicht gebucht ist."
            ),
            grey=True,
        )


def _draw_talked(writer: Writer, report: AuditReport) -> None:
    """Draws the questions and objections and what the auditors write themselves.

    :param writer: Position on the page.
    :param report: The report.
    """
    _title(writer, _("Feststellungen"))
    if not report.talked and not report.findings:
        _paragraph(writer, _("Es gab keine Rückfragen und keine Beanstandungen."))
    for mark in report.talked:
        entry = mark.entry
        writer.ensure(ROW * 3.5)
        writer.y += ROW * 0.5
        what = entry.text or entry.counterparty
        head = ", ".join(
            filter(
                None,
                (
                    entry.display_number,
                    format_day(entry.booked_on),
                    what,
                    format_money_grouped(entry.amount),
                ),
            )
        )
        _paragraph(writer, head, "bold")
        for note in notes_of(mark):
            if not note.text and note.kind != AuditMarkState.CHECKED:
                continue
            day = format_day(to_local(note.at).date())
            text = f"{NOTE_KINDS[note.kind]} ({note.by_name}, {day})"
            _paragraph(writer, f"{text}: {note.text}" if note.text else text, indent=INDENT)
        _paragraph(writer, _result(mark, report.figures), "bold", indent=INDENT)
    if report.findings:
        writer.y += ROW * 0.5
        _paragraph(writer, report.findings)


def _result(mark: AccountingAuditMark, figures: MarkFigures) -> str:
    """Says what became of a question or an objection.

    :param mark: The mark.
    :param figures: Which entries were changed since.
    :return: A short sentence.
    """
    text = {
        AuditMarkState.OPEN: _("Ergebnis: nicht geprüft"),
        AuditMarkState.CHECKED: _("Ergebnis: geklärt"),
        AuditMarkState.QUESTION: _("Ergebnis: ohne Antwort"),
        AuditMarkState.ANSWERED: _("Ergebnis: beantwortet, nicht abschließend geprüft"),
        AuditMarkState.FINDING: _("Ergebnis: beanstandet"),
    }[mark.state]
    if mark.entry_id in figures.stale:
        return _("{result}. Die Buchung wurde danach geändert.").format(result=text)
    return text


def render_audit(settings: Settings, group: Group, report: AuditReport) -> bytes:
    """Draws the report of an audit.

    :param settings: Settings naming the file store.
    :param group: The leading group, its design is used.
    :param report: What it says.
    :return: The PDF file.
    """
    row = report.audit
    design = load_print_design(file_store(settings), group)
    # Only the year: two days would not fit into the title, the period stands right below it
    title = _("Kassenprüfung {period}").format(period=row.fiscal_year.name)
    sheet = ReportSheet(
        title=title if report.advice else _("{title} (Vorschau)").format(title=title),
        group_name=report_name(group),
        created_on=today(),
        logo=design.logo,
        color=design.color,
        heading_font=design.heading_font,
        year=row.fiscal_year,
    )
    document = pymupdf.open()
    writer = Writer(document, sheet)
    draw_head(writer, sheet)
    first, last = format_day(row.starts_on), format_day(row.ends_on)
    draw_facts(
        writer,
        [
            (_("Zeitraum"), _("{first} bis {last}").format(first=first, last=last)),
            (_("Geprüft von"), ", ".join(row.auditor_names)),
        ],
    )
    writer.y -= 6 * PT_PER_MM
    _draw_scope(writer, report)
    _draw_checks(writer, check_lines(row, report.check))
    _draw_money(writer, report.check.money, last)
    _draw_talked(writer, report)
    draw_signature_block(
        writer,
        _("Empfehlung"),
        advice_text(report.advice) if report.advice else _("Noch keine, die Prüfung läuft."),
        [(_("Ort, Datum"),), *_pairs(row.auditor_names)],
    )
    draw_footers(document, sheet)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def _pairs(names: Sequence[str]) -> list[tuple[str, ...]]:
    """Puts the lines to sign beside each other.

    :param names: The auditors.
    :return: One row with a label per auditor.
    """
    return [tuple(_("Unterschrift {name}").format(name=name) for name in names)] if names else []
