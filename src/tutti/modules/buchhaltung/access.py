# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permissions and the scope of the module "Buchhaltung" (#691).

The books belong to the club: all data carries a ``books_id`` (``AccountingBooks``), and the module
runs in one group of it, the leading one (``ModuleSpec.single_group``, ``tutti.modules.leading``).
A page or route is therefore opened the usual way, module on in the group of the path and
permission in that group, and ``books_scope`` names the books it works on.

Money needs its own rights: apart from handing in one's own expenses, no permission reaches the
role "Ausschuss" by itself (``for_committee``). Two roles split the work, "Kassier" keeps the
books and "Kassenprüfer" reads and audits them, never both by default. Locking bookings for good
and the second approval of an expense claim are closed to AI assistants (``assistant_blocked``).
"""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import (
    ApiGroupAccess,
    GroupAccess,
    GroupContext,
    RequireAnyApiPermission,
    RequireAnyPermission,
    RequireApiPermission,
    RequirePermission,
    refuse_assistant,
)
from tutti.i18n import _
from tutti.models import AccountingExpenseClaim, Group

MODULE_KEY = "buchhaltung"
# Seeing the books: journal, accounts, receipts, reports
READ = "buchhaltung.lesen"
# Creating and changing bookings and receipts that are not locked yet
WRITE = "buchhaltung.buchen"
# Locking bookings for good, closing a fiscal year
LOCK = "buchhaltung.festschreiben"
# Master data in the administration: chart of accounts, money accounts, fiscal years
SETUP = "buchhaltung.einrichten"
# Auditing the books: ticking off, notes, the audit report
AUDIT = "buchhaltung.pruefen"
# Seeing planned and actual totals per cost center, without a single booking; planning is ``SETUP``
BUDGET = "buchhaltung.budget"
# Handing in one's own expenses, also without the read permission
EXPENSES = "buchhaltung.auslagen"
# Second approval of an expense claim from an amount on, also without the read permission (#699)
APPROVE = "buchhaltung.freigeben"

# Changing the master data on a page and through the API
AccountingSetupAccess = Annotated[GroupContext, Depends(RequirePermission(SETUP))]
ApiAccountingSetupAccess = Annotated[GroupContext, Depends(RequireApiPermission(SETUP))]
# Entering and changing entries and receipts
AccountingWriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiAccountingWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
# Locking for good, closing and deleting fiscal years
AccountingLockAccess = Annotated[GroupContext, Depends(RequirePermission(LOCK))]
ApiAccountingLockAccess = Annotated[GroupContext, Depends(RequireApiPermission(LOCK))]
# Handing in one's own expenses
ExpensesAccess = Annotated[GroupContext, Depends(RequirePermission(EXPENSES))]
ApiExpensesAccess = Annotated[GroupContext, Depends(RequireApiPermission(EXPENSES))]


class RequireBooksImport(RequirePermission):
    """Lets the import of the books of another program through (#1377).

    It belongs to the administration, but it also makes entries, so whoever may only set up the
    books does not get around the right to book.
    """

    def __init__(self) -> None:
        """Names the first permission, the sweep of the tests reads it."""
        super().__init__(SETUP)

    def __call__(self, context: GroupAccess) -> GroupContext:
        """Checks both permissions.

        :param context: Group context of the request.
        :return: The same context when both are granted.
        :raises HTTPException: 403 when one is missing.
        """
        if not (context.can(SETUP) and context.can(WRITE)):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireApiBooksImport(RequireApiPermission):
    """Like ``RequireBooksImport`` for API routes, the group context comes from the token."""

    def __init__(self) -> None:
        """Names the first permission, the sweep of the tests reads it."""
        super().__init__(SETUP)

    def __call__(self, context: ApiGroupAccess) -> GroupContext:  # type: ignore[override]
        """Checks both permissions.

        :param context: Group context of the request.
        :return: The same context when both are granted.
        :raises HTTPException: 403 when one is missing.
        """
        if not (context.can(SETUP) and context.can(WRITE)):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


BooksImportAccess = Annotated[GroupContext, Depends(RequireBooksImport())]
ApiBooksImportAccess = Annotated[GroupContext, Depends(RequireApiBooksImport())]
# Seeing the claims of the club: who reads the books, and who only gives the second approval
CLAIM_READERS = (READ, WRITE, APPROVE)
ClaimsAccess = Annotated[GroupContext, Depends(RequireAnyPermission(*CLAIM_READERS))]
# Printing the blank sheet for expenses (#1429): who hands some in, and who enters those on paper
SheetAccess = Annotated[GroupContext, Depends(RequireAnyPermission(EXPENSES, *CLAIM_READERS))]
ApiSheetAccess = Annotated[GroupContext, Depends(RequireAnyApiPermission(EXPENSES, *CLAIM_READERS))]
# Giving the second approval
SecondApprovalAccess = Annotated[GroupContext, Depends(RequirePermission(APPROVE))]
ApiSecondApprovalAccess = Annotated[GroupContext, Depends(RequireApiPermission(APPROVE))]
# Rejecting: who approves first or second
ClaimDecisionAccess = Annotated[GroupContext, Depends(RequireAnyPermission(WRITE, APPROVE))]
# Working on an audit of the books; the service checks that it is one of its auditors (#704)
AuditorAccess = Annotated[GroupContext, Depends(RequirePermission(AUDIT))]
ApiAuditorAccess = Annotated[GroupContext, Depends(RequireApiPermission(AUDIT))]
# Seeing plan and actual: who reads the books, and who only gets the sums (#701)
BUDGET_READERS = (READ, BUDGET)
BudgetAccess = Annotated[GroupContext, Depends(RequireAnyPermission(*BUDGET_READERS))]
ApiBudgetAccess = Annotated[GroupContext, Depends(RequireAnyApiPermission(*BUDGET_READERS))]
ApiClaimsAccess = Annotated[GroupContext, Depends(RequireAnyApiPermission(*CLAIM_READERS))]
ApiClaimDecisionAccess = Annotated[GroupContext, Depends(RequireAnyApiPermission(WRITE, APPROVE))]


def may_audit(ctx: GroupContext) -> bool:
    """Tells whether the user can work on an audit, once it names them.

    :param ctx: Group context.
    :return: ``False`` for whoever enters bookings as well, nobody audits their own work.
    """
    return ctx.can(AUDIT) and not ctx.can(WRITE)


def books_scope(ctx: GroupContext) -> uuid.UUID:
    """Names the books a request works on: those of the group.

    Every query of the module filters by this id, never by the group of the path, so the books
    stay whole when another group of the club takes the module over.

    :param ctx: Group context of the request.
    :return: Id of the books.
    """
    return ctx.group.books_id


def book_group_ids(db: Session, ctx: GroupContext) -> list[uuid.UUID]:
    """Lists the groups whose history belongs to the books of a request.

    An event is stored with the group that led the books at the moment, so the history is read
    over all groups of the books.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Ids of the groups of the books.
    """
    return list(db.scalars(select(Group.id).where(Group.books_id == books_scope(ctx))))


def refuse_bank_data(
    ctx: GroupContext, body: BaseModel, claim: AccountingExpenseClaim | None = None
) -> None:
    """Refuses bank data from an assistant: where money goes is entered by a person (#707).

    :param ctx: Group context of the request.
    :param body: Body with some of ``iban``, ``account_holder`` and ``remember``.
    :param claim: The claim that is changed. When it was donated and the member wants the money
        after all, it needs bank data again, so that is refused too.
    :raises HTTPException: 403 when an assistant sends one of them.
    """
    sent = body.model_fields_set & {"iban", "account_holder", "remember"}
    if sent or (claim is not None and claim.donate and getattr(body, "donate", None) is False):
        refuse_assistant(ctx, _("Das Eintragen von Bankdaten"))
