# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the slips of the list to bring (#608).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET …/bring-slip-templates`` and ``GET …/bring-slip-templates/{slip_template_id}`` read the
  slip templates of the group (name, heading, text, ingredients, whether a picture is set) with
  the read permission; ``POST …/bring-slip-templates``, ``POST …/bring-slip-templates/example``
  ("Beispiel Kuchen anlegen"), ``PATCH`` and ``DELETE …/bring-slip-templates/{slip_template_id}``
  change them with ``organisation.vorlagen``. ``GET|PUT|DELETE …/{slip_template_id}/image``
  reads, replaces or removes the picture (PNG, JPEG or WebP, stored as PNG).
- ``GET …/projects/{project_id}/bring-slips.pdf`` gives the numbers of the chosen slips and
  sends them as PDF, with ``organisation.helfer``: a day (``day``), a category (``category_id``),
  some pledges (``pledge_ids``), unsure pledges on request (``tentative``), blank slips per
  category (``blank``, ``blank_only``), ``format`` and ``duplex`` as for the info sheets.

Slip template, place and time of a category and the numbers of a pledge are fields of the list to
bring (``bring_api``). Slips never show a phone number. A row of another group answers 404.
"""

import uuid
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.answers import PNG, file_answer
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.models import PlanningBringSlipTemplate, QuotaMetric
from tutti.modules.organisation.access import (
    ApiOrganisationHelpersAccess,
    ApiOrganisationTemplatesAccess,
)
from tutti.modules.organisation.api import ProjectByPath, unprocessable
from tutti.modules.organisation.bring_slip_pdf import pdf_file_name, slips_document
from tutti.modules.organisation.bring_slips import (
    MAX_BLANK,
    MAX_IMAGE_BYTES,
    MAX_INGREDIENT,
    MAX_INGREDIENTS,
    Ingredient,
    SlipChoice,
    SlipTemplateValues,
    create_example,
    create_slip_template,
    delete_slip_template,
    image_key,
    ingredients_of,
    lock_template,
    pick_slips,
    remove_image,
    set_image,
    slip_templates,
    template_in_group,
    update_slip_template,
)
from tutti.modules.organisation.print_templates import MAX_TEXT
from tutti.modules.organisation.service import MAX_NAME, PlanningError
from tutti.print_sheets import SheetFormat
from tutti.quotas.guard import api_error
from tutti.quotas.reconcile import refresh_storage
from tutti.quotas.usage import QuotaExceededError, ensure_room
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


# --- Models ------------------------------------------------------------------------------------


class SlipIngredient(RequestModel):
    """An ingredient to tick on the back of a slip."""

    name: str = Field(max_length=MAX_INGREDIENT, description="E.g. „Mehl“")
    variety: bool = Field(False, description="Followed by a line „Sorte“, e.g. the kind of flour")


class SlipTemplateOut(ResponseModel):
    """A slip template of the group."""

    id: uuid.UUID
    name: str = Field(description="Name in the lists, e.g. „Kuchen“")
    title: str | None = Field(description="Heading on the front")
    body: str | None = Field(
        description="Text of the front; placeholders {vorname}, {fest}, {tag}, {ort}, "
        "{uhrzeit}, {verein}"
    )
    ingredients: list[SlipIngredient]
    has_image: bool = Field(description="Whether a picture is set, see `…/image`")


class SlipTemplateInput(RequestModel):
    """A new slip template."""

    name: str = Field(max_length=MAX_NAME)
    title: str | None = Field(None, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT)
    ingredients: list[SlipIngredient] = Field(default_factory=list, max_length=MAX_INGREDIENTS)


class SlipTemplatePatch(RequestModel):
    """Changes of a slip template; only the fields sent change."""

    name: Omittable[str] = Field(None, max_length=MAX_NAME)
    title: str | None = Field(None, max_length=MAX_NAME)
    body: str | None = Field(None, max_length=MAX_TEXT)
    ingredients: Omittable[list[SlipIngredient]] = Field(None, max_length=MAX_INGREDIENTS)


def template_out(template: PlanningBringSlipTemplate) -> SlipTemplateOut:
    """Converts a slip template.

    :param template: The template.
    :return: The JSON model.
    """
    return SlipTemplateOut(
        id=template.id,
        name=template.name,
        title=template.title,
        body=template.body,
        ingredients=[
            SlipIngredient(name=each.name, variety=each.variety)
            for each in ingredients_of(template)
        ],
        has_image=template.image_name is not None,
    )


def get_template(
    slip_template_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> PlanningBringSlipTemplate:
    """Loads the slip template of the path.

    :param slip_template_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return template_in_group(db, ctx.group, slip_template_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


TemplateByPath = Annotated[PlanningBringSlipTemplate, Depends(get_template)]


def _ingredients(values: list[SlipIngredient]) -> tuple[Ingredient, ...]:
    """Turns the ingredients of a request into values.

    :param values: The ingredients sent.
    :return: The values.
    """
    return tuple(Ingredient(each.name, each.variety) for each in values)


# --- Templates ---------------------------------------------------------------------------------


@router.get("/bring-slip-templates")
def list_slip_templates_api(ctx: ApiGroupAccess, db: DbSession) -> list[SlipTemplateOut]:
    """Lists the slip templates of the group by name.

    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :return: The templates.
    """
    return [template_out(row) for row in slip_templates(db, ctx.group)]


@router.post("/bring-slip-templates", status_code=status.HTTP_201_CREATED)
def create_slip_template_api(
    body: SlipTemplateInput, ctx: ApiOrganisationTemplatesAccess, db: DbSession
) -> SlipTemplateOut:
    """Adds a slip template without picture.

    :param body: The template.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :return: The new template.
    :raises HTTPException: 422 for a name the group has, too many ingredients or templates.
    """
    values = SlipTemplateValues(body.name, body.title, body.body, _ingredients(body.ingredients))
    try:
        template = create_slip_template(db, ctx.group, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return template_out(template)


@router.post("/bring-slip-templates/example", status_code=status.HTTP_201_CREATED)
def create_example_api(
    request: Request, ctx: ApiOrganisationTemplatesAccess, db: DbSession
) -> SlipTemplateOut:
    """Creates the example "Kuchen" with texts, ingredients and the drawing of a cake.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :return: The new template; its name gets a number when "Kuchen" is taken.
    :raises HTTPException: 422 for too many templates, 409 (code ``quota_exceeded``) when the
        storage of the account is full.
    """
    settings = request.app.state.settings
    store = file_store(settings)
    try:
        ensure_room(db, settings, ctx.group.account_id, QuotaMetric.STORAGE, ctx.group.id)
        template = create_example(db, store, ctx.group)
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    return template_out(template)


@router.get("/bring-slip-templates/{slip_template_id}")
def get_slip_template_api(ctx: ApiGroupAccess, template: TemplateByPath) -> SlipTemplateOut:
    """Reads a slip template.

    :param ctx: Group context; the registry checked the read permission.
    :param template: Template from the path.
    :return: The template.
    """
    del ctx  # checked by the dependency
    return template_out(template)


@router.patch("/bring-slip-templates/{slip_template_id}")
def update_slip_template_api(
    body: SlipTemplatePatch,
    ctx: ApiOrganisationTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
) -> SlipTemplateOut:
    """Changes a slip template; only the fields sent change.

    :param body: The changes.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :return: The template.
    :raises HTTPException: 422 for a value that breaks a rule or ``null`` for ``name``.
    """
    sent = body.model_fields_set
    values = SlipTemplateValues(
        name=body.name if "name" in sent else template.name,
        title=body.title if "title" in sent else template.title,
        body=body.body if "body" in sent else template.body,
        ingredients=_ingredients(body.ingredients or [])
        if "ingredients" in sent
        else ingredients_of(template),
    )
    try:
        update_slip_template(db, ctx.group, template, values)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return template_out(template)


@router.delete("/bring-slip-templates/{slip_template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_slip_template_api(
    request: Request, ctx: ApiOrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
) -> Response:
    """Deletes a slip template with its picture; categories using it are left without one.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :return: 204.
    """
    store = file_store(request.app.state.settings)
    delete_slip_template(db, store, template)
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/bring-slip-templates/{slip_template_id}/image",
    response_class=Response,
    responses=file_answer(PNG, ranges=True),
)
def template_image_api(request: Request, ctx: ApiGroupAccess, template: TemplateByPath) -> Response:
    """Sends the picture of a slip template.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param template: Template from the path.
    :return: The PNG.
    :raises HTTPException: 404 without a picture.
    """
    del ctx  # checked by the dependency
    key = image_key(template)
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        return file_store(request.app.state.settings).response(
            request, key, "image/png", {"Cache-Control": "private, no-store"}
        )
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


@router.put("/bring-slip-templates/{slip_template_id}/image")
def upload_image_api(
    request: Request,
    ctx: ApiOrganisationTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    file: Annotated[UploadFile, File()],
) -> SlipTemplateOut:
    """Replaces the picture of a slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :param file: PNG, JPEG or WebP, at most 2 MB; stored as PNG of at most 1200 pixels.
    :return: The template.
    :raises HTTPException: 422 for another type, a file too large or not readable, 409 (code
        ``quota_exceeded``) when the storage of the account is full.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    store = file_store(settings)
    try:
        # Before the counter, as when its picture is removed
        lock_template(db, template)
        ensure_room(db, settings, ctx.group.account_id, QuotaMetric.STORAGE)
        set_image(db, store, template, file.file.read(MAX_IMAGE_BYTES + 1))
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error, {"image": "file"}) from error
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    return template_out(template)


@router.delete("/bring-slip-templates/{slip_template_id}/image")
def delete_image_api(
    request: Request, ctx: ApiOrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
) -> SlipTemplateOut:
    """Removes the picture of a slip template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session.
    :param template: Template from the path.
    :return: The template.
    """
    store = file_store(request.app.state.settings)
    remove_image(db, store, template)
    refresh_storage(db, store, ctx.group.account_id)
    db.commit()
    return template_out(template)


# --- Printing ----------------------------------------------------------------------------------


@router.get(
    "/projects/{project_id}/bring-slips.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The slips as PDF"}},
)
def bring_slips_pdf_api(
    request: Request,
    ctx: ApiOrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[date | None, Query(description="Only categories of this day")] = None,
    category_id: Annotated[uuid.UUID | None, Query(description="Only this category")] = None,
    pledge_ids: Annotated[
        list[uuid.UUID] | None,
        Query(max_length=500, description="Only these pledges, also unsure ones"),
    ] = None,
    tentative: Annotated[
        bool, Query(description="Print unsure pledges too (without `pledge_ids`)")
    ] = False,
    blank: Annotated[
        int, Query(ge=0, le=MAX_BLANK, description="Blank slips per category, numbers go on")
    ] = 0,
    blank_only: Annotated[bool, Query(description="Only blank slips, no pledges")] = False,
    format: Annotated[  # noqa: A002
        SheetFormat, Query(description="`a5`: two on A4 landscape, `a4`: one per page")
    ] = SheetFormat.A5_TWO_UP,
    duplex: Annotated[bool, Query(description="Printed on both sides")] = True,
) -> Response:
    """Gives the numbers of the chosen slips and draws them as PDF.

    Numbers run per category; a pledge gets one per piece on its first print and keeps it, blank
    slips draw from the same counter. Categories without a slip template are left out.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Only categories of this day.
    :param category_id: Only this category.
    :param pledge_ids: Only these pledges.
    :param tentative: Print unsure pledges too.
    :param blank: Blank slips per category.
    :param blank_only: Only blank slips.
    :param format: ``a5`` (default) or ``a4``.
    :param duplex: Double-sided (default), the backs of A5 swapped for turning over the short edge.
    :return: The PDF.
    :raises HTTPException: 422 for a category or pledge not of the choice, without any slip or
        for more slips than one PDF takes (nothing is numbered then), 429 above the limit
        ``shifts``.
    """
    enforce(request, "shifts", str(ctx.user.id))
    choice = SlipChoice(
        day=day,
        category_id=category_id,
        pledge_ids=tuple(pledge_ids or ()),
        tentative=tentative,
        blank=blank,
        blank_only=blank_only,
    )
    try:
        parts = pick_slips(db, ctx.group, project, choice)
        pdf = slips_document(
            db, file_store(request.app.state.settings), ctx.group, project, parts, format, duplex
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error, {"pledge_id": "pledge_ids"}) from error
    db.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=utf-8''{quote(pdf_file_name(project.name))}"
            ),
            "Cache-Control": "private, no-store",
        },
    )
