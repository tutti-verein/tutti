# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the value lists of the member records below ``/api/v1/g/{slug}/register/values``.

The lists (status, area, function, relation, qualification) belong to the club, not to a group
(#710): every group of the account with the module on sees and changes the same ones. Reading
needs the read permission of the module (the registry checks it for the whole router), changing
needs ``mitglieder.einrichten``. A value of another account answers 404 like an unknown one; a
name already in the list, or deleting a value that periods still use, answers 409; a bad name or
a link that does not fit the kind (or a reverse name or guardian flag on a value that is no
relation) answers 422. Linking a function to a role needs
``gruppe.rollen`` in the group of the role (403 otherwise); removing the link does not.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.models import RegisterValue, StatusMeaning, ValueKind
from tutti.modules.mitglieder import values as service
from tutti.modules.mitglieder.access import ApiRegisterSetupAccess, account_scope

router = APIRouter(prefix="/api/v1/g/{slug}/register/values", tags=["register"])


class RegisterValueOut(ResponseModel):
    """One entry of a value list of the card index."""

    id: uuid.UUID
    kind: ValueKind = Field(
        description="`status`, `area`, `function`, `qualification` or `relation`"
    )
    name: str = Field(description="Name, unique within the list (ignoring case)")
    meaning: StatusMeaning | None = Field(
        description="Only for `status`: what it means, whatever its name. `left` and `deceased` "
        "end the membership, `external`, `helper` and `guest` are no members; `null` is a "
        "membership without a rule of its own (#1066)"
    )
    other_club: bool = Field(
        description="Only for `status`: the time was spent in another club of the association. It "
        "counts for the honours, except for those with `own_club_only` (#1440)"
    )
    position: int = Field(description="Place in the list; the first running status is the main one")
    group_id: uuid.UUID | None = Field(description="Group an area stands for, only for `area`")
    role_id: uuid.UUID | None = Field(
        description="Role the holder of a function has while it runs, only for `function`"
    )
    association_name: OptionalText = Field(
        description="Only for `function`: what the association calls it in its reports, `null` "
        "when it uses `name` (#722)"
    )
    archived: bool = Field(description="Hidden from new choices, kept on old records")
    reverse_name: OptionalText = Field(
        description="Only for `relation`: the name seen from the other person, `null` when both "
        "sides carry the same name (#716)"
    )
    guardian: bool = Field(
        description="Only for `relation`: person A is guardian of person B, so A keeps the data "
        "of B while B is a minor without a login (#716)"
    )
    usage: int = Field(description="Number of periods and relations that use the value")


class RegisterValueIn(RequestModel):
    """A new value at the end of its list."""

    kind: ValueKind
    name: str = Field(max_length=service.MAX_NAME)
    group_id: uuid.UUID | None = Field(
        None, description="Group of the same account; only for `area`"
    )
    role_id: uuid.UUID | None = Field(
        None, description="Role of a group of the same account; only for `function`"
    )
    association_name: str | None = Field(
        None, max_length=service.MAX_NAME, description="Only for `function`, see the answer"
    )
    reverse_name: str | None = Field(
        None, max_length=service.MAX_NAME, description="Only for `relation`, see the answer"
    )
    guardian: bool = Field(False, description="Only for `relation`, see the answer")
    meaning: StatusMeaning | None = Field(
        None,
        description="Only for `status`, see the answer; left out, a name Tutti starts with "
        "(`Ausgetreten`) brings its own, `null` is a membership without a rule of its own",
    )
    other_club: bool = Field(False, description="Only for `status`, see the answer")


class RegisterValuePatch(RequestModel):
    """Changes of a value; fields left out stay, `null` removes a group or role."""

    name: Omittable[str] = Field(None, max_length=service.MAX_NAME)
    archived: Omittable[bool] = None
    group_id: uuid.UUID | None = None
    role_id: uuid.UUID | None = None
    association_name: BlankText = Field(
        None, max_length=service.MAX_NAME, description="Only for `function`"
    )
    reverse_name: BlankText = Field(None, max_length=service.MAX_NAME)
    guardian: Omittable[bool] = None
    meaning: StatusMeaning | None = Field(
        None, description="Only for `status`; `null` for a membership without a rule of its own"
    )
    other_club: Omittable[bool] = Field(None, description="Only for `status`")


class RegisterValueOrder(RequestModel):
    """The new order of one list."""

    kind: ValueKind
    ids: list[uuid.UUID] = Field(
        max_length=1000,
        description="Value ids in the new order; values not named follow in their old order",
    )


def to_out(row: service.ValueRow) -> RegisterValueOut:
    """Builds the answer for a value.

    :param row: The value with its usage.
    :return: The API model.
    """
    value = row.value
    return RegisterValueOut(
        id=value.id,
        kind=value.kind,
        name=value.name,
        meaning=value.meaning,
        other_club=value.other_club,
        position=value.position,
        group_id=value.group_id,
        role_id=value.role_id,
        association_name=value.association_name,
        archived=value.archived,
        reverse_name=value.reverse_name,
        guardian=value.guardian,
        usage=row.usage,
    )


def refuse(error: service.RegisterValueError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def one(db: DbSession, value: RegisterValue) -> RegisterValueOut:
    """Builds the answer for one stored value, with its current usage.

    :param db: Database session.
    :param value: The value.
    :return: The API model.
    """
    return to_out(service.ValueRow(value, service.usage_counts(db, [value.id]).get(value.id, 0)))


@router.get("", response_model=list[RegisterValueOut])
def get_values(
    ctx: ApiGroupAccess,
    db: DbSession,
    kind: Annotated[ValueKind | None, Query(description="Only this list")] = None,
) -> list[RegisterValueOut]:
    """Lists the values of the club, archived ones included and marked.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param kind: Only this list, all when left out.
    :return: Values by kind and position, with the number of periods that use each.
    """
    return [to_out(row) for row in service.list_values(db, account_scope(ctx), kind)]


@router.post("", response_model=RegisterValueOut, status_code=status.HTTP_201_CREATED)
def post_value(
    ctx: ApiRegisterSetupAccess, db: DbSession, body: RegisterValueIn
) -> RegisterValueOut:
    """Adds a value at the end of its list.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: Kind, name and the optional group or role.
    :return: The new value.
    :raises HTTPException: 409 for a name in the list, 422 for an empty or long name or a link that
        does not fit the kind, 404 for a group or role of another account, 403 for a role of a
        group in which the user lacks ``gruppe.rollen`` or any role sent by an assistant.
    """
    try:
        value = service.create_value(
            db,
            account_scope(ctx),
            body.kind,
            body.name,
            group_id=body.group_id,
            role_id=body.role_id,
            association_name=body.association_name,
            reverse_name=body.reverse_name,
            guardian=body.guardian,
            meaning=body.meaning,
            other_club=body.other_club,
            by_name="meaning" not in body.model_fields_set,
            ctx=ctx,
        )
    except service.RegisterValueError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return one(db, value)


@router.put("/order", response_model=list[RegisterValueOut])
def put_value_order(
    ctx: ApiRegisterSetupAccess, db: DbSession, body: RegisterValueOrder
) -> list[RegisterValueOut]:
    """Sets the order of one list.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param body: The kind and the ids in the new order.
    :return: The whole list in the new order.
    :raises HTTPException: 404 for an id that is no value of this list of the club, 422 for an id
        named twice.
    """
    try:
        service.reorder_values(db, account_scope(ctx), body.kind, body.ids)
    except service.RegisterValueError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return [to_out(row) for row in service.list_values(db, account_scope(ctx), body.kind)]


@router.patch("/{value_id}", response_model=RegisterValueOut)
def patch_value(
    ctx: ApiRegisterSetupAccess, db: DbSession, value_id: uuid.UUID, body: RegisterValuePatch
) -> RegisterValueOut:
    """Renames, archives or restores a value, or changes its group or role.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param value_id: Id of the value.
    :param body: The fields to change.
    :return: The value.
    :raises HTTPException: 404 for a value, group or role of another account, 409 for a name in
        the list, 422 for a bad name or a link that does not fit the kind, 403 for a new role of a
        group in which the user lacks ``gruppe.rollen`` (removing a
        role needs none) and for a role changed or removed by an assistant.
    """
    try:
        value = service.find_value(db, account_scope(ctx), value_id)
        service.update_value(db, value, body.model_dump(exclude_unset=True), ctx)
    except service.RegisterValueError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return one(db, value)


@router.delete("/{value_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_value(ctx: ApiRegisterSetupAccess, db: DbSession, value_id: uuid.UUID) -> Response:
    """Deletes a value that no period uses.

    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session.
    :param value_id: Id of the value.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown value, 409 with the number of periods while it is in
        use.
    """
    try:
        service.delete_value(db, service.find_value(db, account_scope(ctx), value_id))
    except service.RegisterValueError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
