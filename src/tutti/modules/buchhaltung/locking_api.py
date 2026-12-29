# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for locking the books below ``/api/v1/g/{slug}/accounting`` (#695).

How far the books are locked, the audit log and the check that nobody changed them are open to
everybody who reads the books, so an auditor can look for themselves. Locking, closing a fiscal year
and deleting an expired one need ``buchhaltung.festschreiben``; none of it can be undone, so an
assistant may not do it (``assistant_blocked``). The reversal is at the entry (``entries_api.py``).
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.models import FiscalYearStatus
from tutti.modules.buchhaltung import audit, expiry, locking
from tutti.modules.buchhaltung.access import ApiAccountingLockAccess, books_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


class OpenMonthOut(ResponseModel):
    """A month that is not locked yet, or the rest of one."""

    starts_on: date
    ends_on: date
    entries: int = Field(description="Booked entries")
    drafts: int = Field(description="Have to be booked or deleted before locking")


class LockYearOut(ResponseModel):
    """A fiscal year and what can be done to it."""

    fiscal_year_id: uuid.UUID
    name: str
    status: FiscalYearStatus
    closed_at: datetime | None
    closable: bool = Field(
        description="Open, locked to its last day, and the year before is closed"
    )
    retain_until: date = Field(description="Last day its data has to be kept")
    deletable: bool = Field(description="The oldest year, closed, and it no longer has to be kept")


class IntegrityOut(ResponseModel):
    """What the last check of the locked books found."""

    checked_at: datetime | None = Field(description="Runs every night; `null` before the first one")
    ok: bool = Field(description="Log, locked entries and receipts are what was locked")
    first_bad_log_row: int | None = Field(description="`seq` of the first row that does not fit")
    changed_entries: list[str] = Field(description="Numbers of changed entries, at most 20")
    changed_entries_total: int
    damaged_documents: int = Field(
        description="Receipts whose file is missing or changed, see `file_error_at` of a receipt"
    )


class LockingOut(ResponseModel):
    """How far the books are locked and what is still open."""

    locked_until: date | None = Field(
        description="Last locked day. Nothing up to it can be entered, changed or deleted"
    )
    suggested_until: date | None = Field(
        description="End of the last finished month without a draft before it"
    )
    overdue_since: date | None = Field(
        description="First day of the oldest open month with entries that ended over 60 days ago"
    )
    open_months: list[OpenMonthOut] = Field(description="Up to the current one, the oldest first")
    fiscal_years: list[LockYearOut] = Field(description="The newest first")
    integrity: IntegrityOut


class LockIn(RequestModel):
    """Locking the books for good."""

    until: date = Field(description="Last day to lock, as a rule the end of a month")


class LockedOut(ResponseModel):
    """What locking did."""

    locked_entries: int
    locking: LockingOut


class IntegrityIn(RequestModel):
    """What to check besides the log and the locked entries."""

    fiscal_year_id: uuid.UUID | None = Field(
        None, description="Also compares the files of the receipts of this year; `null` for none"
    )


class ExpiredYearIn(RequestModel):
    """Confirms deleting a fiscal year."""

    confirm_name: str = Field(max_length=50, description="Name of the fiscal year")


class AuditRowOut(ResponseModel):
    """A row of the audit log."""

    seq: int = Field(description="Number of the row, without gaps")
    occurred_at: datetime
    actor_name: OptionalText = Field(description="`null` for Tutti itself")
    action: str = Field(
        description="`booked`, `updated`, `reversed`, `locked`, `period_locked`, `year_closed`, "
        "`year_deleted`, `retention_lifted`, `retention_restored`, "
        "`second_approval_changed`, `vat_status_changed`, `donation_setup_changed`, "
        "`donation_signature_stored`, "
        "`donation_signature_removed`, `receipt_issued`, `receipt_cancelled`, "
        "`audit_started`, `audit_deleted`, `audit_closed`, `bank_matched`, `bank_released`, "
        "`books_renamed`, `books_imported`, `imported`"
    )
    object_kind: str = Field(
        description="`buchhaltung.entry`, `buchhaltung.document`, `buchhaltung.fiscal_year`, "
        "`buchhaltung.donation_receipt`, `buchhaltung.audit` or `buchhaltung.books`"
    )
    object_id: uuid.UUID | None
    label: str = Field(description="What people know it by, e.g. the number of the entry")
    data: dict[str, Any] = Field(
        description="Details per action, for `updated` the `changes`. Keys may be added, ignore "
        "unknown ones"
    )
    hash: str = Field(description="SHA-256 over the row and the hash of the row before")


class AuditLogOut(PageOut[AuditRowOut]):
    """One page of the audit log, the newest row first."""


def integrity_out(state: locking.LockState) -> IntegrityOut:
    """Builds the result of the last check for an answer.

    :param state: State of the locking.
    :return: The answer.
    """
    findings = state.findings or {}
    return IntegrityOut(
        checked_at=state.checked_at,
        ok=state.intact,
        first_bad_log_row=findings.get("chain"),
        changed_entries=findings.get("entries", []),
        changed_entries_total=findings.get("count", 0),
        damaged_documents=state.damaged,
    )


def locking_out(db: DbSession, books_id: uuid.UUID) -> LockingOut:
    """Builds the state of the locking for an answer.

    :param db: Database session.
    :param books_id: The books.
    :return: The answer.
    """
    state = locking.lock_state(db, books_id)
    months = locking.open_months(db, books_id)
    return LockingOut(
        locked_until=state.locked_until,
        suggested_until=locking.suggested_day(months),
        overdue_since=state.overdue,
        open_months=[OpenMonthOut(**vars(month)) for month in months],
        fiscal_years=[
            LockYearOut(
                fiscal_year_id=row.year.id,
                name=row.year.name,
                status=row.year.status,
                closed_at=row.year.closed_at,
                closable=row.closable,
                retain_until=row.retain_until,
                deletable=row.deletable,
            )
            for row in locking.year_rows(db, books_id)
        ],
        integrity=integrity_out(state),
    )


@router.get("/locking")
def get_locking(ctx: ApiGroupAccess, db: DbSession) -> LockingOut:
    """Reads how far the books are locked, what is open and what the last check found.

    :param ctx: Group context.
    :param db: Database session.
    :return: The state.
    """
    return locking_out(db, books_scope(ctx))


@router.post("/locking")
def lock_books_api(
    request: Request, ctx: ApiAccountingLockAccess, db: DbSession, body: LockIn
) -> LockedOut:
    """Locks everything booked up to a day for good.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.festschreiben``.
    :param db: Database session.
    :param body: The day.
    :return: How many entries were locked and the new state.
    """
    with api_change(db, names={"day": "until"}):
        count = locking.lock_until(db, request.app.state.settings, ctx.group, body.until)
    return LockedOut(locked_entries=count, locking=locking_out(db, books_scope(ctx)))


@router.post("/integrity")
def check_integrity_api(
    request: Request, ctx: ApiGroupAccess, db: DbSession, body: IntegrityIn
) -> IntegrityOut:
    """Checks the audit log, the locked entries and on request the files of a fiscal year.

    :param request: Current request.
    :param ctx: Group context; reading is enough, only the result is stored.
    :param db: Database session.
    :param body: Fiscal year whose receipts are compared.
    :return: What was found.
    """
    enforce(request, "books_check", str(ctx.user.id))
    books_id = books_scope(ctx)
    with api_change(db):
        locking.check_integrity(db, request.app.state.settings, books_id, body.fiscal_year_id)
    return integrity_out(locking.lock_state(db, books_id))


@router.get("/audit-log")
def get_audit_log(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    object_id: Annotated[
        uuid.UUID | None, Query(description="Only rows about this entry, receipt or fiscal year")
    ] = None,
) -> AuditLogOut:
    """Lists the audit log of the books, the newest row first.

    :param ctx: Group context.
    :param db: Database session.
    :param paging: Wanted page.
    :param object_id: Id of the object.
    :return: The page.
    """
    found = audit.list_log(
        db, books_scope(ctx), object_id=object_id, page=paging.page, page_size=paging.per_page
    )
    return AuditLogOut(
        **paging.of(
            found.rows,
            found.total,
            lambda row: AuditRowOut(
                **{name: getattr(row, name) for name in AuditRowOut.model_fields}
            ),
        ),
    )


@router.post("/setup/fiscal-years/{fiscal_year_id}/close")
def close_fiscal_year_api(
    ctx: ApiAccountingLockAccess, db: DbSession, fiscal_year_id: uuid.UUID
) -> LockingOut:
    """Closes a fiscal year for good and carries its balances over to the next one.

    :param ctx: Group context with ``buchhaltung.festschreiben``.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :return: The new state.
    """
    with api_change(db):
        locking.close_year(db, ctx.group, fiscal_year_id, ctx.user)
    return locking_out(db, books_scope(ctx))


@router.post(
    "/setup/fiscal-years/{fiscal_year_id}/delete-expired", status_code=status.HTTP_204_NO_CONTENT
)
def delete_expired_year_api(
    request: Request,
    ctx: ApiAccountingLockAccess,
    db: DbSession,
    fiscal_year_id: uuid.UUID,
    body: ExpiredYearIn,
) -> Response:
    """Deletes the oldest fiscal year with its entries and receipts once nobody has to keep it.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.festschreiben``.
    :param db: Database session.
    :param fiscal_year_id: Id of the year.
    :param body: Its name as confirmation.
    :return: Empty answer.
    """
    with api_change(db):
        expiry.delete_expired_year(
            db,
            request.app.state.settings,
            books_scope(ctx),
            fiscal_year_id,
            body.confirm_name,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
