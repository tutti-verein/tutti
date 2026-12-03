# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the items: list per area, detail page, form, retiring and deleting (#201).

Paths are ``/g/{slug}/inventory/{type_path}`` for the list of an area and
``/g/{slug}/inventory/{type_path}/{item_id}`` for one item. Items are loaded only through
``sharing.search_items`` and ``sharing.item_for_group``, so items other groups share appear with
their owner, and an item of another group, or of another area than the path, is not found (404).
What a member may do with a shared item is the level of the grant and their own permissions
(``sharing.allowed_permissions``); deleting stays with the primary group, so do the sets of
main item and parts (#211, ``sets.py``).
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.links.service import link_for, link_url, may_create_links
from tutti.loans.service import last_return
from tutti.models import (
    AccountState,
    AttachmentKind,
    Group,
    Instrument,
    InventoryItem,
    InventoryMaintenance,
    ItemCondition,
)
from tutti.modules.inventar.access import ISSUE, WRITE, InventoryWriteAccess
from tutti.modules.inventar.attachments import (
    MAX_ATTACHMENTS,
    attachments_of,
    covers_of,
    may_see_documents,
)
from tutti.modules.inventar.forms import ItemForm, form_field, form_of, read_form
from tutti.modules.inventar.links import ITEM_LINK_KIND
from tutti.modules.inventar.loans import may_issue, open_item_loans, path_of
from tutti.modules.inventar.maintenance import (
    KIND_LABELS,
    REPORT_LABELS,
    STATUS_LABELS,
    check_states,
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
    add_part_by_number,
    parts_of,
    remove_part,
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
    filter_options,
    item_for_group,
    items_by_id,
    may_categorise,
    received_grants,
    search_items,
    size_values,
)
from tutti.modules.inventar.sizes import has_sizes, natural_key
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_PATH, ItemType
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])

ONLY_PRIMARY_GROUP = "Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen."
NO_WRITE_GRANT = "Diesen Gegenstand darfst du nur ansehen."


def get_area(type_path: str) -> ItemType:
    """Finds the area of the path.

    :param type_path: Path segment of the area, e.g. ``instruments``.
    :return: The area.
    :raises HTTPException: 404 for an unknown area.
    """
    area = TYPES_BY_PATH.get(type_path)
    if area is None:
        raise not_found()
    return area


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
        raise HTTPException(status.HTTP_403_FORBIDDEN, NO_WRITE_GRANT)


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
    :param name: Exact name, whatever the case (links of the page "Größen", #211).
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
        name=name.strip(),
        origin=origin if origin in ORIGINS else "",
        status=status_filter if status_filter in STATUSES else "",
        sort=sort if sort in SORTS else "number",
        page=page,
        per_page=page_size,
    )
    found, total = search_items(db, ctx.group, area.key, filters)
    loans = open_item_loans(db, [visible.item.id for visible in found])
    page_count = max(1, -(-total // filters.per_page))
    context = {
        "ctx": ctx,
        "area": area,
        "items": found,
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
        # Whether the page "Größen" covers the area
        "has_sizes": has_sizes(area.key),
        "sorts": SORTS,
        "statuses": STATUSES,
        "origins": ORIGINS,
        # The origin filter only matters when other groups share something
        "has_received": bool(received_grants(db, ctx.group)),
    }
    return templates.TemplateResponse(request, "inventory/list.html", context)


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
    if visible is None:
        choices, uncategorised = categories(db, ctx.group, area.key), True
    else:
        choices, uncategorised = categories_for_item(db, ctx.group, visible)
    instruments = (
        db.scalars(select(Instrument).order_by(Instrument.sort_order)).all()
        if area.key == "instrument"
        else []
    )
    field = form_field(error) if error else ""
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
            "errors": {field: str(error)} if error and field else {},
            "error": str(error) if error and not field else None,
            "list_path": area_path(ctx, area),
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("/{type_path}/new", response_class=HTMLResponse)
def new_item_form(
    request: Request, ctx: InventoryWriteAccess, db: DbSession, area: AreaByPath
) -> HTMLResponse:
    """Shows the empty form for a new item of an area.

    The first time a group uses the inventory it gets the default categories here.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :return: Rendered form.
    """
    if may_store(ctx.group) and ensure_default_categories(db, ctx.group):
        db.commit()
    return render_form(request, ctx, db, area, ItemForm())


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
    :return: Redirect to the new item, or the form with the error at its field.
    """
    try:
        item = create_item(db, ctx.group, area.key, read_form(form, area))
    except InventoryError as error:
        db.rollback()
        return render_form(request, ctx, db, area, form, error=error)
    db.commit()
    flash(request, f"{item.number} angelegt.")
    # The page offers printing the label right away (#217)
    return redirect_to(f"{item_path(ctx, area, item.id)}?created=1")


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
    loans = open_item_loans(db, [part.id for part in shown])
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


def render_detail(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    area: ItemType,
    visible: VisibleItem,
    *,
    part_number: str = "",
    part_error: str | None = None,
    just_created: bool = False,
    attachment_error: str | None = None,
) -> HTMLResponse:
    """Renders the page of an item with all its fields.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared.
    :param part_number: Number typed into the field for a new part of the set.
    :param part_error: Message at that field, 422 when given.
    :param just_created: The item was created right before, the page offers its label.
    :param attachment_error: Message at the upload of attachments, 422 when given.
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
    loan = open_item_loans(db, [item.id]).get(item.id)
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
            "may_maintain": may_maintain,
            "records": records,
            # Who reported damage or loss under "Meine Ausrüstung" (#425)
            "reporters": {record.id: reporter_of(record) for record in records},
            "report_labels": REPORT_LABELS,
            "kind_labels": KIND_LABELS,
            "status_labels": STATUS_LABELS,
            "today": today(),
            "list_path": area_path(ctx, area),
            "item_path": item_path(ctx, area, item.id),
            "loan": loan,
            # The receipt of the last return of this group (#423), for who may issue
            "last_return": last_return(db, ctx.group.id, ITEM_LOAN_KIND, item.id)
            if loan is None and ISSUE in allowed
            else None,
            "loan_kind": ITEM_LOAN_KIND,
            # Issue or take back here: permission, level of the grant, single item not retired
            "can_lend": ISSUE in allowed
            and lent_here
            and (loan is not None or may_issue(db, ctx, visible)),
            "lent_elsewhere": loan is not None and not lent_here,
            # Which group has it out is for the primary group with the permission to issue only
            "lending_group": db.get(Group, loan.group_id)
            if loan is not None and not lent_here and not visible.shared and ISSUE in allowed
            else None,
            **set_context(db, ctx, visible),
            "part_number": part_number,
            "part_error": part_error,
            "short_code": code,
            "short_url": link_url(request.app.state.settings, code) if code else None,
            # Labels are printed by those who may write, of own items only
            "label_url": f"/g/{ctx.group.slug}/inventory/labels?id={item.id}"
            if code and ctx.can(WRITE)
            else None,
            "just_created": just_created,
            # Photos for all who see the item, documents only with write access (#203)
            **attachment_context(db, ctx, visible),
            "attachment_error": attachment_error,
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
        if part_error or attachment_error
        else status.HTTP_200_OK,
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


def require_primary_write(visible: VisibleItem) -> None:
    """Checks that the group may change the set of an item: only its primary group (#211).

    :param visible: The item as the group sees it.
    :raises HTTPException: 403 for a shared item.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ONLY_PRIMARY)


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
            request, ctx, db, area, visible, part_number=part_number, part_error=str(error)
        )
    db.commit()
    flash(request, f"{part.number} gehört jetzt zum Satz.")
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
    flash(request, f"{item.number} gehört nicht mehr zum Satz.")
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
                "In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben.",
                field="category_id",
            )
        update_item(db, visible.item, values)
    except InventoryError as error:
        db.rollback()
        return render_form(request, ctx, db, area, form, visible=visible, error=error)
    db.commit()
    flash(request, "Änderungen gespeichert.")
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
    try:
        day = date.fromisoformat(retired_on) if retired_on.strip() else today()
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Bitte ein gültiges Datum.") from None
    if day > today():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Das Datum liegt in der Zukunft.")
    try:
        retire_item(db, visible.item, day, reason)
    except InventoryError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    flash(request, f"{visible.item.number} ausgesondert.")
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
    flash(request, f"{visible.item.number} ist wieder im Bestand.")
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
    :raises HTTPException: 403 for a shared item.
    """
    if visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ONLY_PRIMARY_GROUP)
    number = visible.item.number
    delete_item(db, visible.item, file_store(request.app.state.settings))
    db.commit()
    flash(request, f"{number} gelöscht.")
    return redirect_to(area_path(ctx, area))
