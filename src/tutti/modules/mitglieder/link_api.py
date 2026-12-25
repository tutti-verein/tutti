# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes that connect the card index to logins (#713): access link and manual link.

Below ``/api/v1/g/{slug}/register``: create or revoke the personal access link of a person, list
the logins a person may be linked to, link a login to a person and cut the link. All of them need
``mitglieder.bearbeiten`` (``ApiRegisterWriteAccess``). The token of an access link appears once,
in the answer that creates it; the database holds only its hash. A person, login or club that does
not exist for the caller answers 404 without text; ``UserLinkError`` maps to its status (409 for a
login or person that is linked already, 422 for a login that cannot be linked).
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import Field

from tutti.access import refuse_assistant
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import User
from tutti.modules.mitglieder import access_links, user_link
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, find_person
from tutti.modules.mitglieder.people_api import RegisterPersonOut, sheet_of

router = APIRouter(prefix="/api/v1/g/{slug}/register", tags=["register"])

LINK_PATH = "/register/link/{token}"


class AccessLinkOut(ResponseModel):
    """A new access link; the only answer that holds the token."""

    url: str = Field(
        description="Absolute address to hand to the person; the token is part of it and is "
        "never shown again"
    )
    expires_at: datetime = Field(description="Until when the link works (14 days), single use")


class UserCandidateOut(ResponseModel):
    """A login a person may be linked to."""

    id: uuid.UUID
    display_name: str


class UserLinkIn(RequestModel):
    """The login to link to a person."""

    user_id: uuid.UUID = Field(description="Id of a login from `GET /register/users`")


def _refuse(error: user_link.UserLinkError | RegisterPersonError) -> HTTPException:
    """Turns a refused link into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


@router.post(
    "/people/{person_id}/access-link",
    response_model=AccessLinkOut,
    status_code=status.HTTP_201_CREATED,
)
def post_access_link(
    ctx: ApiRegisterWriteAccess, db: DbSession, request: Request, person_id: uuid.UUID
) -> AccessLinkOut:
    """Creates a personal access link for a person and revokes their open one.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param request: The request, for the public address of the instance.
    :param person_id: Id of the person.
    :return: The URL with the token and its expiry; the token cannot be read again.
    :raises HTTPException: 403 through the MCP server (whoever holds the link takes the login of
        the person, #1078) and when a function of the person gives a role that the caller may not
        give (an app admin whom only the token names counts by their roles, #1263), 404
        for an unknown person or one of another club, 409 when the person is linked to a login
        already.
    """
    refuse_assistant(ctx, _("Das Erstellen eines Zugangslinks"))
    try:
        person = find_person(db, account_scope(ctx), person_id)
        link, token = access_links.create_link(db, ctx, person)
    except (user_link.UserLinkError, RegisterPersonError) as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    base = request.app.state.settings.base_url.rstrip("/")
    return AccessLinkOut(url=base + LINK_PATH.format(token=token), expires_at=link.expires_at)


@router.delete("/people/{person_id}/access-link", status_code=status.HTTP_204_NO_CONTENT)
def delete_access_link(
    ctx: ApiRegisterWriteAccess, db: DbSession, person_id: uuid.UUID
) -> Response:
    """Revokes the open access link of a person.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown person or one of another club; without an open link
        nothing changes and the answer is the same 204.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        access_links.revoke_link(db, ctx, person)
    except (user_link.UserLinkError, RegisterPersonError) as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/users", response_model=list[UserCandidateOut])
def get_user_candidates(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    q: Annotated[
        str,
        Query(
            max_length=100, description="Part of the name (the e-mail address is never searched)"
        ),
    ] = "",
) -> list[User]:
    """Lists the logins a person of the club may be linked to, by name.

    Users without a record in this club, without service users, and only those who wait without a
    group or belong to a group of this club. With more than one account in the installation only an
    app admin sees those who wait (#1125); an access link brings them in. Suggestions only, nobody
    is linked automatically.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param q: Search text, empty for all (at most 50 are listed).
    :return: Candidates with id and name, no e-mail address.
    """
    return user_link.candidate_users(db, ctx, q)


@router.put("/people/{person_id}/user", response_model=RegisterPersonOut)
def put_person_user(
    request: Request,
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    body: UserLinkIn,
) -> RegisterPersonOut:
    """Links a login to a person; the login joins the groups of the person's areas.

    :param request: Current request, its settings hold the member limit.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param body: The login.
    :return: The master sheet with `linked_user`.
    :raises HTTPException: 403 when a function of the person gives a role that the caller may not
        give, or for the caller's own login when the person has bank data and the caller lacks
        ``mitglieder.beitraege``, 404 for an unknown person, an unknown login or one of another
        club, 409 when the person or the login is linked already or the account is at its member
        limit, 422 for a service user.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        user_link.link_user(db, ctx, person, body.user_id, request.app.state.settings)
    except (user_link.UserLinkError, RegisterPersonError) as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return sheet_of(ctx, db, person)


@router.delete("/people/{person_id}/user", response_model=RegisterPersonOut)
def delete_person_user(
    ctx: ApiRegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    wrong_link: Annotated[
        bool,
        Query(
            description="The login never was this person: its loans and helper cards do not count "
            "as theirs"
        ),
    ] = False,
) -> RegisterPersonOut:
    """Cuts the link of a person to their login and removes the register memberships.

    Loans and helper cards of the login go on counting as those of the person, in the information
    file and when their data are erased, unless the link was wrong.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param person_id: Id of the person.
    :param wrong_link: Whether the link was a mistake.
    :return: The master sheet without a login.
    :raises HTTPException: 403 for an assistant when a function of the person gives a role, 404 for
        an unknown person, 409 when the person has no login.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        user_link.unlink_user(db, ctx, person, wrong_link=wrong_link)
    except (user_link.UserLinkError, RegisterPersonError) as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return sheet_of(ctx, db, person)
