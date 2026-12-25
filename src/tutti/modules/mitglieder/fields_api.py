# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the custom fields below ``/api/v1/g/{slug}/register/fields`` (#716).

The fields belong to the club, not to a group (like the value lists). Reading the list needs the
read permission of the module (checked by the registry), but a field with the visibility
``bearbeiten`` is only listed for holders of ``mitglieder.bearbeiten`` or ``mitglieder.einrichten``:
for everybody else it does not exist, also by its id. Creating, changing, ordering and deleting
need ``mitglieder.einrichten``. ``PUT /register/people/{id}/fields`` sets the values of one person
(``mitglieder.bearbeiten``). A name already used answers 409, a bad value 422, a field of another
club 404.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.input_limits import MAX_COUNTER
from tutti.models import FieldKind, FieldVisibility, RegisterField
from tutti.modules.mitglieder import fields as service
from tutti.modules.mitglieder.access import (
    WRITE,
    ApiRegisterSetupAccess,
    ApiRegisterWriteAccess,
    account_scope,
)
from tutti.modules.mitglieder.people import RegisterPersonError, find_person

router = APIRouter(prefix="/api/v1/g/{slug}/register/fields", tags=["register"])
values_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/fields", tags=["register"]
)

# What a client may send as the value of a field; ``null`` or blank text removes the value
RawValue = (
    Annotated[str, Shown(max_length=service.MAX_VALUE)]
    | Annotated[int, Shown(minimum=-MAX_COUNTER, maximum=MAX_COUNTER)]
    | Annotated[float, Shown(minimum=-MAX_COUNTER, maximum=MAX_COUNTER)]
    | bool
    | None
)


class FieldOut(ResponseModel):
    """A custom field of the card index."""

    id: uuid.UUID
    name: str = Field(description="Name, unique in the club (ignoring case)")
    kind: FieldKind = Field(description="`text`, `number`, `date`, `bool` or `choice`")
    choices: list[str] = Field(description="The options of a `choice` field, empty for other kinds")
    visibility: FieldVisibility = Field(
        description="`lesen`: everybody who reads the card index sees the values; `bearbeiten`: "
        "only holders of `mitglieder.bearbeiten`"
    )
    position: int = Field(description="Place in the list, the first is 0")
    usage: int = Field(description="Number of people with a value in this field")


# An option of a choice field, checked by the service
Choice = Annotated[str, Shown(max_length=service.MAX_NAME)]


class FieldIn(RequestModel):
    """A new field at the end of the list."""

    name: str = Field(max_length=service.MAX_NAME)
    kind: FieldKind
    choices: list[Choice] = Field(
        default_factory=list,
        max_length=service.MAX_CHOICES,
        description="Options, required for `choice` and ignored for every other kind",
    )
    visibility: FieldVisibility = FieldVisibility.READ


class FieldPatch(RequestModel):
    """Changes of a field; fields left out stay. The kind cannot change (422)."""

    name: Omittable[str] = Field(None, max_length=service.MAX_NAME)
    kind: Omittable[FieldKind] = Field(None, description="Only the stored kind is accepted")
    choices: Omittable[list[Choice]] = Field(
        None,
        max_length=service.MAX_CHOICES,
        description="New list of options of a `choice` field; an option that values still use "
        "cannot be removed (409)",
    )
    visibility: Omittable[FieldVisibility] = None


class FieldOrder(RequestModel):
    """The new order of the fields."""

    ids: list[uuid.UUID] = Field(
        max_length=service.MAX_FIELDS,
        description="Field ids in the new order; fields not named follow in their old order",
    )


class FieldValueOut(ResponseModel):
    """The value of one custom field for one person."""

    field_id: uuid.UUID
    name: str
    kind: FieldKind
    choices: list[str]
    visibility: FieldVisibility
    value: str | None = Field(
        description="Stored notation: text as entered, numbers with a dot (`12.5`), dates as "
        "`YYYY-MM-DD`, yes/no as `1` or `0`, a choice by its name; `null` without a value"
    )


class FieldValuesIn(RequestModel):
    """New values of fields of one person."""

    values: dict[uuid.UUID, RawValue] = Field(
        max_length=service.MAX_FIELDS,
        description="New value by field id; `null` or empty text removes a value, fields left "
        "out stay. A number may be sent as number or text, yes/no as bool, `1`/`0`, `ja`/`nein`",
    )


def refuse(error: service.RegisterFieldError | RegisterPersonError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of a service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def field_out(field: RegisterField, usage: int) -> FieldOut:
    """Builds the answer for a field.

    :param field: The field.
    :param usage: Number of stored values.
    :return: The API model.
    """
    return FieldOut(
        id=field.id,
        name=field.name,
        kind=field.kind,
        choices=list(field.choices),
        visibility=field.visibility,
        position=field.position,
        usage=usage,
    )


def value_out(row: service.FieldValueRow) -> FieldValueOut:
    """Builds the answer for the value of a field.

    :param row: Field and stored value.
    :return: The API model.
    """
    field = row.field
    return FieldValueOut(
        field_id=field.id,
        name=field.name,
        kind=field.kind,
        choices=list(field.choices),
        visibility=field.visibility,
        value=row.value,
    )


def one(db: DbSession, field: RegisterField) -> FieldOut:
    """Builds the answer for one stored field with its current usage.

    :param db: Database session.
    :param field: The field.
    :return: The API model.
    """
    return field_out(field, service.usage_counts(db, [field.id]).get(field.id, 0))


@router.get("", response_model=list[FieldOut])
def get_fields(ctx: ApiGroupAccess, db: DbSession) -> list[FieldOut]:
    """Lists the custom fields of the club in their order.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :return: The fields with the number of values; the fields with the visibility `bearbeiten`
        only for holders of `mitglieder.bearbeiten`.
    """
    # The same rule as filtering the list and the sheet: only whoever may edit the people reads the
    # restricted fields, setting up the fields is no reason to see them
    fields = service.list_fields(db, account_scope(ctx), include_restricted=ctx.can(WRITE))
    used = service.usage_counts(db, [f.id for f in fields])
    return [field_out(f, used.get(f.id, 0)) for f in fields]


@router.post("", response_model=FieldOut, status_code=status.HTTP_201_CREATED)
def post_field(ctx: ApiRegisterSetupAccess, db: DbSession, body: FieldIn) -> FieldOut:
    """Adds a custom field at the end of the list.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: Name, kind, options and visibility.
    :return: The new field.
    :raises HTTPException: 409 for a name already used, 422 for bad input (also a choice field
        without options) or when the club has too many fields.
    """
    try:
        field = service.create_field(
            db,
            account_scope(ctx),
            body.name,
            body.kind,
            choices=body.choices,
            visibility=body.visibility,
        )
    except service.RegisterFieldError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return one(db, field)


@router.put("/order", response_model=list[FieldOut])
def put_field_order(ctx: ApiRegisterSetupAccess, db: DbSession, body: FieldOrder) -> list[FieldOut]:
    """Sets the order of the fields.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The ids in the new order.
    :return: All fields in the new order.
    :raises HTTPException: 404 for an id that is no field of the club, 422 for an id named twice.
    """
    try:
        service.reorder_fields(db, account_scope(ctx), body.ids)
    except service.RegisterFieldError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return [field_out(row.field, row.usage) for row in service.field_rows(db, account_scope(ctx))]


@router.patch("/{field_id}", response_model=FieldOut)
def patch_field(
    ctx: ApiRegisterSetupAccess, db: DbSession, field_id: uuid.UUID, body: FieldPatch
) -> FieldOut:
    """Renames a field or changes its options and visibility.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param field_id: Id of the field.
    :param body: The fields to change.
    :return: The field.
    :raises HTTPException: 404 for a field of another club, 409 for a name already used or an
        option still in use, 422 for bad input or another kind.
    """
    try:
        field = service.find_field(db, account_scope(ctx), field_id)
        service.update_field(db, field, body.model_dump(exclude_unset=True))
    except service.RegisterFieldError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return one(db, field)


@router.delete("/{field_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_field(ctx: ApiRegisterSetupAccess, db: DbSession, field_id: uuid.UUID) -> Response:
    """Deletes a field with all its values.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param field_id: Id of the field.
    :return: Empty answer.
    :raises HTTPException: 404 for a field of another club.
    """
    try:
        service.delete_field(db, service.find_field(db, account_scope(ctx), field_id))
    except service.RegisterFieldError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@values_router.put("", response_model=list[FieldValueOut])
def put_values(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: FieldValuesIn
) -> list[FieldValueOut]:
    """Sets the values of custom fields of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: New value by field id; all values are checked before one is written.
    :return: All fields with the values of the person after the change.
    :raises HTTPException: 404 for a person or field of another club, 422 for a value that does
        not fit its field.
    """
    raw: dict[uuid.UUID, Any] = dict(body.values)
    try:
        person = find_person(db, account_scope(ctx), person_id)
        service.set_values(db, ctx, person, raw)
    except (service.RegisterFieldError, RegisterPersonError) as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return [value_out(row) for row in service.sheet_values(db, person, include_restricted=True)]
