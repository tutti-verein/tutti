# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the relations of a person (#716), below ``/api/v1/g/{slug}/register/people/{id}``.

``GET`` lists the relations of the person with the label that fits their side (the parent sees
"Kind", the child "Elternteil"), every reader of the card index may call it. ``POST`` adds one to a
person found by id or creates a person outside the club with the status "Extern" on the spot;
``DELETE`` removes one (the other person stays). Changing needs ``mitglieder.bearbeiten``. The
kinds are the value list ``relation`` (``/register/values?kind=relation``). A person or relation of
another club answers 404 like an unknown one.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import Field, model_validator

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.models import ContactKind, RegisterPerson
from tutti.modules.mitglieder import relations as service
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.modules.mitglieder.people_api import refuse as refuse_person

router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/relations", tags=["register"]
)


class RelationOtherOut(ResponseModel):
    """The other person of a relation."""

    id: uuid.UUID
    member_number: str
    name: str
    external: bool = Field(description='Whether the person has the status "Extern"')


class RelationOut(ResponseModel):
    """A relation as the sheet of one person shows it."""

    id: uuid.UUID = Field(description="Id of the stored relation, to remove it")
    kind_id: uuid.UUID = Field(description="The relation kind, see `/register/values`")
    label: str = Field(
        description="What the other person is to this one (the name of the kind, or its reverse "
        "name seen from the other side)"
    )
    other: RelationOtherOut
    guardian: bool = Field(
        description="The other person is guardian of this one (a kind flagged `guardian`)"
    )


class NewExternalPerson(RequestModel):
    """A person outside the club, created together with the relation."""

    first_name: str = Field("", max_length=120)
    last_name: str = Field("", max_length=120)
    contact_kind: ContactKind = ContactKind.PHONE
    contact_value: str = Field("", max_length=255)


class RelationIn(RequestModel):
    """A new relation: the kind, which name it carries on this sheet and the other person."""

    kind_id: uuid.UUID
    label: service.Side = Field(
        "name",
        description="`name`: the other person is called by the name of the kind on this sheet "
        "(the other is person A of the kind); `reverse`: by its reverse name (this person is A). "
        "A kind without a reverse name reads the same either way",
    )
    other_id: uuid.UUID | None = Field(None, description="A person of the club")
    new_person: NewExternalPerson | None = Field(
        None, description='Create a person with the status "Extern" instead of naming one'
    )

    @model_validator(mode="after")
    def exactly_one_person(self) -> "RelationIn":
        """Checks that either ``other_id`` or ``new_person`` is given.

        :return: The model.
        :raises ValueError: When both or neither are given.
        """
        if (self.other_id is None) == (self.new_person is None):
            raise ValueError("Give either other_id or new_person")
        return self


def refuse(error: service.RelationError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def get_person(ctx: ApiGroupAccess, db: DbSession, person_id: uuid.UUID) -> RegisterPerson:
    """Loads the person of the path from the club of the group.

    :param ctx: Group context.
    :param db: Database session.
    :param person_id: Id from the path.
    :return: The person.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    try:
        return find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error


def rows_out(db: DbSession, person: RegisterPerson) -> list[RelationOut]:
    """Builds the answers for the relations of a person.

    :param db: Database session.
    :param person: The person of the sheet.
    :return: The relations in the order of the sheet.
    """
    return [
        RelationOut(
            id=row.id,
            kind_id=row.kind_id,
            label=row.label,
            other=RelationOtherOut(
                id=row.other_id,
                member_number=row.other_number,
                name=row.other_name,
                external=row.other_external,
            ),
            guardian=row.guardian,
        )
        for row in service.list_relations(db, person)
    ]


@router.get("", response_model=list[RelationOut])
def get_relations(
    ctx: ApiGroupAccess, db: DbSession, person: Annotated[RegisterPerson, Depends(get_person)]
) -> list[RelationOut]:
    """Lists the relations of a person.

    :param ctx: Group context; the registry has checked the module switch and the read right.
    :param db: Database session.
    :param person: The person of the path.
    :return: The relations with the label seen from this person.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    return rows_out(db, person)


@router.post("", response_model=RelationOut, status_code=status.HTTP_201_CREATED)
def post_relation(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, body: RelationIn
) -> RelationOut:
    """Adds a relation, creating an external person when asked.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: The person of the path.
    :param body: Kind, label side and the other person (id or new external person).
    :return: The new relation as this person's sheet shows it.
    :raises HTTPException: 404 for a person, kind or relation of another club, 409 when the
        relation exists, 422 for the same person twice, an archived kind, a missing name or a bad
        contact.
    """
    person = get_person(ctx, db, person_id)
    try:
        if body.other_id is not None:
            other = service.find_other(db, ctx, body.other_id)
        else:
            assert body.new_person is not None
            other = service.create_external(
                db,
                ctx,
                person,
                body.new_person.first_name,
                body.new_person.last_name,
                contact_kind=body.new_person.contact_kind.value,
                contact_value=body.new_person.contact_value,
            )
        relation = service.add_relation(db, ctx, person, other, body.kind_id, body.label)
    except service.RelationError as error:
        db.rollback()
        raise refuse(error) from error
    except RegisterPersonError as error:
        db.rollback()
        if error.field is not None:
            error.field = f"new_person.{error.field}"
        raise refuse_person(error) from error
    db.commit()
    return next(row for row in rows_out(db, person) if row.id == relation.id)


@router.delete("/{relation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_relation(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID, relation_id: uuid.UUID
) -> Response:
    """Removes a relation; the other person stays in the card index.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: The person of the path.
    :param relation_id: Id of the relation.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person, or a relation that is not one of theirs.
    """
    person = get_person(ctx, db, person_id)
    try:
        service.remove_relation(db, ctx, person, relation_id)
    except service.RelationError as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
