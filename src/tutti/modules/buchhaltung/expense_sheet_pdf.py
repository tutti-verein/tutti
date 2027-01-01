# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the blank sheet for expenses on paper (#1429).

Members hand in what they paid in the app ("Meine Auslagen"). Whoever does not use it fills in this
sheet and glues the receipt to it; the treasurer enters it under "Auslagen" for the member. It
asks for the same things as the form of the app, in the same order. The details stand at the top
and the receipt goes below them, so a scan shows both and nothing is covered. Its hint and its
footer are settings of the books (``AccountingSettings.expense_sheet_note`` and
``expense_sheet_footer``).
"""

from fastapi import Request, Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.config import Settings
from tutti.filestore import content_disposition, file_store
from tutti.i18n import _
from tutti.labels.render import PT_PER_MM
from tutti.models import Group
from tutti.modules.buchhaltung.books import legal_name
from tutti.modules.buchhaltung.setup import settings_of
from tutti.paper_form import SMALL_SIZE, FormWriter, load_form
from tutti.ratelimit import enforce

# Least room for the receipt: long texts of the club move it to a page of its own
RECEIPT_HEIGHT = 80 * PT_PER_MM


def render_expense_sheet(db: Session, settings: Settings, group: Group) -> bytes:
    """Draws the sheet for the books of a group.

    :param db: Database session.
    :param settings: Settings of the app, for the file store.
    :param group: The group that prints it, its print design is used.
    :return: The PDF file.
    """
    books = settings_of(db, group.books_id)
    writer = FormWriter(
        load_form(
            group,
            file_store(settings),
            _("Auslagenersatz"),
            legal_name(db, group.books_id),
            books.expense_sheet_footer,
        )
    )
    for label in (
        _("Vorname und Name"),
        _("Betrag in Euro"),
        _("Datum des Belegs"),
        _("Wofür"),
        _("Gruppe oder Projekt"),
    ):
        writer.blank(label)
    writer.choices("", (_("Mit Karte oder Geld des Vereins bezahlt, nichts zu erstatten"),))
    writer.choices("", (_("Ich will das Geld nicht zurück und spende es dem Verein"),))
    for label in (_("Kontoinhaber"), _("IBAN")):
        writer.blank(label)
    writer.signatures((_("Ort, Datum"), _("Unterschrift")))
    writer.space(3)
    writer.paragraph(
        books.expense_sheet_note or _("Bitte mit dem Beleg bei der Kasse abgeben."), SMALL_SIZE
    )
    writer.space(4)
    writer.rest_frame(
        (
            _("Beleg nur in dieses Feld kleben, dann bleibt beim Scannen alles lesbar."),
            _("Größere Belege auf die Rückseite kleben oder als eigenes Blatt beilegen."),
        ),
        RECEIPT_HEIGHT,
    )
    return writer.finish()


def send_expense_sheet(request: Request, ctx: GroupContext, db: Session) -> Response:
    """Answers with the sheet, for the page and the API.

    :param request: Current request, for the settings and the rate limit.
    :param ctx: Group context.
    :param db: Database session.
    :return: The PDF, shown in the browser.
    :raises HTTPException: 429 above the limit.
    """
    enforce(request, "slips", str(ctx.user.id))
    return Response(
        render_expense_sheet(db, request.app.state.settings, ctx.group),
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", "auslagenersatz.pdf"),
            "Cache-Control": "private, no-store",
        },
    )
