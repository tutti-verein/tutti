# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the open loans per person (#433) for the app.

The same rules as the pages in ``people_routes``: membership via the Bearer token, only kinds the
user may lend count, 404 when no module of the group lends anything, 403 when the user may lend
nothing. A member is addressed by the membership, anyone else by one of their loans (the anchor);
unlike the page, the anchor of a member answers with the member directly instead of a redirect.

The router is registered before the one of ``loans.api``, whose ``GET /loans/{loan_id}`` would
otherwise read ``people`` as a loan id and answer 422.

The combined slip of a person (#434, ``…/statement``) is a PDF with the same rights, drawn by
``statement_routes.statement_response`` with the rate limit of the slips and never stored.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.db import DbSession
from tutti.history.anonymous import api_recipient
from tutti.loans.api import LoanOut, row_out
from tutti.loans.people import (
    MAX_PERSON_LOANS,
    PersonRow,
    Recipient,
    membership_in_group,
    person_loans,
    recipients,
)
from tutti.loans.routes import require_some_kind
from tutti.loans.service import PAGE_SIZE, loan_in_group
from tutti.loans.statement_routes import anchor_person, statement_response
from tutti.models import Loan, Membership, RecipientKind

router = APIRouter(prefix="/api/v1/g/{slug}/loans/people", tags=["loans"])


def api_member_of_path(ctx: ApiGroupAccess, db: DbSession, membership_id: uuid.UUID) -> Membership:
    """Loads the membership of the path within the group, before the answer is built.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param membership_id: Id from the path.
    :return: The membership.
    :raises HTTPException: 404 for memberships of other groups.
    """
    return membership_in_group(db, ctx, membership_id)


def api_anchor_of_path(ctx: ApiGroupAccess, db: DbSession, loan_id: uuid.UUID) -> Loan:
    """Loads the anchor loan of the path within the group, before the answer is built.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan_id: Id from the path.
    :return: The loan, open or taken back.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of its kind.
    """
    loan, _kind = loan_in_group(db, ctx, loan_id, lock=False)
    return loan


ApiMemberOfPath = Annotated[Membership, Depends(api_member_of_path)]
ApiAnchorOfPath = Annotated[Loan, Depends(api_anchor_of_path)]


class RecipientOut(BaseModel):
    """A person loans of the group went to."""

    kind: RecipientKind = Field(
        description="member (also a member who left the group) or text (person without account)"
    )
    membership_id: uuid.UUID | None = Field(
        description="Membership of a current member; empty for free text and members who left"
    )
    name: str = Field(description="Current display name of a member, else the name as stored")
    contact: str | None = Field(description="Stored contact of a free-text recipient")
    member_left: bool = Field(description="Went to a member who is no longer in the group")


class PersonOut(RecipientOut):
    """A person with the number of their open loans, in the kinds the user may lend."""

    open: int = Field(description="Open loans")
    overdue: int = Field(description="Of those, the ones whose return date has passed")
    unconfirmed: int = Field(
        description="Of those, the ones the member has not confirmed in the app yet (#421), "
        "only for kinds members confirm"
    )
    due_on: date | None = Field(description="Earliest return date of the open loans")
    anchor_loan_id: uuid.UUID = Field(
        description="Newest open loan; addresses a person without membership in "
        "GET /loans/people/loans/{loan_id}"
    )


class PersonPage(BaseModel):
    """One page of people with open loans, by name."""

    items: list[PersonOut]
    total: int


class PersonLoansOut(BaseModel):
    """The open loans of one person, in the kinds the user may lend."""

    person: RecipientOut
    loans: list[LoanOut] = Field(
        description=f"Open loans by kind, then return date; at most {MAX_PERSON_LOANS}"
    )
    total: int = Field(description="Number of all open loans of the person")


def recipient_out(person: Recipient) -> RecipientOut:
    """Describes a person for the API.

    :param person: The person.
    :return: The model.
    """
    return RecipientOut(
        kind=person.kind,
        membership_id=person.membership_id,
        name=api_recipient(person.name) or person.name,
        contact=person.contact,
        member_left=person.member_left,
    )


def person_out(row: PersonRow) -> PersonOut:
    """Describes a row of the overview for the API.

    :param row: The row.
    :return: The model.
    """
    return PersonOut(
        **recipient_out(row.recipient).model_dump(),
        open=row.open,
        overdue=row.overdue,
        unconfirmed=row.unconfirmed,
        due_on=row.due_on,
        anchor_loan_id=row.anchor_id,
    )


def person_answer(db: DbSession, ctx: GroupContext, person: Recipient) -> PersonLoansOut:
    """Collects the open loans of a person for the API.

    :param db: Database session of the request.
    :param ctx: Group context of the API request.
    :param person: The person.
    :return: The person and their loans.
    :raises HTTPException: As ``require_some_kind``.
    """
    require_some_kind(ctx)
    sections, total = person_loans(db, ctx, person)
    return PersonLoansOut(
        person=recipient_out(person),
        loans=[row_out(row) for section in sections for row in section.rows],
        total=total,
    )


@router.get("")
def list_people(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=200, description="Part of the name")] = None,
    overdue: Annotated[bool, Query(description="Only people with an overdue loan")] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PersonPage:
    """Lists everyone who has open loans of the group, with counts.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param q: Only people whose name contains this text.
    :param overdue: Only people with an overdue loan.
    :param limit: Rows per page.
    :param offset: Rows to skip.
    :return: The page and the number of all matching people.
    """
    require_some_kind(ctx)
    rows, total = recipients(
        db, ctx, q=(q or "").strip() or None, overdue=overdue, limit=limit, offset=offset
    )
    return PersonPage(items=[person_out(row) for row in rows], total=total)


@router.get("/members/{membership_id}")
def get_member_loans(
    ctx: ApiGroupAccess, db: DbSession, membership: ApiMemberOfPath
) -> PersonLoansOut:
    """Returns the open loans of a member of the group; empty when they have none.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param membership: Member from the path, already checked against the group.
    :return: The member and their loans.
    """
    return person_answer(db, ctx, Recipient.of_membership(membership))


@router.get("/loans/{loan_id}")
def get_anchor_loans(ctx: ApiGroupAccess, db: DbSession, loan: ApiAnchorOfPath) -> PersonLoansOut:
    """Returns the open loans of the person a loan went to, open or taken back.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: Anchor loan from the path, already checked against the group and its kind.
    :return: The person and their loans; for a current member the same as the member route.
    """
    if loan.recipient_membership_id is not None:
        membership = membership_in_group(db, ctx, loan.recipient_membership_id)
        return person_answer(db, ctx, Recipient.of_membership(membership))
    return person_answer(db, ctx, Recipient.of_loan(loan))


# Answer of the combined slip in the schema: a PDF, not JSON
STATEMENT_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"content": {"application/pdf": {}}, "description": "The combined slip as PDF"}
}


@router.get(
    "/members/{membership_id}/statement",
    response_class=Response,
    responses=STATEMENT_RESPONSES,
)
def get_member_statement(
    request: Request, ctx: ApiGroupAccess, db: DbSession, membership: ApiMemberOfPath
) -> Response:
    """Draws everything a member has right now on one sheet (#434), never stored.

    One section per kind the user may lend, with the loan terms of every scope involved and the
    lines to sign when the group prints them on its slips.

    :param request: Current request.
    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param membership: Member from the path, already checked against the group.
    :return: The PDF.
    :raises HTTPException: 404 for memberships of other groups, 403 without any kind to lend,
        409 without open loans, 429 above the limit ``slips``.
    """
    kinds = require_some_kind(ctx)
    return statement_response(request, ctx, db, Recipient.of_membership(membership), kinds)


@router.get(
    "/loans/{loan_id}/statement",
    response_class=Response,
    responses=STATEMENT_RESPONSES,
)
def get_anchor_statement(
    request: Request, ctx: ApiGroupAccess, db: DbSession, loan: ApiAnchorOfPath
) -> Response:
    """Draws everything the person of a loan has right now on one sheet (#434), never stored.

    :param request: Current request.
    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param loan: Anchor loan from the path, open or taken back, checked against the group and
        its kind.
    :return: The PDF; for a current member the same as the member route.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of its kind,
        409 without open loans, 429 above the limit ``slips``.
    """
    kinds = require_some_kind(ctx)
    return statement_response(request, ctx, db, anchor_person(db, ctx, loan), kinds)
