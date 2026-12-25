# SPDX-License-Identifier: AGPL-3.0-or-later
"""HTTP answer of the combined slip of a person (#434), shared by every route that offers it.

The pages and the API of a person (``people_routes``, ``people_api``) and "Meine Ausrüstung" of
the inventory (``mine_routes``, ``mine_api``) check the rights and choose the kinds themselves;
``statement_response`` then applies the rate limit of the slips, builds the sheet
(``statement.build_statement``), draws it (``statement_render``) and answers with the PDF. Nothing
is stored. ``statement.py`` stays free of FastAPI, this module holds the web side.
"""

from collections.abc import Sequence

from fastapi import Request, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.api.errors import refusal
from tutti.filestore import file_store
from tutti.loans.kinds import LoanKind
from tutti.loans.people import Recipient, membership_in_group
from tutti.loans.routes import pdf_response
from tutti.loans.statement import StatementError, build_statement, statement_filename
from tutti.loans.statement_render import render_statement
from tutti.models import Loan
from tutti.ratelimit import enforce


def statement_response(
    request: Request,
    ctx: GroupContext,
    db: Session,
    person: Recipient,
    kinds: Sequence[LoanKind],
) -> Response:
    """Draws the combined slip of a person, for the pages, the API and "Meine Ausrüstung".

    The caller has checked the rights and chosen the kinds; nothing is stored.

    :param request: Current request, for the rate limit and the storage of the logo.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param person: The person, already checked against the group.
    :param kinds: Kinds the sheet covers (``loan_kinds`` or ``own_loan_kinds``).
    :return: The PDF, shown in the browser, never cached.
    :raises HTTPException: 409 when the person has nothing open in these kinds, 429 above the
        limit (shared with the slips).
    """
    enforce(request, "slips", str(ctx.user.id))
    try:
        statement = build_statement(db, ctx, file_store(request.app.state.settings), person, kinds)
    except StatementError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return pdf_response(render_statement(statement), statement_filename(statement))


def anchor_person(db: Session, ctx: GroupContext, loan: Loan) -> Recipient:
    """Names the person of an anchor loan for the combined slip.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param loan: Anchor loan, already checked against the group and its kind.
    :return: The current member the loan went to, else the person as the loan stores them.
    :raises HTTPException: 404 when the membership of the loan is not one of the group.
    """
    if loan.recipient_membership_id is not None:
        return Recipient.of_membership(membership_in_group(db, ctx, loan.recipient_membership_id))
    return Recipient.of_loan(loan)
