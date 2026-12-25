# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web picker for the parts of a set (#631): search the inventory, tick several, add them at once.

The detail page of a main item opens the picker in a modal (``inventory/_part_picker.html``,
loaded by htmx); the same address is a full page, so the picker works without JavaScript and for
a link opened in a new tab. Both routes sit at ``…/{type_path}/{item_id}/part-candidates``: the
GET lists the items that can join the set (``sets.set_candidates``, the rules of ``add_part``),
the POST adds the ticked ones (``sets.add_parts``, all or none).

The server keeps no state. What was ticked travels with every request as repeated ``item_ids``;
the picker shows those items on top ("Ausgewählt") and the other candidates below, so a filter
or the next page never loses a choice. Only the primary group changes a set, so a shared item
answers 403 like the other set routes.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _, ngettext
from tutti.loans.many import SkippedLine
from tutti.models import Group, InventoryCategory, InventoryItem
from tutti.modules.inventar.access import InventoryWriteAccess
from tutti.modules.inventar.item_routes import (
    AreaByPath,
    ItemByPath,
    item_path,
    require_primary_write,
    require_write,
)
from tutti.modules.inventar.service import categories
from tutti.modules.inventar.sets import (
    MAX_PARTS_AT_ONCE,
    PartsRefused,
    add_parts,
    candidate_condition,
    set_candidates,
)
from tutti.modules.inventar.sharing import ItemFilters, VisibleItem, search_items
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, ItemType
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])

# Candidates on one page of the picker; small, because the list sits in a modal
PICKER_PAGE_SIZE = 10


def read_ids(values: list[str]) -> list[uuid.UUID]:
    """Reads the ids of ticked items, ignoring anything that is no id and repeated ones.

    :param values: ``item_ids`` as sent.
    :return: The ids in the order sent, each once, at most ``MAX_PARTS_AT_ONCE``.
    """
    found: dict[uuid.UUID, None] = {}
    for value in values:
        try:
            found[uuid.UUID(value.strip())] = None
        except ValueError:
            continue
    return list(found)[:MAX_PARTS_AT_ONCE]


def chosen_items(
    db: Session, group: Group, parent: InventoryItem, ids: list[uuid.UUID]
) -> list[VisibleItem]:
    """Loads the ticked items that can still join the set, for the list "Ausgewählt".

    :param db: Database session.
    :param group: The primary group of the main item.
    :param parent: The main item.
    :param ids: Ticked ids.
    :return: The items by inventory number; those that are no candidate any more are missing.
    """
    if not ids:
        return []
    found, _total = search_items(
        db,
        group,
        None,
        ItemFilters(origin="own", per_page=MAX_PARTS_AT_ONCE),
        where=candidate_condition(parent) & InventoryItem.id.in_(ids),
    )
    return found


def category_names(db: Session, items: list[VisibleItem]) -> dict[uuid.UUID, str]:
    """Loads the category names of some items with one query (no query per row).

    :param db: Database session.
    :param items: The items shown.
    :return: Name by category id.
    """
    wanted = {v.item.category_id for v in items if v.item.category_id is not None}
    if not wanted:
        return {}
    rows = db.execute(
        select(InventoryCategory.id, InventoryCategory.name).where(InventoryCategory.id.in_(wanted))
    )
    return {category_id: name for category_id, name in rows}


def render_picker(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    area: ItemType,
    visible: VisibleItem,
    *,
    ids: list[uuid.UUID],
    q: str = "",
    filter_area: str = "",
    category: str = "",
    page: int = 1,
    problems: list[SkippedLine] | None = None,
    error: str | None = None,
) -> Response:
    """Renders the picker: the whole page, the modal content or just the lists.

    The ``HX-Target`` of an htmx request says which: ``part-picker-pick`` is a filter or page
    change (only the lists), any other htmx target the first load into the modal, no htmx the
    full page (also the answer to a refused POST, with ``problems`` named per item).

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area of the main item (from the path).
    :param visible: The main item.
    :param ids: Ticked items.
    :param q: Search text.
    :param filter_area: Key of the area to look in, empty for all.
    :param category: Id of a category to filter by, empty for all.
    :param page: Page of the candidates, starting at 1.
    :param problems: Items the POST refused, with the reasons.
    :param error: Message above the list when nothing was ticked.
    :return: The rendered answer, 422 with ``problems`` or ``error``.
    """
    main = visible.item
    try:
        category_id = uuid.UUID(category) if category else None
    except ValueError:
        category_id = None
    area_key = filter_area if filter_area in TYPES_BY_KEY else ""
    chosen = chosen_items(db, ctx.group, main, ids)
    found, total = set_candidates(
        db,
        ctx.group,
        main,
        area_key or None,
        ItemFilters(query=q.strip(), category_id=category_id, page=page, per_page=PICKER_PAGE_SIZE),
        exclude=[v.item.id for v in chosen],
    )
    page_count = max(1, -(-total // PICKER_PAGE_SIZE))
    own_categories = categories(db, ctx.group, area_key or None)
    context = {
        "ctx": ctx,
        "area": area,
        "main": main,
        "item_path": item_path(ctx, area, main.id),
        "picker_path": f"{item_path(ctx, area, main.id)}/part-candidates",
        "chosen": chosen,
        "candidates": found,
        "total": total,
        "page": page,
        "page_count": page_count,
        "has_next_page": page < page_count,
        "names": category_names(db, [*chosen, *found]),
        "areas": ITEM_TYPES,
        "areas_by_key": TYPES_BY_KEY,
        "category_options": [
            (types, [c for c in own_categories if c.area == types.key])
            for types in ITEM_TYPES
            if not area_key or types.key == area_key
        ],
        "q": q.strip(),
        "filter_area": area_key,
        "category_id": category_id,
        "problems": problems or [],
        "error": error,
        "max_parts": MAX_PARTS_AT_ONCE,
    }
    refused = bool(problems or error)
    code = status.HTTP_422_UNPROCESSABLE_CONTENT if refused else status.HTTP_200_OK
    target = request.headers.get("hx-target")
    if target == "part-picker-pick":
        template = "inventory/_part_picker_pick.html"
    elif request.headers.get("hx-request"):
        template = "inventory/_part_picker.html"
    else:
        template = "inventory/part_picker.html"
    return templates.TemplateResponse(request, template, context, status_code=code)


@router.get("/{type_path}/{item_id}/part-candidates", response_class=HTMLResponse)
def part_picker(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    q: Annotated[str, Query(max_length=200)] = "",
    area_filter: Annotated[str, Query(alias="in", max_length=32)] = "",
    category: Annotated[str, Query(max_length=36)] = "",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    item_ids: Annotated[list[str] | None, Query(max_length=MAX_PARTS_AT_ONCE)] = None,
) -> Response:
    """Shows the items that can become parts of this item's set, with a box for each.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: The main item from the path.
    :param q: Text searched in number, name, serial number, maker and model.
    :param area_filter: Key of the area to look in (query name ``in``), empty for all.
    :param category: Id of a category of the group, empty for all.
    :param page: Page, starting at 1.
    :param item_ids: Items ticked so far; they stay on top while the filter changes.
    :return: Full page, modal content or the lists, see ``render_picker``.
    :raises HTTPException: 403 for a shared item or one the grant does not let change.
    """
    require_write(ctx, visible)
    require_primary_write(visible)
    return render_picker(
        request,
        ctx,
        db,
        area,
        visible,
        ids=read_ids(item_ids or []),
        q=q,
        filter_area=area_filter,
        category=category,
        page=page,
    )


@router.post("/{type_path}/{item_id}/part-candidates", response_model=None)
def add_picked_parts(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    item_ids: Annotated[list[str] | None, Form(max_length=MAX_PARTS_AT_ONCE)] = None,
) -> Response:
    """Adds the ticked items as parts of the set, all or none.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: The main item from the path.
    :param item_ids: Ids of the ticked items.
    :return: Redirect to the set section of the main item with a message, or the picker page
        with 422 and the reason per refused item (nothing is added then).
    :raises HTTPException: 403 for a shared item or one the grant does not let change.
    """
    require_write(ctx, visible)
    require_primary_write(visible)
    ids = read_ids(item_ids or [])
    if not ids:
        return render_picker(
            request,
            ctx,
            db,
            area,
            visible,
            ids=ids,
            error=_("Bitte mindestens einen Gegenstand ankreuzen."),
        )
    try:
        parts = add_parts(db, visible.item, ids)
    except PartsRefused as refused:
        db.rollback()
        return render_picker(request, ctx, db, area, visible, ids=ids, problems=refused.problems)
    db.commit()
    count = len(parts)
    flash(
        request,
        ngettext("%(num)s Teil hinzugefügt.", "%(num)s Teile hinzugefügt.", count) % {"num": count},
    )
    return redirect_to(f"{item_path(ctx, area, visible.item.id)}#satz")
