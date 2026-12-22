# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the own master sheet below ``/api/v1/g/{slug}/register/me`` (#715).

A personal router of the module (``ModuleSpec.load_personal_api_routers``): the registry only checks
that the group has the module on, every route needs ``mitglieder.selbst`` and no read permission.
``GET`` returns the own record without the memo, ``PATCH`` changes the address and the consents;
the contacts have routes of their own (add, change, delete), so has the photo (``/photo``: read,
upload, delete, #716; the keeper gets the notice "Foto"). Name, birth data, periods, status,
functions, memo and bank data cannot be changed here: the body refuses unknown fields with 422.
The record is the one linked to the login of the token; without one every route answers 404, and
so does a contact of somebody else. A guardian reaches the minor children without a login of
their own below ``/me/people/{person_id}`` with the same routes (``GET /me/people`` lists them);
anybody not maintained answers 404. Each change leaves a notice for the keeper
(``changes_api.py``).
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.models import ContactKind, ContactScope, RegisterContact, RegisterPerson, Sharing
from tutti.modules.mitglieder import own as service
from tutti.modules.mitglieder import photos
from tutti.modules.mitglieder.access import ApiRegisterOwnAccess, account_scope
from tutti.modules.mitglieder.consent_models import ConsentChanges, ConsentOut, consents_out
from tutti.modules.mitglieder.fields_api import FieldValueOut, value_out
from tutti.modules.mitglieder.mounting import mount
from tutti.modules.mitglieder.people import RegisterPersonError, display_name, person_sheet
from tutti.modules.mitglieder.people_api import (
    ActiveYearsOut,
    ContactIn,
    PeriodOut,
    PersonInstrumentOut,
    ValueRefOut,
    ref_out,
    refuse,
)
from tutti.modules.mitglieder.photos_api import PhotoOut, photo_out, store_upload
from tutti.modules.mitglieder.register import is_minor

# The routes live on ``inner`` and are mounted twice: for the own record at ``/me`` and, for a child
# the member maintains (#716), below ``/me/people/{person_id}`` (``declare_person_id`` documents the
# path parameter, ``own_person`` reads it).
inner = APIRouter()
router = APIRouter(tags=["register"])
BASE = "/api/v1/g/{slug}/register/me"


class MaintainedOut(BaseModel):
    """A record the caller keeps up to date: their own or a minor child's (#716)."""

    id: uuid.UUID = Field(description="Id of the person, also in `…/register/me/people/{id}`")
    member_number: str
    name: str
    own: bool = Field(description="`true` for the caller's own entry")
    minor: bool = Field(description="Under 18 today")


class OwnContactOut(ContactIn):
    """A contact of the own record; the id addresses it in the routes below."""

    id: uuid.UUID
    position: int = Field(description="Place in the list, the first is 0")


class OwnContactPatch(BaseModel):
    """Changes of a contact; fields left out stay."""

    model_config = ConfigDict(extra="forbid")

    kind: ContactKind | None = None
    scope: ContactScope | None = None
    value: str | None = Field(None, max_length=255)
    remark: str | None = Field(None, max_length=255)
    sharing: Sharing | None = None


class OwnPatch(BaseModel):
    """What a member may change on their own sheet: the address and the consents.

    Any other field, such as a name, the birth date, the memo or the status, is refused with 422.
    A text of `null` empties the field.
    """

    model_config = ConfigDict(extra="forbid")

    street: str | None = Field(None, max_length=200)
    postal_code: str | None = Field(None, max_length=32)
    city: str | None = Field(None, max_length=120)
    district: str | None = Field(None, max_length=120)
    country: str | None = Field(None, max_length=120)
    consents: ConsentChanges | None = Field(
        None, description="Consents to give or withdraw; those left out stay"
    )


class OwnRegisterOut(BaseModel):
    """The own master sheet: everything of the record except the memo."""

    id: uuid.UUID
    member_number: str
    salutation: str
    first_name: str
    last_name: str
    birth_name: str
    birth_date: date | None
    birth_place: str
    marital_status: str
    wedding_date: date | None
    occupation: str
    street: str
    postal_code: str
    city: str
    district: str
    country: str
    remark: str
    gema_free: bool
    age: int | None = Field(description="Full years today")
    main_status: ValueRefOut | None
    active_years: ActiveYearsOut
    contacts: list[OwnContactOut]
    consents: list[ConsentOut] = Field(description="All four consents, also those never set")
    photo: PhotoOut | None = Field(
        description="Your photo (the one of the card index, else your profile picture), `null` "
        "without one; the picture is `GET …/register/me/photo` (#716)"
    )
    fields: list[FieldValueOut] = Field(
        description="The custom fields with the visibility `lesen` and your values, read only: "
        "fields with the visibility `bearbeiten` are not listed (#716)"
    )
    statuses: list[PeriodOut] = Field(description="All statuses, newest start first")
    areas: list[PeriodOut] = Field(description="All areas, newest start first")
    functions: list[PeriodOut] = Field(description="All functions, newest start first")
    instruments: list[PersonInstrumentOut]
    bank: list[str] = Field(
        description="Bank data of the member, masked like `DE…7158`; empty until the bank data "
        "exist (#719)"
    )
    created_at: datetime
    updated_at: datetime


def declare_person_id(person_id: uuid.UUID) -> None:
    """Declares the path parameter of the routes below ``/me/people/{person_id}`` for the schema.

    :param person_id: Id of the maintained person; ``own_person`` reads and checks it.
    """


def own_person(request: Request, ctx: ApiRegisterOwnAccess, db: DbSession) -> RegisterPerson:
    """Finds the record the request works on; a dependency, so it runs before the body is read.

    On the routes of the own record that is the one linked to the login, below
    ``/me/people/{person_id}`` a child the user maintains (``access.maintainable_people``).
    Without a linked record, or for anybody not maintained, a request answers 404 even with a body
    that would be refused (422), like the other routes of the own membership (#425).

    :param request: Current request; its path names the child on the routes below ``/people``.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :return: The record.
    :raises HTTPException: 404 without a linked record or for a person the user does not maintain.
    """
    raw = request.path_params.get("person_id")
    try:
        person_id = None if raw is None else uuid.UUID(str(raw))
        return service.maintained_person(db, ctx, person_id)
    except ValueError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    except RegisterPersonError as error:
        raise refuse(error) from error


OwnPerson = Annotated[RegisterPerson, Depends(own_person)]


def contact_out(contact: RegisterContact) -> OwnContactOut:
    """Builds the answer for a contact.

    :param contact: The contact.
    :return: The API model.
    """
    return OwnContactOut(
        id=contact.id,
        kind=contact.kind,
        scope=contact.scope,
        value=contact.value,
        remark=contact.remark,
        sharing=contact.sharing,
        position=contact.position,
    )


def own_out(db: Session, ctx: GroupContext, person: RegisterPerson) -> OwnRegisterOut:
    """Builds the answer for the own sheet.

    :param db: Database session.
    :param ctx: Group context.
    :param person: The own record.
    :return: The API model; no memo.
    """
    sheet = person_sheet(db, account_scope(ctx), person.id, today())
    own = service.own_sheet(db, person)
    return OwnRegisterOut(
        id=person.id,
        member_number=person.member_number,
        salutation=person.salutation,
        first_name=person.first_name,
        last_name=person.last_name,
        birth_name=person.birth_name,
        birth_date=person.birth_date,
        birth_place=person.birth_place,
        marital_status=person.marital_status,
        wedding_date=person.wedding_date,
        occupation=person.occupation,
        street=person.street,
        postal_code=person.postal_code,
        city=person.city,
        district=person.district,
        country=person.country,
        remark=person.remark,
        gema_free=person.gema_free,
        age=sheet.age,
        main_status=ref_out(sheet.main_status),
        active_years=ActiveYearsOut(
            since=sheet.active_years.since,
            total_days=sheet.active_years.total_days,
            total_years=sheet.active_years.total_years,
        ),
        contacts=[contact_out(c) for c in own.contacts],
        consents=consents_out(own.consents),
        photo=photo_out(own.photo),
        fields=[value_out(row) for row in own.fields],
        statuses=[PeriodOut(**vars(row)) for row in sheet.statuses],
        areas=[PeriodOut(**vars(row)) for row in sheet.areas],
        functions=[PeriodOut(**vars(row)) for row in sheet.functions],
        instruments=[PersonInstrumentOut(**vars(row)) for row in sheet.instruments],
        bank=own.bank_rows,
        created_at=person.created_at,
        updated_at=person.updated_at,
    )


@router.get(f"{BASE}/people", response_model=list[MaintainedOut])
def get_people(ctx: ApiRegisterOwnAccess, db: DbSession) -> list[MaintainedOut]:
    """Lists the people the caller maintains: their own entry and the minor children of whom they
    are guardian.

    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :return: The own entry first, then the children by name; empty without a linked record. The
        sheet of a child is `GET …/register/me/people/{person_id}`.
    :raises HTTPException: 404 when the login is linked to no record of the club.
    """
    maintained = service.maintained_people(db, ctx)
    if not maintained:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    today_ = today()
    return [
        MaintainedOut(
            id=person.id,
            member_number=person.member_number,
            name=display_name(person),
            own=person.user_id == ctx.user.id,
            minor=is_minor(person, today_),
        )
        for person in maintained
    ]


@inner.get("", response_model=OwnRegisterOut)
def get_me(ctx: ApiRegisterOwnAccess, db: DbSession, person: OwnPerson) -> OwnRegisterOut:
    """Reads the own master sheet.

    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :return: The own record without the memo.
    :raises HTTPException: 404 when the login is linked to no record of the club.
    """
    return own_out(db, ctx, person)


@inner.patch("", response_model=OwnRegisterOut)
def patch_me(
    ctx: ApiRegisterOwnAccess, db: DbSession, person: OwnPerson, body: OwnPatch
) -> OwnRegisterOut:
    """Changes the own address and consents; the keeper gets a notice.

    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param person: The own record (404 without one, before the body is read).
    :param body: The fields to change; any other field is refused with 422.
    :return: The own sheet after the change.
    :raises HTTPException: 404 without a linked record, 422 for a field a member may not change
        or a text that is too long.
    """
    sent = body.model_dump(exclude_unset=True, exclude={"consents"})
    try:
        service.update_address(db, ctx, person, sent)
        if body.consents is not None:
            service.update_consents(db, ctx, person, body.consents.as_changes())
    except RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return own_out(db, ctx, person)


@inner.post("/contacts", response_model=OwnContactOut, status_code=status.HTTP_201_CREATED)
def post_contact(
    ctx: ApiRegisterOwnAccess, db: DbSession, person: OwnPerson, body: ContactIn
) -> OwnContactOut:
    """Adds a contact to the own record.

    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param person: The own record (404 without one, before the body is read).
    :param body: The contact.
    :return: The new contact with its id.
    :raises HTTPException: 404 without a linked record, 422 for bad input.
    """
    try:
        contact = service.add_contact(db, ctx, person, body.model_dump())
    except RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return contact_out(contact)


def own_contact(db: Session, person: RegisterPerson, own_contact_id: uuid.UUID) -> RegisterContact:
    """Loads a contact of the own record.

    :param db: Database session.
    :param person: The own record.
    :param own_contact_id: Id from the path.
    :return: The contact.
    :raises HTTPException: 404 for an unknown contact or one of another person.
    """
    try:
        return service.own_contact(db, person, own_contact_id)
    except RegisterPersonError as error:
        raise refuse(error) from error


@inner.patch("/contacts/{own_contact_id}", response_model=OwnContactOut)
def patch_contact(
    ctx: ApiRegisterOwnAccess,
    db: DbSession,
    person: OwnPerson,
    own_contact_id: uuid.UUID,
    body: OwnContactPatch,
) -> OwnContactOut:
    """Changes a contact of the own record, among others its sharing level.

    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param own_contact_id: Id of the contact.
    :param body: The fields to change.
    :return: The contact.
    :raises HTTPException: 404 for another person's contact, 422 for bad input.
    """
    contact = own_contact(db, person, own_contact_id)
    try:
        service.update_contact(
            db,
            ctx,
            person,
            contact,
            {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None},
        )
    except RegisterPersonError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return contact_out(contact)


@inner.delete("/contacts/{own_contact_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_contact(
    ctx: ApiRegisterOwnAccess, db: DbSession, person: OwnPerson, own_contact_id: uuid.UUID
) -> Response:
    """Deletes a contact of the own record.

    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param own_contact_id: Id of the contact.
    :return: Empty answer.
    :raises HTTPException: 404 for another person's contact or an unknown one.
    """
    service.delete_contact(db, ctx, person, own_contact(db, person, own_contact_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@inner.get("/photo", response_class=Response, responses={200: {"content": {"image/*": {}}}})
def get_photo(
    request: Request, ctx: ApiRegisterOwnAccess, db: DbSession, person: OwnPerson
) -> Response:
    """Sends the own picture: the photo of the card index, else the profile picture.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param person: The own record (404 without one).
    :return: The picture (PNG, JPEG or WebP), or 304 when the caller has it already.
    :raises HTTPException: 404 without a linked record or a picture.
    """
    view = photos.photo_view(db, person, sees_all=True)
    if view is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        return photos.photo_response(request, db, person, view)
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


@inner.post("/photo", response_model=PhotoOut, status_code=status.HTTP_201_CREATED)
def post_photo(
    request: Request,
    ctx: ApiRegisterOwnAccess,
    db: DbSession,
    person: OwnPerson,
    file: Annotated[UploadFile, File()],
) -> PhotoOut:
    """Uploads the own photo (multipart, field `file`); the keeper gets the notice "Foto".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param person: The own record (404 without one).
    :param file: The picture, PNG, JPEG or WebP up to 1 MB; it is shrunk to 256 pixels.
    :return: The photo.
    :raises HTTPException: 404 without a linked record, 422 for a file that is no usable picture,
        409 (code ``quota_exceeded``) when the storage is full.
    """
    store_upload(request, db, ctx, person, file, by_member=True)
    shown = photo_out(photos.photo_view(db, person, sees_all=True))
    assert shown is not None
    return shown


@inner.delete("/photo", status_code=status.HTTP_204_NO_CONTENT)
def delete_photo(
    request: Request, ctx: ApiRegisterOwnAccess, db: DbSession, person: OwnPerson
) -> Response:
    """Removes the own photo of the card index; the keeper gets the notice "Foto".

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param db: Database session.
    :param person: The own record (404 without one).
    :return: Empty answer.
    :raises HTTPException: 404 without a linked record or without a photo of the card index.
    """
    if not service.remove_photo(db, request.app.state.settings, ctx, person):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


mount(router, inner, BASE)
mount(router, inner, f"{BASE}/people/{{person_id}}", [Depends(declare_person_id)])
