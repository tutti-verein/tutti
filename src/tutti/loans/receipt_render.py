# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the receipt of a return (#423) as an A4 PDF, laid out like the slip (``slip_render``).

Layout from top to bottom: the letterhead in the print design of the group (``draw_head``: logo at
the top right, name and heading in its heading font, heading in its primary colour), the facts of
the return (recipient, day of issue and of return, who took it back, whether everything is back),
the list of what came back with the state at issue and at return, the objects of the handover still
out with their planned return, the notes, and when the group prints lines to sign on its slips
(#420) a confirmation with lines for whoever brings the objects back and whoever takes them. Head,
list, notes, block to sign and footer are the drawing parts of the slip, so both sheets look alike.
"""

import pymupdf

from tutti.i18n import N_, _, ngettext
from tutti.labels.render import PT_PER_MM
from tutti.loans.receipt import Receipt
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    MARGIN,
    PLACE_LABEL,
    SIZES,
    TableRow,
    Writer,
    draw_facts,
    draw_footers,
    draw_head,
    draw_notes,
    draw_signature_block,
    draw_table,
    format_day,
    table_start_height,
)

# Columns of what came back: object, state at issue, state at return
RETURNED_COLUMNS = (0.5, 0.25, 0.25)
RETURNED_HEADINGS = (N_("Gegenstand"), N_("Zustand bei Ausgabe"), N_("Zustand bei Rückgabe"))
# Columns of what is still out: object, planned return
OPEN_COLUMNS = (0.75, 0.25)
OPEN_HEADINGS = (N_("Gegenstand"), N_("Zurück bis"))
OPEN_HEADING = N_("Noch nicht zurück")
SIGNATURE_HEADING = N_("Rückgabebestätigung")
RETURNER_LABEL = N_("Unterschrift Rückgebender")
TAKER_LABEL = N_("Unterschrift Zurücknehmender")
# Labels of the facts are longer than on the slip ("Zurückgenommen von")
FACTS_LABEL_WIDTH = 46 * PT_PER_MM


def render_receipt(receipt: Receipt) -> bytes:
    """Draws a receipt into a PDF.

    :param receipt: Content of the receipt.
    :return: The PDF file.
    """
    document = pymupdf.open()
    writer = Writer(document, receipt)
    draw_head(writer, receipt)
    draw_facts(writer, receipt_facts(receipt), FACTS_LABEL_WIDTH)
    draw_table(
        writer,
        tuple(_(heading) for heading in RETURNED_HEADINGS),
        RETURNED_COLUMNS,
        [
            TableRow(
                (f"{position}. {line.label}", line.condition_out or "–", line.condition_in or "–"),
                line.details,
            )
            for position, line in enumerate(receipt.lines, start=1)
        ],
        receipt.more,
    )
    _draw_open(writer, receipt)
    draw_notes(writer, receipt)
    if receipt.signatures:
        draw_signature_block(
            writer, _(SIGNATURE_HEADING), receipt.confirmation, receipt_signature_rows()
        )
    draw_footers(document, receipt)
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data


def completeness(receipt: Receipt) -> str:
    """Says whether everything of the handover is back.

    :param receipt: The receipt.
    :return: ``ja``, or ``nein`` with the number still out (translated).
    """
    if receipt.complete:
        return _("ja")
    count = receipt.open_count
    return ngettext(
        "nein, %(num)s Objekt noch nicht zurück", "nein, %(num)s Objekte noch nicht zurück", count
    ) % {"num": count}


def receipt_facts(receipt: Receipt) -> list[tuple[str, str]]:
    """Lists the facts of the return as label and value.

    :param receipt: The receipt.
    :return: The facts in the order they are printed.
    """
    facts = [(_("Empfänger"), receipt.recipient)]
    if receipt.contact:
        facts.append((_("Kontakt"), receipt.contact))
    facts.append((_("Ausgabe am"), format_day(receipt.issued_on)))
    facts.append((_("Rückgabe am"), format_day(receipt.returned_on)))
    if receipt.returned_by:
        facts.append((_("Zurückgenommen von"), receipt.returned_by))
    facts.append((_("Vollständig zurück"), completeness(receipt)))
    return facts


def receipt_signature_rows() -> list[tuple[str, ...]]:
    """Lists the labels of the lines to sign on a receipt, row by row.

    :return: Place and date beside whoever brings the objects back, below whoever takes them.
    """
    return [(_(PLACE_LABEL), _(RETURNER_LABEL)), (_(TAKER_LABEL),)]


def _draw_open(writer: Writer, receipt: Receipt) -> None:
    """Draws the objects of the handover that are still out, nothing when everything is back.

    The heading names the day of the receipt: the list is the state when it is drawn.

    :param writer: Position on the page.
    :param receipt: The receipt.
    """
    if receipt.complete:
        return
    writer.y += 6 * PT_PER_MM
    # The heading never ends a page without the head and first row of its list
    writer.ensure(SIZES["text"] + 2 * PT_PER_MM + table_start_height())
    writer.y += SIZES["text"]
    heading = _("{heading} (Stand {day})").format(
        heading=_(OPEN_HEADING), day=format_day(receipt.created_on)
    )
    writer.heading(MARGIN, heading, SIZES["text"], CONTENT_WIDTH)
    writer.y += 2 * PT_PER_MM
    draw_table(
        writer,
        tuple(_(heading) for heading in OPEN_HEADINGS),
        OPEN_COLUMNS,
        [
            TableRow((f"{position}. {line.label}", format_day(line.due_on)), line.details)
            for position, line in enumerate(receipt.open_lines, start=1)
        ],
        receipt.more_open,
    )
