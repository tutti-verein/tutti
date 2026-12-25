# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the start page and the search below ``/api/v1/g/{slug}/accounting`` (#705).

What lies on the money accounts, the sums of the year, what waits and what is left, and one search
over entries, receipts and donations. Both need ``buchhaltung.lesen`` (checked by the registry).
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.models import MoneyAccountKind
from tutti.modules.buchhaltung import journal, search
from tutti.modules.buchhaltung.access import account_scope
from tutti.modules.buchhaltung.budget_report import budget_report
from tutti.modules.buchhaltung.documents_api import AccountingDocumentOut, document_out
from tutti.modules.buchhaltung.donations_api import DonationOut, donation_out
from tutti.modules.buchhaltung.entries_api import (
    AccountingEntryOut,
    EntrySumsOut,
    entry_out,
    sums_out,
)
from tutti.modules.buchhaltung.locking import lock_state
from tutti.modules.buchhaltung.report_api import CommercialLimitOut, limit_out
from tutti.modules.buchhaltung.sphere_report import commercial_limit
from tutti.modules.buchhaltung.todo import TaskKind, open_tasks

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


class MoneyBalanceOut(ResponseModel):
    """What lies on a money account."""

    money_account_id: uuid.UUID
    name: str
    kind: MoneyAccountKind
    balance: Decimal = Field(description="With everything booked up to and including today")
    upcoming: Decimal = Field(
        description="Booked for later days already, money in minus money out; not in `balance`"
    )


class AccountingTaskOut(ResponseModel):
    """Something that waits in the books."""

    kind: TaskKind = Field(
        description="`audit_questions` (only with `buchhaltung.buchen`), `audit_answers` (only for "
        "an auditor of the running audit), `open_expenses`, `expenses_to_pay`, `open_proposals`, "
        "`changed_proposals` (the purchase changed after booking), `open_bank_transactions`, "
        "`unlinked_documents`, `drafts`, `entries_without_document` (booked and still "
        "changeable), `blocked_recurring_entries` or `overdue_months` (ended over 60 days ago and "
        "not locked)"
    )
    count: int
    path: str = Field(description="Page with exactly these, below the address of the instance")


class AccountingOverviewOut(ResponseModel):
    """The figures of the start page."""

    fiscal_year_id: uuid.UUID | None = Field(
        description="Year of today, else the newest one; `null` before the setup"
    )
    fiscal_year_name: str
    balances: list[MoneyBalanceOut] = Field(
        description="Money accounts in use, archived ones only while money lies on them "
        "or is booked for a later day"
    )
    total_balance: Decimal = Field(description="All `balance` together, up to and including today")
    total_upcoming: Decimal = Field(description="All `upcoming` together")
    sums: EntrySumsOut = Field(description="Booked in that fiscal year")
    budget_rest: Decimal | None = Field(
        description="Left of the planned expenses of that year, negative when they are exceeded; "
        "`null` without a plan, see `GET /accounting/reports/budget`"
    )
    commercial_limit: CommercialLimitOut | None = Field(
        description="`null` before the setup and for a club that is not nonprofit"
    )
    tasks: list[AccountingTaskOut] = Field(
        description="What waits, the most urgent first; nothing for a kind without any"
    )
    locked_until: date | None = Field(description="Last locked day, see `GET /accounting/locking`")
    locking_overdue_since: date | None = Field(
        description="First day of the oldest open month with entries that ended over 60 days ago"
    )
    integrity_ok: bool = Field(
        description="`false` when a check found locked entries, the log or receipts changed"
    )
    expired_fiscal_years: list[str] = Field(
        description="Names of the fiscal years nobody has to keep any more"
    )


class AccountingSearchOut(ResponseModel):
    """What a search over the books found, the newest of each kind first."""

    amount_from: Decimal | None = Field(
        description="Smallest amount that was looked for, `null` when `q` is no amount"
    )
    amount_to: Decimal | None = Field(description="Largest one, the same for an exact amount")
    entries: list[AccountingEntryOut]
    entries_total: int
    documents: list[AccountingDocumentOut]
    documents_total: int
    donations: list[DonationOut]
    donations_total: int


@router.get("/overview")
def get_accounting_overview(ctx: ApiGroupAccess, db: DbSession) -> AccountingOverviewOut:
    """Reads the figures of the start page: balances, sums of the year and what is still to do.

    :param ctx: Group context.
    :param db: Database session.
    :return: The figures.
    """
    account_id = account_scope(ctx)
    found, lock = journal.overview(db, account_id), lock_state(db, account_id)
    year = found.year
    limit = commercial_limit(db, year) if year else None
    return AccountingOverviewOut(
        fiscal_year_id=year.id if year else None,
        fiscal_year_name=year.name if year else "",
        balances=[
            MoneyBalanceOut(
                money_account_id=row.money.id,
                name=row.money.name,
                kind=row.money.kind,
                balance=row.amount,
                upcoming=row.upcoming,
            )
            for row in found.balances
        ],
        total_balance=found.total,
        total_upcoming=found.upcoming,
        sums=sums_out(found.sums),
        budget_rest=budget_report(db, year).expenses.rest if year else None,
        commercial_limit=limit and limit_out(limit),
        tasks=[
            AccountingTaskOut(
                kind=task.kind,
                count=task.count,
                path=f"/g/{ctx.group.slug}/accounting{task.path}",
            )
            for task in open_tasks(db, ctx)
        ],
        locked_until=lock.locked_until,
        locking_overdue_since=lock.overdue,
        integrity_ok=lock.intact,
        expired_fiscal_years=list(lock.expired),
    )


@router.get("/search")
def search_accounting(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=100,
            description="Text, name, number of entry, invoice or donation receipt, or an amount; "
            "`~50` also finds amounts nearby (five percent, at least one euro)",
        ),
    ],
    limit: Annotated[int, Query(ge=1, le=50, description="Hits of each kind")] = search.HITS,
) -> AccountingSearchOut:
    """Searches the entries, receipts and donations of all years.

    :param ctx: Group context.
    :param db: Database session.
    :param q: What to look for.
    :param limit: Hits of each kind.
    :return: The hits; more of a kind are in its own list with the same ``q``.
    """
    found = search.find(db, account_scope(ctx), q, limit)
    if found is None:
        return AccountingSearchOut(
            amount_from=None,
            amount_to=None,
            entries=[],
            entries_total=0,
            documents=[],
            documents_total=0,
            donations=[],
            donations_total=0,
        )
    return AccountingSearchOut(
        amount_from=found.span and found.span.low,
        amount_to=found.span and found.span.high,
        entries=[entry_out(entry) for entry in found.entries.entries],
        entries_total=found.entries.total,
        documents=[document_out(row) for row in found.documents.rows],
        documents_total=found.documents.total,
        donations=[donation_out(row) for row in found.donations.rows],
        donations_total=found.donations.total,
    )
