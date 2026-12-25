# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the list to bring of a project (#544): cakes, salads and who brings them.

Below ``/g/{slug}/organisation``:

- ``/projects/{project_id}/bring-list`` every day of the shift plan with its categories and their
  figures (needed, pledged, unsure, missing or surplus, last year), the sum per day and, with
  ``organisation.helfer``, a form to add a category. ``…/bring-list/print?day=YYYY-MM-DD`` is the
  list of a day to hang up at the cake counter, without phone numbers.
- ``/bring-categories/{bring_category_id}`` a category with its pledges and last year's, with
  ``organisation.helfer`` the forms to add a pledge and to change or delete the category (also
  its slip template, place and time of handing in, #608); slips are printed in
  ``bring_slip_routes``;
  ``/bring-pledges/{bring_pledge_id}/edit`` changes a pledge.

Reading needs the read permission of the module (checked by the registry) and shows names, sorts
and figures; phone numbers of the card index show only with ``organisation.helfer``, which every
change needs as well. A category, pledge or project of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import Field

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import N_, _
from tutti.models import PlanningBringCategory, PlanningBringPledge, PlanningPerson, PlanningProject
from tutti.modules.organisation.access import (
    HELPERS,
    SHIFTS,
    TEMPLATES,
    OrganisationHelpersAccess,
)
from tutti.modules.organisation.bring import (
    HINTS,
    MAX_NEEDED,
    MAX_QUANTITY,
    CategoryValues,
    PledgeValues,
    add_pledge,
    bring_list,
    category_in_group,
    category_view,
    create_category,
    delete_category,
    delete_pledge,
    entries_of,
    last_year,
    last_year_of,
    pledge_counts,
    pledge_in_group,
    update_category,
    update_pledge,
)
from tutti.modules.organisation.bring_slips import numbers_of, slip_templates
from tutti.modules.organisation.helpers import people, person_rows
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shifts import DAY_KIND_LABELS, days
from tutti.modules.organisation.task_routes import _time, _uuid
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Names offered for a new category; any other name is allowed as well
CATEGORY_SUGGESTIONS = (N_("Kuchen"), N_("Torten"), N_("Salat"), N_("Brot"), N_("Fingerfood"))


class CategoryForm(SeenForm):
    """Fields of a category, as text."""

    day_id: str = Field("", max_length=50)
    name: str = Field("", max_length=1000)
    needed: str = Field("0", max_length=10)
    position: str = Field("", max_length=10)
    slip_template_id: str = Field("", max_length=50)
    drop_off_place: str = Field("", max_length=1000)
    drop_off_from: str = Field("", max_length=10)


class PledgeForm(SeenForm):
    """Fields of a pledge, as text: a person of the card index or a name in free text."""

    person_id: str = Field("", max_length=50)
    name: str = Field("", max_length=1000)
    variety: str = Field("", max_length=1000)
    quantity: str = Field("1", max_length=10)
    hint: str = Field("", max_length=1000)
    tentative: bool = False


def category_form_of(category: PlanningBringCategory) -> CategoryForm:
    """Fills the form with the values of a category.

    :param category: The object.
    :return: The form.
    """
    return CategoryForm(
        day_id=str(category.day_id),
        name=category.name,
        needed=str(category.needed),
        position=str(category.position),
        slip_template_id=str(category.slip_template_id or ""),
        drop_off_place=category.drop_off_place or "",
        drop_off_from=category.drop_off_from.strftime("%H:%M") if category.drop_off_from else "",
    )


def pledge_form_of(pledge: PlanningBringPledge) -> PledgeForm:
    """Fills the form with the values of a pledge.

    :param pledge: The object.
    :return: The form.
    """
    return PledgeForm(
        person_id=str(pledge.person_id or ""),
        name=pledge.name or "",
        variety=pledge.variety or "",
        quantity=str(pledge.quantity),
        hint=pledge.hint or "",
        tentative=pledge.tentative,
    )


# --- Paths and loading --------------------------------------------------------------------------


def org_path(ctx: GroupContext) -> str:
    """Builds the path of the module.

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation``.
    """
    return f"/g/{ctx.group.slug}/organisation"


def list_path(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the list to bring of a project.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>/bring-list``.
    """
    return f"{org_path(ctx)}/projects/{project_id}/bring-list"


def category_path(ctx: GroupContext, category_id: uuid.UUID) -> str:
    """Builds the path of a category.

    :param ctx: Group context.
    :param category_id: Id of the category.
    :return: ``/g/<slug>/organisation/bring-categories/<id>``.
    """
    return f"{org_path(ctx)}/bring-categories/{category_id}"


def get_category(
    bring_category_id: uuid.UUID, ctx: GroupAccess, db: DbSession
) -> PlanningBringCategory:
    """Loads the category of the path.

    :param bring_category_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The category.
    :raises HTTPException: 404 for a category of another group.
    """
    try:
        return category_in_group(db, ctx.group, bring_category_id)
    except LookupError:
        raise not_found() from None


def get_pledge(bring_pledge_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningBringPledge:
    """Loads the pledge of the path.

    :param bring_pledge_id: Id from the path.
    :param ctx: Group context.
    :param db: Database session.
    :return: The pledge.
    :raises HTTPException: 404 for a pledge of another group.
    """
    try:
        return pledge_in_group(db, ctx.group, bring_pledge_id)
    except LookupError:
        raise not_found() from None


CategoryByPath = Annotated[PlanningBringCategory, Depends(get_category)]
PledgeByPath = Annotated[PlanningBringPledge, Depends(get_pledge)]


def _project(db: DbSession, project_id: uuid.UUID) -> PlanningProject:
    """Loads the project of a row already checked against the group.

    :param db: Database session.
    :param project_id: Id of the project.
    :return: The project.
    """
    project = db.get(PlanningProject, project_id)
    assert project is not None
    return project


def _number(value: str, field: str, low: int, high: int) -> int:
    """Reads a whole number of a form.

    :param value: The text.
    :param field: Form field for the message.
    :param low: Smallest value.
    :param high: Largest value.
    :return: The number.
    :raises PlanningError: for anything else or a number outside.
    """
    try:
        number = int(value.strip())
    except ValueError:
        raise PlanningError(
            _("Bitte eine Zahl von {low} bis {high} eingeben.").format(low=low, high=high), field
        ) from None
    if not low <= number <= high:
        raise PlanningError(
            _("Bitte eine Zahl von {low} bis {high} eingeben.").format(low=low, high=high), field
        )
    return number


def _category_values(form: CategoryForm) -> CategoryValues:
    """Turns the sent form of a category into values.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a day, need or place that cannot be read.
    """
    position = _number(form.position, "position", 0, 999) if form.position.strip() else None
    return CategoryValues(
        _uuid(form.day_id, "day_id", _("Bitte einen Tag wählen.")),
        form.name,
        _number(form.needed or "0", "needed", 0, MAX_NEEDED),
        position,
        _uuid(form.slip_template_id, "slip_template_id", _("Bitte eine Zettelvorlage wählen.")),
        form.drop_off_place,
        _time(form.drop_off_from, "drop_off_from"),
    )


def _pledge_values(form: PledgeForm) -> PledgeValues:
    """Turns the sent form of a pledge into values.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a person or number that cannot be read.
    """
    return PledgeValues(
        _uuid(form.person_id, "person_id", _("Bitte eine Person aus der Helferkartei wählen.")),
        form.name,
        form.variety,
        _number(form.quantity or "1", "quantity", 1, MAX_QUANTITY),
        form.hint,
        form.tentative,
    )


def _labels() -> dict[str, object]:
    """Gives the German names and suggestions the templates of the list need.

    :return: Kinds of days, hints and names of categories.
    """
    return {
        "day_kind_labels": {key.value: label for key, label in DAY_KIND_LABELS.items()},
        "hints": [_(each) for each in HINTS],
        "category_suggestions": [_(each) for each in CATEGORY_SUGGESTIONS],
        "max_needed": MAX_NEEDED,
        "max_quantity": MAX_QUANTITY,
    }


# --- The list -----------------------------------------------------------------------------------


def render_list(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: CategoryForm | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the list to bring of a project.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param project: The project.
    :param form: Values of the form of a new category.
    :param errors: Messages by field of that form.
    :return: The page, 422 with errors.
    """
    current = bring_list(db, ctx.group, project)
    return templates.TemplateResponse(
        request,
        "organisation/bring_list.html",
        {
            "ctx": ctx,
            "project": project,
            "bring": current,
            "last_year": last_year(db, ctx.group, current),
            "can_helpers": ctx.can(HELPERS),
            "can_shifts": ctx.can(SHIFTS),
            "values": form or CategoryForm(),
            "errors": errors or {},
            "project_url": project_path(ctx, project),
            "base": list_path(ctx, project.id),
            "org_base": org_path(ctx),
            "slips_url": f"{org_path(ctx)}/projects/{project.id}/bring-slips",
            **_labels(),
        },
        status_code=422 if errors else 200,
    )


@router.get("/projects/{project_id}/bring-list", response_class=HTMLResponse)
def show_bring_list(
    request: Request, ctx: GroupAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows every day with its categories, figures and last year's.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :return: The page.
    """
    return render_list(request, ctx, db, project)


@router.post("/projects/{project_id}/bring-categories", response_model=None)
def create_category_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[CategoryForm, Form()],
) -> Response:
    """Adds a category to a day.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the list, or the page with the message.
    """
    try:
        category = create_category(db, ctx.group, project, _category_values(form))
    except PlanningError as error:
        db.rollback()
        return render_list(request, ctx, db, project, form, {error.field: str(error)})
    db.commit()
    flash(request, _("Kategorie „{name}“ angelegt.").format(name=category.name))
    return redirect_to(f"{list_path(ctx, project.id)}#tag-{category.day_id}")


@router.get("/projects/{project_id}/bring-list/print", response_class=HTMLResponse)
def print_bring_list(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    day: Annotated[str, Query(max_length=20)] = "",
) -> HTMLResponse:
    """Shows the list of a day (or every day) for the cake counter, without phone numbers.

    Pledges show the numbers of their slips (#608), so each cake finds its slip.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param project: Project from the path.
    :param day: Day ``YYYY-MM-DD``, empty for every day with categories.
    :return: The page, a sheet per day without the frame of the app.
    """
    current = bring_list(db, ctx.group, project)
    try:
        chosen = _day(day, "day")
    except PlanningError:
        chosen = None
    sheets = [each for each in current.days if each.views]
    if chosen is not None:
        sheets = [each for each in sheets if each.day.day == chosen]
    return templates.TemplateResponse(
        request,
        "organisation/bring_print.html",
        {
            "project": project,
            "group": ctx.group,
            "sheets": sheets,
            "back_url": list_path(ctx, project.id),
            "design_url": f"/g/{ctx.group.slug}/design.css",
            "logo_url": f"/g/{ctx.group.slug}/logo",
            "drawn_on": today(),
            "numbers_of": numbers_of,
            **_labels(),
        },
    )


# --- A category ---------------------------------------------------------------------------------


def _phones(db: DbSession, ctx: GroupContext, person_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Reads the phone numbers of people, only for those who maintain the card index.

    :param db: Database session.
    :param ctx: Group context.
    :param person_ids: The people.
    :return: Phone by person; empty without ``organisation.helfer``.
    """
    if not ctx.can(HELPERS) or not person_ids:
        return {}
    found = [
        person
        for person in (db.get(PlanningPerson, each) for each in set(person_ids))
        if person is not None and person.group_id == ctx.group.id
    ]
    rows = person_rows(db, ctx.group, found)
    return {row.person.id: row.phone for row in rows if row.phone}


def _person_choices(
    db: DbSession, ctx: GroupContext, project: PlanningProject
) -> list[tuple[uuid.UUID, str, int]]:
    """Lists the active people of the card index to choose, with their pledges in the project.

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: Id, name and pledges, by name.
    """
    counts = pledge_counts(db, project)
    return [
        (row.person.id, row.name, counts.get(row.person.id, 0))
        for row in people(db, ctx.group, details=False)
    ]


def render_category(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    category: PlanningBringCategory,
    pledge_form: PledgeForm | None = None,
    category_form: CategoryForm | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders a category with its pledges and last year's.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param category: The category.
    :param pledge_form: Values of the form of a new pledge.
    :param category_form: Values of the form of the category.
    :param errors: Messages by field, ``pledge_*`` or ``category_*``.
    :return: The page, 422 with errors.
    """
    project = _project(db, category.project_id)
    view = category_view(db, ctx.group, category)
    before = last_year_of(db, ctx.group, category)
    can_helpers = ctx.can(HELPERS)
    slip_choices = slip_templates(db, ctx.group)
    return templates.TemplateResponse(
        request,
        "organisation/bring_category.html",
        {
            "ctx": ctx,
            "project": project,
            "view": view,
            "plan_days": days(db, project),
            "last_year": before,
            "last_view": before.view if before else None,
            "phones": _phones(
                db, ctx, [e.pledge.person_id for e in view.entries if e.pledge.person_id]
            ),
            "can_helpers": can_helpers,
            "choices": _person_choices(db, ctx, project) if can_helpers else [],
            "pledge_values": pledge_form or PledgeForm(),
            "category_values": category_form or category_form_of(category).stamped(),
            "slip_templates": slip_choices if can_helpers else [],
            "slip_template": next(
                (each for each in slip_choices if each.id == category.slip_template_id), None
            ),
            "numbers_of": numbers_of,
            "can_templates": ctx.can(TEMPLATES),
            "slips_url": f"{org_path(ctx)}/projects/{project.id}/bring-slips",
            "templates_url": f"{org_path(ctx)}/print-templates#zettel",
            "errors": errors or {},
            "list_url": list_path(ctx, project.id),
            "base": category_path(ctx, category.id),
            "org_base": org_path(ctx),
            **_labels(),
        },
        status_code=422 if errors else 200,
    )


@router.get("/bring-categories/{bring_category_id}", response_class=HTMLResponse)
def show_category(
    request: Request, ctx: GroupAccess, db: DbSession, category: CategoryByPath
) -> HTMLResponse:
    """Shows a category with its pledges.

    :param request: Current request.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session.
    :param category: Category from the path.
    :return: The page.
    """
    return render_category(request, ctx, db, category)


@router.post("/bring-categories/{bring_category_id}", response_model=None)
def update_category_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    category: CategoryByPath,
    form: Annotated[CategoryForm, Form()],
) -> Response:
    """Changes name, day, need or place of a category.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param category: Category from the path.
    :param form: The sent form.
    :return: Redirect to the category, or the page with the message.
    """
    project = _project(db, category.project_id)
    try:
        refuse_stale(db, ctx.group.id, form, lambda: category_form_of(category))
        update_category(db, ctx.group, project, category, _category_values(form))
    except PlanningError as error:
        db.rollback()
        return render_category(
            request,
            ctx,
            db,
            category,
            category_form=form,
            errors={f"category_{error.field}": str(error)},
        )
    db.commit()
    flash(request, _("Kategorie gespeichert."))
    return redirect_to(category_path(ctx, category.id))


@router.post("/bring-categories/{bring_category_id}/delete", response_model=None)
def delete_category_route(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, category: CategoryByPath
) -> Response:
    """Deletes a category with its pledges.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param category: Category from the path.
    :return: Redirect to the list.
    """
    project_id = category.project_id
    delete_category(db, category)
    db.commit()
    flash(request, _("Kategorie gelöscht."))
    return redirect_to(list_path(ctx, project_id))


@router.post("/bring-categories/{bring_category_id}/pledges", response_model=None)
def add_pledge_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    category: CategoryByPath,
    form: Annotated[PledgeForm, Form()],
) -> Response:
    """Records a pledge in a category.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param category: Category from the path.
    :param form: The sent form.
    :return: Redirect to the category, or the page with the message.
    """
    try:
        add_pledge(db, ctx.group, category, _pledge_values(form))
    except PlanningError as error:
        db.rollback()
        return render_category(
            request,
            ctx,
            db,
            category,
            pledge_form=form,
            errors={f"pledge_{error.field}": str(error)},
        )
    db.commit()
    flash(request, _("Zusage eingetragen."))
    return redirect_to(f"{category_path(ctx, category.id)}#zusagen")


# --- A pledge -----------------------------------------------------------------------------------


def render_pledge(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    pledge: PlanningBringPledge,
    form: PledgeForm | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to change a pledge.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param pledge: The pledge.
    :param form: Values sent, ``None`` for the stored ones.
    :param errors: Messages by field.
    :return: The page, 422 with errors.
    """
    category = db.get(PlanningBringCategory, pledge.category_id)
    assert category is not None
    project = _project(db, category.project_id)
    entry = entries_of(db, ctx.group, [pledge])[0]
    return templates.TemplateResponse(
        request,
        "organisation/bring_pledge_form.html",
        {
            "ctx": ctx,
            "project": project,
            "category": category,
            "entry": entry,
            "choices": _person_choices(db, ctx, project),
            "values": form or pledge_form_of(pledge).stamped(),
            "errors": errors or {},
            "category_url": category_path(ctx, category.id),
            "org_base": org_path(ctx),
            **_labels(),
        },
        status_code=422 if errors else 200,
    )


@router.get("/bring-pledges/{bring_pledge_id}/edit", response_class=HTMLResponse)
def edit_pledge(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, pledge: PledgeByPath
) -> HTMLResponse:
    """Shows the form to change a pledge.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param pledge: Pledge from the path.
    :return: The page.
    """
    return render_pledge(request, ctx, db, pledge)


@router.post("/bring-pledges/{bring_pledge_id}", response_model=None)
def update_pledge_route(
    request: Request,
    ctx: OrganisationHelpersAccess,
    db: DbSession,
    pledge: PledgeByPath,
    form: Annotated[PledgeForm, Form()],
) -> Response:
    """Changes a pledge.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param pledge: Pledge from the path.
    :param form: The sent form.
    :return: Redirect to the category, or the form with the message.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: pledge_form_of(pledge))
        update_pledge(db, ctx.group, pledge, _pledge_values(form))
    except PlanningError as error:
        db.rollback()
        return render_pledge(request, ctx, db, pledge, form, {error.field: str(error)})
    db.commit()
    flash(request, _("Zusage gespeichert."))
    return redirect_to(f"{category_path(ctx, pledge.category_id)}#zusagen")


@router.post("/bring-pledges/{bring_pledge_id}/delete", response_model=None)
def delete_pledge_route(
    request: Request, ctx: OrganisationHelpersAccess, db: DbSession, pledge: PledgeByPath
) -> Response:
    """Deletes a pledge.

    :param request: Current request.
    :param ctx: Group context with ``organisation.helfer``.
    :param db: Database session.
    :param pledge: Pledge from the path.
    :return: Redirect to the category.
    """
    category_id = pledge.category_id
    delete_pledge(db, pledge)
    db.commit()
    flash(request, _("Zusage gelöscht."))
    return redirect_to(f"{category_path(ctx, category_id)}#zusagen")
