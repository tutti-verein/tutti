# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the info sheets of the helpers of a project (#607).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET …/projects/{project_id}/info-sheet`` texts, picture, contact and switches of the info
  sheet (the default texts of the group while the project has none of its own, ``own`` false);
  ``PUT`` stores them.
- ``GET …/projects/{project_id}/info-sheets.pdf`` the sheets as PDF like the page: everybody, one
  person (``person_id``), the people of a day (``day``) or of an area (``area_id``), ``format``
  ``a5`` (two on A4 landscape, backs swapped for double-sided printing) or ``a4``, ``duplex``.
  Every print remembers what the sheets showed, for "Seit dem letzten Druck geändert".
- ``GET …/mine/info-sheet.pdf`` (``mine_api``) the own sheet of the member asking.

Place and hint of an area for the sheets are fields of the area (``shift_api``). All routes here
need ``organisation.schichten`` besides reading; the contact's phone number is the only one they
return or print, phone numbers of the card index never.
"""

import uuid
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.models import PlanningPerson
from tutti.modules.organisation.access import ApiOrganisationShiftsAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.info_sheet_pdf import document_for, pdf_file_name
from tutti.modules.organisation.info_sheets import (
    SheetValues,
    choose,
    own_sheets,
    record_prints,
    save_sheet,
    sheet_image,
    sheet_row,
    sheet_set,
    sheet_values,
)
from tutti.modules.organisation.service import PlanningError
from tutti.print_sheets import SheetFormat
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class InfoSheetFields(BaseModel):
    """Texts, picture, contact and switches of an info sheet."""

    intro: str | None = Field(None, description="Greeting at the top of the front; placeholders")
    plan_note: str | None = Field(None, description="„Zum Einteilungsplan“; placeholders")
    work_note: str | None = Field(None, description="Set-up, tear-down and food; placeholders")
    closing: str | None = Field(None, description="Thanks and sender; placeholders")
    contact_name: str | None = Field(None, description="Whom to ask, under „Fragen?“")
    contact_phone: str | None = Field(
        None, description="Phone number of the contact, the only one on the sheet"
    )
    image_id: uuid.UUID | None = Field(None, description="A photo of the project's documents")
    show_setup_days: bool = Field(True, description="Table of the days of set-up and tear-down")
    show_team: bool = Field(True, description="„Wer ist dabei?“ on each shift")
    show_pledges: bool = Field(True, description="Pledges of the list to bring")
    show_tentative: bool = Field(True, description="Shifts marked „vorläufig“; else left out")


class InfoSheetOut(InfoSheetFields):
    """The info sheet of a project."""

    project_id: uuid.UUID
    own: bool = Field(description="`false` while the project uses the default texts of the group")


def sheet_out(
    db: DbSession, ctx: ApiOrganisationShiftsAccess, project: ProjectByPath
) -> InfoSheetOut:
    """Reads the info sheet of a project as response model.

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: The response model.
    """
    values = sheet_values(db, ctx.group, project)
    return InfoSheetOut(
        project_id=project.id, own=sheet_row(db, project) is not None, **values.__dict__
    )


@router.get("/projects/{project_id}/info-sheet")
def get_info_sheet_api(
    ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> InfoSheetOut:
    """Reads texts, picture, contact and switches of the info sheet of a project.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The info sheet.
    """
    return sheet_out(db, ctx, project)


@router.put("/projects/{project_id}/info-sheet")
def put_info_sheet_api(
    body: InfoSheetFields, ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> InfoSheetOut:
    """Stores the info sheet of a project; fields left out are stored empty or switched on.

    :param body: The info sheet.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The info sheet.
    :raises HTTPException: 422 for a text that is too long, a phone number with letters or
        without a name, or a picture that is not a photo of the project.
    """
    try:
        save_sheet(db, ctx.group, project, SheetValues(**body.model_dump()))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return sheet_out(db, ctx, project)


@router.get(
    "/projects/{project_id}/info-sheets.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The info sheets as PDF"}},
)
def info_sheets_pdf_api(
    request: Request,
    ctx: ApiOrganisationShiftsAccess,
    db: DbSession,
    project: ProjectByPath,
    person_id: Annotated[
        uuid.UUID | None, Query(description="Only this person of the card index")
    ] = None,
    membership_id: Annotated[
        uuid.UUID | None,
        Query(description="Only this member, also when entered only through a duty"),
    ] = None,
    day: Annotated[date | None, Query(description="Only people with a duty on this day")] = None,
    area_id: Annotated[
        uuid.UUID | None, Query(description="Only people with a duty in this area")
    ] = None,
    format: Annotated[  # noqa: A002
        SheetFormat, Query(description="`a5`: two on A4 landscape, `a4`: one per page")
    ] = SheetFormat.A5_TWO_UP,
    duplex: Annotated[bool, Query(description="Printed on both sides")] = True,
) -> Response:
    """Draws the info sheets of the people of the shift plan as PDF, by last name.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :param person_id: Only this person of the card index (with the member it is linked to).
    :param membership_id: Only this member (with the card index entry linked to them).
    :param day: Only people with a duty on this day.
    :param area_id: Only people with a duty in this area.
    :param format: ``a5`` (default) or ``a4``.
    :param duplex: Double-sided (default), the backs of A5 swapped for turning over the short edge.
    :return: The PDF. Every print remembers what the sheets showed, so they no longer count as
        changed since the last print.
    :raises HTTPException: 404 when nobody of the choice has a sheet (a person, day or area
        without duties of people), 422 for an unknown format or more notes than one PDF takes
        (``print_sheets.MAX_LEAVES``), 429 above the limit ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    sheets = sheet_set(db, ctx.group, project)
    keys = None
    if person_id is not None or membership_id is not None:
        keys = [f"p:{person_id}"] if person_id is not None else []
        linked = db.get(PlanningPerson, person_id) if person_id is not None else None
        member = membership_id or (
            linked.membership_id if linked is not None and linked.group_id == ctx.group.id else None
        )
        if member is not None:
            keys += [each.key for each in own_sheets(db, ctx.group, sheets, member)]
    people = choose(sheets, keys=keys, day=day, area_id=area_id)
    if not people:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        pdf = document_for(
            file_store(request.app.state.settings),
            ctx.group,
            sheets,
            people,
            format,
            duplex,
            lambda: sheet_image(db, sheets),
        )
    except PlanningError as error:
        raise unprocessable(error) from error
    record_prints(db, sheets, people)
    db.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=utf-8''{quote(pdf_file_name(project.name, people))}"
            ),
            "Cache-Control": "private, no-store",
        },
    )
