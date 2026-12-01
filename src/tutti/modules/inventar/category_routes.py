# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page for the categories of the inventory: add, rename, change the prefix, delete (#201).

Categories subdivide the fixed areas (``types.py``) and belong to one group. The page needs
``inventar.schreiben``; the first visit gives the group the default categories of every area.
A category in use cannot be deleted, the service says how many items are still in it. In areas
whose items carry a size (uniforms, #211) a category also says what its sizes measure and which
sizes it comes in; the forms of other areas do not send these fields, so they stay as they are.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.models import InventoryCategory, InventoryItem
from tutti.modules.inventar.access import InventoryWriteAccess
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
from tutti.modules.inventar.sizes import has_sizes, parse_options, set_sizes
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory/categories", tags=["inventar"])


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


def categories_path(ctx: GroupContext) -> str:
    """Builds the path of the page.

    :param ctx: Group context of the request.
    :return: Path ``/g/{slug}/inventory/categories``.
    """
    return f"/g/{ctx.group.slug}/inventory/categories"


def render_categories(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    *,
    error: str | None = None,
    error_at: str = "",
    form: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page with the categories of every area.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param error: Message to show, the status is then 400.
    :param error_at: Where to show it: the id of a category, or ``new-<area>`` for the form that
        adds one.
    :param form: Values of the refused form (``name``, ``prefix``, ``interval``, ``size_label``,
        ``sizes``), so they stay in the fields.
    :return: Rendered page.
    """
    rows = db.execute(
        select(InventoryItem.category_id, func.count())
        .where(InventoryItem.group_id == ctx.group.id, InventoryItem.category_id.is_not(None))
        .group_by(InventoryItem.category_id)
    )
    counts = {category_id: count for category_id, count in rows}
    by_area: dict[str, list[InventoryCategory]] = {item_type.key: [] for item_type in ITEM_TYPES}
    for category in categories(db, ctx.group):
        by_area.setdefault(category.area, []).append(category)
    return templates.TemplateResponse(
        request,
        "inventory/categories.html",
        {
            "ctx": ctx,
            "item_types": ITEM_TYPES,
            "by_area": by_area,
            "counts": counts,
            "error": error,
            "error_at": error_at,
            "form": form or {},
            # Areas whose categories carry size label and sizes (#211)
            "size_areas": {item_type.key for item_type in ITEM_TYPES if has_sizes(item_type.key)},
        },
        status_code=400 if error else 200,
    )


@router.get("", response_class=HTMLResponse)
def category_page(request: Request, ctx: InventoryWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the categories of every area with the number of items in each.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    if may_store(ctx.group) and ensure_default_categories(db, ctx.group):
        db.commit()
    return render_categories(request, ctx, db)


@router.post("", response_model=None)
def add_category(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
    prefix: Annotated[str, Form()] = "",
    interval: Annotated[str, Form(max_length=10)] = "",
    size_label: Annotated[str, Form(max_length=200)] = "",
    sizes: Annotated[str, Form(max_length=5000)] = "",
) -> Response:
    """Adds a category at the end of an area.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Key of the area.
    :param name: Name of the category.
    :param prefix: Prefix of its inventory numbers, the one of the area when empty.
    :param interval: Months between two inspections of its items, empty for none (#212).
    :param size_label: What its sizes measure, only areas with sizes (#211).
    :param sizes: Its sizes separated by commas, semicolons or lines (#211).
    :return: Redirect back, or the page with the error at the form of the area.
    """
    # The area comes from the form, not the path: an unknown one is a bad request, not a 404
    if area not in TYPES_BY_KEY:
        return render_categories(request, ctx, db, error="Bitte einen Bereich wählen.")
    try:
        category = create_category(
            db, ctx.group, area, name, prefix or None, parse_interval(interval)
        )
        set_sizes(category, size_label, parse_options(sizes))
        db.flush()
    except InventoryError as error:
        db.rollback()
        return render_categories(
            request,
            ctx,
            db,
            error=str(error),
            error_at=f"new-{area}",
            form={
                "name": name,
                "prefix": prefix,
                "interval": interval,
                "size_label": size_label,
                "sizes": sizes,
            },
        )
    db.commit()
    flash(request, f"Kategorie „{name.strip()}“ angelegt.")
    return redirect_to(categories_path(ctx))


@router.post("/{category_id}", response_model=None)
def change_category(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    category: CategoryByPath,
    name: Annotated[str, Form()] = "",
    prefix: Annotated[str, Form()] = "",
    interval: Annotated[str, Form(max_length=10)] = "",
    size_label: Annotated[str, Form(max_length=200)] = "",
    sizes: Annotated[str, Form(max_length=5000)] = "",
    sizes_sent: Annotated[str, Form(max_length=10)] = "",
) -> Response:
    """Renames a category or changes its prefix, interval or sizes; numbers already given stay.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :param name: New name.
    :param prefix: New prefix.
    :param interval: Months between two inspections of its items, empty for none (#212).
    :param size_label: What its sizes measure (#211).
    :param sizes: Its sizes separated by commas, semicolons or lines.
    :param sizes_sent: Set by forms with size fields; without it (areas without sizes) label and
        sizes stay, with it empty fields clear them. An empty form field arrives like a missing
        one, so the marker is the only way to tell them apart.
    :return: Redirect back, or the page with the error at the category.
    """
    category_id = str(category.id)
    try:
        update_category(db, category, name, prefix, parse_interval(interval))
        if sizes_sent:
            set_sizes(category, size_label, parse_options(sizes))
        db.flush()
    except InventoryError as error:
        db.rollback()
        return render_categories(
            request,
            ctx,
            db,
            error=str(error),
            error_at=category_id,
            form={
                "name": name,
                "prefix": prefix,
                "interval": interval,
                "size_label": size_label,
                "sizes": sizes,
            },
        )
    db.commit()
    flash(request, "Kategorie gespeichert.")
    return redirect_to(categories_path(ctx))


@router.post("/{category_id}/delete", response_model=None)
def remove_category(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, category: CategoryByPath
) -> Response:
    """Deletes a category without items.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param category: Category from the path.
    :return: Redirect back, or the page with the error at the category while items are in it.
    """
    category_id = str(category.id)
    name = category.name
    try:
        delete_category(db, category)
    except InventoryError as error:
        db.rollback()
        return render_categories(request, ctx, db, error=str(error), error_at=category_id)
    db.commit()
    flash(request, f"Kategorie „{name}“ gelöscht.")
    return redirect_to(categories_path(ctx))
