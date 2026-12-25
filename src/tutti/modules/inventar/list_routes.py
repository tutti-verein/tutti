# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages that maintain the lists of makers, models and locations of the inventory (#490).

Manufacturer, model and location of an item are chosen from lists of the group, not typed. The
makers are kept per area and the models per area and maker; both are maintained on the tab of an
area of "Kategorien" (``category_routes``), whose forms post here: ``POST
/g/{slug}/inventory/makers`` replaces the makers of an area, ``POST …/makers/models`` the models
of one maker. The locations of the whole group have a page of their own, ``/g/{slug}/inventory/
locations``. The shop list is shared with the score sets and lives in the core
(``tutti.shops_routes``).

Every list is a set of chips: each value with a hidden field ``opt_<kind>`` and a button ×
(``remove_<kind>``), a text field ``new_<kind>`` with the button "Hinzufügen" (``add_<kind>``), so
the pages work without JavaScript, one change per round trip; ``static/js/inventory-tags.js``
does the same without sending the form. All routes need ``inventar.schreiben``. Removing a value
changes no item, items keep their values until someone changes them; removing a maker drops the
list of its models.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.modules.inventar.access import InventoryWriteAccess
from tutti.modules.inventar.types import TYPES_BY_KEY
from tutti.templating import templates
from tutti.value_lists import (
    LOCATION,
    MAX_LENGTH,
    MODEL,
    ValueListError,
    find_value,
    model_scope,
    read_list,
    sent_values,
    set_list,
    set_manufacturers,
)
from tutti.value_lists import MANUFACTURER as MAKER_KIND

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])


class LocationsForm(BaseModel):
    """The form of the page "Standorte": the chips, the new values and the pressed button."""

    opt_location: list[str] = Field(default_factory=list, max_length=500)
    new_location: str = Field("", max_length=5000)
    add_location: str = Field("", max_length=10)
    remove_location: str = Field("", max_length=400)


class MakersForm(BaseModel):
    """The form of the makers of one area."""

    area: str = Field("", max_length=32)
    opt_manufacturer: list[str] = Field(default_factory=list, max_length=500)
    new_manufacturer: str = Field("", max_length=5000)
    add_manufacturer: str = Field("", max_length=10)
    remove_manufacturer: str = Field("", max_length=400)


class ModelsForm(BaseModel):
    """The form of the models of one maker in one area."""

    area: str = Field("", max_length=32)
    manufacturer: str = Field("", max_length=400)
    opt_model: list[str] = Field(default_factory=list, max_length=500)
    new_model: str = Field("", max_length=5000)
    add_model: str = Field("", max_length=10)
    remove_model: str = Field("", max_length=400)


def locations_path(ctx: GroupContext) -> str:
    """Builds the path of the page "Standorte".

    :param ctx: Group context of the request.
    :return: ``/g/{slug}/inventory/locations``.
    """
    return f"/g/{ctx.group.slug}/inventory/locations"


def render_locations(
    request: Request, ctx: GroupContext, locations: list[str], errors: dict[str, str] | None = None
) -> HTMLResponse:
    """Renders the page "Standorte", with status 400 when the list was refused.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param locations: The values to show.
    :param errors: Messages by field (``errors_at``).
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "inventory/locations.html",
        {
            "ctx": ctx,
            "locations": locations,
            "errors": errors,
            "action": locations_path(ctx),
            "max_length": MAX_LENGTH,
        },
        status_code=400 if errors else 200,
    )


@router.get("/locations", response_class=HTMLResponse)
def locations_page(request: Request, ctx: InventoryWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the list of locations of the group.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The page.
    """
    return render_locations(request, ctx, read_list(db, ctx.group.id, LOCATION))


@router.post("/locations", response_model=None)
def save_locations(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    form: Annotated[LocationsForm, Form()],
) -> Response:
    """Saves the list of locations; an empty list deletes it.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, or the page with the message when a value is refused.
    """
    wanted = sent_values(form.opt_location, form.new_location, form.remove_location)
    try:
        set_list(db, ctx.group.id, LOCATION, "", wanted, "new_location")
    except ValueListError as error:
        db.rollback()
        return render_locations(request, ctx, wanted, errors_at(error))
    db.commit()
    if not (form.add_location or form.remove_location):
        flash(request, _("Standorte gespeichert."))
    return redirect_to(locations_path(ctx))


def maker_page(ctx: GroupContext, area: str, anchor: str = "makers") -> str:
    """Builds the path of the tab of an area on "Kategorien", at the lists of makers.

    :param ctx: Group context of the request.
    :param area: Key of the area.
    :param anchor: Id of the form to jump to.
    :return: The path with ``?area=<key>#<anchor>``.
    """
    return f"/g/{ctx.group.slug}/inventory/categories?area={area}#{anchor}"


def unknown_area(request: Request, ctx: GroupContext, db: DbSession) -> Response:
    """Answers a form of the lists that names no area of the inventory.

    The area comes from the form, not the path: like the form that adds a category this is a bad
    request, not a 404; the message shows on the first tab.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The first tab with the message, status 400.
    """
    from tutti.modules.inventar.category_routes import render_categories

    first = next(iter(TYPES_BY_KEY.values()))
    return render_categories(
        request,
        ctx,
        db,
        first,
        errors=errors_at(_("Bitte einen Bereich wählen.")),
        error_at="makers",
    )


@router.post("/makers", response_model=None)
def save_makers(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    form: Annotated[MakersForm, Form()],
) -> Response:
    """Saves the makers of one area; the model lists of removed makers go with them.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form with the key of the area.
    :return: Redirect to the lists on the tab of the area, or that tab with the message when a
        value is refused or the form names no area (status 400).
    """
    # Imported here: category_routes imports the module of the routes of the items
    from tutti.modules.inventar.category_routes import render_categories

    if form.area not in TYPES_BY_KEY:
        return unknown_area(request, ctx, db)
    area = TYPES_BY_KEY[form.area]
    wanted = sent_values(form.opt_manufacturer, form.new_manufacturer, form.remove_manufacturer)
    try:
        set_manufacturers(db, ctx.group.id, area.key, wanted, "new_manufacturer")
    except ValueListError as error:
        db.rollback()
        return render_categories(
            request,
            ctx,
            db,
            area,
            errors=errors_at(error),
            error_at="makers",
            maker_override={"makers": wanted},
        )
    db.commit()
    if not (form.add_manufacturer or form.remove_manufacturer):
        flash(request, _("Hersteller gespeichert."))
    return redirect_to(maker_page(ctx, area.key))


@router.post("/makers/models", response_model=None)
def save_models(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    form: Annotated[ModelsForm, Form()],
) -> Response:
    """Saves the models of one maker in one area.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form with the key of the area and the maker.
    :return: Redirect to the lists on the tab of the area, or that tab with the message when a
        value is refused or the maker is not on the list.
    """
    from tutti.modules.inventar.category_routes import render_categories

    if form.area not in TYPES_BY_KEY:
        return unknown_area(request, ctx, db)
    area = TYPES_BY_KEY[form.area]
    makers = read_list(db, ctx.group.id, MAKER_KIND, area.key)
    maker = find_value(makers, form.manufacturer)
    wanted = sent_values(form.opt_model, form.new_model, form.remove_model)
    anchor = f"models-{makers.index(maker) + 1}" if maker is not None else "makers"
    try:
        if maker is None:
            raise ValueListError(_("Den Hersteller gibt es in der Liste nicht."), "manufacturer")
        set_list(db, ctx.group.id, MODEL, model_scope(area.key, maker), wanted, "new_model")
    except ValueListError as error:
        db.rollback()
        return render_categories(
            request,
            ctx,
            db,
            area,
            errors=errors_at(error),
            error_at=anchor,
            maker_override={"models": {maker: wanted}} if maker is not None else None,
        )
    db.commit()
    if not (form.add_model or form.remove_model):
        flash(request, _("Modelle von „{maker}“ gespeichert.").format(maker=maker))
    return redirect_to(maker_page(ctx, area.key, anchor))
