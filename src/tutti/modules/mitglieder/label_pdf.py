# SPDX-License-Identifier: AGPL-3.0-or-later
"""Address labels of the card index (#723) on the sheets of the inventory labels.

The format comes from ``tutti.labels.layouts`` (A4 3 × 8 and the others), the fonts and the cell
geometry from ``tutti.labels.render``. An address label has no QR code: name in bold, street, then
postal code and city. People without a street and a city have no label. The file decides nothing
about rights, the route does.
"""

import pymupdf

from tutti.i18n import _
from tutti.labels.layouts import LabelLayout
from tutti.labels.render import (
    FONT_NAMES,
    MAX_LABELS,
    PT_PER_MM,
    _cell,
    _write,
    fit_text,
    font_buffer,
)
from tutti.models import RegisterPerson
from tutti.modules.mitglieder.people import display_name


def address_lines(person: RegisterPerson) -> tuple[str, ...]:
    """Writes the lines of the label of one person.

    :param person: The person.
    :return: Name, street, postal code with city, and the country when it is set; empty when the
        person has neither a street nor a city.
    """
    town = " ".join(part for part in (person.postal_code, person.city) if part)
    if not person.street and not town:
        return ()
    return tuple(
        line for line in (display_name(person), person.street, town, person.country) if line
    )


def render_address_labels(
    people: list[RegisterPerson], layout: LabelLayout, start: int = 1
) -> bytes:
    """Draws the address labels of some people.

    :param people: The people in print order; those without an address are skipped.
    :param layout: A sheet format; rolls are accepted, too.
    :param start: Position of the first label on the first sheet, from 1, for sheets that are
        partly used.
    :return: The PDF file.
    :raises ValueError: Without any address, with more than ``MAX_LABELS`` or a start outside the
        sheet.
    """
    labels = [lines for lines in map(address_lines, people) if lines]
    if not labels:
        raise ValueError(_("Keine Einträge mit Anschrift."))
    if len(labels) > MAX_LABELS:
        raise ValueError(_("Höchstens {max} Etiketten auf einmal.").format(max=MAX_LABELS))
    if not 1 <= start <= layout.per_page:
        raise ValueError(
            _("Die Startposition liegt zwischen 1 und {max}.").format(max=layout.per_page)
        )
    offset = start - 1 if layout.is_sheet else 0
    size = min(10.0, 10.0 * layout.label_height / 37.0 + 1.5)
    pad = 4 * PT_PER_MM
    document = pymupdf.open()
    page = None
    for index, lines in enumerate(labels):
        position = (index + offset) % layout.per_page
        if page is None or position == 0:
            page = document.new_page(
                width=layout.page_width * PT_PER_MM, height=layout.page_height * PT_PER_MM
            )
            for weight, name in FONT_NAMES.items():
                page.insert_font(fontname=name, fontbuffer=font_buffer(weight))
        cell = _cell(layout, position)
        width = cell.width - 2 * pad
        y = cell.y0 + (cell.height - len(lines) * size * 1.25) / 2 + size
        for number, line in enumerate(lines):
            weight = "bold" if number == 0 else "regular"
            _write(page, cell.x0 + pad, y, fit_text(line, weight, size, width), weight, size)
            y += size * 1.25
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
