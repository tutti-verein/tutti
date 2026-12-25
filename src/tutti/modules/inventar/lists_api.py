# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the lists of makers, models and locations of the inventory (#490).

``GET /api/v1/g/{slug}/inventory/value-lists`` reads every list the group has, ``PUT
…/value-lists/{kind}`` replaces one (kind ``manufacturer``, ``model`` or ``location``; the shop
list is shared with the score sets and lives at ``/api/v1/g/{slug}/shops``). Makers belong to an
area (``area``), models to an area and a maker that is on the list (``area`` and
``manufacturer``), the location list to the whole group. Reading needs ``inventar.lesen`` like
the rest of the module, replacing ``inventar.schreiben``. A value that is too long or too many
values answer 422, an unknown kind 404. Items keep a value that left its list.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal, refused_field
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.inventar.access import ApiInventoryWriteAccess
from tutti.modules.inventar.types import ITEM_TYPES, TYPES_BY_KEY, AreaKey
from tutti.value_lists import (
    LOCATION,
    MANUFACTURER,
    MAX_LENGTH,
    MAX_VALUES,
    MODEL,
    ValueListError,
    find_value,
    model_scope,
    read_list,
    read_scopes,
    set_list,
    set_manufacturers,
)

router = APIRouter(prefix="/api/v1/g/{slug}/inventory/value-lists", tags=["inventar"])

# The kinds this router maintains; the shop list has an endpoint of its own in the core
KINDS = (MANUFACTURER, MODEL, LOCATION)


class ValueListOut(ResponseModel):
    """One list of makers, models or locations."""

    kind: Literal["manufacturer", "model", "location"] = Field(
        description="`manufacturer`, `model` or `location`"
    )
    area: str | None = Field(
        description="Key of the area for makers and models, empty for locations"
    )
    manufacturer: str | None = Field(description="The maker of a list of models, else empty")
    values: list[str] = Field(description="The values in their order")


class ValueListIn(RequestModel):
    """The new values of one list."""

    area: AreaKey | None = Field(
        None, description="Key of the area; required for `manufacturer` and `model`"
    )
    manufacturer: str | None = Field(
        None,
        max_length=400,
        description="Maker of the models; required for `model`, must be on the list of makers",
    )
    values: list[Annotated[str, Shown(max_length=MAX_LENGTH)]] = Field(
        max_length=1000,
        description=(
            f"The values in their order; each at most {MAX_LENGTH} characters, at most "
            f"{MAX_VALUES} values, repeated values (any case) count once; empty deletes the list"
        ),
    )


def all_lists(db: DbSession, ctx: ApiGroupAccess) -> list[ValueListOut]:
    """Reads every list of makers, models and locations of the group.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :return: Makers and models per area in the order of the areas, then the locations.
    """
    found: list[ValueListOut] = []
    makers = read_scopes(db, ctx.group.id, MANUFACTURER)
    models = read_scopes(db, ctx.group.id, MODEL)
    for item_type in ITEM_TYPES:
        listed = makers.get(item_type.key, [])
        if listed:
            found.append(
                ValueListOut(
                    kind=MANUFACTURER, area=item_type.key, manufacturer=None, values=listed
                )
            )
        for maker in listed:
            values = models.get(model_scope(item_type.key, maker), [])
            if values:
                found.append(
                    ValueListOut(kind=MODEL, area=item_type.key, manufacturer=maker, values=values)
                )
    places = read_list(db, ctx.group.id, LOCATION)
    if places:
        found.append(ValueListOut(kind=LOCATION, area=None, manufacturer=None, values=places))
    return found


@router.get("", response_model=list[ValueListOut])
def get_value_lists(ctx: ApiGroupAccess, db: DbSession) -> list[ValueListOut]:
    """Reads the lists of makers, models and locations of the group.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :return: One entry per list that has values.
    """
    return all_lists(db, ctx)


@router.put("/{kind}", response_model=ValueListOut)
def put_value_list(
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    kind: Annotated[str, Path(max_length=16)],
    body: ValueListIn,
) -> ValueListOut:
    """Replaces one list; items keep their values, also those no longer listed.

    Replacing the makers of an area drops the model lists of makers that left it.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param kind: `manufacturer`, `model` or `location`.
    :param body: Area and maker where the kind needs them, and the new values.
    :return: The list as stored.
    :raises HTTPException: 404 for an unknown kind, 422 for an unknown area, a missing or
        unlisted maker, an area or maker where the kind has none, a value that is too long or too
        many values.
    """
    if kind not in KINDS:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    area = body.area
    if kind == LOCATION:
        if area is not None or body.manufacturer is not None:
            raise refused_field(
                "area" if area is not None else "manufacturer",
                _("Die Standorte gelten für die ganze Gruppe."),
            )
    elif area is None or area not in TYPES_BY_KEY:
        raise refused_field("area", _("Diesen Bereich gibt es nicht."))
    elif kind == MANUFACTURER and body.manufacturer is not None:
        raise refused_field("manufacturer", _("Die Hersteller gelten für den ganzen Bereich."))
    try:
        if kind == LOCATION:
            values = set_list(db, ctx.group.id, LOCATION, "", body.values, field="values")
            out = ValueListOut(kind=kind, area=None, manufacturer=None, values=values)
        elif kind == MANUFACTURER:
            assert area is not None
            values = set_manufacturers(db, ctx.group.id, area, body.values, field="values")
            out = ValueListOut(kind=kind, area=area, manufacturer=None, values=values)
        else:
            assert area is not None
            makers = read_list(db, ctx.group.id, MANUFACTURER, area)
            maker = find_value(makers, body.manufacturer or "")
            if maker is None:
                raise ValueListError(_("Der Hersteller steht nicht in der Liste."), "manufacturer")
            values = set_list(
                db, ctx.group.id, MODEL, model_scope(area, maker), body.values, field="values"
            )
            out = ValueListOut(kind=kind, area=area, manufacturer=maker, values=values)
    except ValueListError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return out
