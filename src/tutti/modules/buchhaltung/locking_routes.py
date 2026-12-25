# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages for locking the books below ``/g/{slug}/accounting/locking`` (#695).

One page shows how far the books are locked, the open months, the fiscal years and what the last
check found; another the audit log. Everybody who reads the books sees both and may start the check.
Locking, closing a year and deleting an expired one need ``buchhaltung.festschreiben``. The API does
the same things (``locking_api.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import AccountingEntry
from tutti.modules.buchhaltung import audit, expiry, labels, locking
from tutti.modules.buchhaltung.access import LOCK, AccountingLockAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.history import (
    DOCUMENT_HISTORY_KIND,
    DOCUMENT_KIND,
    DONATION_SETUP_KIND,
    ENTRY_HISTORY_KIND,
    ENTRY_KIND,
)
from tutti.modules.buchhaltung.reading import read_day, read_id
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting/locking", tags=["accounting"])

Short = Annotated[str, Form(max_length=100)]


def locking_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the locking.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting/locking…``.
    """
    return f"/g/{ctx.group.slug}/accounting/locking{page}"


@router.get("", response_class=HTMLResponse)
def locking_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    overdue: Annotated[str, Query(max_length=8)] = "",
) -> HTMLResponse:
    """Shows how far the books are locked and what is still open.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param overdue: Not empty to list only the months that should have been locked long ago.
    :return: The page.
    """
    account_id = account_scope(ctx)
    months = locking.open_months(db, account_id)
    return templates.TemplateResponse(
        request,
        "buchhaltung/locking.html",
        {
            "ctx": ctx,
            "base": locking_path(ctx),
            "books": f"/g/{ctx.group.slug}/accounting",
            "state": locking.lock_state(db, account_id),
            "months": months,
            "overdue": bool(overdue),
            "suggested": locking.suggested_day(months),
            "years": locking.year_rows(db, account_id),
            "can_lock": ctx.can(LOCK),
            "labels": labels,
        },
    )


@router.post("", response_model=None)
def lock_books(
    request: Request, ctx: AccountingLockAccess, db: DbSession, day: Short = ""
) -> RedirectResponse:
    """Locks everything booked up to a day for good.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.festschreiben``.
    :param db: Database session of the request.
    :param day: Last day to lock.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        locking_path(ctx),
        lambda: locking.lock_until(db, request.app.state.settings, ctx.group, read_day(day, "day")),
        _("Festgeschrieben."),
    )


@router.post("/check", response_model=None)
def check_books(
    request: Request, ctx: GroupAccess, db: DbSession, fiscal_year_id: Short = ""
) -> RedirectResponse:
    """Checks the audit log, the locked entries and on request the files of a fiscal year.

    :param request: Current request.
    :param ctx: Group context; reading is enough, only the result is stored.
    :param db: Database session of the request.
    :param fiscal_year_id: Fiscal year whose receipts are compared, empty for none.
    :return: Redirect to the page, which shows the result.
    """
    enforce(request, "books_check", str(ctx.user.id))
    return page_change(
        request,
        db,
        locking_path(ctx),
        lambda: locking.check_integrity(
            db,
            request.app.state.settings,
            account_scope(ctx),
            read_id(fiscal_year_id, "fiscal_year_id") if fiscal_year_id else None,
        ),
        _("Prüfung abgeschlossen."),
    )


@router.post("/fiscal-years/{fiscal_year_id}/close", response_model=None)
def close_year(
    request: Request, ctx: AccountingLockAccess, db: DbSession, fiscal_year_id: uuid.UUID
) -> RedirectResponse:
    """Closes a fiscal year for good.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.festschreiben``.
    :param db: Database session of the request.
    :param fiscal_year_id: The year.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        locking_path(ctx),
        lambda: locking.close_year(db, ctx.group, fiscal_year_id, ctx.user),
        _("Geschäftsjahr abgeschlossen."),
    )


@router.post("/fiscal-years/{fiscal_year_id}/delete", response_model=None)
def delete_year(
    request: Request,
    ctx: AccountingLockAccess,
    db: DbSession,
    fiscal_year_id: uuid.UUID,
    confirm_name: Short = "",
) -> RedirectResponse:
    """Deletes the oldest fiscal year once nobody has to keep it any more.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.festschreiben``.
    :param db: Database session of the request.
    :param fiscal_year_id: The year.
    :param confirm_name: Its name as confirmation.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        locking_path(ctx),
        lambda: expiry.delete_expired_year(
            db, request.app.state.settings, account_scope(ctx), fiscal_year_id, confirm_name
        ),
        _("Geschäftsjahr gelöscht."),
    )


@router.get("/log", response_class=HTMLResponse)
def log_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
) -> HTMLResponse:
    """Shows the audit log.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param page: Page from 1.
    :return: The page.
    """
    log = audit.list_log(db, account_scope(ctx), page=page)
    # Rows outlive the entries of an expired fiscal year, those get no link
    entry_ids = {row.object_id for row in log.rows if row.object_kind == ENTRY_KIND}
    linked = set(
        db.scalars(
            select(AccountingEntry.id).where(
                AccountingEntry.account_id == account_scope(ctx),
                AccountingEntry.id.in_(entry_ids),
            )
        )
    )
    return templates.TemplateResponse(
        request,
        "buchhaltung/audit_log.html",
        {
            "ctx": ctx,
            "base": locking_path(ctx),
            "books": f"/g/{ctx.group.slug}/accounting",
            "log": log,
            "linked": linked,
            "actions": audit.ACTIONS,
            "kinds": {
                ENTRY_KIND: ENTRY_HISTORY_KIND,
                DOCUMENT_KIND: DOCUMENT_HISTORY_KIND,
                audit.BOOKS_KIND: DONATION_SETUP_KIND,
            },
            "notices": labels.NOTICE_KINDS,
            "vat_labels": labels.VAT_STATUSES,
        },
    )
