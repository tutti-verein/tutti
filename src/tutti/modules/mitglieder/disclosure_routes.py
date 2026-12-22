# SPDX-License-Identifier: AGPL-3.0-or-later
"""Downloads of the information on one person's data (#724, part 3): PDF and JSON.

``GET /g/{slug}/register/people/{person_id}/disclosure.pdf`` and ``…/disclosure.json`` need
``mitglieder.bearbeiten``; fees and the bank hint are only in them with ``mitglieder.beitraege``.
A person of another club answers 404. The files are never cached. The router comes before
``people_router`` so that the id route does not take these paths.
"""

import json
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import Response

from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import content_disposition, file_store
from tutti.groups.routes import not_found
from tutti.i18n import _, format_day
from tutti.modules.mitglieder import bank_log, disclosure
from tutti.modules.mitglieder.access import FEES, RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.person_pdf import SheetCollection, SheetPage, render_collection
from tutti.print_design import heading_font_ttf, hex_to_rgb, logo_png

router = APIRouter(prefix="/g/{slug}/register/people", tags=["register"])


class DisclosureCollection(SheetCollection):
    """The sheet writer's file with the heading of an information instead of a master sheet."""

    @property
    def title(self) -> str:
        """Heading of the file.

        :return: ``Auskunft`` with the day.
        """
        return f"{_('Auskunft')} {format_day(self.on)}"


def _load(db: DbSession, ctx: RegisterWriteAccess, person_id: uuid.UUID):
    """Collects the information or answers 404.

    :param db: Database session.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param person_id: The person.
    :return: The person and the sections.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        return disclosure.collect(db, account_scope(ctx), person_id, with_fees=ctx.can(FEES))
    except RegisterPersonError as error:
        raise not_found() from error


def _log_bank(db: DbSession, ctx: RegisterWriteAccess, person, sections) -> None:  # noqa: ANN001
    """Writes the access log when the file holds bank data.

    :param db: Database session; committed here.
    :param ctx: Group context.
    :param person: The person.
    :param sections: The sections that go into the file.
    """
    if any(section.key == "bank" for section in sections):
        bank_log.record(db, ctx, bank_log.INFORMATION, person)
        db.commit()


@router.get("/{person_id}/disclosure.json", response_class=Response)
def disclosure_json(ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID) -> Response:
    """Sends the stored data of one person as a JSON file.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person.
    :return: The file.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person, sections = _load(db, ctx, person_id)
    _log_bank(db, ctx, person, sections)
    body = json.dumps(disclosure.as_json(person, sections), ensure_ascii=False, indent=2)
    return Response(
        body,
        media_type="application/json",
        headers={
            "Content-Disposition": content_disposition(
                "attachment", f"auskunft-{person.member_number}.json"
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get("/{person_id}/disclosure.pdf", response_class=Response)
def disclosure_pdf(
    request: Request, ctx: RegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> Response:
    """Sends the stored data of one person as a PDF in the print design.

    :param request: Current request, its settings name the file store.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person.
    :return: The file.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person, sections = _load(db, ctx, person_id)
    _log_bank(db, ctx, person, sections)
    store = file_store(request.app.state.settings)
    collection = DisclosureCollection(
        group_name=ctx.group.name,
        pages=(
            SheetPage(
                name=f"{person.first_name} {person.last_name}".strip(),
                number=person.member_number,
                sections=disclosure.as_facts(sections),
            ),
        ),
        on=today(),
        logo=logo_png(store, ctx.group),
        color=hex_to_rgb(ctx.group.print_primary_color),
        heading_font=heading_font_ttf(store, ctx.group),
    )
    return Response(
        render_collection(collection),
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition(
                "attachment", f"auskunft-{person.member_number}.pdf"
            ),
            "Cache-Control": "no-store",
        },
    )
