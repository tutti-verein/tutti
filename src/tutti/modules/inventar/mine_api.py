# SPDX-License-Identifier: AGPL-3.0-or-later
"""API "Meine Ausrüstung" (#210): the items issued to the member the token belongs to.

A personal router of the module (``ModuleSpec.load_personal_api_routers``): the registry only
checks that the group has the inventory on, the route needs ``inventar.eigene`` and no read
permission. It returns the same fields as the page, never purchase data, notes or location.
"""

import uuid
from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, Field

from tutti.db import DbSession
from tutti.modules.inventar.access import ApiInventoryOwnAccess
from tutti.modules.inventar.mine import MyItem, my_items

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class MyItemDetailOut(BaseModel):
    """One filled extra field of the item's area."""

    label: str = Field(description="German name of the field, e.g. `Größe`")
    value: str


class MyItemOut(BaseModel):
    """An item issued to the member, with the fields a member may see."""

    item_id: uuid.UUID
    number: str = Field(description="Inventory number")
    name: str
    area: str = Field(description="Key of the area, see `AreaOut.key`")
    area_label: str = Field(description="German name of the area")
    category_name: str | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    details: list[MyItemDetailOut] = Field(
        description="Filled extra fields of the area, in the order of the area"
    )
    issued_on: date
    due_on: date | None = Field(description="Planned return, empty when none was agreed")
    overdue: bool = Field(description="The planned return lies before today")
    condition_out: str | None = Field(description="Condition when it was issued, as entered")


def my_item_out(entry: MyItem) -> MyItemOut:
    """Builds the answer for one issued item.

    :param entry: The item with its loan.
    :return: Fields a member may see.
    """
    item = entry.item
    return MyItemOut(
        item_id=item.id,
        number=item.number,
        name=item.name,
        area=item.area,
        area_label=entry.area_label,
        category_name=item.category.name if item.category is not None else None,
        manufacturer=item.manufacturer,
        model=item.model,
        serial_number=item.serial_number,
        details=[MyItemDetailOut(label=label, value=value) for label, value in entry.details],
        issued_on=entry.loan.issued_on,
        due_on=entry.loan.due_on,
        overdue=entry.overdue,
        condition_out=entry.loan.condition_out,
    )


@router.get("/mine")
def get_my_equipment(ctx: ApiInventoryOwnAccess, db: DbSession) -> list[MyItemOut]:
    """Lists the items the group issued to the member and has not taken back.

    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The items, the next return first; empty for an app admin without membership.
    """
    return [my_item_out(entry) for entry in my_items(db, ctx)]
