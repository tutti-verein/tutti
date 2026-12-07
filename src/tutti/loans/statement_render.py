# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the combined slip of a person (#434) as an A4 PDF, laid out like the loan slip.

Layout from top to bottom: the letterhead in the print design of the group (``draw_head``: logo at
the top right, name and heading in its heading font, heading in its primary colour), the facts
(person, contact, the day the list stands for, the number of objects), one section per kind with a
heading and a list of object, day of issue, state at issue and planned return (below an object,
smaller, the facts that identify the piece), then the loan terms of every scope involved, the lines
to sign when the group wants them (#420) and the footers. No QR code: the sheet covers many
handovers, each is taken back on its own page. Head, lists, terms, block to sign and footers are the
drawing parts of ``slip_render``, so the sheets look alike."""

import pymupdf

from tutti.i18n import N_, _, pgettext
from tutti.labels.render import PT_PER_MM
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    MARGIN,
    SIGNATURE_HEADING,
    SIZES,
    TableRow,
    Writer,
    draw_facts,
    draw_footers,
    draw_head,
    draw_signature_block,
    draw_table,
    draw_terms,
    format_day,
    signature_labels,
    table_start_height,
)
from tutti.loans.statement import Statement, StatementSection

# Share of the width per column: object, day of issue, state at issue, planned return
COLUMNS = (0.44, 0.15, 0.26, 0.15)
# Heads of the columns after the first, which names the kind (``Gegenstand``, ``Notensatz``)
HEADINGS = (N_("Ausgabe am"), N_("Zustand bei Ausgabe"), N_("Zurück bis"))


def render_statement(statement: Statement) -> bytes:
    """Draws a combined slip into a PDF.

    :param statement: Content of the sheet.
    :return: The PDF file.
    """
    document = pymupdf.open()
    writer = Writer(document, statement)
    draw_head(writer, statement)
    draw_facts(writer, statement_facts(statement))
    for section in statement.sections:
        _draw_section(writer, section)
    draw_terms(writer, statement.terms)
    if statement.signatures:
        draw_signature_block(
            writer,
            _(SIGNATURE_HEADING),
            statement.confirmation,
            signature_labels(guardian_line=statement.guardian_line),
        )
    draw_footers(document, statement)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def statement_facts(statement: Statement) -> list[tuple[str, str]]:
    """Lists the facts of the sheet as label and value.

    :param statement: The sheet.
    :return: The facts in the order they are printed.
    """
    facts = [(_("Empfänger"), statement.recipient)]
    if statement.contact:
        facts.append((_("Kontakt"), statement.contact))
    facts.append((pgettext("as of", "Stand"), format_day(statement.created_on)))
    count = ", ".join(section.counted for section in statement.sections)
    if len(statement.sections) > 1:
        count = f"{statement.count} ({count})"
    facts.append((_("Anzahl"), count))
    return facts


def _draw_section(writer: Writer, section: StatementSection) -> None:
    """Draws the heading of a kind and the list of its objects.

    :param writer: Position on the page.
    :param section: The open loans of one kind.
    """
    writer.y += 4 * PT_PER_MM
    # The heading never ends a page without the head and first row of its list
    writer.ensure(SIZES["text"] * 1.2 + 2 * PT_PER_MM + table_start_height())
    writer.y += SIZES["text"] * 1.2
    heading = f"{section.objects} ({section.count})"
    writer.heading(MARGIN, heading, SIZES["text"] * 1.2, CONTENT_WIDTH)
    writer.y += 2 * PT_PER_MM
    draw_table(
        writer,
        (section.label, *(_(heading) for heading in HEADINGS)),
        COLUMNS,
        [
            TableRow(
                (
                    f"{position}. {line.label}",
                    format_day(line.issued_on),
                    line.condition or "–",
                    format_day(line.due_on),
                ),
                line.details,
            )
            for position, line in enumerate(section.lines, start=1)
        ],
        section.more,
    )
