# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for labels of inventory items (#217): the app sends a selection and gets the PDF.

Same selection as the web page (``modules.inventar.labels``): chosen ids or the area and filters
of an item list, narrowed by a range of inventory numbers. Only own items get a label. Needs
``inventar.schreiben``.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.api.answers import PDF, file_answer
from tutti.api.errors import ApiError, refused_field
from tutti.api.models import RequestModel, Shown
from tutti.db import DbSession
from tutti.i18n import _
from tutti.labels.layouts import DEFAULT_LAYOUT, LAYOUTS, LayoutKey
from tutti.labels.render import MAX_LABELS, render_labels
from tutti.models import ItemCondition
from tutti.modules.inventar.access import ApiInventoryWriteAccess
from tutti.modules.inventar.labels import LabelSelection, item_labels, selected_items
from tutti.modules.inventar.sharing import ItemFilters
from tutti.modules.inventar.sizes import has_sizes
from tutti.modules.inventar.types import TYPES_BY_KEY, has_field
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/inventory/labels", tags=["inventar"])


class ItemLabelInput(RequestModel):
    """Which items get a label, in which format."""

    layout: LayoutKey = Field(DEFAULT_LAYOUT, description="Key from GET /api/v1/labels/layouts")
    start: int = Field(1, ge=1, le=100, description="Position of the first label on the sheet")
    item_ids: list[uuid.UUID] = Field(
        [],
        max_length=MAX_LABELS,
        description="Chosen items; when given, area, filters and range are ignored. Items of "
        "other groups are left out",
    )
    area: Annotated[str, Shown(one_of=lambda: ["", *TYPES_BY_KEY])] | None = Field(
        None, max_length=32, description="Key of the area (instrument, clothing, …), empty for all"
    )
    q: str = Field("", max_length=200, description="Search term of the item list")
    category_id: uuid.UUID | None = None
    condition: ItemCondition | None = None
    location: str = Field("", max_length=200)
    size: str = Field("", max_length=100, description="Only in areas with sizes")
    cut: str = Field("", max_length=100, description="Only in areas with cuts (#493)")
    name: str = Field("", max_length=200, description="Exact name, whatever the case")
    status: Literal["issued", "available", "repair", "retired", "all"] | None = Field(
        None, description="Like the item list; empty gives the items in use"
    )
    number_from: str = Field(
        "", max_length=64, description="First inventory number, inclusive; filters only"
    )
    number_to: str = Field(
        "", max_length=64, description="Last inventory number, inclusive; filters only"
    )


@router.post("", response_class=Response, responses=file_answer(PDF))
def item_label_pdf(
    request: Request, ctx: ApiInventoryWriteAccess, db: DbSession, data: ItemLabelInput
) -> Response:
    """Draws labels for a selection of own items, ordered by inventory number.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param data: Selection, format and start position.
    :return: The PDF.
    :raises HTTPException: 422 for an unknown format or area, a start beyond the sheet, an empty
        selection or more than ``MAX_LABELS`` items, 429 above the limit.
    """
    # A read-only account is turned away by ApiInventoryWriteAccess already, POST is a write
    enforce(request, "labels", str(ctx.user.id))
    layout = LAYOUTS.get(data.layout)
    if layout is None:
        raise refused_field("layout", _("Unbekanntes Etikettenformat."))
    if data.start > layout.per_page:
        raise refused_field(
            "start",
            _("Die Startposition liegt zwischen 1 und {limit}.").format(limit=layout.per_page),
        )
    area = data.area or None
    if area is not None and area not in TYPES_BY_KEY:
        raise refused_field("area", _("Unbekannter Bereich."))
    selection = LabelSelection(
        ids=tuple(data.item_ids),
        area=area,
        filters=ItemFilters(
            query=data.q.strip(),
            category_id=data.category_id,
            condition=data.condition,
            location=data.location.strip(),
            size=data.size.strip() if area and has_sizes(area) else "",
            cut=data.cut.strip() if area and has_field(area, "cut") else "",
            name=data.name.strip(),
            status=data.status or "",
        ),
        number_from=data.number_from.strip(),
        number_to=data.number_to.strip(),
    )
    items = selected_items(db, ctx.group, selection)
    if not items:
        message = _("Keine eigenen Gegenstände in dieser Auswahl.")
        # Without ids all filters together find nothing, that is no single field
        fields = [("item_ids", message)] if data.item_ids else []
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", message, fields=fields)
    if len(items) > MAX_LABELS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _("Höchstens {limit} Etiketten auf einmal.").format(limit=MAX_LABELS),
        )
    labels = item_labels(db, request.app.state.settings, ctx.group, items)
    db.commit()
    return Response(
        render_labels(labels, layout, data.start),
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="inventar-etiketten-{ctx.group.slug}.pdf"'
            )
        },
    )
