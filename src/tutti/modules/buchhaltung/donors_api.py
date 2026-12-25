# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the donors below ``/api/v1/g/{slug}/accounting/donors`` (#700).

The API of ``donor_routes.py``. Reading needs ``buchhaltung.lesen``, changes ``buchhaltung.buchen``.
Linking a person of the member register also needs the right to read it.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.api.versions import SeenNumber
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.modules.buchhaltung import donors
from tutti.modules.buchhaltung.access import ApiAccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.donors import TEXT_LIMITS, DonorRow, DonorValues
from tutti.modules.buchhaltung.errors import UnknownObjectError

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


class DonorOut(ResponseModel):
    """Somebody who gave something to the club."""

    id: uuid.UUID
    name: str
    street: OptionalText
    postal_code: OptionalText
    city: OptionalText
    country: OptionalText = Field(description="`null` for Germany")
    email: OptionalText
    person_id: uuid.UUID | None = Field(
        description="Person of the member register; name and address come from there then"
    )
    address_complete: bool = Field(description="`false`: no receipt can be issued yet")
    donations: int
    total: Decimal = Field(description="Sum of all donations")
    last_on: date | None = Field(description="Day of the last donation")
    version: int = Field(description="Changes with every change, see `version` of the PATCH")


class DonorsOut(PageOut[DonorOut]):
    """One page of the donors by name."""


class DonorIn(RequestModel):
    """A new donor: ``name`` or ``person_id`` is needed."""

    name: str = Field("", max_length=TEXT_LIMITS["name"], description="Person or company")
    street: str = Field("", max_length=TEXT_LIMITS["street"])
    postal_code: str = Field("", max_length=TEXT_LIMITS["postal_code"])
    city: str = Field("", max_length=TEXT_LIMITS["city"])
    country: str = Field("", max_length=TEXT_LIMITS["country"], description="Only outside Germany")
    email: str = Field("", max_length=TEXT_LIMITS["email"])
    person_id: uuid.UUID | None = Field(
        None, description="Person of the register instead of name and address"
    )


class DonorPatch(RequestModel):
    """Changes of a donor; fields left out stay."""

    name: Omittable[str] = Field(
        None,
        max_length=TEXT_LIMITS["name"],
        description="Name and address are ignored while a person is linked",
    )
    street: BlankText = Field(None, max_length=TEXT_LIMITS["street"])
    postal_code: BlankText = Field(None, max_length=TEXT_LIMITS["postal_code"])
    city: BlankText = Field(None, max_length=TEXT_LIMITS["city"])
    country: BlankText = Field(None, max_length=TEXT_LIMITS["country"])
    email: BlankText = Field(None, max_length=TEXT_LIMITS["email"])
    person_id: uuid.UUID | None = Field(
        None, description="`null` removes the link, name and address then stay as they are"
    )
    version: Omittable[SeenNumber] = Field(
        None, description="`version` the client saw; another one by now is a 409"
    )


class DonorPersonOut(ResponseModel):
    """A person of the register who is no donor yet."""

    id: uuid.UUID
    first_name: OptionalText
    last_name: OptionalText


class DonorPeopleOut(ResponseModel):
    """People by last name; empty without the right to read the register."""

    people: list[DonorPersonOut]


def load_donor(db: DbSession, ctx: GroupContext, donor_id: uuid.UUID) -> DonorRow:
    """Loads a donor of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param donor_id: Id from the path.
    :return: The donor.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return donors.find_donor(db, account_scope(ctx), donor_id)
    except UnknownObjectError as error:
        raise not_found() from error


def donor_out(row: DonorRow) -> DonorOut:
    """Builds the answer for a donor.

    :param row: The donor.
    :return: The answer.
    """
    donor = row.donor
    return DonorOut(
        **{name: getattr(donor, name) for name in ("id", "person_id", *TEXT_LIMITS)},
        address_complete=not donors.missing_address(donor),
        donations=row.donations,
        total=row.total,
        last_on=row.last_on,
        version=donor.change_seq,
    )


@router.get("/donors")
def list_donors(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    q: Annotated[str, Query(max_length=100, description="Name, city or email address")] = "",
) -> DonorsOut:
    """Lists the donors of the club.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param q: Search text.
    :return: The page.
    """
    found = donors.list_donors(
        db, account_scope(ctx), text=q, page=paging.page, page_size=paging.per_page
    )
    return DonorsOut(
        **paging.of(found.rows, found.total, donor_out),
    )


@router.get("/donors/people")
def list_donor_people(ctx: ApiAccountingWriteAccess, db: DbSession) -> DonorPeopleOut:
    """Lists who can be linked from the member register.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :return: The people.
    """
    return DonorPeopleOut(
        people=[
            DonorPersonOut(id=each.id, first_name=each.first_name, last_name=each.last_name)
            for each in donors.register_people(db, account_scope(ctx), ctx.user)
        ]
    )


@router.post("/donors", status_code=status.HTTP_201_CREATED)
def add_donor(ctx: ApiAccountingWriteAccess, db: DbSession, body: DonorIn) -> DonorOut:
    """Enters a donor.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The donor.
    :return: The donor.
    """
    with api_change(db):
        donor = donors.create_donor(
            db, account_scope(ctx), DonorValues(**body.model_dump()), ctx.user
        )
    return donor_out(load_donor(db, ctx, donor.id))


@router.get("/donors/{accounting_donor_id}")
def get_donor(ctx: ApiGroupAccess, db: DbSession, accounting_donor_id: uuid.UUID) -> DonorOut:
    """Reads a donor.

    :param ctx: Group context.
    :param db: Database session.
    :param accounting_donor_id: The donor.
    :return: The donor.
    """
    return donor_out(load_donor(db, ctx, accounting_donor_id))


@router.patch("/donors/{accounting_donor_id}")
def patch_donor(
    ctx: ApiAccountingWriteAccess, db: DbSession, accounting_donor_id: uuid.UUID, body: DonorPatch
) -> DonorOut:
    """Changes a donor; receipts issued before keep the former name and address.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_donor_id: The donor.
    :param body: The changes.
    :return: The donor.
    """
    donor = load_donor(db, ctx, accounting_donor_id).donor
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    values = {name: getattr(donor, name) for name in ("person_id", *TEXT_LIMITS)}
    with api_change(db):
        donors.update_donor(
            db,
            account_scope(ctx),
            donor.id,
            DonorValues(**{**values, **changes}),
            ctx.user,
            body.version if body.version is not None else donor.change_seq,
        )
    return donor_out(load_donor(db, ctx, donor.id))


@router.delete("/donors/{accounting_donor_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_donor(
    ctx: ApiAccountingWriteAccess, db: DbSession, accounting_donor_id: uuid.UUID
) -> Response:
    """Deletes a donor without donations and receipts.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param accounting_donor_id: The donor.
    :return: Empty answer.
    """
    donor = load_donor(db, ctx, accounting_donor_id).donor
    with api_change(db):
        donors.delete_donor(db, account_scope(ctx), donor.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
