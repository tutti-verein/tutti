# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages for printing labels of inventory items (#217): choose, preview, download the PDF.

All three routes read the same query: ``id`` (repeated) for chosen items, otherwise the area and
the filters of an item list, plus a range of inventory numbers, the format and the start position
on a partly used sheet. They need ``inventar.schreiben``, labels are work of those who look after
the inventory. The router comes before the item routes, so ``/inventory/labels`` is not taken for
an area.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import READ_ONLY_MESSAGE
from tutti.db import DbSession
from tutti.i18n import N_, _
from tutti.labels.layouts import DEFAULT_LAYOUT, LAYOUTS
from tutti.labels.render import MAX_LABELS, preview_png, render_labels
from tutti.links.service import may_create_links
from tutti.models import ItemCondition
from tutti.modules.inventar.access import InventoryWriteAccess
from tutti.modules.inventar.labels import LabelSelection, item_labels, selected_items
from tutti.modules.inventar.sharing import STATUSES, ItemFilters
from tutti.modules.inventar.sizes import has_sizes
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, has_field
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory/labels", tags=["inventar"])

TOO_MANY = N_("Höchstens {limit} Etiketten auf einmal, bitte die Auswahl eingrenzen.")
NOTHING = N_("Keine eigenen Gegenstände in dieser Auswahl.")


def too_many() -> str:
    """Names the limit of one sheet run.

    :return: The message in the language of the request.
    """
    return _(TOO_MANY).format(limit=MAX_LABELS)


def check_drawing(request: Request, ctx: InventoryWriteAccess) -> None:
    """Turns away drawing labels in a read-only account and limits how often they are drawn.

    Labels store the missing short links, which a read-only account takes no more; rendering up
    to ``MAX_LABELS`` QR codes is costly, hence the limit.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :raises HTTPException: 403 in a read-only account, 429 above the limit.
    """
    if not may_create_links(ctx.group):
        raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY_MESSAGE)
    enforce(request, "labels", str(ctx.user.id))


def _uuid_or_none(value: str) -> uuid.UUID | None:
    """Reads an id from the query string, ignoring anything else.

    :param value: The value sent.
    :return: The id, ``None`` when it is empty or no id.
    """
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


class LabelQuery:
    """The query string shared by the three routes, read once as a dependency."""

    def __init__(
        self,
        id: Annotated[list[uuid.UUID], Query(max_length=MAX_LABELS)] = [],  # noqa: A002, B006
        area: Annotated[str, Query(max_length=32)] = "",
        q: Annotated[str, Query(max_length=200)] = "",
        category: Annotated[str, Query(max_length=64)] = "",
        condition: Annotated[str, Query(max_length=32)] = "",
        location: Annotated[str, Query(max_length=200)] = "",
        size: Annotated[str, Query(max_length=100)] = "",
        cut: Annotated[str, Query(max_length=100)] = "",
        name: Annotated[str, Query(max_length=200)] = "",
        status_filter: Annotated[str, Query(alias="status", max_length=32)] = "",
        number_from: Annotated[str, Query(max_length=64)] = "",
        number_to: Annotated[str, Query(max_length=64)] = "",
        layout: Annotated[str, Query(max_length=32)] = DEFAULT_LAYOUT,
        start: Annotated[int, Query(ge=1, le=100)] = 1,
    ) -> None:
        """Reads the query.

        :param id: Chosen items; when given, area, filters and range are ignored.
        :param area: Key of the area (``instrument``), empty or unknown for all areas.
        :param q: Search term of the item list.
        :param category: Id of a category, unknown values are ignored.
        :param condition: Condition, unknown values are ignored.
        :param location: Storage location.
        :param size: Size, only in areas with sizes.
        :param cut: Cut, only in areas with cuts (#493).
        :param name: Exact name.
        :param status_filter: Status filter of the list (``status``), unknown values give the items
            in use.
        :param number_from: First inventory number of the range.
        :param number_to: Last inventory number of the range.
        :param layout: Key of the label format, unknown keys give the default.
        :param start: Position of the first label on a partly used sheet.
        """
        area_key = area if area in TYPES_BY_KEY else ""
        self.selection = LabelSelection(
            ids=tuple(id),
            area=area_key or None,
            filters=ItemFilters(
                query=q.strip(),
                category_id=_uuid_or_none(category),
                condition=ItemCondition(condition) if condition in ItemCondition else None,
                location=location.strip(),
                size=size.strip() if area_key and has_sizes(area_key) else "",
                cut=cut.strip() if area_key and has_field(area_key, "cut") else "",
                name=name.strip(),
                status=status_filter if status_filter in STATUSES else "",
            ),
            number_from=number_from.strip(),
            number_to=number_to.strip(),
        )
        self.layout = LAYOUTS.get(layout, LAYOUTS[DEFAULT_LAYOUT])
        # A start beyond the sheet starts at its first position
        self.start = start if start <= self.layout.per_page else 1
        self.values = {
            "id": [str(item_id) for item_id in id],
            "area": area_key,
            "q": q,
            "category": category,
            "condition": condition,
            "location": location,
            "size": size,
            "cut": cut,
            "name": name,
            "status": status_filter,
            "number_from": number_from,
            "number_to": number_to,
            "layout": self.layout.key,
            "start": self.start,
        }


@router.get("", response_class=HTMLResponse)
def label_page(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    query: Annotated[LabelQuery, Depends()],
) -> HTMLResponse:
    """Shows the choice of area, format and start position with a preview of the first sheet.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param query: Selection, format and start position.
    :return: The page.
    """
    items = selected_items(db, ctx.group, query.selection)
    if not may_create_links(ctx.group):
        error: str | None = READ_ONLY_MESSAGE
    elif len(items) > MAX_LABELS:
        error = too_many()
    else:
        error = _(NOTHING) if not items else None
    area = TYPES_BY_KEY.get(query.values["area"])
    return templates.TemplateResponse(
        request,
        "inventory/labels.html",
        {
            "ctx": ctx,
            "items": items[:MAX_LABELS],
            "count": min(len(items), MAX_LABELS),
            "error": error,
            "layouts": LAYOUTS.values(),
            "layout": query.layout,
            "values": query.values,
            "areas": ITEM_TYPES,
            # Back to the list the labels came from, otherwise to the start page
            "back_path": f"/g/{ctx.group.slug}/inventory" + (f"/{area.path}" if area else ""),
            "back_label": area.label if area else _("Inventar"),
        },
    )


@router.get("/preview.png", response_class=Response)
def label_preview(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    query: Annotated[LabelQuery, Depends()],
) -> Response:
    """Draws the first sheet of the labels with the edges of the cells.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param query: Selection, format and start position.
    :return: The PNG; an empty answer (204) when nothing is selected.
    :raises HTTPException: 403 in a read-only account, 429 above the limit.
    """
    check_drawing(request, ctx)
    items = selected_items(db, ctx.group, query.selection)[: query.layout.per_page]
    if not items:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    labels = item_labels(db, request.app.state.settings, ctx.group, items)
    db.commit()
    return Response(
        preview_png(labels, query.layout, query.start),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(".pdf", response_class=Response)
def label_pdf(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    query: Annotated[LabelQuery, Depends()],
) -> Response:
    """Sends the labels as PDF to print.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param query: Selection, format and start position.
    :return: The PDF as download.
    :raises HTTPException: 422 for an empty selection or more than ``MAX_LABELS`` items, 403 in
        a read-only account, 429 above the limit.
    """
    check_drawing(request, ctx)
    items = selected_items(db, ctx.group, query.selection)
    if not items or len(items) > MAX_LABELS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, _(NOTHING) if not items else too_many()
        )
    labels = item_labels(db, request.app.state.settings, ctx.group, items)
    db.commit()
    return Response(
        render_labels(labels, query.layout, query.start),
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="inventar-etiketten-{ctx.group.slug}.pdf"'
            ),
            "Cache-Control": "private, no-store",
        },
    )
