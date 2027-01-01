# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page "Adressbuch" of a group (#1435): ``/g/{slug}/addresses``.

Shared by the modules that write to others. Whoever may read sees the list, changing needs the
right to write (``access.py``). One dialog serves all entries (``static/js/dialog-fill.js``); a
refused entry leads back with a red toast and ``static/js/modal-retry.js`` opens the dialog again.
An entry of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupContext
from tutti.address_book.access import AddressReadAccess, AddressWriteAccess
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
    update_address,
)
from tutti.db import DbSession
from tutti.flash import flash, flash_refusal
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import Address
from tutti.modules import ADDRESSES_PATH, may_write_addresses
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/addresses", tags=["groups"])


class AddressForm(BaseModel):
    """Fields of an entry of the address book."""

    name: str = ""
    contact_person: str = ""
    address: str = ""
    email: str = ""
    salutation: str = ""
    note: str = ""


def addresses_page(ctx: GroupContext) -> str:
    """Builds the path of the address book.

    :param ctx: Group context.
    :return: ``/g/<slug>/addresses``.
    """
    return f"/g/{ctx.group.slug}{ADDRESSES_PATH}"


def get_address(address_id: uuid.UUID, ctx: AddressWriteAccess, db: DbSession) -> Address:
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
        raise not_found() from None


AddressByPath = Annotated[Address, Depends(get_address)]


def refused(request: Request, ctx: GroupContext, error: AddressError) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context.
    :param error: What the service refused.
    :return: Redirect with 303.
    """
    flash_refusal(request, error, error.field)
    return redirect_to(addresses_page(ctx))


@router.get("", response_class=HTMLResponse)
def list_addresses_page(
    request: Request,
    ctx: AddressReadAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=MAX_NAME)] = "",
) -> HTMLResponse:
    """Shows the address book.

    :param request: Current request.
    :param ctx: Group context of a user who may read.
    :param db: Database session of the request.
    :param q: Text in name, person, address or email.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "address_book/index.html",
        {
            "ctx": ctx,
            "rows": [
                (each, {name: value or "" for name, value in vars(address_values(each)).items()})
                for each in list_addresses(db, ctx.group, q)
            ],
            "q": q,
            "can_write": may_write_addresses(ctx),
            "page_url": addresses_page(ctx),
            "max_name": MAX_NAME,
            "max_address": MAX_ADDRESS,
            "max_email": MAX_EMAIL,
            "max_note": MAX_NOTE,
        },
    )


@router.post("", response_model=None)
def create_address_route(
    request: Request,
    ctx: AddressWriteAccess,
    db: DbSession,
    form: Annotated[AddressForm, Form()],
) -> RedirectResponse:
    """Adds an entry.

    :param request: Current request.
    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the address book, with a toast.
    """
    try:
        create_address(db, ctx.group, AddressValues(**form.model_dump()))
    except AddressError as error:
        db.rollback()
        return refused(request, ctx, error)
    db.commit()
    flash(request, _("Eintrag angelegt."))
    return redirect_to(addresses_page(ctx))


@router.post("/{address_id}", response_model=None)
def update_address_route(
    request: Request,
    ctx: AddressWriteAccess,
    db: DbSession,
    address: AddressByPath,
    form: Annotated[AddressForm, Form()],
) -> RedirectResponse:
    """Changes an entry; drafts that go to it follow, sent letters stay as they were.

    :param request: Current request.
    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :param address: Entry from the path.
    :param form: The sent form.
    :return: Redirect to the address book, with a toast.
    """
    try:
        update_address(db, address, AddressValues(**form.model_dump()))
    except AddressError as error:
        db.rollback()
        return refused(request, ctx, error)
    db.commit()
    flash(request, _("Eintrag gespeichert."))
    return redirect_to(addresses_page(ctx))


@router.post("/{address_id}/delete", response_model=None)
def delete_address_route(
    request: Request, ctx: AddressWriteAccess, db: DbSession, address: AddressByPath
) -> RedirectResponse:
    """Deletes an entry; letters keep the address they were given.

    :param request: Current request.
    :param ctx: Group context of a user who may write.
    :param db: Database session of the request.
    :param address: Entry from the path.
    :return: Redirect to the address book, with a toast.
    """
    delete_address(db, address)
    db.commit()
    flash(request, _("Eintrag gelöscht."))
    return redirect_to(addresses_page(ctx))
