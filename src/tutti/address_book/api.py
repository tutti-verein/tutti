# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the address book of a group (#1435): ``/api/v1/g/{slug}/addresses``.

``GET`` with ``q`` and paging, ``POST``, ``PATCH`` and ``DELETE /{address_id}``. The address book is
shared by the modules that write to others, who may use it is in ``access.py``: 404 in a group
without such a module, 403 without the right, 404 for an entry of another group, 422 with a German
message for a value that breaks a rule.
"""

import uuid
from dataclasses import replace
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field

from tutti.address_book.access import ApiAddressReadAccess, ApiAddressWriteAccess
from tutti.address_book.service import (
    MAX_ADDRESS,
    MAX_EMAIL,
    MAX_NAME,
    MAX_NOTE,
    AddressError,
    AddressValues,
    address_in_group,
    address_values,
    create_address,
    delete_address,
    list_addresses,
    lock_address,
    update_address,
)
from tutti.api.errors import refusal
from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.models import Address

router = APIRouter(prefix="/api/v1/g/{slug}/addresses", tags=["groups"])

_SALUTATION = "Whole line, e.g. `Liebe Erika,`"
_NOTE = "For those who use the address book, never printed"


class AddressOut(ResponseModel):
    """An entry of the address book."""

    id: uuid.UUID
    name: str = Field(description="Name of the club or company, first line of the address")
    contact_person: str | None
    address: str | None = Field(description="Street, postcode and town as lines")
    email: str | None
    salutation: str | None = Field(description=_SALUTATION)
    note: str | None = Field(description=_NOTE)
    created_at: datetime
    updated_at: datetime


class AddressPage(PageOut[AddressOut]):
    """One page of the address book."""


class AddressInput(RequestModel):
    """A new entry of the address book."""

    name: str = Field(min_length=1, max_length=MAX_NAME, description="Name of the club or company")
    contact_person: str | None = Field(None, max_length=MAX_NAME)
    address: str | None = Field(
        None, max_length=MAX_ADDRESS, description="Street, postcode and town as lines, at most six"
    )
    email: str | None = Field(None, max_length=MAX_EMAIL)
    salutation: str | None = Field(None, max_length=MAX_NAME, description=_SALUTATION)
    note: str | None = Field(None, max_length=MAX_NOTE, description=_NOTE)


class AddressPatch(RequestModel):
    """Changes to an entry; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    contact_person: str | None = Field(None, max_length=MAX_NAME)
    address: str | None = Field(None, max_length=MAX_ADDRESS)
    email: str | None = Field(None, max_length=MAX_EMAIL)
    salutation: str | None = Field(None, max_length=MAX_NAME, description=_SALUTATION)
    note: str | None = Field(None, max_length=MAX_NOTE, description=_NOTE)


def address_out(address: Address) -> AddressOut:
    """Converts an entry.

    :param address: The entry.
    :return: The API model.
    """
    return AddressOut.model_validate(address, from_attributes=True)


def get_address(address_id: uuid.UUID, ctx: ApiAddressWriteAccess, db: DbSession) -> Address:
    """Loads the entry of the path from the group.

    :param address_id: Id from the path.
    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :return: The entry.
    :raises HTTPException: 404 for an entry of another group.
    """
    try:
        return address_in_group(db, ctx.group, address_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


AddressByPath = Annotated[Address, Depends(get_address)]


@router.get("")
def list_addresses_api(
    ctx: ApiAddressReadAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[
        str, Query(max_length=MAX_NAME, description="Text in name, person, address or email")
    ] = "",
) -> AddressPage:
    """Lists the address book by name.

    :param ctx: Group context of a user who may read.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param q: Text to look for.
    :return: The page.
    """
    return AddressPage(**paging.cut(list_addresses(db, ctx.group, q), address_out))


@router.post("", status_code=status.HTTP_201_CREATED)
def create_address_api(body: AddressInput, ctx: ApiAddressWriteAccess, db: DbSession) -> AddressOut:
    """Adds an entry to the address book.

    :param body: The entry.
    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :return: The new entry.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    try:
        address = create_address(db, ctx.group, AddressValues(**body.model_dump()))
    except AddressError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from None
    db.commit()
    return address_out(address)


@router.patch("/{address_id}")
def update_address_api(
    body: AddressPatch, ctx: ApiAddressWriteAccess, db: DbSession, address: AddressByPath
) -> AddressOut:
    """Changes an entry; drafts of letters that go to it follow, sent ones stay as they were.

    :param body: Fields to change.
    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :param address: Entry from the path.
    :return: The changed entry.
    :raises HTTPException: 422 for a value that breaks a rule.
    """
    lock_address(db, address)
    values = replace(address_values(address), **body.model_dump(exclude_unset=True))
    try:
        update_address(db, address, values)
    except AddressError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from None
    db.commit()
    return address_out(address)


@router.delete("/{address_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_address_api(
    ctx: ApiAddressWriteAccess, db: DbSession, address: AddressByPath
) -> Response:
    """Deletes an entry; letters keep the address they were given.

    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :param address: Entry from the path.
    :return: Empty answer.
    """
    delete_address(db, address)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
