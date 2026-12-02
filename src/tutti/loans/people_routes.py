# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the open loans per person (#433): the overview "Nach Person" and the page of one
person with everything they have, per kind.

The addresses carry no names. A member is addressed by the membership, loaded within the group of
the path, so a foreign id answers 404 before the page is built. Anyone else (free text, a member
who left) is addressed by one of their loans, the anchor, loaded like on the handover page
(``loan_in_group(..., lock=False)``: 404 for other groups, 403 without the permission of its
kind). An anchor that went to a current member leads to the page of the member; an anchor taken
back meanwhile still names the person, so a bookmarked page keeps working.

Rights as in the list "Ausgeliehen" (``require_some_kind``): 404 when no module of the group lends
anything, 403 when the user may lend nothing; only kinds the user may lend are counted and shown.

The combined slip of a person (#434, ``statement.pdf`` below both pages) has the same rights and
lists the kinds the user may lend; ``statement_routes.statement_response`` draws it, with the
rate limit of the slips. Nothing of it is stored.

The router is registered before the one of ``loans.routes``, so ``/loans/people`` is never read as
a loan id there.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.loans.people import (
    MAX_PERSON_LOANS,
    Recipient,
    membership_in_group,
    person_loans,
    person_path,
    recipients,
)
from tutti.loans.routes import require_some_kind
from tutti.loans.service import PAGE_SIZE, loan_in_group
from tutti.loans.statement_routes import anchor_person, statement_response
from tutti.models import Loan, Membership
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/loans/people", tags=["loans"])


def member_of_path(ctx: GroupAccess, db: DbSession, membership_id: uuid.UUID) -> Membership:
    """Loads the membership of the path within the group, before the page is built.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param membership_id: Id from the path.
    :return: The membership.
    :raises HTTPException: 404 for memberships of other groups.
    """
    return membership_in_group(db, ctx, membership_id)


def anchor_of_path(ctx: GroupAccess, db: DbSession, loan_id: uuid.UUID) -> Loan:
    """Loads the anchor loan of the path within the group, before the page is built.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id from the path.
    :return: The loan, open or taken back.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of its kind.
    """
    loan, _kind = loan_in_group(db, ctx, loan_id, lock=False)
    return loan


MemberOfPath = Annotated[Membership, Depends(member_of_path)]
AnchorOfPath = Annotated[Loan, Depends(anchor_of_path)]


@router.get("", response_class=HTMLResponse)
def people_list(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    overdue: bool = False,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists everyone who has open loans of the group, with counts.

    :param request: Current request.
    :param ctx: Group context of a member who may lend something.
    :param db: Database session of the request.
    :param q: Only people whose name contains this text.
    :param overdue: Only people with an overdue loan.
    :param page: Page from 1.
    :return: Rendered overview.
    """
    kinds = require_some_kind(ctx)
    rows, total = recipients(
        db,
        ctx,
        q=q.strip() or None,
        overdue=overdue,
        limit=PAGE_SIZE,
        offset=(page - 1) * PAGE_SIZE,
    )
    return templates.TemplateResponse(
        request,
        "loans/people.html",
        {
            "ctx": ctx,
            "rows": rows,
            "total": total,
            "page": page,
            "pages": max(1, -(-total // PAGE_SIZE)),
            "q": q,
            "overdue": overdue,
            "confirmable": any(kind.confirmable for kind in kinds),
        },
    )


def render_person(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    person: Recipient,
    anchor_id: uuid.UUID | None = None,
) -> HTMLResponse:
    """Renders the page of one person with their open loans per kind.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param person: The person.
    :param anchor_id: The loan the address of a person without membership names; the combined
        slip (#434) and the buttons to issue more to them (#435) take it from there.
    :return: Rendered page; with open loans it offers the combined slip (#434).
    :raises HTTPException: As ``require_some_kind``.
    """
    kinds = require_some_kind(ctx)
    sections, total = person_loans(db, ctx, person)
    # Address of the page "Mehrere ausgeben" with this person filled in (#435)
    if person.membership_id is not None:
        batch_query = f"membership_id={person.membership_id}"
    else:
        batch_query = f"anchor={anchor_id}" if anchor_id is not None else ""
    return templates.TemplateResponse(
        request,
        "loans/person.html",
        {
            "ctx": ctx,
            "person": person,
            "sections": sections,
            "total": total,
            "limit": MAX_PERSON_LOANS,
            "issue_kinds": kinds if batch_query else [],
            "batch_query": batch_query,
            "statement_url": f"/g/{ctx.group.slug}{person_path(person, anchor_id)}/statement.pdf",
            # Keeps "Nach Person" marked in the sidebar on the page of a person
            "nav_path": f"/g/{ctx.group.slug}/loans/people",
        },
    )


@router.get("/members/{membership_id}", response_class=HTMLResponse)
def member_page(
    request: Request, ctx: GroupAccess, db: DbSession, membership: MemberOfPath
) -> HTMLResponse:
    """Shows what a member of the group has right now.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param membership: Member from the path, already checked against the group.
    :return: Rendered page; a member without open loans gets an empty one.
    """
    return render_person(request, ctx, db, Recipient.of_membership(membership))


@router.get("/loans/{loan_id}", response_model=None)
def anchor_page(request: Request, ctx: GroupAccess, db: DbSession, loan: AnchorOfPath) -> Response:
    """Shows what a person without membership has, found through one of their loans.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan: Anchor loan from the path, already checked against the group and its kind.
    :return: Rendered page, or a redirect to the page of the member the loan went to.
    """
    if loan.recipient_membership_id is not None:
        return RedirectResponse(
            f"/g/{ctx.group.slug}/loans/people/members/{loan.recipient_membership_id}",
            status.HTTP_303_SEE_OTHER,
        )
    return render_person(request, ctx, db, Recipient.of_loan(loan), loan.id)


@router.get("/members/{membership_id}/statement.pdf", response_class=Response)
def member_statement(
    request: Request, ctx: GroupAccess, db: DbSession, membership: MemberOfPath
) -> Response:
    """Prints everything a member has right now on one sheet (#434).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param membership: Member from the path, already checked against the group.
    :return: The PDF.
    :raises HTTPException: As ``require_some_kind``, 409 without open loans, 429 above the limit.
    """
    kinds = require_some_kind(ctx)
    return statement_response(request, ctx, db, Recipient.of_membership(membership), kinds)


@router.get("/loans/{loan_id}/statement.pdf", response_class=Response)
def anchor_statement(
    request: Request, ctx: GroupAccess, db: DbSession, loan: AnchorOfPath
) -> Response:
    """Prints everything the person of a loan has right now on one sheet (#434).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan: Anchor loan from the path, already checked against the group and its kind.
    :return: The PDF; for a current member the same as the member's.
    :raises HTTPException: As ``require_some_kind``, 409 without open loans, 429 above the limit.
    """
    kinds = require_some_kind(ctx)
    return statement_response(request, ctx, db, anchor_person(db, ctx, loan), kinds)
