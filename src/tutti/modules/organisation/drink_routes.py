# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the drinks of an event by consumption (#1005) below ``/g/{slug}/organisation``.

``/projects/{id}/drinks`` shows the settlement of a project: what should have been taken in, the
comparison with the cash registers, articles and deliveries. An article, a delivery and the rest at
the end have forms of their own that fit a phone; deliveries and the rest list every article with
its numbers to type. The rules live in ``drinks.py``, the PDF in ``drink_pdf.py``.

Every route needs ``organisation.kasse`` besides the right to read the module, which the registry
checks. A project, article or delivery of another group answers 404. Every form names the version
it was made on, so nobody overwrites what somebody else entered meanwhile.
"""

import re
import uuid
from collections.abc import Callable, Collection, Mapping
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi import status as http_status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import read_day
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, current_language, format_number, ngettext
from tutti.models import (
    DrinkContainer,
    PlanningCashRegister,
    PlanningDrinkArticle,
    PlanningDrinkDelivery,
    PlanningProject,
)
from tutti.modules.organisation import drinks
from tutti.modules.organisation.access import OrganisationCashSetupAccess
from tutti.modules.organisation.document_routes import FILE_HEADERS
from tutti.modules.organisation.drink_copies import MAX_ARTICLES, MAX_NAME
from tutti.modules.organisation.drink_figures import CONTAINER_LABELS, DRINKS_KIND, ZERO
from tutti.modules.organisation.drink_pdf import (
    load_sheet,
    missing_text,
    percent_text,
    problem_text,
    render_sheet,
)
from tutti.modules.organisation.routes import ProjectByPath, project_path
from tutti.modules.organisation.seen_form import outdated
from tutti.modules.organisation.service import MAX_NOTE, PlanningError, project_in_group
from tutti.modules.organisation.shifts import areas
from tutti.modules.organisation.task_routes import _uuid
from tutti.purchase import PurchaseError, format_cost, parse_cost
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Thousands typed the way of the language ("1.000" in German, "1,000" or "1,000.5" in English)
_THOUSANDS_DE = re.compile(r"\d{1,3}(\.\d{3})+")
_THOUSANDS_EN = re.compile(r"\d{1,3}(,\d{3})+(\.\d+)?")
_REST_FIELDS = ("returned", "leftover", "free", "broken")
# Fields of the forms by the name of the service: one list offers registers, their lines and areas
_FORM_FIELDS = {
    "register_id": "target",
    "line_id": "target",
    "area_id": "target",
    "items": "quantities",
}


def _errors(error: PlanningError) -> dict[str, str]:
    """Turns a refused value into the message at its field.

    :param error: The error of the service or of reading the form.
    :return: Message by field, ``form`` when it names none.
    """
    field = error.field or "form"
    return {_FORM_FIELDS.get(field, field): str(error)}


# --- Forms --------------------------------------------------------------------------------------


class ArticleForm(BaseModel):
    """Fields of an article, as text."""

    name: str = Field("", max_length=1000)
    container: str = Field(DrinkContainer.CRATE.value, max_length=16)
    portions: str = Field("", max_length=30)
    price: str = Field("", max_length=30)
    purchase_price: str = Field("", max_length=30)
    deposit: str = Field("", max_length=30)
    # "register:<id>:<line>" holds two ids
    target: str = Field("", max_length=100)
    version: str = Field("", max_length=20)


class DeliveryForm(BaseModel):
    """Fields of a delivery, as text; articles and numbers are parallel lists."""

    day: str = Field("", max_length=10)
    note: str = Field("", max_length=2000)
    article: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    quantity: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    version: str = Field("", max_length=20)


class RestForm(BaseModel):
    """What was left of every article, parallel lists of text."""

    article: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    version: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    returned: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    leftover: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    free: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    broken: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    # What the fields held when the form was opened: only rows that differ are changed
    was_returned: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    was_leftover: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    was_free: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)
    was_broken: list[str] = Field(default_factory=list, max_length=MAX_ARTICLES)


# --- Loading and paths --------------------------------------------------------------------------


def get_article(
    drink_article_id: uuid.UUID, ctx: OrganisationCashSetupAccess, db: DbSession
) -> PlanningDrinkArticle:
    """Loads the article of the path.

    :param drink_article_id: Id from the path.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :return: The article.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return drinks.article_in_group(db, ctx.group, drink_article_id)
    except LookupError:
        raise not_found() from None


def get_delivery(
    drink_delivery_id: uuid.UUID, ctx: OrganisationCashSetupAccess, db: DbSession
) -> PlanningDrinkDelivery:
    """Loads the delivery of the path.

    :param drink_delivery_id: Id from the path.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :return: The delivery.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return drinks.delivery_in_group(db, ctx.group, drink_delivery_id)
    except LookupError:
        raise not_found() from None


ArticleByPath = Annotated[PlanningDrinkArticle, Depends(get_article)]
DeliveryByPath = Annotated[PlanningDrinkDelivery, Depends(get_delivery)]


def drinks_path(ctx: GroupContext, project: PlanningProject) -> str:
    """Builds the path of the drinks of a project.

    :param ctx: Group context.
    :param project: The project.
    :return: ``/g/<slug>/organisation/projects/<id>/drinks``.
    """
    return f"{project_path(ctx, project)}/drinks"


# --- Reading forms ------------------------------------------------------------------------------


def _version(text: str) -> int:
    """Reads the version a form was made on.

    :param text: Hidden field.
    :return: The version; one that cannot be read matches none.
    """
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 9 else 0


def _money(text: str, field: str) -> Decimal | None:
    """Reads an amount.

    :param text: As typed.
    :param field: Form field for the message.
    :return: The amount, ``None`` when empty.
    :raises PlanningError: When it is no amount.
    """
    try:
        return parse_cost(text)
    except PurchaseError:
        raise PlanningError(_("Bitte einen gültigen Betrag angeben."), field) from None


def _count(text: str, field: str) -> int:
    """Reads a number of containers.

    :param text: As typed, empty for none.
    :param field: Form field for the message.
    :return: The number.
    :raises PlanningError: When it is no whole number.
    """
    text = text.strip()
    if not text:
        return 0
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        raise PlanningError(_("Bitte die Anzahl als ganze Zahl angeben."), field)
    return int(text)


def _portions(text: str, field: str) -> Decimal:
    """Reads a number of portions.

    :param text: As typed (``7,5`` or ``1.000``, in English ``7.5`` or ``1,000``), empty for none.
    :param field: Form field for the message.
    :return: The number.
    :raises PlanningError: When it is no number.
    """
    text = text.strip()
    if not text:
        return ZERO
    german = current_language() == "de"
    if not german and _THOUSANDS_EN.fullmatch(text):
        text = text.replace(",", "")
    elif "," in text or (german and _THOUSANDS_DE.fullmatch(text)):
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        raise PlanningError(_("Bitte eine Zahl angeben."), field) from None


def _portions_text(value: Decimal) -> str:
    """Writes a number of portions for a form, so that ``_portions`` reads the same number.

    :param value: The number.
    :return: ``1200`` or ``7,5`` without separators of thousands.
    """
    text = f"{value.normalize():f}"
    return text.replace(".", ",") if current_language() == "de" else text


def _read_article(form: ArticleForm) -> drinks.ArticleValues:
    """Reads the form of an article.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: For a field that cannot be read.
    """
    try:
        container = DrinkContainer(form.container)
    except ValueError:
        raise PlanningError(_("Bitte wähle einen Eintrag der Liste."), "container") from None
    price = _money(form.price, "price")
    if price is None:
        raise PlanningError(_("Bitte den Preis einer Portion angeben."), "price")
    kind, __, key = form.target.partition(":")
    # A kind of income is chosen together with its register: "register:<id>:<id of the line>"
    first, __, second = key.partition(":")
    message = _("Bitte wähle einen Eintrag der Liste.")
    return drinks.ArticleValues(
        name=form.name,
        container=container,
        portions=_portions(form.portions, "portions"),
        price=price,
        purchase_price=_money(form.purchase_price, "purchase_price"),
        deposit=_money(form.deposit, "deposit"),
        register_id=_uuid(first, "target", message) if kind == "register" else None,
        line_id=_uuid(second, "target", message) if kind == "register" else None,
        area_id=_uuid(first, "target", message) if kind == "area" else None,
    )


def _target_of(article: PlanningDrinkArticle, offered: Collection[str]) -> str:
    """Writes what an article is compared with as value of the selection.

    A register with one kind of income offers only itself (``_targets``), so its line, which the
    API may have named, counts as the register.

    :param article: The article.
    :param offered: Values of the registers to choose from.
    :return: ``register:<id>``, ``register:<id>:<line>``, ``area:<id>`` or nothing.
    """
    if article.area_id is not None:
        return f"area:{article.area_id}"
    if article.register_id is None:
        return ""
    register = f"register:{article.register_id}"
    line = f"{register}:{article.line_id}"
    return line if line in offered else register


def _targets(
    db: DbSession, project: PlanningProject
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Lists what an article can be compared with.

    :param db: Database session.
    :param project: The project.
    :return: Value and label of the registers, with their kinds of income when there are several,
        and of the areas of the shift plan.
    """
    registers = []
    for register in db.scalars(
        select(PlanningCashRegister)
        .where(PlanningCashRegister.project_id == project.id)
        .order_by(PlanningCashRegister.position, PlanningCashRegister.name)
    ):
        registers.append((f"register:{register.id}", register.name))
        if len(register.lines) > 1:
            registers += [
                (f"register:{register.id}:{line.id}", f"{register.name}: {line.text}")
                for line in register.lines
            ]
    return registers, [(f"area:{area.id}", area.name) for area in areas(db, project)]


def _article_ids(sent: list[str]) -> list[uuid.UUID]:
    """Reads the articles of a form with a row for each.

    :param sent: Hidden fields.
    :return: Their ids.
    :raises HTTPException: 404 for one that cannot be read, as for an unknown one.
    """
    try:
        return [uuid.UUID(each) for each in sent]
    except ValueError:
        raise not_found() from None


# --- The settlement -----------------------------------------------------------------------------


@router.get("/projects/{project_id}/drinks", response_class=HTMLResponse)
def drinks_page(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the drinks of a project: result, comparison, articles and deliveries.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The page.
    """
    view, base = drinks.view_of(db, project), drinks_path(ctx, project)
    return templates.TemplateResponse(
        request,
        "organisation/drinks.html",
        {
            "ctx": ctx,
            "project": project,
            "drinks": view,
            "container_labels": CONTAINER_LABELS,
            "targets": _target_names(db, project, view),
            "came": {
                delivery.id: {item.article_id: item.quantity for item in delivery.items}
                for delivery in view.deliveries
            },
            "sources": drinks.source_projects(db, project),
            "number": format_number,
            "percent": percent_text,
            "missing": missing_text,
            "problem": problem_text,
            "base": base,
            "articles_url": f"/g/{ctx.group.slug}/organisation/drink-articles",
            "deliveries_url": f"/g/{ctx.group.slug}/organisation/drink-deliveries",
            "back": project_path(ctx, project),
            "history_url": f"{base}/history",
            "view": "project",
        },
    )


def _target_names(
    db: DbSession, project: PlanningProject, view: drinks.DrinksView
) -> dict[uuid.UUID, str]:
    """Names what each article is compared with.

    :param db: Database session.
    :param project: The project.
    :param view: Its drinks.
    :return: Name by article, without those compared with nothing.
    """
    registers, plan_areas = _targets(db, project)
    names = dict(registers + plan_areas)
    return {
        row.article.id: names[target]
        for row in view.rows
        if (target := _target_of(row.article, names)) in names
    }


@router.get("/projects/{project_id}/drinks/sheet.pdf")
def drinks_sheet(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Shows the settlement of the drinks as PDF.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The PDF.
    """
    enforce(request, "shifts", str(ctx.user.id))
    pdf = render_sheet(load_sheet(db, ctx.group, request.app.state.settings, project))
    return Response(pdf, media_type="application/pdf", headers=FILE_HEADERS)


def _change(
    request: Request, db: DbSession, back: str, change: Callable[[], object], message: str
) -> Response:
    """Runs a change that has no form to show again.

    :param request: Current request.
    :param db: Database session.
    :param back: Page to return to.
    :param change: The change.
    :param message: What to say when it worked.
    :return: Redirect, with the reason as a message when it was refused.
    :raises HTTPException: 404 when the thing is gone.
    """
    try:
        change()
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(back)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, message)
    return redirect_to(back)


@router.post("/projects/{project_id}/drinks/copy", response_model=None)
def copy_drink_articles(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
    source: Annotated[str, Form(max_length=50)] = "",
) -> Response:
    """Takes articles and prices over from another project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param source: The other project.
    :return: Redirect to the drinks.
    :raises HTTPException: 404 for a project of another group.
    """
    back = drinks_path(ctx, project)
    try:
        source_id = _uuid(source, "source", _("Bitte ein Projekt wählen."))
        if source_id is None:
            raise PlanningError(_("Bitte ein Projekt wählen."), "source")
        other = project_in_group(db, ctx.group, source_id)
        added = drinks.copy_articles(db, project, other)
    except LookupError:
        raise not_found() from None
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(back)
    db.commit()
    if added:
        message = ngettext("{num} Artikel übernommen.", "{num} Artikel übernommen.", added)
        flash(request, message.format(num=added))
    else:
        flash(request, _("Alle Artikel gibt es hier schon."))
    return redirect_to(back)


# --- Articles -----------------------------------------------------------------------------------


def _render_article(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: ArticleForm,
    article: PlanningDrinkArticle | None = None,
    errors: Mapping[str, str] | None = None,
) -> HTMLResponse:
    """Shows the form of an article.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param project: Its project.
    :param form: Values to show.
    :param article: The article it changes, ``None`` for a new one.
    :param errors: Messages by field.
    :return: The page, with 422 when something was refused.
    """
    base = drinks_path(ctx, project)
    registers, plan_areas = _targets(db, project)
    return templates.TemplateResponse(
        request,
        "organisation/drink_form.html",
        {
            "ctx": ctx,
            "project": project,
            "article": article,
            "values": form,
            "errors": errors or {},
            "container_labels": CONTAINER_LABELS,
            "registers": registers,
            "areas": plan_areas,
            "action": f"/g/{ctx.group.slug}/organisation/drink-articles/{article.id}"
            if article
            else f"{base}/articles",
            "back": base,
            "max_name": MAX_NAME,
            "view": "project",
        },
        status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT if errors else 200,
    )


@router.get("/projects/{project_id}/drinks/articles/new", response_class=HTMLResponse)
def new_drink_article(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the form for a new article, compared with the same register as the last one.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The page.
    """
    present = drinks.articles_of(db, project)
    form = ArticleForm()
    if present:
        form.container = present[-1].container.value
        form.target = _target_of(present[-1], dict(_targets(db, project)[0]))
    return _render_article(request, ctx, db, project, form)


@router.post("/projects/{project_id}/drinks/articles", response_model=None)
def create_drink_article(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ArticleForm, Form()],
) -> Response:
    """Adds an article to a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param form: The sent form.
    :return: Redirect to the drinks, or the form with the error at its field.
    """
    try:
        article = drinks.create_article(db, project, _read_article(form))
    except PlanningError as error:
        db.rollback()
        return _render_article(request, ctx, db, project, form, errors=_errors(error))
    db.commit()
    flash(request, _("Artikel „{name}“ angelegt.").format(name=article.name))
    return redirect_to(f"{drinks_path(ctx, project)}#artikel")


@router.get("/drink-articles/{drink_article_id}/edit", response_class=HTMLResponse)
def edit_drink_article(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, article: ArticleByPath
) -> HTMLResponse:
    """Shows the form of an article.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param article: Article of the path.
    :return: The page.
    """
    project = db.get_one(PlanningProject, article.project_id)
    form = ArticleForm(
        name=article.name,
        container=article.container.value,
        portions=_portions_text(article.portions),
        price=format_cost(article.price),
        purchase_price=format_cost(article.purchase_price),
        deposit=format_cost(article.deposit),
        target=_target_of(article, dict(_targets(db, project)[0])),
        version=str(article.version),
    )
    return _render_article(request, ctx, db, project, form, article)


@router.post("/drink-articles/{drink_article_id}", response_model=None)
def update_drink_article(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    article: ArticleByPath,
    form: Annotated[ArticleForm, Form()],
) -> Response:
    """Changes an article.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param article: Article of the path.
    :param form: The sent form.
    :return: Redirect to the drinks, or the form with the error at its field.
    :raises HTTPException: 404 when it was deleted meanwhile.
    """
    project = db.get_one(PlanningProject, article.project_id)
    try:
        drinks.update_article(db, article, _read_article(form), _version(form.version))
    except PlanningError as error:
        db.rollback()
        errors = outdated(error, form, article.version) or _errors(error)
        return _render_article(request, ctx, db, project, form, article, errors)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Artikel gespeichert."))
    return redirect_to(f"{drinks_path(ctx, project)}#artikel")


@router.post("/drink-articles/{drink_article_id}/delete", response_model=None)
def delete_drink_article(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    article: ArticleByPath,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Deletes an article with all its quantities.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param article: Article of the path.
    :param version: Version the page showed.
    :return: Redirect to the drinks.
    """
    project = db.get_one(PlanningProject, article.project_id)
    return _change(
        request,
        db,
        f"{drinks_path(ctx, project)}#artikel",
        lambda: drinks.delete_article(db, article, _version(version)),
        _("Artikel gelöscht."),
    )


# --- Deliveries ---------------------------------------------------------------------------------


def _render_delivery(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: DeliveryForm,
    delivery: PlanningDrinkDelivery | None = None,
    errors: Mapping[str, str] | None = None,
) -> Response:
    """Shows the form of a delivery with a row for every article.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param project: Its project.
    :param form: Values to show.
    :param delivery: The delivery it changes, ``None`` for a new one.
    :param errors: Messages by field.
    :return: The page, with 422 when something was refused; without articles the way back.
    """
    base = drinks_path(ctx, project)
    articles = drinks.articles_of(db, project)
    if not articles:
        flash(request, _("Lege zuerst die Artikel an."), "danger")
        return redirect_to(base)
    typed = dict(zip(form.article, form.quantity, strict=False))
    return templates.TemplateResponse(
        request,
        "organisation/drink_delivery.html",
        {
            "ctx": ctx,
            "project": project,
            "delivery": delivery,
            "values": form,
            "rows": [(each, typed.get(str(each.id), "")) for each in articles],
            "errors": errors or {},
            "container_labels": CONTAINER_LABELS,
            "number": format_number,
            "action": f"/g/{ctx.group.slug}/organisation/drink-deliveries/{delivery.id}"
            if delivery
            else f"{base}/deliveries",
            "back": base,
            "max_note": drinks.MAX_NOTE,
            "view": "project",
        },
        status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT if errors else 200,
    )


def _read_delivery(form: DeliveryForm) -> drinks.DeliveryValues:
    """Reads the form of a delivery.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: For a field that cannot be read.
    :raises HTTPException: 404 for an article that cannot be read.
    """
    missing = PlanningError(_("Bitte den Tag der Lieferung angeben."), "delivered_on")
    return drinks.DeliveryValues(
        delivered_on=read_day(form.day, missing),
        quantities={
            article_id: _count(text, f"quantity_{article_id}")
            for article_id, text in zip(_article_ids(form.article), form.quantity, strict=False)
        },
        note=form.note,
    )


@router.get(
    "/projects/{project_id}/drinks/deliveries/new", response_class=HTMLResponse, response_model=None
)
def new_drink_delivery(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Shows the form for a delivery of today.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The page, or the way back when there are no articles yet.
    """
    form = DeliveryForm(day=today().isoformat())
    return _render_delivery(request, ctx, db, project, form)


@router.post("/projects/{project_id}/drinks/deliveries", response_model=None)
def create_drink_delivery(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[DeliveryForm, Form()],
) -> Response:
    """Records a delivery.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param form: The sent form.
    :return: Redirect to the drinks, or the form with the error at its field.
    :raises HTTPException: 404 for an article the project does not have.
    """
    try:
        drinks.create_delivery(db, project, _read_delivery(form))
    except PlanningError as error:
        db.rollback()
        return _render_delivery(request, ctx, db, project, form, errors=_errors(error))
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Lieferung eingetragen."))
    return redirect_to(f"{drinks_path(ctx, project)}#lieferungen")


@router.get(
    "/drink-deliveries/{drink_delivery_id}/edit", response_class=HTMLResponse, response_model=None
)
def edit_drink_delivery(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, delivery: DeliveryByPath
) -> Response:
    """Shows the form of a delivery.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param delivery: Delivery of the path.
    :return: The page.
    """
    form = DeliveryForm(
        day=delivery.delivered_on.isoformat(),
        note=delivery.note or "",
        article=[str(item.article_id) for item in delivery.items],
        quantity=[str(item.quantity) for item in delivery.items],
        version=str(delivery.version),
    )
    project = db.get_one(PlanningProject, delivery.project_id)
    return _render_delivery(request, ctx, db, project, form, delivery)


@router.post("/drink-deliveries/{drink_delivery_id}", response_model=None)
def update_drink_delivery(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    delivery: DeliveryByPath,
    form: Annotated[DeliveryForm, Form()],
) -> Response:
    """Corrects a delivery.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param delivery: Delivery of the path.
    :param form: The sent form.
    :return: Redirect to the drinks, or the form with the error at its field.
    :raises HTTPException: 404 when it was deleted meanwhile or for an unknown article.
    """
    project = db.get_one(PlanningProject, delivery.project_id)
    try:
        drinks.update_delivery(db, delivery, _read_delivery(form), _version(form.version))
    except PlanningError as error:
        db.rollback()
        errors = outdated(error, form, delivery.version) or _errors(error)
        return _render_delivery(request, ctx, db, project, form, delivery, errors)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Lieferung gespeichert."))
    return redirect_to(f"{drinks_path(ctx, project)}#lieferungen")


@router.post("/drink-deliveries/{drink_delivery_id}/delete", response_model=None)
def delete_drink_delivery(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    delivery: DeliveryByPath,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Deletes a delivery.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param delivery: Delivery of the path.
    :param version: Version the page showed.
    :return: Redirect to the drinks.
    """
    project = db.get_one(PlanningProject, delivery.project_id)
    return _change(
        request,
        db,
        f"{drinks_path(ctx, project)}#lieferungen",
        lambda: drinks.delete_delivery(db, delivery, _version(version)),
        _("Lieferung gelöscht."),
    )


# --- What was left ------------------------------------------------------------------------------


def _render_rest(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    typed: Mapping[str, dict[str, str]] | None = None,
    errors: Mapping[str, str] | None = None,
) -> Response:
    """Shows the form for what went back, stayed over, was given away or broke.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param project: The project.
    :param typed: What was changed in the form by article, to show again; an article somebody
        else changed meanwhile shows its new numbers instead.
    :param errors: Messages by field.
    :return: The page, with 422 when something was refused; without articles the way back.
    """
    base = drinks_path(ctx, project)
    rows: list[dict[str, Any]] = []
    for row in drinks.view_of(db, project).rows:
        article, sent = row.article, (typed or {}).get(str(row.article.id))
        stored = {"version": str(article.version), "returned": str(article.returned or "")}
        for key in _REST_FIELDS[1:]:
            value = getattr(article, key)
            stored[key] = _portions_text(value) if value else ""
        rows.append(
            {
                "article": article,
                "delivered": row.delivered,
                "was": stored,
                "stale": sent is not None and sent["version"] != stored["version"],
                **(sent if sent and sent["version"] == stored["version"] else stored),
            }
        )
    if not rows:
        flash(request, _("Lege zuerst die Artikel an."), "danger")
        return redirect_to(base)
    return templates.TemplateResponse(
        request,
        "organisation/drink_rest.html",
        {
            "ctx": ctx,
            "project": project,
            "rows": rows,
            "errors": errors or {},
            "container_labels": CONTAINER_LABELS,
            "number": format_number,
            "action": f"{base}/rest",
            "back": base,
            "view": "project",
        },
        status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT if errors else 200,
    )


@router.get("/projects/{project_id}/drinks/rest", response_class=HTMLResponse, response_model=None)
def drinks_rest_form(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Shows the form for what was left at the end.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :return: The page, or the way back when there are no articles yet.
    """
    return _render_rest(request, ctx, db, project)


@router.post("/projects/{project_id}/drinks/rest", response_model=None)
def save_drinks_rest(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[RestForm, Form()],
) -> Response:
    """Records what was left of the articles.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param form: The sent form.
    :return: Redirect to the drinks, or the form with the error at its field.
    :raises HTTPException: 404 for an article the project does not have.
    """
    names = ("version", *_REST_FIELDS, *(f"was_{key}" for key in _REST_FIELDS))
    columns = [getattr(form, name) for name in names]
    typed = {
        str(article_id): {
            key: column[index] if index < len(column) else ""
            for key, column in zip(names, columns, strict=True)
        }
        for index, article_id in enumerate(_article_ids(form.article))
    }
    # Two people count different articles at the same time: a row nobody touched is not sent on
    typed = {
        article_id: row
        for article_id, row in typed.items()
        if any(row[key].strip() != row[f"was_{key}"] for key in _REST_FIELDS)
    }
    try:
        rests = {
            uuid.UUID(key): drinks.RestValues(
                _count(row["returned"], f"returned_{key}"),
                _portions(row["leftover"], f"leftover_{key}"),
                _portions(row["free"], f"free_{key}"),
                _portions(row["broken"], f"broken_{key}"),
                _version(row["version"]),
            )
            for key, row in typed.items()
        }
        drinks.save_rests(db, project, rests)
    except PlanningError as error:
        db.rollback()
        return _render_rest(request, ctx, db, project, typed, _errors(error))
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Rückgabe und Rest gespeichert."))
    return redirect_to(drinks_path(ctx, project))


# --- History ------------------------------------------------------------------------------------


@router.get("/projects/{project_id}/drinks/history", response_class=HTMLResponse)
def drinks_history(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of the drinks, newest first.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, DRINKS_KIND),
        project.id,
        url=f"{drinks_path(ctx, project)}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/projects/{project_id}/drinks/history", response_model=None)
def add_drinks_correction(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project: ProjectByPath,
    note: Annotated[str, Form(max_length=MAX_NOTE)],
) -> Response:
    """Adds a correction to the history of the drinks; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project: Project of the path.
    :param note: Text of the correction.
    :return: Redirect to the drinks.
    """
    kind = history_kind_for(ctx, DRINKS_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, project.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{drinks_path(ctx, project)}#verlauf")
