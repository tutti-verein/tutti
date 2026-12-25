# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the shop list of a group (#490): ``GET`` and ``PUT /api/v1/g/{slug}/shops``.

The shop of purchase data (inventory items and score sets) is chosen from this one list. Every
member reads it, replacing it needs the right to write in a module that records purchases
(``noten.schreiben`` or ``inventar.schreiben``, ``modules.may_manage_shops``): a member without it
gets 403, a value that is too long or too many values 422. Removing a shop changes no object.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.modules import may_manage_shops
from tutti.value_lists import MAX_LENGTH, MAX_VALUES, SHOP, ValueListError, read_list, set_list

router = APIRouter(prefix="/api/v1/g/{slug}/shops", tags=["groups"])


class ShopsOut(ResponseModel):
    """The shop list of a group."""

    values: list[str] = Field(description="The shops in their order, empty without a list")
    editable: bool = Field(description="Whether the caller may replace the list")


class ShopsIn(RequestModel):
    """The new shop list."""

    values: list[Annotated[str, Shown(max_length=MAX_LENGTH)]] = Field(
        max_length=1000,
        description=(
            f"The shops in their order; each at most {MAX_LENGTH} characters, at most "
            f"{MAX_VALUES} values, repeated values (any case) count once; empty deletes the list"
        ),
    )


def shops_out(db: DbSession, ctx: ApiGroupAccess) -> ShopsOut:
    """Reads the list into the API model.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :return: The list and whether the caller may change it.
    """
    return ShopsOut(values=read_list(db, ctx.group.id, SHOP), editable=may_manage_shops(ctx))


@router.get("", response_model=ShopsOut)
def get_shops(ctx: ApiGroupAccess, db: DbSession) -> ShopsOut:
    """Reads the shop list of the group.

    :param ctx: Group context of the API request; every member may read.
    :param db: Database session of the request.
    :return: The shops in their order.
    """
    return shops_out(db, ctx)


@router.put("", response_model=ShopsOut)
def put_shops(ctx: ApiGroupAccess, db: DbSession, body: ShopsIn) -> ShopsOut:
    """Replaces the shop list; objects keep their shop, also one no longer listed.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param body: The new list.
    :return: The list as stored.
    :raises HTTPException: 403 without the right to maintain the list, 422 for a value that is
        too long or too many values.
    """
    if not may_manage_shops(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    try:
        set_list(db, ctx.group.id, SHOP, "", body.values, field="values")
    except ValueListError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return shops_out(db, ctx)
