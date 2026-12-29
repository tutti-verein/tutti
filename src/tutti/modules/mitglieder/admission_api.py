# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for taking a signed-in user into the group in one request (#1375).

``GET /register/admissions`` lists who has signed in and is not in the group, ``POST`` takes one of
them in: person of the card index, area, login, function and roles, all or nothing
(``admission.py``). Both need ``gruppe.verwalten`` and ``mitglieder.bearbeiten``, like the dialog on
the member page. The single routes (``people``, ``people/{id}/areas``, ``people/{id}/user``) stay.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from pydantic import Field

from tutti.access import refuse_assistant
from tutti.api.groups import MemberOut, member_out
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.groups.membership import MAX_EMAIL
from tutti.groups.role_admin import register_roles_of
from tutti.i18n import _
from tutti.modules.mitglieder import admission as service
from tutti.modules.mitglieder.access import ApiRegisterAdmissionAccess
from tutti.modules.mitglieder.people import RegisterPersonError, display_name
from tutti.modules.mitglieder.people_api import (
    PersonFields,
    PersonIn,
    RegisterPersonOut,
    refuse,
    sheet_of,
)
from tutti.modules.mitglieder.user_link import UserLinkError

router = APIRouter(prefix="/api/v1/g/{slug}/register/admissions", tags=["register"])

MAX_ROLES = 50


class AdmissionPersonOut(ResponseModel):
    """The person of the card index a login is linked to already."""

    id: uuid.UUID
    member_number: str
    name: str


class AdmissionCandidateOut(ResponseModel):
    """Somebody who has signed in and is not in the group."""

    id: uuid.UUID = Field(description="Id of the login, `user_id` of `POST /register/admissions`")
    display_name: str
    email: str | None
    person: AdmissionPersonOut | None = Field(
        description="The person of the member records the login has already, `null` when one has "
        "to be named"
    )


class AdmissionIn(RequestModel):
    """Whom to take in and as what."""

    user_id: uuid.UUID = Field(description="Id of a login from `GET /register/admissions`")
    email: str | None = Field(
        None,
        max_length=MAX_EMAIL,
        description="The address the login was found by, when the list needed one",
    )
    person_id: uuid.UUID | None = Field(
        None,
        description="The person of the member records this login belongs to; may be left out when "
        "the login has one",
    )
    person: PersonIn | None = Field(
        None, description="A new person instead of `person_id`, like `POST /register/people`"
    )
    area_id: uuid.UUID | None = Field(
        None, description="An area of this group that starts today; its first one when left out"
    )
    function_id: uuid.UUID | None = Field(
        None, description="A function that starts today; it brings its role with it"
    )
    role_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=MAX_ROLES,
        description="Roles of the group besides `Mitglied`, needs `gruppe.rollen`",
    )


class AdmissionOut(ResponseModel):
    """What the admission made."""

    person: RegisterPersonOut
    member: MemberOut


@router.get("")
def get_admissions(
    ctx: ApiRegisterAdmissionAccess,
    db: DbSession,
    email: Annotated[
        str, Query(max_length=MAX_EMAIL, description="Only users with exactly this address")
    ] = "",
) -> list[AdmissionCandidateOut]:
    """Lists the signed-in users the group may take in, with their person if they have one.

    The same users as `GET /members/candidates`: with more than one account in the installation,
    users who wait without a group are only listed when `email` names their exact address, or for
    an app admin (#1125).

    :param ctx: Group context with ``gruppe.verwalten`` and ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param email: Only users with exactly this address.
    :return: The users by name.
    :raises HTTPException: 403 for a call through the MCP server.
    """
    refuse_assistant(ctx, _("Das Aufnehmen von Mitgliedern"))
    return [
        AdmissionCandidateOut(
            id=entry.user.id,
            display_name=entry.user.display_name,
            email=entry.user.email,
            person=AdmissionPersonOut(
                id=entry.person.id,
                member_number=entry.person.member_number,
                name=display_name(entry.person),
            )
            if entry.person is not None
            else None,
        )
        for entry in service.newcomers(db, ctx, email)
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
def post_admission(
    request: Request, ctx: ApiRegisterAdmissionAccess, db: DbSession, body: AdmissionIn
) -> AdmissionOut:
    """Takes a signed-in user into the group: person, area, login, function and roles at once.

    Nothing is saved when one part is refused.

    :param request: Current request, its settings hold the member limit.
    :param ctx: Group context with ``gruppe.verwalten`` and ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: Whom to take in and as what.
    :return: The master sheet of the person and the new member.
    :raises HTTPException: 403 for a call through the MCP server, for a role or a function with a
        role the caller may not give and for the own login when the person has bank data the
        caller may not see, 404 for an unknown user, person, area, function or role or one of
        another club, 409 for a member already, a person or login that is linked, a taken member
        number, a possible duplicate or a full member limit, 422 for bad input or an area of
        another group.
    """
    new = body.person
    wanted = service.Admission(
        user_id=body.user_id,
        email=body.email or "",
        person_id=body.person_id,
        new_person=service.NewPerson(
            new.model_dump(include=set(PersonFields.model_fields)),
            {
                "member_number": new.member_number,
                "contacts": [contact.model_dump() for contact in new.contacts],
                "initial_status_id": new.initial_status_id,
                "initial_status_from": new.initial_status_from,
            },
            new.confirm_duplicate,
        )
        if new is not None
        else None,
        area_id=body.area_id,
        function_id=body.function_id,
        role_ids=body.role_ids,
    )
    try:
        person, member = service.admit(db, ctx, wanted, request.app.state.settings)
    except (RegisterPersonError, UserLinkError) as error:
        db.rollback()
        raise refuse(error) from error
    db.commit()
    return AdmissionOut(
        person=sheet_of(ctx, db, person),
        member=member_out(member, register_roles_of(db, [member.id]).get(member.id, set())),
    )
