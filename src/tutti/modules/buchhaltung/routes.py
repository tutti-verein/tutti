# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the module "Buchhaltung" below ``/g/{slug}/accounting``.

Only the start page and the search are here (#705). The start page leads through the setup until
entries can be made (#693) and shows what is still to do and what lies on the money accounts. The
pages of the setup are in ``setup_routes.py``, the entries in ``entry_routes.py``, the receipts in
``document_routes.py``, locking and audit log in ``locking_routes.py``, the statements of the bank
in ``bank_routes.py``, the proposals of other modules in ``proposal_routes.py``, plan and actual in
``budget_routes.py``, the audit of the books in ``audit_routes.py``. Reading needs the read
permission of the module (checked by the registry), so a plain member gets 403 and a group with the
module off 404.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.modules.buchhaltung import journal, labels, search
from tutti.modules.buchhaltung.access import SETUP, WRITE, account_scope
from tutti.modules.buchhaltung.amount_search import NEAR_SIGN
from tutti.modules.buchhaltung.locking import lock_state
from tutti.modules.buchhaltung.sphere_report import commercial_limit
from tutti.modules.buchhaltung.start import checklist
from tutti.modules.buchhaltung.stats import figures_of
from tutti.modules.buchhaltung.todo import open_tasks
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])


@router.get("", response_class=HTMLResponse)
def accounting_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of the bookkeeping.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :return: Rendered page with the open steps of the setup and the figures of the books.
    """
    account_id = account_scope(ctx)
    books = journal.overview(db, account_id)
    limit = commercial_limit(db, books.year) if books.year else None
    return templates.TemplateResponse(
        request,
        "buchhaltung/index.html",
        {
            "ctx": ctx,
            "steps": checklist(db, account_id),
            "lock": lock_state(db, account_id),
            "tasks": open_tasks(db, ctx),
            "books": books,
            "figures": figures_of(db, books.year, limit) if books.year else [],
            "limit": limit,
            "base": f"/g/{ctx.group.slug}/accounting",
            "labels": labels,
            "can_edit": ctx.can(SETUP),
            "can_write": ctx.can(WRITE),
        },
    )


@router.get("/search", response_class=HTMLResponse)
def accounting_search(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=100)] = "",
) -> HTMLResponse:
    """Searches the entries, receipts and donations of all years.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param q: What to look for.
    :return: The page with the newest hits of each kind and links to the full lists.
    """
    found = search.find(db, account_scope(ctx), q)
    return templates.TemplateResponse(
        request,
        "buchhaltung/search.html",
        {
            "ctx": ctx,
            "q": q.strip(),
            "found": found,
            # Only offered for an exact amount
            "nearby": found.span.around() if found and found.span and found.span.exact else None,
            "near_sign": NEAR_SIGN,
            "base": f"/g/{ctx.group.slug}/accounting",
            "labels": labels,
        },
    )
