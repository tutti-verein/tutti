# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the categories of the inventory: list, add, change, delete (#201, #509).

Categories subdivide the fixed areas (``types.py``) and belong to one group. The page needs
``inventar.schreiben``; the first visit gives the group the default categories of every area.
A category in use cannot be deleted, the service says how many items are still in it. In areas
whose items carry a size (clothing, #211) a category also says what its sizes measure and which
sizes it comes in; the forms of other areas do not send these fields, so they stay as they are.

Sizes and the values of other listed fields such as the colour (#485, ``field_values.py``) are
kept like tags: each value is a chip with a hidden field ``opt_<key>`` and a button × that
submits ``remove_<key>``, a text field ``new_<key>`` with the button "Hinzufügen" submits
``add_<key>``. So the lists work without JavaScript, one value per round trip;
``static/js/inventory-tags.js`` does the same in the page without sending the form. The switches
"Andere Größen erlauben", "Andere Farben erlauben", "Andere Schnitte erlauben" (``free_<key>``,
stored in ``free_fields``) let items of the category carry values outside the list of that
field. Below the categories each tab shows the makers of its area and the models of each maker
(#490, ``list_routes.py`` saves them), the lists the item form chooses maker and model from.
The form that adds a category starts with the default values of the area, e.g. the cuts Herren,
Damen, Unisex and Kinder of clothing (#493).

Each category also says whether and how its items are inspected (#488, ``checks.py``): kinds of
inspection and intervals in months are chips like the values (``opt_check_kinds``,
``new_check_kinds``, ``add_check_kinds``, ``remove_check_kinds``, the same for
``check_intervals``), and the select "Standard" (``interval``) picks the default interval from the
list. The marker ``checks_sent`` tells that these fields came; a form without it (before #488)
keeps the lists and adds a sent ``interval`` to them.

The list page shows one area at a time, chosen with tabs like the list of items (#489): the query
``?area=<key>`` picks it, without one the first area shows, an unknown key is a 404 like the page
"Größen". It is a table (name, prefix, number of items) above the lists of makers and models (#490).
Since #509 each category has its own page (``GET /{id}``) with the form, ``GET /new?area=<key>``
shows the form that adds one. Saving or adding leads to the page of the category with a message (the
buttons of the lists without JavaScript too, without one), deleting to the tab of the area; errors
show on the page of the form, a bad area of the adding form above the list.
"""

import uuid
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, create_model
from sqlalchemy import func, select

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import InventoryCategory, InventoryItem
from tutti.modules.inventar.access import InventoryWriteAccess
from tutti.modules.inventar.checks import (
    INTERVALS_FIELD,
    KINDS_FIELD,
    MAX_KIND_LENGTH,
    check_interval_list,
    intervals_of,
    kinds_of,
    months_label,
    set_checks,
)
from tutti.modules.inventar.field_values import (
    SIZE_KEY,
    UNIT_KEY,
    listed_fields,
    options_field,
    options_of,
    set_free_fields,
    set_options,
)
from tutti.modules.inventar.forms import parse_interval
from tutti.modules.inventar.item_routes import may_store
from tutti.modules.inventar.service import (
    InventoryError,
    categories,
    category_in_group,
    create_category,
    delete_category,
    ensure_default_categories,
    update_category,
)
from tutti.modules.inventar.sizes import parse_options
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, ItemType
from tutti.templating import templates
from tutti.value_lists import MANUFACTURER, MAX_LENGTH, MODEL, model_scope, read_list

router = APIRouter(prefix="/g/{slug}/inventory/categories", tags=["inventar"])

# Keys of the listed extra fields of any area, each once: ``colour``, ``cut``, ``size``
# and the unit (#527), which every area lists
_LISTED_KEYS = sorted(
    {f.key for item_type in ITEM_TYPES for f in item_type.fields if f.listed} | {UNIT_KEY}
)
# Keys of the lists of inspection of every category (#488)
_CHECK_KEYS = (KINDS_FIELD, INTERVALS_FIELD)


class _CategoryFields(BaseModel):
    """Fields of the category forms every area has, all as entered."""

    area: str = ""
    name: str = ""
    prefix: str = ""
    interval: str = Field("", max_length=10)
    # Sizes as text separated by commas, the form before #485; still read
    sizes: str = Field("", max_length=5000)
    # Set by forms with list fields; without it (other areas) sizes and lists stay as they are
    sizes_sent: str = Field("", max_length=10)
    # Set by forms with the section "Prüfung" (#488); without it its lists stay as they are
    checks_sent: str = Field("", max_length=10)


CategoryForm = create_model(
    "CategoryForm",
    __base__=_CategoryFields,
    **{
        name: kind
        for key in _LISTED_KEYS
        for name, kind in (
            (f"opt_{key}", (list[str], Field(default_factory=list, max_length=200))),
            (f"new_{key}", (str, Field("", max_length=5000))),
            (f"add_{key}", (str, Field("", max_length=10))),
            (f"remove_{key}", (str, Field("", max_length=200))),
            # Switch "Andere … erlauben" of the field (#485)
            (f"free_{key}", (str, Field("", max_length=10))),
        )
    },
    **{
        name: kind
        for key in _CHECK_KEYS
        for name, kind in (
            (f"opt_{key}", (list[str], Field(default_factory=list, max_length=200))),
            (f"new_{key}", (str, Field("", max_length=5000))),
            (f"add_{key}", (str, Field("", max_length=10))),
            (f"remove_{key}", (str, Field("", max_length=200))),
        )
    },
)
"""The category form: common fields; per listed field its values, new value, buttons, switch;
per list of inspection (#488) its values, new value and buttons."""


def sent_checks(form: BaseModel) -> dict[str, list[str]]:
    """Reads the lists of inspection a category form sends, after adding and removing (#488).

    :param form: The sent ``CategoryForm``.
    :return: ``check_kinds`` and ``check_intervals`` as entered: the chips, a value of the
        button × taken out, then the new values (separated by commas).
    """
    values = form.model_dump()
    lists: dict[str, list[str]] = {}
    for key in _CHECK_KEYS:
        found = [*values[f"opt_{key}"], *parse_options(values[f"new_{key}"])]
        removed = values[f"remove_{key}"].strip().lower()
        lists[key] = [value for value in found if not removed or value.strip().lower() != removed]
    return lists


def apply_checks(db: DbSession, category: InventoryCategory, form: BaseModel) -> None:
    """Writes kinds, intervals and the default interval of a category form (#488).

    A default that is no longer in the list is cleared, whether a button × of the list took it
    out (without JavaScript) or the script removed its chip before saving: the select
    "Standard" only offers listed intervals, so a default outside the list was removed.

    :param db: Database session of the request.
    :param category: The category.
    :param form: The sent ``CategoryForm``.
    :raises InventoryError: for a wrong kind or interval.
    """
    values = form.model_dump()
    lists = sent_checks(form)
    default = parse_interval(values["interval"])
    # A wrong interval in the list fails here with the same error ``set_checks`` would give
    if default is not None and default not in check_interval_list(lists[INTERVALS_FIELD]):
        default = None
    set_checks(category, lists[KINDS_FIELD], lists[INTERVALS_FIELD], default)
    db.flush()


def form_checks(form: BaseModel | None, category: InventoryCategory | None) -> dict[str, Any]:
    """Builds what the section "Prüfung" of a category form shows (#488).

    :param form: A refused form, whose values stay; ``None`` for the stored values.
    :param category: The category, ``None`` for the form that adds one.
    :return: ``check_kinds`` and ``check_intervals`` as chips (texts), ``default`` as text and
        ``defaults`` as the options of the select "Standard" (value and text).
    """
    if form is not None:
        lists = sent_checks(form)
        default = form.model_dump()["interval"].strip()
    else:
        lists = {
            KINDS_FIELD: kinds_of(category),
            INTERVALS_FIELD: [str(months) for months in intervals_of(category)],
        }
        default = (
            str(category.check_interval_months)
            if category is not None and category.check_interval_months is not None
            else ""
        )
    options = [
        (text, months_label(int(text)) if text.isascii() and text.isdecimal() else text)
        for text in lists[INTERVALS_FIELD]
    ]
    return {**lists, "default": default, "defaults": options}


def sent_lists(form: BaseModel, area: str) -> dict[str, list[str]]:
    """Reads the lists of values a category form sends, after adding and removing.

    :param form: The sent ``CategoryForm``.
    :param area: Key of the area of the category.
    :return: Per listed field of the area its values in order: the chips, a value of the button
        ×  taken out, then the new values (separated by commas), for the size also the old text
        field ``sizes``.
    """
    values = form.model_dump()
    lists: dict[str, list[str]] = {}
    for item_field in listed_fields(area):
        key = item_field.key
        found = [*values[f"opt_{key}"], *parse_options(values[f"new_{key}"])]
        if key == SIZE_KEY:
            found += parse_options(values["sizes"])
        removed = values[f"remove_{key}"].strip().lower()
        lists[key] = [value for value in found if not removed or value.strip().lower() != removed]
    return lists


def apply_lists(category: InventoryCategory, form: BaseModel) -> None:
    """Writes lists of values and the switches for other values of a category form.

    :param category: The category.
    :param form: The sent ``CategoryForm``, with ``sizes_sent``.
    :raises InventoryError: for a value that is too long or too many values.
    """
    values = form.model_dump()
    for key, found in sent_lists(form, category.area).items():
        set_options(category, key, found)
    set_free_fields(
        category, [f.key for f in listed_fields(category.area) if values[f"free_{f.key}"]]
    )


def form_free(form: BaseModel | None, category: InventoryCategory | None, area: str) -> list[str]:
    """Tells which switches "Andere … erlauben" a category form shows on.

    :param form: The refused form whose values the page shows again, ``None`` otherwise.
    :param category: The category of the form, ``None`` for the form that adds one.
    :param area: Key of the area of the form.
    :return: Keys of the listed fields switched on: as sent, else as stored, else none.
    """
    if form is not None:
        values = form.model_dump()
        return [f.key for f in listed_fields(area) if values.get(f"free_{f.key}")]
    return list(category.free_fields or []) if category is not None else []


def form_lists(form: BaseModel | None, category: InventoryCategory | None, area: str) -> dict:
    """Builds the values the chips of a category form show.

    :param form: A refused form, whose values stay; ``None`` for the stored values.
    :param category: The category, ``None`` for the form that adds one.
    :param area: Key of the area.
    :return: Per listed field key its values; the form that adds a category starts with the
        default values of the area (#493), which can be removed before it is sent.
    """
    if form is not None:
        return sent_lists(form, area)
    if category is None:
        return {f.key: list(f.default_options) for f in listed_fields(area)}
    return {
        item_field.key: options_of(category, item_field.key) for item_field in listed_fields(area)
    }


def get_category(
    category_id: uuid.UUID, ctx: InventoryWriteAccess, db: DbSession
) -> InventoryCategory:
    """Loads the category of the path, restricted to the group.

    :param category_id: Id from the path.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The category.
    :raises HTTPException: 404 for a category of another group.
    """
    try:
        return category_in_group(db, ctx.group, category_id)
    except LookupError:
        raise not_found() from None


CategoryByPath = Annotated[InventoryCategory, Depends(get_category)]


def categories_path(ctx: GroupContext, area: str | None = None) -> str:
    """Builds the path of the page, on the tab of an area.

    :param ctx: Group context of the request.
    :param area: Key of the area whose tab to open, ``None`` for the first one.
    :return: Path ``/g/{slug}/inventory/categories``, with ``?area=<key>`` for an area.
    """
    path = f"/g/{ctx.group.slug}/inventory/categories"
    return f"{path}?{urlencode({'area': area})}" if area else path


def chosen_area(key: str) -> ItemType:
    """Picks the area whose tab the page shows.

    :param key: Key from the query, empty for none.
    :return: The area of the key, the first area without one.
    :raises HTTPException: 404 for an unknown key, like the page "Größen".
    """
    if not key:
        return ITEM_TYPES[0]
    if key not in TYPES_BY_KEY:
        raise not_found()
    return TYPES_BY_KEY[key]


def category_count(db: DbSession, ctx: GroupContext, category: InventoryCategory) -> int:
    """Counts the items of a category.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param category: The category.
    :return: Number of items of the group in the category.
    """
    return (
        db.scalar(
            select(func.count())
            .select_from(InventoryItem)
            .where(InventoryItem.group_id == ctx.group.id, InventoryItem.category_id == category.id)
        )
        or 0
    )


def area_tabs(ctx: GroupContext) -> list[tuple[ItemType, str]]:
    """Lists every area with the path of its tab (#489, like the list of items).

    :param ctx: Group context of the request.
    :return: Pairs of area and the path of its tab on the list of categories.
    """
    return [(item_type, categories_path(ctx, item_type.key)) for item_type in ITEM_TYPES]


def base_path(ctx: GroupContext) -> str:
    """Builds the path the pages and forms of the categories hang below.

    :param ctx: Group context of the request.
    :return: Path ``/g/{slug}/inventory/categories``.
    """
    return f"/g/{ctx.group.slug}/inventory/categories"


def category_page_path(ctx: GroupContext, category: InventoryCategory) -> str:
    """Builds the path of the page of one category (#509).

    :param ctx: Group context of the request.
    :param category: The category.
    :return: Path ``/g/{slug}/inventory/categories/{id}``.
    """
    return f"{base_path(ctx)}/{category.id}"


def render_categories(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    area: ItemType,
    *,
    errors: dict[str, str] | None = None,
    error_at: str = "",
    maker_override: dict[str, Any] | None = None,
) -> HTMLResponse:
    """Renders the tab of one area: a table of its categories and the lists of makers and models.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: The area whose tab shows.
    :param errors: Messages by field (``errors_at``), the status is then 400.
    :param error_at: Where to show them: ``list`` above the table, ``makers`` or ``models-<n>`` at
        the lists of makers and models (#490).
    :param maker_override: Values of a refused list form of makers or models (#490), so they
        stay in the chips: ``{"makers": [...]}`` or ``{"models": {maker: [...]}}``.
    :return: Rendered page.
    """
    makers = (maker_override or {}).get("makers")
    if makers is None:
        makers = read_list(db, ctx.group.id, MANUFACTURER, area.key)
    model_override = (maker_override or {}).get("models", {})
    models = {
        maker: model_override[maker]
        if maker in model_override
        else read_list(db, ctx.group.id, MODEL, model_scope(area.key, maker))
        for maker in makers
    }
    rows = db.execute(
        select(InventoryItem.category_id, func.count())
        .where(InventoryItem.group_id == ctx.group.id, InventoryItem.category_id.is_not(None))
        .group_by(InventoryItem.category_id)
    )
    counts = {category_id: count for category_id, count in rows}
    shown = [category for category in categories(db, ctx.group) if category.area == area.key]
    base = base_path(ctx)
    return templates.TemplateResponse(
        request,
        "inventory/categories.html",
        {
            "ctx": ctx,
            "area": area,
            "categories": shown,
            "area_tabs": area_tabs(ctx),
            "base": base,
            "new_path": f"{base}/new?{urlencode({'area': area.key})}",
            "counts": counts,
            # Makers of the area and the models of each, as chips (#490); the forms post to
            # list_routes.py
            "makers": makers,
            "models": models,
            "makers_action": f"/g/{ctx.group.slug}/inventory/makers",
            "max_length": MAX_LENGTH,
            "errors": errors,
            "error_at": error_at,
        },
        status_code=400 if errors else 200,
    )


def category_errors(error: InventoryError) -> dict[str, str]:
    """Sorts an error under the field of the category form it belongs to (``errors_at``).

    :param error: Error of the service.
    :return: The message by the name of its field; a list of values is refused at the field
        that adds to it (``new_<key>``).
    """
    names = {"number_prefix": "prefix", "check_interval_months": "interval"}
    names |= {key: f"new_{key}" for key in _CHECK_KEYS}
    names |= {options_field(key): f"new_{key}" for key in _LISTED_KEYS}
    return errors_at(error, names)


def render_category_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    area: ItemType,
    category: InventoryCategory | None,
    *,
    errors: dict[str, str] | None = None,
    form: BaseModel | None = None,
) -> HTMLResponse:
    """Renders the page with the form of one category, or of a new one in an area (#509).

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: The area of the category.
    :param category: The category, ``None`` for the form that adds one.
    :param errors: Messages by field (``category_errors``), the status is then 400.
    :param form: The refused ``CategoryForm``, so its values stay in the fields.
    :return: Rendered page.
    """
    base = base_path(ctx)
    return templates.TemplateResponse(
        request,
        "inventory/category.html",
        {
            "ctx": ctx,
            "area": area,
            "category": category,
            "action": base if category is None else f"{base}/{category.id}",
            "base": base,
            "back": categories_path(ctx, area.key),
            "count": category_count(db, ctx, category) if category is not None else 0,
            "errors": errors,
            "form": form.model_dump() if form is not None else {},
            "listed": listed_fields(area.key),
            "lists": form_lists(form, category, area.key),
            "free": form_free(form, category, area.key),
            "checks": form_checks(
                form if form is not None and form.model_dump().get("checks_sent") else None,
                category,
            ),
            "kind_max": MAX_KIND_LENGTH,
        },
        status_code=400 if errors else 200,
    )


def _added(form: BaseModel) -> bool:
    """Tells whether a button "Hinzufügen" or × of a list sent the form (without JavaScript).

    :param form: The sent ``CategoryForm``.
    :return: ``True`` when the page should stay where the lists are.
    """
    values = form.model_dump()
    return any(
        values[f"add_{key}"] or values[f"remove_{key}"] for key in (*_LISTED_KEYS, *_CHECK_KEYS)
    )


@router.get("", response_class=HTMLResponse)
def category_page(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: Annotated[str, Query(max_length=32)] = "",
) -> HTMLResponse:
    """Shows the categories of one area as a table with the number of items in each (#509).

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Key of the area whose tab shows, empty for the first area.
    :return: Rendered page.
    :raises HTTPException: 404 for an unknown area.
    """
    shown = chosen_area(area)
    if may_store(ctx.group) and ensure_default_categories(db, ctx.group):
        db.commit()
    return render_categories(request, ctx, db, shown)


@router.get("/new", response_class=HTMLResponse)
def new_category_page(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: Annotated[str, Query(max_length=32)] = "",
) -> HTMLResponse:
    """Shows the form that adds a category to an area (#509).

    The form starts with the default values of the area, e.g. the cuts of clothing (#493).

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Key of the area the category goes to, empty for the first area.
    :return: Rendered page.
    :raises HTTPException: 404 for an unknown area.
    """
    return render_category_form(request, ctx, db, chosen_area(area), None)


@router.get("/{category_id}", response_class=HTMLResponse)
def category_detail_page(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, category: CategoryByPath
) -> HTMLResponse:
    """Shows the form of one category with its lists, switches and inspection (#509).

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :return: Rendered page.
    :raises HTTPException: 404 for a category of another group.
    """
    area = TYPES_BY_KEY.get(category.area, ITEM_TYPES[0])
    return render_category_form(request, ctx, db, area, category)


@router.post("", response_model=None)
def add_category(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    form: Annotated[CategoryForm, Form()],  # type: ignore[valid-type]
) -> Response:
    """Adds a category at the end of an area, with its sizes and lists of values.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param form: Sent form: area, name, prefix (the one of the area when empty), interval in
        months (#212), size label and lists (#211, #485).
    :return: Redirect to the page of the new category, or the form of the new category with the
        error (the list of the first tab for an unknown area).
    """
    values = form.model_dump()
    area = values["area"]
    # The area comes from the form, not the query: an unknown one is a bad request, not a 404;
    # the error shows above the list of the first tab
    if area not in TYPES_BY_KEY:
        return render_categories(
            request,
            ctx,
            db,
            ITEM_TYPES[0],
            errors=errors_at(_("Bitte einen Bereich wählen.")),
            error_at="list",
        )
    try:
        category = create_category(
            db,
            ctx.group,
            area,
            values["name"],
            values["prefix"] or None,
            # A form before #488 sends only the interval, it becomes the list
            None if values["checks_sent"] else parse_interval(values["interval"]),
        )
        apply_lists(category, form)
        if values["checks_sent"]:
            apply_checks(db, category, form)
        db.flush()
    except InventoryError as error:
        db.rollback()
        return render_category_form(
            request, ctx, db, TYPES_BY_KEY[area], None, errors=category_errors(error), form=form
        )
    path = category_page_path(ctx, category)
    db.commit()
    flash(request, _("Kategorie „{name}“ angelegt.").format(name=values["name"].strip()))
    return redirect_to(path)


@router.post("/{category_id}", response_model=None)
def change_category(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    category: CategoryByPath,
    form: Annotated[CategoryForm, Form()],  # type: ignore[valid-type]
) -> Response:
    """Renames a category or changes its prefix, interval, sizes or lists; numbers stay.

    Items keep their values, also those no longer listed (#485).

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :param form: Sent form. Without ``sizes_sent`` (areas without list fields) label, lists
        and switch stay; with it, empty lists clear them. An empty form field arrives like a
        missing one, so the marker is the only way to tell them apart.
    :return: Redirect to the page of the category (with a message, except after a button of a
        list), or that page with the error.
    """
    values = form.model_dump()
    area = TYPES_BY_KEY.get(category.area, ITEM_TYPES[0])
    try:
        update_category(
            db,
            category,
            values["name"],
            values["prefix"],
            # A form before #488 sends only the interval, it joins the list
            category.check_interval_months
            if values["checks_sent"]
            else parse_interval(values["interval"]),
        )
        if values["sizes_sent"]:
            apply_lists(category, form)
        if values["checks_sent"]:
            apply_checks(db, category, form)
        db.flush()
    except InventoryError as error:
        db.rollback()
        return render_category_form(
            request, ctx, db, area, category, errors=category_errors(error), form=form
        )
    path = category_page_path(ctx, category)
    db.commit()
    if not _added(form):
        flash(request, _("Kategorie gespeichert."))
    return redirect_to(path)


@router.post("/{category_id}/delete", response_model=None)
def remove_category(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, category: CategoryByPath
) -> Response:
    """Deletes a category without items.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :return: Redirect to the tab of the category's area, or the page of the category with the
        error while items are in it.
    """
    name = category.name
    area = TYPES_BY_KEY.get(category.area, ITEM_TYPES[0])
    try:
        delete_category(db, category)
    except InventoryError as error:
        db.rollback()
        return render_category_form(request, ctx, db, area, category, errors=category_errors(error))
    db.commit()
    flash(request, _("Kategorie „{name}“ gelöscht.").format(name=name))
    return redirect_to(categories_path(ctx, area.key))
