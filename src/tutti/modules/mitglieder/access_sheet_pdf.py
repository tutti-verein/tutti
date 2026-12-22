# SPDX-License-Identifier: AGPL-3.0-or-later
"""Print sheet with the access link of one person and its QR code (#723, #713).

The member hands the sheet to the person: name and number, a large QR code, the link in writing,
the day it expires and a short how-to. The token is never stored (only its hash), so the sheet
can only be drawn from the page that shows the new link; the route checks that the token still
belongs to an open link of this person. It draws in the print design of the group like the other
sheets of the card index. The file decides nothing about rights.
"""

from dataclasses import dataclass, field
from datetime import date

import pymupdf

from tutti.clock import today
from tutti.filestore import FileStore
from tutti.i18n import _, format_day
from tutti.labels.render import PT_PER_MM, draw_qr, wrap_all
from tutti.loans.slip_render import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    Writer,
    draw_footers,
    draw_head,
)
from tutti.models import Group
from tutti.print_design import heading_font_ttf, hex_to_rgb, logo_png

# Edge of the QR code and characters per line of the written link
QR_EDGE = 90 * PT_PER_MM
URL_CHARS = 48
NAME_SIZE = 16.0
TEXT_SIZE = 10.5


@dataclass(frozen=True)
class AccessSheet:
    """The sheet with the design of the group; it satisfies the ``Sheet`` protocol of the slip.

    :param name: Name of the person.
    :param number: Member number.
    :param url: The full link with the token.
    :param expires_on: Last day the link works.
    :param group_name: Name of the group for the letterhead.
    :param logo: Logo of the group as PNG, ``None`` without one.
    :param color: Primary colour of the print design.
    :param heading_font: Heading font as TrueType, ``None`` for Inter.
    :param created_on: Day of drawing, for the footer.
    :param notes: Unused, the page writer of the slip asks for it.
    """

    name: str
    number: str
    url: str
    expires_on: date
    group_name: str
    logo: bytes | None = None
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    heading_font: bytes | None = None
    created_on: date = field(default_factory=today)
    notes: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        """Heading of the file.

        :return: ``Zugang zur Mitgliederverwaltung``.
        """
        return _("Zugang zur Mitgliederverwaltung")


def load_sheet(
    group: Group, store: FileStore, name: str, number: str, url: str, expires_on: date
) -> AccessSheet:
    """Adds the print design of the group to the data of the link.

    :param group: The group, for the letterhead.
    :param store: File store of the instance, for logo and heading font.
    :param name: Name of the person.
    :param number: Member number.
    :param url: The full link.
    :param expires_on: Last day the link works.
    :return: The sheet ready to draw.
    """
    return AccessSheet(
        name=name,
        number=number,
        url=url,
        expires_on=expires_on,
        group_name=group.name,
        logo=logo_png(store, group),
        color=hex_to_rgb(group.print_primary_color),
        heading_font=heading_font_ttf(store, group),
    )


def render_access_sheet(sheet: AccessSheet) -> bytes:
    """Draws the sheet into a one page PDF.

    :param sheet: What ``load_sheet`` returned.
    :return: The PDF file.
    """
    document = pymupdf.open()
    writer = Writer(document, sheet)  # type: ignore[arg-type]
    draw_head(writer, sheet)  # type: ignore[arg-type]
    writer.y += NAME_SIZE * 2
    writer.text(MARGIN, sheet.name or sheet.number, "bold", NAME_SIZE, CONTENT_WIDTH, writer.color)
    writer.y += TEXT_SIZE * 1.6
    writer.text(
        MARGIN,
        _("Mitglied Nr. {number}").format(number=sheet.number),
        "regular",
        TEXT_SIZE,
        CONTENT_WIDTH,
        GREY,
    )
    writer.y += 6 * PT_PER_MM
    left = MARGIN + (CONTENT_WIDTH - QR_EDGE) / 2
    draw_qr(
        writer.page, pymupdf.Rect(left, writer.y, left + QR_EDGE, writer.y + QR_EDGE), sheet.url
    )
    writer.y += QR_EDGE + 6 * PT_PER_MM
    for chunk in (
        sheet.url[start : start + URL_CHARS] for start in range(0, len(sheet.url), URL_CHARS)
    ):
        writer.y += 9 * 1.4
        writer.text(MARGIN, chunk, "regular", 9, CONTENT_WIDTH)
    writer.y += 6 * PT_PER_MM
    steps = (
        _("Scanne den QR-Code mit dem Handy oder öffne den Link im Browser."),
        _("Melde dich an und bestätige, dass dieser Eintrag zu dir gehört."),
        _("Der Link gilt bis {day} und lässt sich nur einmal benutzen.").format(
            day=format_day(sheet.expires_on)
        ),
        _("Gib ihn nicht weiter: Wer ihn hat, kann sich mit deinem Eintrag verbinden."),
    )
    for number, step in enumerate(steps, 1):
        for index, line in enumerate(wrap_all(step, "regular", TEXT_SIZE, CONTENT_WIDTH - 20)):
            writer.y += TEXT_SIZE * 1.4
            writer.text(MARGIN, f"{number}." if index == 0 else "", "bold", TEXT_SIZE, 20)
            writer.text(MARGIN + 20, line, "regular", TEXT_SIZE, CONTENT_WIDTH - 20)
        writer.y += 3
    draw_footers(document, sheet)  # type: ignore[arg-type]
    data = document.tobytes(garbage=3, deflate=True)
    document.close()
    return data
