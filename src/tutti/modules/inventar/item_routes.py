# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the items: list per area, detail page, form, retiring and deleting (#201).

Paths are ``/g/{slug}/inventory/{type_path}`` for the list of an area and
``/g/{slug}/inventory/{type_path}/{item_id}`` for one item. Items are loaded only through
``sharing.search_items`` and ``sharing.item_for_group``, so items other groups share appear with
their owner, and an item of another group, or of another area than the path, is not found (404).
What a member may do with a shared item is the level of the grant and their own permissions
(``sharing.allowed_permissions``); deleting stays with the primary group, so do the sets of
main item and parts (#211, ``sets.py``). A former path segment of an area (``uniforms`` before
#494) answers with a permanent redirect to the same page under today's segment.
"""

import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from tutti.access import GroupAccess, GroupContext
from tutti.accounting_sources.service import state_of, states_of
from tutti.clock import today
from tutti.db import DbSession
from tutti.errors import FieldError
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import read_day
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import N_, _, format_day
from tutti.links.service import link_for, link_url, may_create_links
from tutti.loans.reservations import cancel as cancel_reservation
from tutti.loans.reservations import object_lines
from tutti.loans.service import last_return
from tutti.models import (
    AccountState,
    AttachmentKind,
    Group,
    Instrument,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    ItemCondition,
    Loan,
)
from tutti.modules.inventar.access import ISSUE, WRITE, InventoryWriteAccess
from tutti.modules.inventar.attachments import (
    MAX_ATTACHMENTS,
    attachments_of,
    covers_of,
    may_see_documents,
)
from tutti.modules.inventar.checks import months_label
from tutti.modules.inventar.forms import (
    ItemForm,
    ListedFields,
    MakerChoices,
    check_choices,
    form_errors,
    form_of,
    listed_choices,
    location_choice,
    maker_choices,
    read_form,
)
from tutti.modules.inventar.links import ITEM_LINK_KIND
from tutti.modules.inventar.loans import (
    LOAN_KIND,
    free_of,
    issued_units,
    may_issue,
    open_item_loans,
    path_of,
)
from tutti.modules.inventar.maintenance import (
    KIND_LABELS,
    REPORT_LABELS,
    STATUS_LABELS,
    check_states,
    checks_enabled,
    records_of,
    repair_items,
    reporter_of,
)
from tutti.modules.inventar.service import (
    CONDITION_LABELS,
    ITEM_LOAN_KIND,
    InventoryError,
    categories,
    create_item,
    delete_item,
    ensure_default_categories,
    restore_item,
    retire_item,
    update_item,
)
from tutti.modules.inventar.sets import (
    ONLY_PRIMARY,
    add_part,
    add_part_by_number,
    parts_of,
    remove_part,
    visible_part_ids,
)
from tutti.modules.inventar.sharing import (
    MAX_PAGE,
    ORIGINS,
    PAGE_SIZE,
    PAGE_SIZES,
    SORTS,
    STATUSES,
    ItemFilters,
    VisibleItem,
    allowed_permissions,
    categories_for_item,
    cut_values,
    filter_options,
    item_for_group,
    items_by_id,
    may_categorise,
    received_grants,
    search_items,
    size_values,
)
from tutti.modules.inventar.sizes import has_sizes, natural_key
from tutti.modules.inventar.types import (
    ITEM_TYPES,
    TYPES_BY_FORMER_PATH,
    TYPES_BY_PATH,
    ItemType,
    has_field,
)
from tutti.shops_routes import shops_path
from tutti.templating import templates
from tutti.value_lists import shop_choice

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])

ONLY_PRIMARY_GROUP = N_("Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen.")
NO_WRITE_GRANT = N_("Diesen Gegenstand darfst du nur ansehen.")


# Text of the redirect from a former path of an area; browsers follow it without showing it
AREA_MOVED = N_("Dieser Bereich ist umgezogen.")


def moved_location(request: Request, type_path: str, area: ItemType) -> str:
    """Builds the address of the same page under today's path segment of an area (#494).

    :param request: Request to a former path, e.g. ``/g/x/inventory/uniforms/1?size=52``.
    :param type_path: The former path segment in it.
    :param area: The area that segment belongs to today.
    :return: The path with today's segment and the same query, e.g.
        ``/g/x/inventory/clothing/1?size=52``.
    """
    # The path as the client sent it (still encoded), so nothing decoded reaches the Location
    # header; without it (some test servers) the decoded path is encoded again
    old = f"/inventory/{type_path}"
    raw = request.scope.get("raw_path")
    path = raw.decode("latin-1") if raw else ""
    if old not in path:
        # A segment the client encoded itself, e.g. "unifor%6Ds"
        path = quote(request.url.path, safe="/")
    start = path.index(old)
    moved = f"{path[:start]}/inventory/{area.path}{path[start + len(old) :]}"
    query = request.scope.get("query_string", b"").decode("latin-1")
    return f"{moved}?{quote(query, safe='=&%+')}" if query else moved


def get_area(_ctx: GroupAccess, type_path: str, request: Request) -> ItemType:
    """Finds the area of the path.

    Depends on the group access itself, so a non-member gets 404 and never the redirect, whatever
    order a route lists its parameters in (FastAPI caches the access for the request).

    :param _ctx: Group context of the request, only checked here.
    :param type_path: Path segment of the area, e.g. ``instruments``.
    :param request: Current request, for the redirect of a former segment.
    :return: The area.
    :raises HTTPException: 308 to today's path for a former segment of an area (keeps method
        and body, so a form sent from an old page still arrives), 404 for an unknown area.
    """
    area = TYPES_BY_PATH.get(type_path)
    if area is not None:
        return area
    moved = TYPES_BY_FORMER_PATH.get(type_path)
    if moved is not None:
        raise HTTPException(
            status.HTTP_308_PERMANENT_REDIRECT,
            _(AREA_MOVED),
            headers={"Location": moved_location(request, type_path, moved)},
        )
    raise not_found()


AreaByPath = Annotated[ItemType, Depends(get_area)]


def get_item(item_id: uuid.UUID, area: AreaByPath, ctx: GroupAccess, db: DbSession) -> VisibleItem:
    """Loads the item of the path as the group sees it, own or shared.

    :param item_id: Id from the path.
    :param area: Area from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The item with level and owner.
    :raises HTTPException: 404 for an item the group does not see or of another area.
    """
    try:
        visible = item_for_group(db, ctx.group, item_id)
    except LookupError:
        raise not_found() from None
    if visible.item.area != area.key:
        raise not_found()
    return visible


ItemByPath = Annotated[VisibleItem, Depends(get_item)]


def require_write(ctx: GroupContext, visible: VisibleItem) -> None:
    """Checks that the member may change the item, also through the grant of a shared one.

    :param ctx: Group context of a member with ``inventar.schreiben``.
    :param visible: The item.
    :raises HTTPException: 403 when the grant only allows reading or issuing.
    """
    if WRITE not in allowed_permissions(visible, ctx.permissions):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(NO_WRITE_GRANT))


def area_path(ctx: GroupContext, area: ItemType) -> str:
    """Builds the path of the list of an area.

    :param ctx: Group context of the request.
    :param area: The area.
    :return: Path ``/g/{slug}/inventory/{type_path}``.
    """
    return f"/g/{ctx.group.slug}/inventory/{area.path}"


def item_path(ctx: GroupContext, area: ItemType, item_id: uuid.UUID) -> str:
    """Builds the path of the page of an item.

    :param ctx: Group context of the request.
    :param area: Area of the item.
    :param item_id: Id of the item.
    :return: Path ``/g/{slug}/inventory/{type_path}/{item_id}``.
    """
    return f"{area_path(ctx, area)}/{item_id}"


def may_store(group: Group) -> bool:
    """Tells whether a GET may store the default categories of a group.

    A read-only account takes reads only, and the pages that create the defaults are plain GETs,
    so the check is not left to ``load_group_context``.

    :param group: The group.
    :return: ``False`` for a read-only account.
    """
    return group.account.state != AccountState.READ_ONLY


def _uuid_or_none(value: str) -> uuid.UUID | None:
    """Reads an id from the query string, ignoring anything else.

    :param value: The value sent.
    :return: The id, ``None`` when it is empty or no id.
    """
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


@router.get("/{type_path}", response_class=HTMLResponse)
def item_list(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    q: str = "",
    category: str = "",
    condition: str = "",
    location: str = "",
    size: Annotated[str, Query(max_length=100)] = "",
    cut: Annotated[str, Query(max_length=100)] = "",
    name: Annotated[str, Query(max_length=200)] = "",
    origin: str = "",
    status_filter: Annotated[str, Query(alias="status")] = "",
    sort: str = "",
    page: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 1,
    per_page: str = "",
) -> HTMLResponse:
    """Shows the items of an area; htmx requests for the results only get the result table.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param q: Text searched in inventory number, name, serial number, maker and model.
    :param category: Id of a category; unknown values are ignored.
    :param condition: Condition (``ItemCondition``); unknown values are ignored.
    :param location: Storage location.
    :param size: Size (extra field ``size``, only areas with sizes, #211).
    :param cut: Cut (extra field ``cut``, only areas with cuts, #493).
    :param name: Exact name, whatever the case (#211).
    :param origin: ``own`` or ``shared``; other values show both.
    :param status_filter: ``issued`` or ``available`` (in use with or without an open loan),
        ``repair`` (open repair), ``retired`` or ``all``; other values show the items in use.
    :param sort: One of ``SORTS``; other values sort by inventory number.
    :param page: Page, starting at 1.
    :param per_page: Entries per page, one of ``PAGE_SIZES``; other values give the default.
    :return: Full page or result table.
    """
    page_size = int(per_page) if per_page in {str(value) for value in PAGE_SIZES} else PAGE_SIZE
    filters = ItemFilters(
        query=q.strip(),
        category_id=_uuid_or_none(category),
        condition=ItemCondition(condition) if condition in ItemCondition else None,
        location=location.strip(),
        size=size.strip() if has_sizes(area.key) else "",
        cut=cut.strip() if has_field(area.key, "cut") else "",
        name=name.strip(),
        origin=origin if origin in ORIGINS else "",
        status=status_filter if status_filter in STATUSES else "",
        sort=sort if sort in SORTS else "number",
        page=page,
        per_page=page_size,
    )
    found, total = search_items(db, ctx.group, area.key, filters)
    # Open loans of the page by item, several for a stock (#483)
    loans = open_item_loans(db, [visible.item.id for visible in found])
    page_count = max(1, -(-total // filters.per_page))
    set_parents, set_counts = set_hints(db, ctx, found)
    context = {
        "ctx": ctx,
        "area": area,
        "items": found,
        # Set hints of the rows (#631): main item of each part and number of parts per main item
        "set_parents": set_parents,
        "set_counts": set_counts,
        # Open loans of the page; names only of own loans and only where the user may issue
        # the item (permission and level of the grant)
        "loans": loans,
        # Items with an open repair (#212), for every group that sees them
        "repairs": repair_items(db, [visible.item.id for visible in found]),
        # Cover photos for the thumbnails, everyone who sees the item sees its photos (#203)
        "covers": covers_of(db, [visible.item.id for visible in found]),
        "may_name": {
            visible.item.id
            for visible in found
            if ISSUE in allowed_permissions(visible, ctx.permissions)
        },
        "total": total,
        "filters": filters,
        "page_count": page_count,
        "has_next_page": page < page_count,
        "page_sizes": PAGE_SIZES,
        "condition_labels": CONDITION_LABELS,
        "can_write": ctx.can(WRITE),
        # Rows with a checkbox go to the issue of several items at once (#435)
        "can_issue": ctx.can(ISSUE),
        "list_path": area_path(ctx, area),
    }
    if request.headers.get("hx-target") == "inventory-results":
        return templates.TemplateResponse(request, "inventory/_results.html", context)
    category_options, locations = filter_options(db, ctx.group, area.key)
    context |= {
        # All areas as tabs above the filters (#466), each with the path of its list
        "area_tabs": [(other, area_path(ctx, other)) for other in ITEM_TYPES],
        "categories": category_options,
        "locations": locations,
        # Sizes for the filter, only in areas whose items carry one (#211)
        "sizes": sorted(size_values(db, ctx.group, area.key), key=natural_key)
        if has_sizes(area.key)
        else [],
        # Cuts for the filter, only in areas whose items carry one (#493)
        "cuts": cut_values(db, ctx.group, area.key) if has_field(area.key, "cut") else [],
        "sorts": SORTS,
        "statuses": STATUSES,
        "origins": ORIGINS,
        # The origin filter only matters when other groups share something
        "has_received": bool(received_grants(db, ctx.group)),
    }
    return templates.TemplateResponse(request, "inventory/list.html", context)


# Fields of the item form that follow the category besides the extra fields (#488)
CHECK_FIELDS = frozenset({"check_kind", "check_interval_months", "last_checked_on"})


def form_categories(
    db: DbSession, ctx: GroupContext, area: ItemType, visible: VisibleItem | None
) -> tuple[list[InventoryCategory], bool]:
    """Lists the categories the item form offers.

    :param db: Database session of the request.
    :param ctx: Group context of a member who may write.
    :param area: Area of the item.
    :param visible: The item being changed, ``None`` for a new one.
    :return: The categories, and whether "no category" is offered too.
    """
    if visible is None:
        return categories(db, ctx.group, area.key), True
    # A shared item keeps the categories of its owner the grant covers
    return categories_for_item(db, ctx.group, visible)


def chosen_category(
    choices: list[InventoryCategory], uncategorised: bool, values: dict[str, object]
) -> InventoryCategory | None:
    """Finds the category the item form shows as chosen.

    :param choices: Categories the form offers.
    :param uncategorised: Whether "no category" is offered.
    :param values: Values of the form, with ``category_id``.
    :return: The chosen category; a category the form does not offer counts as none.
    """
    wanted = str(values.get("category_id") or "")
    category = next((c for c in choices if str(c.id) == wanted), None)
    if category is None and not uncategorised and choices:
        # The browser shows the first category when none is chosen
        category = choices[0]
    return category


def form_listed(
    ctx: GroupContext,
    area: ItemType,
    choices: list[InventoryCategory],
    uncategorised: bool,
    values: dict[str, object],
    visible: VisibleItem | None,
) -> ListedFields:
    """Builds the selects of the listed fields (size, colour, #485) for the chosen category.

    :param ctx: Group context of the request.
    :param area: Area of the item.
    :param choices: Categories the form offers.
    :param uncategorised: Whether "no category" is offered.
    :param values: Values of the form, ``category_id`` and the extra fields.
    :param visible: The item being changed, ``None`` for a new one.
    :return: The selects.
    """
    category = chosen_category(choices, uncategorised, values)
    return listed_choices(
        area,
        category,
        values,
        dict(visible.item.details or {}) if visible is not None else {},
        own_category=category is not None and category.group_id == ctx.group.id,
        previous_unit=visible.item.unit if visible is not None else None,
    )


def list_group(ctx: GroupContext, visible: VisibleItem | None) -> uuid.UUID:
    """Names the group whose lists (makers, models, locations, shops, #490) the form offers.

    The service checks an item against the lists of its primary group, so the form of a shared
    item offers those of the owner and a new item those of the group of the user.

    :param ctx: Group context of the request.
    :param visible: The item being changed, ``None`` for a new one.
    :return: Id of the group.
    """
    return visible.item.group_id if visible is not None else ctx.group.id


def shops_url(ctx: GroupContext, visible: VisibleItem | None) -> str | None:
    """Gives the page "Shops & Händler" for the hint of the shop select.

    :param ctx: Group context of the request.
    :param visible: The item being changed, ``None`` for a new one.
    :return: The path, ``None`` for the shop list of another group or without the right to
        maintain it.
    """
    own = visible is None or visible.item.group_id == ctx.group.id
    return shops_path(ctx) if own else None


def form_makers(
    db: DbSession,
    ctx: GroupContext,
    area: ItemType,
    values: dict[str, object],
    visible: VisibleItem | None,
    *,
    drop_foreign_model: bool = False,
) -> MakerChoices:
    """Builds the selects of maker and model for the item form.

    :param db: Database session of the request.
    :param ctx: Group context of a member who may write.
    :param area: Area of the item.
    :param values: Values of the form.
    :param visible: The item being changed, ``None`` for a new one.
    :param drop_foreign_model: Drop a model the chosen maker does not list (maker just changed).
    :return: The selects; the hints link to the lists only for the own lists.
    """
    return maker_choices(
        db,
        list_group(ctx, visible),
        ctx.group.slug,
        area,
        values,
        visible.item if visible is not None else None,
        manage=visible is None or visible.item.group_id == ctx.group.id,
        drop_foreign_model=drop_foreign_model,
    )


def render_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    area: ItemType,
    values: BaseModel,
    *,
    visible: VisibleItem | None = None,
    error: InventoryError | None = None,
) -> HTMLResponse:
    """Renders the item form, with status 400 when an error is shown.

    :param request: Current request.
    :param ctx: Group context of a member who may write.
    :param db: Database session of the request.
    :param area: Area of the item.
    :param values: Values to show (``ItemForm``).
    :param visible: The item being changed, ``None`` for a new one.
    :param error: Error to show at its field, or above the form.
    :return: Rendered form.
    """
    choices, uncategorised = form_categories(db, ctx, area, visible)
    instruments = (
        db.scalars(select(Instrument).order_by(Instrument.sort_order)).all()
        if area.key == "instrument"
        else []
    )
    checks = check_choices(
        chosen_category(choices, uncategorised, values.model_dump()),
        values.model_dump(),
        visible.item if visible is not None else None,
    )
    return templates.TemplateResponse(
        request,
        "inventory/form.html",
        {
            "ctx": ctx,
            "area": area,
            "values": values,
            "visible": visible,
            # A shared item keeps the categories of its owner the grant covers
            "categories": choices,
            "uncategorised": uncategorised,
            "instruments": instruments,
            "condition_labels": CONDITION_LABELS,
            "errors": form_errors(error),
            "list_path": area_path(ctx, area),
            "listed": form_listed(ctx, area, choices, uncategorised, values.model_dump(), visible),
            "makers": form_makers(db, ctx, area, values.model_dump(), visible),
            "location": location_choice(
                db,
                list_group(ctx, visible),
                ctx.group.slug,
                values.model_dump().get("location"),
                manage=visible is None or visible.item.group_id == ctx.group.id,
            ),
            "shop": shop_choice(
                db,
                list_group(ctx, visible),
                values.model_dump().get("purchase_shop"),
                manage_url=shops_url(ctx, visible),
            ),
            # Inspection fields of the chosen category (#488), swapped with the listed fields
            "checks": checks,
            "fields_url": f"{area_path(ctx, area)}/fields"
            + (f"?item_id={visible.item.id}" if visible is not None else ""),
            "models_url": f"{area_path(ctx, area)}/models"
            + (f"?item_id={visible.item.id}" if visible is not None else ""),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("/{type_path}/new", response_class=HTMLResponse)
def new_item_form(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    parent: Annotated[str, Query(max_length=36)] = "",
) -> HTMLResponse:
    """Shows the empty form for a new item of an area.

    The first time a group uses the inventory it gets the default categories here.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param parent: Id of a main item: the form passes it on as a hidden field and the new item
        becomes a part of its set (#631). Not checked here, ``create_item_route`` does.
    :return: Rendered form.
    """
    if may_store(ctx.group) and ensure_default_categories(db, ctx.group):
        db.commit()
    return render_form(request, ctx, db, area, ItemForm(parent=parent))


@router.get("/{type_path}/fields", response_class=HTMLResponse)
def listed_fields_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    category_id: str = "",
    item_id: str = "",
) -> HTMLResponse:
    """Renders the fields of the item form that follow the category (htmx, #485, #488).

    The answer is the part with the inspection fields (``#check-fields``), with the listed fields
    of the area (``#listed-fields``) and the unit (``#unit-field``, #527) swapped out of band. The
    values typed so far come along as ``detail_<key>``, ``detail_<key>_other``, ``unit``,
    ``unit_other``, ``check_kind``, ``check_interval_months`` and ``last_checked_on`` and stay.
    A category the form does not offer counts as none, so nothing of another group shows.

    :param request: Current request, with the values of the fields in the query.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param category_id: The chosen category, empty for none.
    :param item_id: The item being changed, empty for a new one.
    :return: The part ``inventory/_category_fields.html``.
    :raises HTTPException: 404 for an item the group does not see or of another area, 403 for a
        shared item without a grant to write.
    """
    visible = None
    wanted = _uuid_or_none(item_id)
    if item_id and wanted is None:
        raise not_found()
    if wanted is not None:
        visible = get_item(wanted, area, ctx, db)
        require_write(ctx, visible)
    choices, uncategorised = form_categories(db, ctx, area, visible)
    values: dict[str, object] = {
        key: value
        for key, value in request.query_params.items()
        if key.startswith("detail_") or key in CHECK_FIELDS or key in ("unit", "unit_other")
    }
    values["category_id"] = category_id
    return templates.TemplateResponse(
        request,
        "inventory/_category_fields.html",
        {
            "ctx": ctx,
            "listed": form_listed(ctx, area, choices, uncategorised, values, visible),
            "checks": check_choices(
                chosen_category(choices, uncategorised, values),
                values,
                visible.item if visible is not None else None,
            ),
            "errors": {},
        },
    )


@router.get("/{type_path}/models", response_class=HTMLResponse)
def maker_fields_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    manufacturer: Annotated[str, Query(max_length=400)] = "",
    model: Annotated[str, Query(max_length=400)] = "",
    item_id: str = "",
) -> HTMLResponse:
    """Renders the selects of maker and model for another maker (htmx, #490).

    The models are those the lists of the group name for the chosen maker. A model the new maker
    does not list is dropped, unless it is the pair the item being changed already has.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param manufacturer: The chosen maker, empty for none.
    :param model: The model chosen so far.
    :param item_id: The item being changed, empty for a new one.
    :return: The part ``inventory/_maker_fields.html``.
    :raises HTTPException: 404 for an item the group does not see or of another area, 403 for a
        shared item without a grant to write.
    """
    visible = None
    wanted = _uuid_or_none(item_id)
    if item_id and wanted is None:
        raise not_found()
    if wanted is not None:
        visible = get_item(wanted, area, ctx, db)
        require_write(ctx, visible)
    values: dict[str, object] = {"manufacturer": manufacturer, "model": model}
    return templates.TemplateResponse(
        request,
        "inventory/_maker_fields.html",
        {
            "ctx": ctx,
            "makers": form_makers(db, ctx, area, values, visible, drop_foreign_model=True),
            "models_url": f"{area_path(ctx, area)}/models"
            + (f"?item_id={visible.item.id}" if visible is not None else ""),
            "errors": {},
        },
    )


@router.post("/{type_path}", response_model=None)
def create_item_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    form: Annotated[ItemForm, Form()],  # type: ignore[valid-type]
) -> Response:
    """Creates an item in the area.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param form: Sent form.
    :return: Redirect to the new item, or the form with the error at its field. With a valid
        ``parent`` in the form the message names the set the item joined.
    """
    try:
        item = create_item(db, ctx.group, area.key, read_form(form, area))
    except InventoryError as error:
        db.rollback()
        return render_form(request, ctx, db, area, form, error=error)
    main = join_set_after_create(request, db, ctx, item, form.parent)  # type: ignore[attr-defined]
    db.commit()
    if main is not None:
        flash(
            request,
            _("{number} angelegt, gehört jetzt zum Satz {main}.").format(
                number=item.number, main=f"{main.number} · {main.name}"
            ),
        )
    else:
        flash(request, _("{number} angelegt.").format(number=item.number))
    # The page offers printing the label right away (#217); a part shows its set there (#631)
    return redirect_to(f"{item_path(ctx, area, item.id)}?created=1")


def join_set_after_create(
    request: Request, db: DbSession, ctx: GroupContext, item: InventoryItem, parent: str
) -> InventoryItem | None:
    """Puts a new item into the set it was created for (#631), as far as that is allowed.

    The item exists already and stays whatever happens here: the person filled in a whole form
    and must not lose it because the set refuses, say a main item that was retired or became
    a part in the meantime, or a forged id. The reason is shown as a warning instead.

    :param request: Current request, for the message.
    :param db: Database session; the caller commits.
    :param ctx: Group context with ``inventar.schreiben``.
    :param item: The new item.
    :param parent: Id of the main item from the form, empty for none.
    :return: The main item when the item joined its set, else ``None``.
    """
    if not parent.strip():
        return None
    try:
        visible = item_for_group(db, ctx.group, uuid.UUID(parent.strip()))
    except (ValueError, LookupError):
        flash(request, _("Diesen Hauptgegenstand gibt es nicht."), "warning")
        return None
    if visible.shared or WRITE not in allowed_permissions(visible, ctx.permissions):
        flash(request, _(ONLY_PRIMARY), "warning")
        return None
    # A savepoint, so a refusal undoes only the set and not the new item
    try:
        with db.begin_nested():
            add_part(db, visible.item, item)
    except InventoryError as error:
        flash(request, f"{item.number}: {error}", "warning")
        return None
    return visible.item


def set_hints(
    db: DbSession, ctx: GroupContext, found: list[VisibleItem]
) -> tuple[dict[uuid.UUID, dict[str, object]], dict[uuid.UUID, int]]:
    """Collects what a list shows of sets (#631): "Teil von …" and "Satz · N Teile".

    Three queries for the whole page of own items (parents, parts, visibility of the parts), a
    few more for items shared by other groups, whatever the number of rows. A group sees a main
    item or a part only as far as it sees that item itself (``sharing.items_by_id``).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param found: The items of the page.
    :return: The main item with its path (``item``, ``path``) by id of each part, and the
        number of visible parts by id of each main item; items outside a set are in neither.
    """
    wanted = {v.item.id: v.item.parent_id for v in found if v.item.parent_id is not None}
    seen = items_by_id(db, ctx.group, set(wanted.values())) if wanted else {}
    parents = {
        item_id: {"item": seen[parent_id].item, "path": path_of(seen[parent_id].item)}
        for item_id, parent_id in wanted.items()
        if parent_id in seen
    }
    mains = [v.item.id for v in found if v.item.parent_id is None and v.item.quantity == 1]
    counts = {
        main_id: len(part_ids)
        for main_id, part_ids in visible_part_ids(db, ctx.group, mains).items()
        if part_ids
    }
    return parents, counts


def set_context(db: DbSession, ctx: GroupContext, visible: VisibleItem) -> dict[str, object]:
    """Collects what the detail page shows of the set of an item (#211).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :return: ``set_parent`` (main item the group sees, with its path), ``set_parts`` (parts the
        group sees, each with path, open loan and ``show_name``: the recipient only for a loan of
        this group and with the permission to issue that very part) and ``can_manage_set``
        (write permission in the primary group).
    """
    item = visible.item
    parent = None
    if item.parent_id is not None:
        try:
            parent = item_for_group(db, ctx.group, item.parent_id).item
        except LookupError:
            parent = None
    parts = parts_of(db, item)
    seen = items_by_id(db, ctx.group, [part.id for part in parts])
    shown = [part for part in parts if part.id in seen]
    # Parts are single items (sets.py), each with at most one open loan
    loans = {
        item_id: found[0] for item_id, found in open_item_loans(db, [p.id for p in shown]).items()
    }
    return {
        "set_parent": {"item": parent, "path": path_of(parent)} if parent is not None else None,
        "set_parts": [
            {
                "item": part,
                "path": path_of(part),
                "loan": loans.get(part.id),
                "show_name": part.id in loans
                and loans[part.id].group_id == ctx.group.id
                and ISSUE in allowed_permissions(seen[part.id], ctx.permissions),
            }
            for part in shown
        ],
        "can_manage_set": WRITE in allowed_permissions(visible, ctx.permissions)
        and not visible.shared,
    }


def stock_context(
    db: DbSession,
    ctx: GroupContext,
    visible: VisibleItem,
    item_loans: list[Loan],
    is_stock: bool,
) -> dict[str, object]:
    """Collects what the detail page shows of a stock that goes out in parts (#483).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param item_loans: Its open loans, of every group (``open_item_loans``).
    :param is_stock: Whether the page shows the item as a stock.
    :return: ``is_stock``; for a stock also ``stock_out`` and ``stock_free`` (units out and
        free), ``stock_loans`` (each open loan with ``mine``: of this group and with the
        permission to issue the item, then the name, the return and the write-off are shown)
        and ``can_issue_stock`` (permission, grant, state and a free unit).
    """
    if not is_stock:
        return {"is_stock": False}
    item = visible.item
    names = ISSUE in allowed_permissions(visible, ctx.permissions)
    free = free_of(item, item_loans)
    return {
        "is_stock": True,
        "stock_out": issued_units(item_loans),
        "stock_free": free,
        "stock_loans": [
            {"loan": found, "mine": names and found.group_id == ctx.group.id}
            for found in item_loans
        ],
        "can_issue_stock": free > 0 and may_issue(db, ctx, visible),
    }


def render_detail(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    area: ItemType,
    visible: VisibleItem,
    *,
    part_number: str = "",
    just_created: bool = False,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page of an item with all its fields.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :param part_number: Number typed into the field for a new part of the set.
    :param just_created: The item was created right before, the page offers its label.
    :param errors: Messages by field (``part_number``, ``photo_files``, ``document_files``),
        422 when given.
    :return: Rendered page; purchase data and documents only for those who may write.
    """
    item = visible.item
    # The short link is created on the first visit and stays for good (#217); it belongs to the
    # primary group, so shared items show none, and a read-only account shows only existing codes.
    # The commit stores just that code: callers showing a refused change roll it back first
    code = (
        None
        if visible.shared
        else link_for(db, ctx.group.id, ITEM_LINK_KIND, item.id, create=may_create_links(ctx.group))
    )
    db.commit()
    allowed = allowed_permissions(visible, ctx.permissions)
    item_loans = open_item_loans(db, [item.id]).get(item.id, [])
    # A stock goes out in parts (#483) and gets its own section; a stock written down to one
    # unit keeps it while units of it are still out
    is_stock = item.quantity != 1 or any(found.stock for found in item_loans)
    loan = None if is_stock or not item_loans else item_loans[0]
    # Only the group that issued an item takes it back; another group sees that it is issued
    lent_here = loan is None or loan.group_id == ctx.group.id
    # Maintenance records stay with the primary group, like the history (#212)
    may_maintain = ctx.can(WRITE) and not visible.shared
    records = records_of(db, item) if may_maintain else []
    return templates.TemplateResponse(
        request,
        "inventory/detail.html",
        {
            "ctx": ctx,
            "area": area,
            "visible": visible,
            "item": item,
            "instrument": db.get(Instrument, item.instrument_id) if item.instrument_id else None,
            "condition_labels": CONDITION_LABELS,
            "can_write": WRITE in allowed,
            # Deleting stays with the primary group, whatever the grant
            "can_delete": WRITE in allowed and not visible.shared,
            # The history stays with the primary group (history_routes.py)
            "show_history": ctx.can(WRITE) and not visible.shared,
            # Next inspection and repair for everyone, the records for the primary group (#212)
            "check": check_states(db, [item])[item.id],
            # Inspection facts only while the category inspects (#488)
            "checks_on": checks_enabled(item.category),
            "months_label": months_label,
            "may_maintain": may_maintain,
            "records": records,
            # What became of purchase and repairs in the books of the club (#697)
            "accounting": None if visible.shared else state_of(db, ctx, "inventar.item", item.id),
            "accounting_records": states_of(
                db, ctx, "inventar.maintenance", [record.id for record in records]
            )
            or {},
            # Who reported damage or loss under "Meine Ausrüstung" (#425)
            "reporters": {record.id: reporter_of(record) for record in records},
            "report_labels": REPORT_LABELS,
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            "today": today(),
            "list_path": area_path(ctx, area),
            "item_path": item_path(ctx, area, item.id),
            "loan": loan,
            # An issued item, or a stock with units out, is neither retired nor deleted (#1073)
            "issued": bool(item_loans),
            # The receipt of the last return of this group (#423), for who may issue
            "last_return": last_return(db, ctx.group.id, ITEM_LOAN_KIND, item.id)
            if not item_loans and ISSUE in allowed
            else None,
            **stock_context(db, ctx, visible, item_loans, is_stock),
            "loan_kind": ITEM_LOAN_KIND,
            # Issue or take back here: permission, level of the grant, single item not retired
            "can_lend": ISSUE in allowed
            and lent_here
            and (loan is not None or may_issue(db, ctx, visible)),
            "lent_elsewhere": any(found.group_id != ctx.group.id for found in item_loans),
            # Which group has it out is for the primary group with the permission to issue only
            "lending_group": db.get(Group, loan.group_id)
            if loan is not None and not lent_here and not visible.shared and ISSUE in allowed
            else None,
            **set_context(db, ctx, visible),
            "part_number": part_number,
            "short_code": code,
            "short_url": link_url(request.app.state.settings, code) if code else None,
            # Labels are printed by those who may write, of own items only
            "label_url": f"/g/{ctx.group.slug}/inventory/labels?id={item.id}"
            if code and ctx.can(WRITE)
            else None,
            "just_created": just_created,
            # Photos for all who see the item, documents only with write access (#203)
            **attachment_context(db, ctx, visible),
            "errors": errors,
            # Reservations of projects (#453) not over yet; the item does not go out to others
            # in their period
            "reservations": object_lines(db, ctx, LOAN_KIND, item.id, today()),
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT if errors else status.HTTP_200_OK,
    )


def attachment_context(db: DbSession, ctx: GroupContext, visible: VisibleItem) -> dict[str, object]:
    """Collects what the attachment section of the item page shows (#203).

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :return: Photos, documents, receipt, whether the member may add or change them, and the
        records of damage reports, whose photos never become the cover (#425).
    """
    documents = may_see_documents(visible, ctx.permissions)
    found = attachments_of(db, [visible.item.id], documents=documents).get(visible.item.id, [])
    linked = {a.maintenance_id for a in found if a.maintenance_id is not None}
    return {
        "report_records": set(
            db.scalars(
                select(InventoryMaintenance.id).where(
                    InventoryMaintenance.id.in_(linked),
                    InventoryMaintenance.report_kind.is_not(None),
                )
            )
        )
        if linked
        else set(),
        "photos": [a for a in found if a.kind is AttachmentKind.PHOTO],
        "documents": [a for a in found if a.kind is AttachmentKind.DOCUMENT],
        "receipt": next((a for a in found if a.purchase_receipt), None),
        "may_attach": documents,
        "attachment_limit": MAX_ATTACHMENTS,
        "attachment_count": len(found),
    }


@router.get("/{type_path}/{item_id}", response_class=HTMLResponse)
def item_detail(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    created: bool = False,
) -> HTMLResponse:
    """Shows an item with all its fields.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the read permission.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :param created: Set by the redirect after creating, offers printing the label (#217).
    :return: Rendered page; purchase data only for those who may write.
    """
    return render_detail(request, ctx, db, area, visible, just_created=created)


@router.post("/{type_path}/{item_id}/reservations/{reservation_id}/cancel", response_model=None)
def cancel_reservation_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    reservation_id: uuid.UUID,
) -> Response:
    """Cancels a reservation of a project for the item (#453), from the side of the inventory.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the read permission.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :param reservation_id: The reservation.
    :return: Redirect to the item.
    :raises HTTPException: 404 for a reservation the item does not have in this group, 403
        without ``inventar.schreiben`` or ``organisation.schreiben``.
    """
    try:
        held = cancel_reservation(db, ctx, LOAN_KIND, visible.item.id, reservation_id, today())
    except LookupError:
        raise not_found() from None
    except PermissionError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from error
    db.commit()
    flash(
        request,
        _("Vormerkung {day} aufgehoben.").format(day=format_day(held.reservation.starts_on)),
    )
    return redirect_to(item_path(ctx, area, visible.item.id))


def require_primary_write(visible: VisibleItem) -> None:
    """Checks that the group may change the set of an item: only its primary group (#211).

    :param visible: The item as the group sees it.
    :raises HTTPException: 403 for a shared item.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY))


@router.post("/{type_path}/{item_id}/parts", response_model=None)
def add_part_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    part_number: Annotated[str, Form(max_length=32)] = "",
) -> Response:
    """Adds an item of the group, by its inventory number, as a part to the set of this item.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: The main item from the path.
    :param part_number: Inventory number of the new part.
    :return: Redirect to the main item, or its page with the message at the field.
    :raises HTTPException: 403 for a shared item.
    """
    require_primary_write(visible)
    try:
        part = add_part_by_number(db, visible.item, part_number)
    except InventoryError as error:
        db.rollback()
        return render_detail(
            request,
            ctx,
            db,
            area,
            visible,
            part_number=part_number,
            errors={"part_number": str(error)},
        )
    db.commit()
    flash(request, _("{number} gehört jetzt zum Satz.").format(number=part.number))
    return redirect_to(item_path(ctx, area, visible.item.id))


@router.post("/{type_path}/{item_id}/leave-set", response_model=None)
def leave_set_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    back: Annotated[str, Form(max_length=10)] = "",
) -> Response:
    """Takes this item out of its set; it stays in the inventory on its own.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: The part from the path.
    :param back: ``parent`` to return to the page of the main item, else to this one.
    :return: Redirect.
    :raises HTTPException: 403 for a shared item, 400 for an item without set.
    """
    require_primary_write(visible)
    item = visible.item
    parent_id = item.parent_id
    try:
        remove_part(db, item)
    except InventoryError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    flash(request, _("{number} gehört nicht mehr zum Satz.").format(number=item.number))
    parent = db.get(InventoryItem, parent_id) if back == "parent" and parent_id else None
    if parent is not None:
        return redirect_to(f"/g/{ctx.group.slug}{path_of(parent)}")
    return redirect_to(item_path(ctx, area, item.id))


@router.get("/{type_path}/{item_id}/edit", response_class=HTMLResponse)
def edit_item_form(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
) -> HTMLResponse:
    """Shows the form filled with the values of an item.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :return: Rendered form.
    :raises HTTPException: 403 for a shared item without a grant to write.
    """
    require_write(ctx, visible)
    return render_form(request, ctx, db, area, form_of(visible.item), visible=visible)


@router.post("/{type_path}/{item_id}/edit", response_model=None)
def update_item_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    form: Annotated[ItemForm, Form()],  # type: ignore[valid-type]
) -> Response:
    """Saves the changes to an item.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :param form: Sent form.
    :return: Redirect to the item, or the form with the error at its field.
    :raises HTTPException: 403 for a shared item without a grant to write.
    """
    require_write(ctx, visible)
    try:
        values = read_form(form, area)
        if not may_categorise(db, ctx.group, visible, values.category_id):
            raise InventoryError(
                _("In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben."),
                field="category_id",
            )
        update_item(db, visible.item, values)
    except InventoryError as error:
        db.rollback()
        return render_form(request, ctx, db, area, form, visible=visible, error=error)
    db.commit()
    flash(request, _("Änderungen gespeichert."))
    return redirect_to(item_path(ctx, area, visible.item.id))


@router.post("/{type_path}/{item_id}/retire")
def retire_item_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    retired_on: Annotated[str, Form()] = "",
    reason: Annotated[str, Form()] = "",
) -> Response:
    """Retires an item: it leaves the lists, its page and history stay.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :param retired_on: Day of retiring as ``YYYY-MM-DD``, today when empty.
    :param reason: Why, e.g. "verkauft".
    :return: Redirect to the item.
    :raises HTTPException: 403 for a shared item without a grant to write, 400 for a wrong day,
        a day in the future, an item retired already or a reason too long.
    """
    require_write(ctx, visible)
    wrong = FieldError(
        status.HTTP_400_BAD_REQUEST, _("Bitte ein gültiges Datum eingeben."), "retired_on"
    )
    day = read_day(retired_on, wrong) if retired_on.strip() else today()
    if day > today():
        raise FieldError(
            status.HTTP_400_BAD_REQUEST, _("Das Datum liegt in der Zukunft."), "retired_on"
        )
    try:
        retire_item(db, visible.item, day, reason)
    except InventoryError as error:
        raise FieldError(status.HTTP_400_BAD_REQUEST, str(error), error.field or "") from error
    db.commit()
    flash(request, _("{number} ausgesondert.").format(number=visible.item.number))
    return redirect_to(item_path(ctx, area, visible.item.id))


@router.post("/{type_path}/{item_id}/restore")
def restore_item_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
) -> Response:
    """Takes back a retirement made by mistake.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :return: Redirect to the item.
    :raises HTTPException: 403 for a shared item without a grant to write, 400 for an item that
        is not retired.
    """
    require_write(ctx, visible)
    try:
        restore_item(db, visible.item)
    except InventoryError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    flash(request, _("{number} ist wieder im Bestand.").format(number=visible.item.number))
    return redirect_to(item_path(ctx, area, visible.item.id))


@router.post("/{type_path}/{item_id}/delete")
def delete_item_route(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
) -> Response:
    """Deletes an item entered by mistake; only its primary group may.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :return: Redirect to the list of the area.
    :raises HTTPException: 403 for a shared item, 400 for one that is still issued.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY_GROUP))
    number = visible.item.number
    try:
        delete_item(db, visible.item, file_store(request.app.state.settings))
    except InventoryError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    flash(request, _("{number} gelöscht.").format(number=number))
    return redirect_to(area_path(ctx, area))
