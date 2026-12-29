# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the card index of helpers and the requests per project (#542).

Below ``/g/{slug}/organisation``:

- ``/helpers`` the card index with search and filters (circle, affiliation, archived, suggested
  for deletion), ``/helpers/new`` and ``/helpers/{helper_id}`` a person with the projects of the
  last years and the answers, ``/helpers/members`` takes members of the group over,
  ``/helpers/settings`` keeps the circles and the years after which people are suggested for
  deletion, ``/helpers/import`` reads an old list from Excel or CSV with preview.
- ``/projects/{project_id}/requests`` the request list of a project with filters (answer, "von
  mir angefragt", circle, search), figures, the column "Vorjahr" and the quick change of the
  answer (htmx, without JavaScript a button), ``…/requests/add`` puts people on the list,
  ``…/requests/previous`` takes over last year's list, ``…/requests/export`` downloads it.
- ``/helper-requests/{helper_request_id}`` one request with its history.

Every route needs ``organisation.helfer`` besides the read permission of the module (checked by
the registry): the card index holds phone numbers, emails and notes of people without an account.
A person, request or project of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.datastructures import FormData

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, ngettext
from tutti.models import PlanningPerson, PlanningProject, PlanningRequest, RequestStatus
from tutti.modules.organisation.access import OrganisationHelpersAccess
from tutti.modules.organisation.helper_export import FORMATS, file_name, render
from tutti.modules.organisation.helper_import import (
    FIELDS as IMPORT_FIELDS,
)
from tutti.modules.organisation.helper_import import (
    ImportReport,
    Mapping,
    analyze,
    import_report,
    suggest_mapping,
)
from tutti.modules.organisation.helpers import (
    MAX_RETENTION_YEARS,
    MISMATCH_LABELS,
    REQUEST_KIND,
    STATUS_LABELS,
    Asker,
    PeopleFilter,
    PersonValues,
    RequestFilter,
    RequestValues,
    add_members,
    add_register_people,
    add_requests,
    affiliations,
    assigned_without_request,
    circles,
    create_person,
    delete_person,
    delete_request,
    has_previous,
    is_stale,
    lock_request,
    member_names,
    members_to_add,
    people,
    people_to_ask,
    people_total,
    person_in_group,
    person_projects,
    person_row,
    project_requests,
    request_figures,
    request_in_group,
    retention_years,
    set_circles,
    set_request_status,
    set_retention_years,
    stale_count,
    stale_since,
    take_over_previous,
    update_person,
    update_request,
)
from tutti.modules.organisation.list_filter import (
    FilterCheck,
    FilterOption,
    FilterSelect,
    ListFilter,
)
from tutti.modules.organisation.register_link import (
    UNKNOWN_PERSON,
)
from tutti.modules.organisation.register_link import (
    active as register_active,
)
from tutti.modules.organisation.register_link import (
    candidates as register_candidates,
)
from tutti.modules.organisation.register_link import (
    link as link_register,
)
from tutti.modules.organisation.register_link import (
    may_choose as may_choose_from_register,
)
from tutti.modules.organisation.register_link import (
    suggestions as register_suggestions,
)
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import PlanningError, member_choices
from tutti.modules.organisation.task_routes import is_htmx
from tutti.parts import short_number
from tutti.ratelimit import enforce
from tutti.table_import import (
    MAX_ROWS,
    ImportFileError,
    Table,
    pack_field,
    parse_table,
    read_upload,
    unpack_field,
)
from tutti.templating import templates
from tutti.value_lists import MAX_LENGTH, sent_values

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

PREVIEW_ROWS = 5
# Most people put on a request list at once; a card index holds a few hundred
MAX_CHOSEN = 2000


class PersonForm(SeenForm):
    """Fields of the form of a person, as text."""

    first_name: str = Field("", max_length=1000)
    last_name: str = Field("", max_length=1000)
    phone: str = Field("", max_length=1000)
    email: str = Field("", max_length=1000)
    circle: str = Field("", max_length=1000)
    affiliation: str = Field("", max_length=1000)
    note: str = Field("", max_length=40_000)
    archived: bool = False


class MembersForm(BaseModel):
    """Members taken over into the card index and their circle."""

    membership_id: list[str] = Field(default_factory=list, max_length=MAX_CHOSEN)
    circle: str = Field("", max_length=1000)


class RegisterForm(BaseModel):
    """Register people taken over into the card index, matches to link and the circle (#721)."""

    register_id: list[str] = Field(default_factory=list, max_length=MAX_CHOSEN)
    match: list[str] = Field(default_factory=list, max_length=MAX_CHOSEN)
    circle: str = Field("", max_length=1000)


class RegisterLinkForm(BaseModel):
    """The register person a helper is linked to; empty removes the link (#721)."""

    register_person_id: str = Field("", max_length=64)


class SettingsForm(BaseModel):
    """The settings page: the chips of the circles, new circles, buttons and the years."""

    opt_circle: list[str] = Field(default_factory=list, max_length=500)
    new_circle: str = Field("", max_length=5000)
    add_circle: str = Field("", max_length=10)
    remove_circle: str = Field("", max_length=400)
    retention_years: str = Field("", max_length=10)


class AddForm(BaseModel):
    """People put on the request list of a project and the answer to start with."""

    person_id: list[str] = Field(default_factory=list, max_length=MAX_CHOSEN)
    status: str = Field("open", max_length=16)


class RequestForm(SeenForm):
    """Fields of the form of a request, as text."""

    QUICK = ("status", "requested_by", "requested_on")

    status: str = Field("open", max_length=16)
    requested_by: str = Field("", max_length=64)
    requested_on: str = Field("", max_length=20)
    shifts: str = Field("", max_length=10)
    wishes: str = Field("", max_length=40_000)
    note: str = Field("", max_length=40_000)


class StatusForm(BaseModel):
    """The quick change of an answer in the list."""

    status: str = Field("", max_length=16)


def helpers_path(ctx: GroupContext) -> str:
    """Builds the path of the card index.

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation/helpers``.
    """
    return f"/g/{ctx.group.slug}/organisation/helpers"


def requests_path(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the request list of a project.

    :param ctx: Group context.
    :param project_id: The project.
    :return: ``/g/<slug>/organisation/projects/<id>/requests``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}/requests"


def request_path(ctx: GroupContext, request_id: uuid.UUID) -> str:
    """Builds the path of one request.

    :param ctx: Group context.
    :param request_id: The request.
    :return: ``/g/<slug>/organisation/helper-requests/<id>``.
    """
    return f"/g/{ctx.group.slug}/organisation/helper-requests/{request_id}"


def asker_of(ctx: GroupContext) -> Asker:
    """Names the member making a change, as the one who asked.

    :param ctx: Group context.
    :return: Membership (none for an app admin without one) and display name.
    """
    return Asker(ctx.membership.id if ctx.is_member else None, ctx.user.display_name)


def _status(value: str, field: str = "status") -> RequestStatus:
    """Reads an answer of a form.

    :param value: Sent value.
    :param field: Form field for the message.
    :return: The status.
    :raises PlanningError: for an unknown value.
    """
    try:
        return RequestStatus(value)
    except ValueError:
        raise PlanningError(_("Bitte eine Antwort der Liste wählen."), field) from None


def _ids(values: list[str]) -> list[uuid.UUID]:
    """Reads the ids of ticked boxes, skipping anything else.

    :param values: Sent values.
    :return: The ids in their order.
    """
    found = []
    for value in values:
        try:
            found.append(uuid.UUID(value))
        except ValueError:
            continue
    return found


def get_person(
    helper_id: uuid.UUID, ctx: OrganisationHelpersAccess, db: DbSession
) -> PlanningPerson:
    """Loads the person of the path from the group.

    :param helper_id: Id from the path.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :return: The person.
    :raises HTTPException: 404 for a person of another group.
    """
    try:
        return person_in_group(db, ctx.group, helper_id)
    except LookupError:
        raise not_found() from None


def get_request(
    helper_request_id: uuid.UUID, ctx: OrganisationHelpersAccess, db: DbSession
) -> PlanningRequest:
    """Loads the request of the path from the group.

    :param helper_request_id: Id from the path.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :return: The request.
    :raises HTTPException: 404 for a request of another group.
    """
    try:
        return request_in_group(db, ctx.group, helper_request_id)
    except LookupError:
        raise not_found() from None


PersonByPath = Annotated[PlanningPerson, Depends(get_person)]
RequestByPath = Annotated[PlanningRequest, Depends(get_request)]


# --- Card index -----------------------------------------------------------------------------


@router.get("/helpers", response_class=HTMLResponse)
def list_helpers(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    circle: Annotated[str, Query(max_length=200)] = "",
    affiliation: Annotated[str, Query(max_length=200)] = "",
    archived: Annotated[bool, Query()] = False,
    stale: Annotated[bool, Query()] = False,
) -> HTMLResponse:
    """Shows the card index of the group with search and filters.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param q: Search text (names, affiliation, phone, email).
    :param circle: Only this circle.
    :param affiliation: Only this affiliation.
    :param archived: Archived people instead of the active ones.
    :param stale: Only people nobody asked or planned in for the retention years.
    :return: The page.
    """
    chosen = PeopleFilter(q, circle, affiliation, archived, stale)
    rows = people(db, ctx.group, chosen)
    base = helpers_path(ctx)
    suggested = stale_count(db, ctx.group)
    # The shared filter form (#609); the deletion suggestions are a mode kept by every link
    list_filter = ListFilter(
        key="helper",
        action=base,
        search_label=_("Nach Name, Zuordnung oder Telefon suchen"),
        search_chip=_("Suche"),
        query=q,
        selects=(
            _choices("circle", _("Kreis"), circles(db, ctx.group), circle),
            _choices("affiliation", _("Zuordnung"), affiliations(db, ctx.group), affiliation),
        ),
        checks=(FilterCheck("archived", _("Archiv"), archived),),
        keep={"stale": "1"} if stale else {},
        shown=len(rows),
        # The deletion suggestions count against all suggestions, the card index against its scope
        total=suggested if stale else people_total(db, ctx.group, archived),
    )
    return templates.TemplateResponse(
        request,
        "organisation/helpers.html",
        {
            "ctx": ctx,
            "rows": rows,
            "filter": chosen,
            "list_filter": list_filter,
            "stale_count": suggested,
            "stale_since": stale_since(db, ctx.group),
            "is_stale": is_stale,
            "years": retention_years(db, ctx.group),
            "base": base,
            "register_on": register_active(ctx.group) and may_choose_from_register(ctx),
        },
    )


def render_person_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    form: PersonForm,
    person: PlanningPerson | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a person.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: Values to show.
    :param person: The person being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = helpers_path(ctx)
    listed = circles(db, ctx.group)
    if person is not None and person.circle and person.circle not in listed:
        listed = [*listed, person.circle]
    return templates.TemplateResponse(
        request,
        "organisation/helper_form.html",
        {
            "ctx": ctx,
            "person": person,
            "member_name": person_row(db, ctx.group, person).member_name if person else None,
            "values": form,
            "errors": errors or {},
            "circles": listed,
            "affiliations": affiliations(db, ctx.group),
            "action": f"{base}/{person.id}" if person else base,
            "back": f"{base}/{person.id}" if person else base,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


def person_values(form: PersonForm) -> PersonValues:
    """Turns the sent form of a person into values for the service.

    :param form: The sent form.
    :return: The values.
    """
    return PersonValues(
        last_name=form.last_name,
        first_name=form.first_name,
        phone=form.phone,
        email=form.email,
        circle=form.circle,
        affiliation=form.affiliation,
        note=form.note,
        archived=form.archived,
    )


@router.get("/helpers/new", response_class=HTMLResponse)
def new_helper(request: Request, ctx: OrganisationHelpersAccess, db: DbSession) -> HTMLResponse:
    """Shows the empty form for a new person.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :return: The page.
    """
    return render_person_form(request, ctx, db, PersonForm())


@router.post("/helpers", response_model=None)
def create_helper(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    form: Annotated[PersonForm, Form()],
) -> Response:
    """Adds a person to the card index.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: The sent form.
    :return: Redirect to the person, or the form with the error.
    """
    try:
        person = create_person(db, ctx.group, person_values(form))
    except PlanningError as error:
        db.rollback()
        return render_person_form(
            request, ctx, db, form, errors={error.field or "last_name": str(error)}
        )
    db.commit()
    flash(request, _("Person angelegt."))
    return redirect_to(f"{helpers_path(ctx)}/{person.id}")


@router.get("/helpers/members", response_class=HTMLResponse)
def members_form(request: Request, ctx: OrganisationHelpersAccess, db: DbSession) -> HTMLResponse:
    """Lists the members not yet in the card index to take them over.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "organisation/helper_members.html",
        {
            "ctx": ctx,
            "members": members_to_add(db, ctx.group),
            "circles": circles(db, ctx.group),
            "base": helpers_path(ctx),
        },
    )


@router.post("/helpers/members", response_model=None)
def add_members_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    form: Annotated[MembersForm, Form()],
) -> Response:
    """Takes the ticked members into the card index, linked to their membership.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: Members and circle.
    :return: Redirect to the card index; an error comes as a message.
    """
    try:
        created = add_members(db, ctx.group, _ids(form.membership_id), form.circle)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(f"{helpers_path(ctx)}/members")
    db.commit()
    flash(
        request,
        ngettext(
            "{count} Mitglied in die Kartei übernommen.",
            "{count} Mitglieder in die Kartei übernommen.",
            len(created),
        ).format(count=len(created)),
    )
    return redirect_to(helpers_path(ctx))


@router.get("/helpers/register", response_class=HTMLResponse)
def register_form(request: Request, ctx: OrganisationHelpersAccess, db: DbSession) -> Response:
    """Lists the people of the member register to take over, and helpers matching a record.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :return: The page.
    :raises HTTPException: 404 while the module "Mitgliederverwaltung" is off or without
        ``mitglieder.lesen``.
    """
    if not register_active(ctx.group) or not may_choose_from_register(ctx):
        raise not_found()
    return templates.TemplateResponse(
        request,
        "organisation/helper_register.html",
        {
            "ctx": ctx,
            "people": register_candidates(db, ctx.group),
            "matches": register_suggestions(db, ctx.group),
            "circles": circles(db, ctx.group),
            "base": helpers_path(ctx),
        },
    )


@router.post("/helpers/register", response_model=None)
def add_register_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    form: Annotated[RegisterForm, Form()],
) -> Response:
    """Takes the ticked register people into the card index and links the accepted matches.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: Register people to take over, matches to link and the circle.
    :return: Redirect to the card index; an error comes as a message.
    :raises HTTPException: 404 while the module "Mitgliederverwaltung" is off or without
        ``mitglieder.lesen``.
    """
    if not register_active(ctx.group) or not may_choose_from_register(ctx):
        raise not_found()
    linked = 0
    try:
        created = add_register_people(db, ctx.group, _ids(form.register_id), form.circle)
        for pair in form.match[:MAX_CHOSEN]:
            helper_text, _separator, register_text = pair.partition(":")
            try:
                helper = person_in_group(db, ctx.group, uuid.UUID(helper_text))
                link_register(db, ctx.group, helper, uuid.UUID(register_text))
            except (ValueError, LookupError):
                continue
            linked += 1
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(f"{helpers_path(ctx)}/register")
    db.commit()
    flash(
        request,
        ngettext(
            "{count} Person aus der Mitgliederkartei übernommen.",
            "{count} Personen aus der Mitgliederkartei übernommen.",
            len(created),
        ).format(count=len(created))
        + (
            " "
            + ngettext("{count} Helfer verknüpft.", "{count} Helfer verknüpft.", linked).format(
                count=linked
            )
            if linked
            else ""
        ),
    )
    return redirect_to(helpers_path(ctx))


def render_settings(
    request: Request,
    ctx: GroupContext,
    listed: list[str],
    years: str,
    error: PlanningError | None = None,
) -> HTMLResponse:
    """Renders the settings of the card index.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param listed: Circles to show.
    :param years: Years to show.
    :param error: Why the settings were refused.
    :return: The page, status 400 with a message.
    """
    return templates.TemplateResponse(
        request,
        "organisation/helper_settings.html",
        {
            "ctx": ctx,
            "circles": listed,
            "years": years,
            "max_years": MAX_RETENTION_YEARS,
            "max_length": MAX_LENGTH,
            "errors": errors_at(error, {"circles": "new_circle"}),
            "base": helpers_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("/helpers/settings", response_class=HTMLResponse)
def settings_page(request: Request, ctx: OrganisationHelpersAccess, db: DbSession) -> HTMLResponse:
    """Shows the circles and the years after which people are suggested for deletion.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :return: The page.
    """
    return render_settings(
        request, ctx, circles(db, ctx.group), str(retention_years(db, ctx.group))
    )


@router.post("/helpers/settings", response_model=None)
def save_settings(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    form: Annotated[SettingsForm, Form()],
) -> Response:
    """Saves circles and years; an empty list of circles brings back the preset.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: The sent form.
    :return: Redirect to the page, or the page with the message.
    """
    wanted = sent_values(form.opt_circle, form.new_circle, form.remove_circle)
    try:
        set_circles(db, ctx.group, wanted)
        years = short_number(form.retention_years.strip(), 10)
        if years is None:
            raise PlanningError(_("Bitte eine ganze Zahl von Jahren eingeben."), "retention_years")
        set_retention_years(db, ctx.group, years)
    except PlanningError as error:
        db.rollback()
        return render_settings(request, ctx, wanted, form.retention_years, error)
    db.commit()
    if not (form.add_circle or form.remove_circle):
        flash(request, _("Einstellungen gespeichert."))
    return redirect_to(f"{helpers_path(ctx)}/settings")


# --- Import ---------------------------------------------------------------------------------


def _import_path(ctx: GroupContext) -> str:
    """Builds the path of the import pages.

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation/helpers/import``.
    """
    return f"{helpers_path(ctx)}/import"


def _open_projects(db: DbSession, ctx: GroupContext) -> list[PlanningProject]:
    """Lists the projects of the group an import may put its answers on, newest first.

    :param db: Database session.
    :param ctx: Group context.
    :return: The projects.
    """
    return list(
        db.scalars(
            select(PlanningProject)
            .where(PlanningProject.group_id == ctx.group.id)
            .order_by(PlanningProject.created_at.desc(), PlanningProject.id.desc())
        )
    )


def render_import_upload(
    request: Request, ctx: GroupContext, error: str | None = None
) -> HTMLResponse:
    """Renders the upload form of the import.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param error: Message about the last upload.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "organisation/helper_import_upload.html",
        {
            "ctx": ctx,
            "error": error,
            "max_rows": MAX_ROWS,
            "fields": IMPORT_FIELDS,
            "base": _import_path(ctx),
            "back": helpers_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


def render_import_review(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    table: Table,
    mapping: Mapping,
    project_id: str,
    error: PlanningError | None = None,
) -> HTMLResponse:
    """Renders mapping, preview and the report of the dry run.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param table: The parsed table.
    :param mapping: Column per field.
    :param project_id: Chosen project for the answers, empty for none.
    :param error: Why the last step was refused.
    :return: The page, or the upload form when the list is too large for the next step.
    """
    try:
        table_json = pack_field(table.to_json())
    except ImportFileError as problem:
        return render_import_upload(request, ctx, str(problem))
    projects = _open_projects(db, ctx)
    project = next((each for each in projects if str(each.id) == project_id), None)
    report: ImportReport | None = None
    if error is None:
        try:
            report = analyze(db, ctx.group, table, mapping, project)
        except PlanningError as problem:
            error = problem
    return templates.TemplateResponse(
        request,
        "organisation/helper_import_review.html",
        {
            "ctx": ctx,
            "table": table,
            "table_json": table_json,
            "preview": table.rows[:PREVIEW_ROWS],
            "mapping": mapping,
            "fields": IMPORT_FIELDS,
            "projects": projects,
            "project": project,
            "report": report,
            "status_labels": {key.value: label for key, label in STATUS_LABELS.items()},
            # Without a name the message belongs to the first of the columns that can hold one
            "errors": errors_at(error, {"mapping": "map_first_name"}),
            "base": _import_path(ctx),
            "back": helpers_path(ctx),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("/helpers/import", response_class=HTMLResponse)
def import_form(request: Request, ctx: OrganisationHelpersAccess) -> HTMLResponse:
    """Shows the upload form of the import.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :return: The page.
    """
    return render_import_upload(request, ctx)


@router.post("/helpers/import", response_class=HTMLResponse)
def upload_import(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> HTMLResponse:
    """Reads the uploaded list and shows mapping, preview and report.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param file: xlsx or CSV file.
    :return: The review page, or the upload form with an error.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        table = parse_table(file.filename or "", read_upload(request, file))
    except ImportFileError as error:
        return render_import_upload(request, ctx, str(error))
    return render_import_review(request, ctx, db, table, suggest_mapping(table.headers), "")


def _read_import_step(submitted: FormData) -> tuple[Table, Mapping, str]:
    """Reads table, mapping and project that the review page sends on.

    :param submitted: The review form.
    :return: Table, mapping and the chosen project id.
    :raises ImportFileError: when the table field is missing or broken.
    """
    form = text_fields(submitted)
    table = Table.from_json(unpack_field(form.get("table", "")))
    mapping: Mapping = {}
    for key in IMPORT_FIELDS:
        column = short_number(form.get(f"map_{key}", ""))
        if column is not None and column < len(table.headers):
            mapping[key] = column
    return table, mapping, form.get("project_id", "")[:64]


@router.post("/helpers/import/check", response_class=HTMLResponse)
def check_import(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, form: SubmittedForm
) -> HTMLResponse:
    """Checks the list again with the mapping chosen on the review page.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: The review form.
    :return: The review page with the new report.
    """
    try:
        table, mapping, project_id = _read_import_step(form)
    except ImportFileError as error:
        return render_import_upload(request, ctx, str(error))
    return render_import_review(request, ctx, db, table, mapping, project_id)


@router.post("/helpers/import/confirm", response_model=None)
def confirm_import(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, form: SubmittedForm
) -> Response:
    """Writes the people and requests of the report in one transaction.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param form: The review form.
    :return: Redirect to the card index, or the review page with an error.
    """
    try:
        table, mapping, project_id = _read_import_step(form)
    except ImportFileError as error:
        return render_import_upload(request, ctx, str(error))
    project = next((p for p in _open_projects(db, ctx) if str(p.id) == project_id), None)
    try:
        report = analyze(db, ctx.group, table, mapping, project)
        outcome = import_report(db, ctx.group, report)
    except PlanningError as error:
        db.rollback()
        return render_import_review(request, ctx, db, table, mapping, project_id, error)
    db.commit()
    parts = [
        ngettext("{count} Person angelegt", "{count} Personen angelegt", outcome.created).format(
            count=outcome.created
        )
    ]
    if project is not None:
        parts.append(
            ngettext(
                "{count} Anfrage für „{project}“",
                "{count} Anfragen für „{project}“",
                outcome.requests,
            ).format(count=outcome.requests, project=project.name)
        )
    if outcome.skipped:
        parts.append(
            ngettext(
                "{count} mit ungültiger Telefonnummer oder E-Mail (siehe Notiz)",
                "{count} mit ungültigen Telefonnummern oder E-Mails (siehe Notiz)",
                outcome.skipped,
            ).format(count=outcome.skipped)
        )
    flash(request, _("Import abgeschlossen: {parts}.").format(parts=", ".join(parts)))
    if project is not None:
        return redirect_to(requests_path(ctx, project.id))
    return redirect_to(helpers_path(ctx))


# --- One person -----------------------------------------------------------------------------


@router.get("/helpers/{helper_id}", response_class=HTMLResponse)
def show_helper(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, person: PersonByPath
) -> HTMLResponse:
    """Shows a person with contact data, note and the projects they were asked for.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param person: Person from the path.
    :return: The page.
    """
    row = person_row(db, ctx.group, person)
    # Without the right to read the register a link can only be removed (#1113)
    choosing = may_choose_from_register(ctx)
    return templates.TemplateResponse(
        request,
        "organisation/helper.html",
        {
            "ctx": ctx,
            "row": row,
            "person": person,
            "projects": person_projects(db, person),
            "stale": is_stale(row, stale_since(db, ctx.group)),
            "years": retention_years(db, ctx.group),
            "status_labels": {key.value: label for key, label in STATUS_LABELS.items()},
            "base": helpers_path(ctx),
            "org_base": f"/g/{ctx.group.slug}/organisation",
            "register_on": register_active(ctx.group) and (choosing or row.register is not None),
            "register_choices": register_candidates(db, ctx.group) if choosing else [],
        },
    )


@router.post("/helpers/{helper_id}/register", response_model=None)
def link_helper_register(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    person: PersonByPath,
    form: Annotated[RegisterLinkForm, Form()],
) -> Response:
    """Links a helper to a person of the member register, or removes the link.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param person: Person from the path.
    :param form: The register person, empty to unlink.
    :return: Redirect to the person; an error comes as a message.
    :raises HTTPException: 404 for a new link without ``mitglieder.lesen``.
    """
    target = f"{helpers_path(ctx)}/{person.id}"
    try:
        chosen = uuid.UUID(form.register_person_id) if form.register_person_id else None
    except ValueError:
        flash(request, _(UNKNOWN_PERSON), "danger", field="register_person_id")
        return redirect_to(target)
    # The form sends the person who is linked already along, that changes nothing
    if chosen not in (None, person.register_person_id) and not may_choose_from_register(ctx):
        raise not_found()
    try:
        link_register(db, ctx.group, person, chosen)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(target)
    db.commit()
    flash(request, _("Verknüpfung gespeichert.") if chosen else _("Verknüpfung entfernt."))
    return redirect_to(target)


def person_form_of(person: PlanningPerson) -> PersonForm:
    """Fills the form with the values of a person.

    :param person: The object.
    :return: The form.
    """
    return PersonForm(
        first_name=person.first_name or "",
        last_name=person.last_name,
        phone=person.phone or "",
        email=person.email or "",
        circle=person.circle or "",
        affiliation=person.affiliation or "",
        note=person.note or "",
        archived=person.archived,
    )


@router.get("/helpers/{helper_id}/edit", response_class=HTMLResponse)
def edit_helper(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, person: PersonByPath
) -> HTMLResponse:
    """Shows the form of a person with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param person: Person from the path.
    :return: The page.
    """
    form = person_form_of(person).stamped()
    return render_person_form(request, ctx, db, form, person)


@router.post("/helpers/{helper_id}", response_model=None)
def update_helper(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    person: PersonByPath,
    form: Annotated[PersonForm, Form()],
) -> Response:
    """Saves the changed form of a person.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param person: Person from the path.
    :param form: The sent form.
    :return: Redirect to the person, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: person_form_of(person))
        update_person(db, ctx.group, person, person_values(form))
    except PlanningError as error:
        db.rollback()
        person = get_person(person.id, ctx, db)
        return render_person_form(
            request, ctx, db, form, person, errors={error.field or "last_name": str(error)}
        )
    db.commit()
    flash(request, _("Person gespeichert."))
    return redirect_to(f"{helpers_path(ctx)}/{person.id}")


@router.post("/helpers/{helper_id}/delete", response_model=None)
def delete_helper(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, person: PersonByPath
) -> Response:
    """Deletes a person; their requests stay anonymised in the projects. The page asks before.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param person: Person from the path.
    :return: Redirect to the card index.
    """
    name = person_row(db, ctx.group, person).name
    delete_person(db, person)
    db.commit()
    flash(
        request,
        _("„{name}“ aus der Kartei gelöscht, die Anfragen sind anonymisiert.").format(name=name),
    )
    return redirect_to(helpers_path(ctx))


# --- Requests of a project ------------------------------------------------------------------


def _choices(name: str, label: str, values: list[str], value: str) -> FilterSelect:
    """Describes a select of the filter whose values are their own labels (circle, affiliation).

    :param name: Query parameter.
    :param label: Label of the field.
    :param values: The listed values.
    :param value: The applied value, empty for all.
    :return: The select for the shared filter form (#609).
    """
    return FilterSelect(name, label, tuple(FilterOption(each, each) for each in values), value)


def _row_context(ctx: GroupContext) -> dict[str, object]:
    """Builds what the partial of a request row needs besides the row.

    :param ctx: Group context.
    :return: Labels, statuses and paths.
    """
    return {
        "ctx": ctx,
        "status_labels": {key.value: label for key, label in STATUS_LABELS.items()},
        "statuses": [status.value for status in RequestStatus],
        "helpers_base": helpers_path(ctx),
        "requests_base": f"/g/{ctx.group.slug}/organisation/helper-requests",
        # Promise against shift plan (#541)
        "mismatch_labels": MISMATCH_LABELS,
    }


@router.get("/projects/{project_id}/requests", response_class=HTMLResponse)
def project_requests_page(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    answer: Annotated[str, Query(alias="status", max_length=16)] = "",
    mine: Annotated[bool, Query()] = False,
    circle: Annotated[str, Query(max_length=200)] = "",
    q: Annotated[str, Query(max_length=200)] = "",
) -> HTMLResponse:
    """Shows the request list of a project with filters, figures and last year's answers.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param answer: Only this answer (``status``).
    :param mine: Only requests the member asked ("von mir angefragt").
    :param circle: Only people of this circle.
    :param q: Search in the names.
    :return: The page.
    """
    chosen = RequestFilter(
        answer,
        ctx.membership.id if mine and ctx.is_member else None,
        circle,
        q,
    )
    rows = project_requests(db, ctx.group, project, chosen)
    previous = has_previous(db, project)
    figures = request_figures(db, project)
    base = requests_path(ctx, project.id)
    # The shared filter form (#609)
    list_filter = ListFilter(
        key="request",
        action=base,
        search_label=_("Nach Name suchen"),
        search_chip=_("Name"),
        query=q,
        selects=(
            FilterSelect(
                "status",
                _("Antwort"),
                tuple(FilterOption(key.value, str(label)) for key, label in STATUS_LABELS.items()),
                answer if answer in {key.value for key in RequestStatus} else "",
            ),
            _choices("circle", _("Kreis"), circles(db, ctx.group), circle),
        ),
        checks=(FilterCheck("mine", _("Von mir angefragt"), mine),),
        shown=len(rows),
        total=figures.total,
    )
    return templates.TemplateResponse(
        request,
        "organisation/requests.html",
        {
            "project": project,
            "rows": rows,
            "filter": chosen,
            "mine": mine,
            "figures": figures,
            "list_filter": list_filter,
            "previous": previous,
            "may_add": bool(people_to_ask(db, ctx.group, project)),
            "project_url": project_path(ctx, project),
            "base": base,
            "formats": FORMATS,
            # People in shifts nobody asked (#541), with the way to the plan
            "not_requested": assigned_without_request(db, ctx.group, project),
            "shifts_url": f"{project_path(ctx, project)}/shifts",
            **_row_context(ctx),
        },
    )


@router.get("/projects/{project_id}/requests/add", response_class=HTMLResponse)
def add_requests_form(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    circle: Annotated[str, Query(max_length=200)] = "",
) -> HTMLResponse:
    """Lists the people of the card index not yet on the list, to tick and add them.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param circle: Only people of this circle.
    :return: The page.
    """
    rows = people_to_ask(db, ctx.group, project)
    if circle:
        rows = [row for row in rows if (row.person.circle or "").casefold() == circle.casefold()]
    return templates.TemplateResponse(
        request,
        "organisation/requests_add.html",
        {
            "ctx": ctx,
            "project": project,
            "rows": rows,
            "circle": circle,
            "circles": circles(db, ctx.group),
            "status_labels": {key.value: label for key, label in STATUS_LABELS.items()},
            "base": requests_path(ctx, project.id),
        },
    )


@router.post("/projects/{project_id}/requests", response_model=None)
def add_requests_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[AddForm, Form()],
) -> Response:
    """Puts the ticked people on the request list.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: People and the answer to start with.
    :return: Redirect to the list; an error comes as a message.
    """
    back = requests_path(ctx, project.id)
    try:
        created = add_requests(
            db,
            ctx.group,
            project,
            _ids(form.person_id),
            _status(form.status),
            asker_of(ctx),
        )
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(f"{back}/add")
    db.commit()
    flash(
        request,
        ngettext(
            "{count} Person auf die Anfrageliste gesetzt.",
            "{count} Personen auf die Anfrageliste gesetzt.",
            len(created),
        ).format(count=len(created)),
    )
    return redirect_to(back)


@router.post("/projects/{project_id}/requests/previous", response_model=None)
def take_over_previous_route(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Puts everybody of last year's list on this list, with the answer "Offen".

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :return: Redirect to the list with the number of people added.
    """
    back = requests_path(ctx, project.id)
    try:
        added = take_over_previous(db, ctx.group, project)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(back)
    db.commit()
    flash(
        request,
        ngettext(
            "{count} Person aus dem Vorjahr übernommen.",
            "{count} Personen aus dem Vorjahr übernommen.",
            added,
        ).format(count=added),
    )
    return redirect_to(back)


@router.get("/projects/{project_id}/requests/export", response_model=None)
def export_requests(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    file_format: Annotated[str, Query(alias="format", max_length=8)] = "xlsx",
) -> Response:
    """Downloads the request list of a project as Excel or CSV file.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param file_format: ``xlsx`` or ``csv``.
    :return: The file; an unknown format answers 404.
    """
    if file_format not in FORMATS:
        raise not_found()
    enforce(request, "export", str(ctx.user.id))
    content = render(project_requests(db, ctx.group, project), file_format, project)
    name = file_name(ctx.group.slug, project, file_format, today())
    return Response(
        content,
        media_type=FORMATS[file_format],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- One request ----------------------------------------------------------------------------


def _request_form_of(request_row: PlanningRequest) -> RequestForm:
    """Fills the form of a request with its values.

    :param request_row: The request.
    :return: The form.
    """
    return RequestForm(
        status=request_row.status.value,
        requested_by=str(request_row.requested_by_membership_id or ""),
        requested_on=request_row.requested_on.isoformat() if request_row.requested_on else "",
        shifts="" if request_row.shifts is None else str(request_row.shifts),
        wishes=request_row.wishes or "",
        note=request_row.note or "",
    )


def render_request_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    item: PlanningRequest,
    form: RequestForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page of a request with its form and history.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: The request.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    project = db.get(PlanningProject, item.project_id)
    row = (
        person_row(db, ctx.group, db.get(PlanningPerson, item.person_id))
        if item.person_id
        else None
    )
    names = member_names(db, ctx.group)
    return templates.TemplateResponse(
        request,
        "organisation/request_form.html",
        {
            "ctx": ctx,
            "item": item,
            "project": project,
            "row": row,
            "values": form,
            "errors": errors or {},
            "members": member_choices(db, ctx.group),
            "asked_by_gone": item.requested_by_name
            if item.requested_by_name and item.requested_by_membership_id not in names
            else None,
            "status_labels": {key.value: label for key, label in STATUS_LABELS.items()},
            "action": request_path(ctx, item.id),
            "back": requests_path(ctx, item.project_id),
            "helpers_base": helpers_path(ctx),
            "history_url": f"{request_path(ctx, item.id)}/history",
            "today": today(),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/helper-requests/{helper_request_id}", response_class=HTMLResponse)
def show_request(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, item: RequestByPath
) -> HTMLResponse:
    """Shows a request with its form and history.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: Request from the path.
    :return: The page.
    """
    return render_request_form(request, ctx, db, item, _request_form_of(item).stamped())


def _request_values(form: RequestForm) -> RequestValues:
    """Turns the sent form of a request into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for an unknown answer, member, day or number.
    """
    asked_by = None
    if form.requested_by.strip():
        try:
            asked_by = uuid.UUID(form.requested_by.strip())
        except ValueError:
            raise PlanningError(_("Bitte ein Mitglied der Liste wählen."), "requested_by") from None
    day = _day(form.requested_on, "requested_on")
    shifts = None
    if form.shifts.strip():
        shifts = short_number(form.shifts.strip(), 10)
        if shifts is None:
            raise PlanningError(_("Bitte eine ganze Zahl eingeben."), "shifts")
    return RequestValues(
        status=_status(form.status),
        note=form.note,
        shifts=shifts,
        wishes=form.wishes,
        requested_by_membership_id=asked_by,
        requested_on=day,
    )


@router.post("/helper-requests/{helper_request_id}", response_model=None)
def update_request_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    item: RequestByPath,
    form: Annotated[RequestForm, Form()],
) -> Response:
    """Saves the form of a request.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: Request from the path.
    :param form: The sent form.
    :return: Redirect to the list, or the page with the error.
    """
    try:
        # Before the check of the form, it forgets that the request had a person
        lock_request(db, item)
        refuse_stale(db, ctx.group.id, form, lambda: _request_form_of(item))
        update_request(db, ctx.group, item, _request_values(form), asker_of(ctx))
    except PlanningError as error:
        db.rollback()
        item = get_request(item.id, ctx, db)
        return render_request_form(
            request, ctx, db, item, form, errors={error.field or "status": str(error)}
        )
    db.commit()
    flash(request, _("Anfrage gespeichert."))
    return redirect_to(f"{requests_path(ctx, item.project_id)}#request-{item.id}")


@router.post("/helper-requests/{helper_request_id}/status", response_model=None)
def request_status_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    item: RequestByPath,
    form: Annotated[StatusForm, Form()],
) -> Response:
    """Changes only the answer; htmx gets the new row, a plain form the list.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: Request from the path.
    :param form: The new answer.
    :return: The row for htmx, else a redirect to the list.
    """
    back = f"{requests_path(ctx, item.project_id)}#request-{item.id}"
    try:
        set_request_status(db, item, _status(form.status), asker_of(ctx))
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        if is_htmx(request):
            return Response(headers={"HX-Redirect": back})
        return redirect_to(back)
    db.commit()
    if is_htmx(request):
        project = db.get(PlanningProject, item.project_id)
        assert project is not None
        row = next(
            each for each in project_requests(db, ctx.group, project) if each.request.id == item.id
        )
        return templates.TemplateResponse(
            request, "organisation/_request_row.html", {"row": row, **_row_context(ctx)}
        )
    return redirect_to(back)


@router.post("/helper-requests/{helper_request_id}/delete", response_model=None)
def delete_request_route(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, item: RequestByPath
) -> Response:
    """Takes a request off the list; the person stays in the card index.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: Request from the path.
    :return: Redirect to the list.
    """
    back = requests_path(ctx, item.project_id)
    delete_request(db, item)
    db.commit()
    flash(request, _("Von der Anfrageliste genommen."))
    return redirect_to(back)


@router.get("/helper-requests/{helper_request_id}/history", response_class=HTMLResponse)
def request_history(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    item: RequestByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a request: who changed the answer when.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: Request from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, REQUEST_KIND),
        item.id,
        url=f"{request_path(ctx, item.id)}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/helper-requests/{helper_request_id}/history", response_model=None)
def add_request_correction(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    item: RequestByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> Response:
    """Adds a correction to the history of a request; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param item: Request from the path.
    :param note: Text of the correction.
    :return: Redirect to the request.
    """
    kind = history_kind_for(ctx, REQUEST_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, item.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{request_path(ctx, item.id)}#verlauf")
