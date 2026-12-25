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
- ``DELETE …/projects/{project_id}/info-sheet`` drops the texts of the project, it uses the
  default texts of the group again.
- ``GET …/print-templates`` the default texts of the group per kind of sheet; ``PUT
  …/print-templates/{print_kind}`` saves them, ``DELETE`` brings back the built-in texts.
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
from pydantic import Field

from tutti.api.models import ANSWER_CONFIG, RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.input_limits import MAX_ENTRIES
from tutti.models import PlanningPerson
from tutti.modules.organisation.access import ApiOrganisationShiftsAccess
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.contacts import MAX_PHONE
from tutti.modules.organisation.info_sheet_pdf import document_for, pdf_file_name
from tutti.modules.organisation.info_sheets import (
    SheetValues,
    choose,
    own_sheets,
    record_prints,
    reset_sheet,
    save_sheet,
    sheet_image,
    sheet_row,
    sheet_set,
    sheet_values,
)
from tutti.modules.organisation.print_templates import (
    MAX_TEXT,
    PRINT_KINDS,
    PrintKind,
    group_texts,
    has_group_texts,
    kind_of,
    reset_group_texts,
    set_group_texts,
)
from tutti.modules.organisation.service import MAX_NAME, PlanningError
from tutti.print_sheets import SheetFormat
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


# A text of several lines, checked when it is saved
SheetText = Annotated[str, Shown(max_length=MAX_TEXT)]


class InfoSheetFields(RequestModel):
    """Texts, picture, contact and switches of an info sheet."""

    intro: SheetText | None = Field(
        None, description="Greeting at the top of the front; placeholders"
    )
    plan_note: SheetText | None = Field(None, description="„Zum Einteilungsplan“; placeholders")
    work_note: SheetText | None = Field(
        None, description="Set-up, tear-down and food; placeholders"
    )
    closing: SheetText | None = Field(None, description="Thanks and sender; placeholders")
    contact_name: Annotated[str, Shown(max_length=MAX_NAME)] | None = Field(
        None, description="Whom to ask, under „Fragen?“"
    )
    contact_phone: Annotated[str, Shown(max_length=MAX_PHONE)] | None = Field(
        None, description="Phone number of the contact, the only one on the sheet"
    )
    image_id: uuid.UUID | None = Field(None, description="A photo of the project's documents")
    show_setup_days: bool = Field(True, description="Table of the days of set-up and tear-down")
    show_team: bool = Field(True, description="„Wer ist dabei?“ on each shift")
    show_pledges: bool = Field(True, description="Pledges of the list to bring")
    show_tentative: bool = Field(True, description="Shifts marked „vorläufig“; else left out")


class InfoSheetOut(InfoSheetFields):
    """The info sheet of a project."""

    model_config = ANSWER_CONFIG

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


@router.delete("/projects/{project_id}/info-sheet")
def reset_info_sheet_api(
    ctx: ApiOrganisationShiftsAccess, db: DbSession, project: ProjectByPath
) -> InfoSheetOut:
    """Drops the texts of a project, so it uses the default texts of the group again.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :param project: Project from the path.
    :return: The info sheet now in force (``own`` false); the same when it had no texts of its own.
    """
    if reset_sheet(db, project):
        db.commit()
    return sheet_out(db, ctx, project)


class PrintTextFieldOut(ResponseModel):
    """One text of a kind of sheet."""

    key: str = Field(description="Key of the text, as in `PUT …/print-templates/{print_kind}`")
    label: str
    builtin: str = Field(description="Built-in text in the language of the request")
    value: str | None = Field(description="Text in force; `null` when saved empty (left out)")


class PrintTemplateOut(ResponseModel):
    """The default texts of a group for one kind of sheet."""

    key: str = Field(description="Key of the kind, e.g. `info_sheet`")
    label: str
    description: str
    own: bool = Field(description="`false` while the built-in texts apply")
    max_length: int = Field(description="Most characters of one text")
    fields: list[PrintTextFieldOut]


class PrintTemplateIn(RequestModel):
    """Texts to save for a kind of sheet."""

    texts: dict[str, SheetText | None] = Field(
        max_length=MAX_ENTRIES,
        description="Text by key; keys left out are saved empty, unknown keys are ignored",
    )


def print_template_out(
    db: DbSession, ctx: ApiOrganisationShiftsAccess, kind: PrintKind
) -> PrintTemplateOut:
    """Reads the default texts of a group for one kind of sheet as response model.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind of sheet.
    :return: The response model.
    """
    texts = group_texts(db, ctx.group, kind.key)
    return PrintTemplateOut(
        key=kind.key,
        label=str(kind.label),
        description=str(kind.description),
        own=has_group_texts(db, ctx.group, kind.key),
        max_length=MAX_TEXT,
        fields=[
            PrintTextFieldOut(
                key=each.key,
                label=str(each.label),
                builtin=str(each.default),
                value=texts.get(each.key),
            )
            for each in kind.fields
        ],
    )


def _kind(print_kind: str) -> PrintKind:
    """Finds a kind of sheet of the path.

    :param print_kind: Key of the kind.
    :return: The kind.
    :raises HTTPException: 404 for an unknown kind.
    """
    try:
        return kind_of(print_kind)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


@router.get("/print-templates")
def list_print_templates(ctx: ApiOrganisationShiftsAccess, db: DbSession) -> list[PrintTemplateOut]:
    """Lists the default texts of the group for every kind of printed sheet.

    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :return: One entry per kind.
    """
    return [print_template_out(db, ctx, kind) for kind in PRINT_KINDS]


@router.put("/print-templates/{print_kind}")
def put_print_template(
    print_kind: str, body: PrintTemplateIn, ctx: ApiOrganisationShiftsAccess, db: DbSession
) -> PrintTemplateOut:
    """Saves the default texts of one kind of sheet; every new project starts with them.

    :param print_kind: Key of the kind.
    :param body: The texts; keys left out are saved empty.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :return: The texts as stored.
    :raises HTTPException: 404 for an unknown kind, 422 for a text that is too long.
    """
    kind = _kind(print_kind)
    try:
        set_group_texts(db, ctx.group, kind.key, body.texts)
    except PlanningError as error:
        db.rollback()
        names = {each.key: f"texts.{each.key}" for each in kind.fields}
        raise unprocessable(error, names) from error
    db.commit()
    return print_template_out(db, ctx, kind)


@router.delete("/print-templates/{print_kind}")
def reset_print_template(
    print_kind: str, ctx: ApiOrganisationShiftsAccess, db: DbSession
) -> PrintTemplateOut:
    """Brings back the built-in texts of one kind of sheet.

    :param print_kind: Key of the kind.
    :param ctx: Group context with ``organisation.schichten``.
    :param db: Database session.
    :return: The built-in texts (``own`` false); the same when the group saved none.
    :raises HTTPException: 404 for an unknown kind.
    """
    kind = _kind(print_kind)
    reset_group_texts(db, ctx.group, kind.key)
    db.commit()
    return print_template_out(db, ctx, kind)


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
