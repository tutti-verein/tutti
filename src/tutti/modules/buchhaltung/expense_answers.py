# SPDX-License-Identifier: AGPL-3.0-or-later
"""What pages and API of expense claims (#699) share when they answer."""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.data_crypto import DataLockedError
from tutti.filestore import file_store
from tutti.groups.routes import not_found
from tutti.models import AccountingExpenseClaim, AccountingExpenseDraft, ExpenseStatus
from tutti.modules.buchhaltung.access import APPROVE, READ, WRITE
from tutti.modules.buchhaltung.answers import api_change, locked_error
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expenses import OPEN
from tutti.purchase import RECEIPT_FIELD, is_shown
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError

# States in which who holds a right may reject
REJECT_STATES = {
    WRITE: (*OPEN, ExpenseStatus.SECOND_APPROVAL),
    APPROVE: (ExpenseStatus.SECOND_APPROVAL,),
}


@contextmanager
def refusal_of(db: Session) -> Iterator[list[AccountingError]]:
    """Commits what the block changes and collects a refusal, for a form that is shown again.

    :param db: Database session of the request.
    :return: Holds the refusal after the block, empty when it worked.
    :raises HTTPException: 404 for an object of another club or member.
    """
    refused: list[AccountingError] = []
    try:
        yield refused
        db.commit()
    except UnknownObjectError as error:
        db.rollback()
        raise not_found() from error
    except AccountingError as error:
        db.rollback()
        refused.append(error)
    except DataLockedError:
        db.rollback()
        refused.append(locked_error())
    except QuotaExceededError as error:
        db.rollback()
        refused.append(AccountingError(error.message, 409, "receipt"))


@contextmanager
def api_upload(db: Session) -> Iterator[None]:
    """Like ``answers.api_change``, for a change that brings a file.

    :param db: Database session of the request.
    :raises HTTPException: As there, and 409 with the code ``quota_exceeded``.
    """
    try:
        # The forms call the file "receipt", the routes "file"
        with api_change(db, names={"receipt": RECEIPT_FIELD}):
            yield
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error


def visible_states(ctx: GroupContext) -> tuple[ExpenseStatus, ...] | None:
    """Tells which claims of the club somebody may see.

    :param ctx: Group context with one of the rights that open the claims.
    :return: ``None`` for all; who only gives the second approval sees what waits for it.
    """
    return None if ctx.can(READ) or ctx.can(WRITE) else (ExpenseStatus.SECOND_APPROVAL,)


def reject_states(ctx: GroupContext) -> tuple[ExpenseStatus, ...]:
    """Tells in which states somebody may reject.

    :param ctx: Group context with one of the rights that decide.
    :return: The states.
    """
    return REJECT_STATES[WRITE if ctx.can(WRITE) else APPROVE]


def send_receipt(
    request: Request, claim: AccountingExpenseClaim | AccountingExpenseDraft, download: bool
) -> Response:
    """Sends the receipt of a claim or draft.

    :param request: Current request.
    :param claim: The claim or draft.
    :param download: Save instead of showing it in the browser.
    :return: The file.
    :raises HTTPException: 404 when the file is gone, or a draft has none yet.
    """
    if not claim.storage_key:
        raise not_found()
    try:
        return file_store(request.app.state.settings).response(
            request,
            claim.storage_key,
            claim.content_type,
            # Whoever lost the right shall not keep it, and another receipt may take its place
            {"Cache-Control": "private, no-cache"},
            filename=claim.filename,
            disposition="inline" if not download and is_shown(claim.content_type) else "attachment",
        )
    except FileNotFoundError as error:
        raise not_found() from error


def send_payment(name: str, content: bytes) -> Response:
    """Sends a payment file for the bank.

    :param name: File name.
    :param content: The XML.
    :return: The download; no cache keeps the bank data in it.
    """
    return Response(
        content,
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
