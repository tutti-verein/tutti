# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the proposals below ``/g/{slug}/accounting/proposals`` (#697).

Purchases and repairs of the other modules wait here until the treasurer books them, links them
with an entry that is there already or rejects them. Booking itself is the form of an entry
(``entry_routes.new_entry`` with ``?proposal=``). Whoever reads the books sees the lists, every
decision needs ``buchhaltung.buchen``. The API does the same (``proposals_api.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import AccountingProposal, ProposalStatus
from tutti.modules.buchhaltung import journal, proposal_list, proposals, sources
from tutti.modules.buchhaltung.access import AccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.entry_routes import books_path, load_entry, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.reading import read_day, read_id, read_number
from tutti.modules.buchhaltung.tax import RULES
from tutti.modules.buchhaltung.years import list_years

PAGE = "/proposals"

router = APIRouter(prefix=f"/g/{{slug}}/accounting{PAGE}", tags=["accounting"])

# Change number of the proposal the page showed
Version = Annotated[str, Form(max_length=20)]
Back = Annotated[str, Form(max_length=8)]


def load_proposal(
    db: Session, ctx: GroupContext, accounting_proposal_id: uuid.UUID
) -> AccountingProposal:
    """Loads the proposal of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param accounting_proposal_id: Id from the path.
    :return: The proposal with lines, entry and receipt.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return proposal_list.find_proposal(db, account_scope(ctx), accounting_proposal_id)
    except UnknownObjectError as error:
        raise not_found() from error


def _target(ctx: GroupContext, proposal: AccountingProposal, back: str = "") -> str:
    """Names the page a decision goes back to.

    :param ctx: Group context.
    :param proposal: The proposal.
    :param back: ``list`` when the form was on the list.
    :return: Path of the list or the proposal.
    """
    return books_path(ctx, PAGE if back == "list" else f"{PAGE}/{proposal.id}")


def caught_up_message(done: sources.CaughtUp) -> str:
    """Words the toast after looking for older purchases.

    :param done: What was found.
    :return: The text.
    """
    if done.created:
        text = ngettext(
            "%(num)s Vorschlag angelegt.", "%(num)s Vorschläge angelegt.", done.created
        ) % {"num": done.created}
    else:
        text = _("Nichts Neues gefunden.")
    if done.skipped:
        text += " " + ngettext(
            "%(num)s Kauf liegt in keinem offenen Geschäftsjahr.",
            "%(num)s Käufe liegen in keinem offenen Geschäftsjahr.",
            done.skipped,
        ) % {"num": done.skipped}
    if done.left:
        text += " " + ngettext(
            "%(num)s Kauf fehlt noch, hol ihn mit demselben Zeitraum nach.",
            "%(num)s Käufe fehlen noch, hol sie mit demselben Zeitraum nach.",
            done.left,
        ) % {"num": done.left}
    if done.failed:
        text += " " + ngettext(
            "Bei %(num)s Kauf ging etwas schief, versuch es später noch einmal.",
            "Bei %(num)s Käufen ging etwas schief, versuch es später noch einmal.",
            done.failed,
        ) % {"num": done.failed}
    return text


@router.get("", response_class=HTMLResponse)
def proposals_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    status: Annotated[str, Query(max_length=20)] = "open",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the proposals of one tab.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param status: Key of ``proposal_list.TABS``; an unknown one shows what is open.
    :param page: Page from 1.
    :return: The page; open ones come with the payment that fits best.
    """
    account_id = account_scope(ctx)
    status = status if status in proposal_list.TABS else "open"
    result = proposal_list.list_proposals(db, account_id, proposal_list.TABS[status], page)
    counts = proposal_list.count_by_status(db, account_id)
    year = journal.current_year(list_years(db, account_id))
    return render(
        request,
        ctx,
        "proposals.html",
        result=result,
        views=proposal_list.describe(db, ctx, result.rows),
        paid=proposal_list.payments(db, account_id, result.rows),
        status=status,
        counts={
            key: sum(counts.get(each, 0) for each in states)
            for key, states in proposal_list.TABS.items()
        },
        year=year,
        last_day=min(year.ends_on, today()) if year else None,
        max_reason=proposals.MAX_REASON,
        path=books_path(ctx, PAGE),
    )


@router.post("/catch-up", response_model=None)
def catch_up(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    first: Annotated[str, Form(max_length=20)] = "",
    last: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Proposes the purchases of a period that have no proposal yet.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param first: First day.
    :param last: Last day.
    :return: Redirect to the list with a toast that says how many there are.
    """
    target = books_path(ctx, PAGE)
    try:
        done = sources.catch_up(
            db,
            request.app.state.settings,
            ctx.group,
            read_day(first, "first"),
            read_day(last, "last"),
        )
    except AccountingError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(target)
    db.commit()
    flash(request, caught_up_message(done))
    return redirect_to(target)


@router.get("/{accounting_proposal_id}", response_class=HTMLResponse)
def proposal_page(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_proposal_id: uuid.UUID
) -> HTMLResponse:
    """Shows a proposal: its source, payments that fit and entries it may be part of.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_proposal_id: The proposal.
    :return: The page.
    """
    row = load_proposal(db, ctx, accounting_proposal_id)
    is_open, entry = row.status == ProposalStatus.OPEN, row.entry
    [view] = proposal_list.describe(db, ctx, [row])
    linked = {document.id for document in entry.documents} if entry else set()
    return render(
        request,
        ctx,
        "proposal.html",
        row=row,
        view=view,
        is_open=is_open,
        paid=proposal_list.payments(db, row.account_id, [row]).get(row.id, []),
        offered=proposal_list.candidates(db, row) if is_open else [],
        attachable=row.status == ProposalStatus.CHANGED
        and entry is not None
        and row.document_id is not None
        and row.document_id not in linked
        and proposals.takes_receipts(db, entry),
        max_reason=proposals.MAX_REASON,
        tax_labels={key: rule.label for key, rule in RULES.items()},
        path=books_path(ctx, f"{PAGE}/{row.id}"),
    )


@router.post("/{accounting_proposal_id}/reject", response_model=None)
def reject_proposal(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_proposal_id: uuid.UUID,
    reason: Annotated[str, Form(max_length=1000)] = "",
    version: Version = "",
    back: Back = "",
) -> RedirectResponse:
    """Rejects a proposal.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_proposal_id: The proposal.
    :param reason: Why.
    :param version: Change number the page showed.
    :param back: ``list`` to go back to the list.
    :return: Redirect with a toast.
    """
    row = load_proposal(db, ctx, accounting_proposal_id)
    return page_change(
        request,
        db,
        _target(ctx, row, back),
        lambda: proposals.reject(
            db, row.account_id, row.id, reason, ctx.user, read_number(version, "version")
        ),
        _("Vorschlag abgelehnt."),
        keep_text=True,
    )


@router.post("/{accounting_proposal_id}/reopen", response_model=None)
def reopen_proposal(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, accounting_proposal_id: uuid.UUID
) -> RedirectResponse:
    """Takes a rejection back.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_proposal_id: The proposal.
    :return: Redirect to the proposal with a toast.
    """
    row = load_proposal(db, ctx, accounting_proposal_id)
    return page_change(
        request,
        db,
        _target(ctx, row),
        lambda: proposals.reopen(db, row.account_id, row.id, ctx.user),
        _("Der Vorschlag ist wieder offen."),
    )


@router.post("/{accounting_proposal_id}/confirm", response_model=None)
def confirm_proposal(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_proposal_id: uuid.UUID,
    attach: Annotated[str, Form(max_length=8)] = "",
    version: Version = "",
) -> RedirectResponse:
    """Says that somebody has looked at a change after booking.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_proposal_id: The changed proposal.
    :param attach: Not empty to add the new receipt to the entry.
    :param version: Change number the page showed.
    :return: Redirect to the proposal with a toast.
    """
    row = load_proposal(db, ctx, accounting_proposal_id)
    return page_change(
        request,
        db,
        _target(ctx, row),
        lambda: proposals.confirm(
            db,
            ctx.group,
            row.id,
            ctx.user,
            attach=bool(attach),
            version=read_number(version, "version"),
        ),
        _("Erledigt, die Buchung bleibt wie sie ist."),
    )


@router.post("/{accounting_proposal_id}/link", response_model=None)
def link_proposal(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_proposal_id: uuid.UUID,
    entry_id: Annotated[str, Form(max_length=40)] = "",
    version: Version = "",
) -> RedirectResponse:
    """Links a proposal with an entry that is in the books already.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_proposal_id: The proposal.
    :param entry_id: The entry.
    :param version: Change number the page showed.
    :return: Redirect to the proposal with a toast.
    :raises HTTPException: 404 for a proposal or an entry of another club.
    """
    row = load_proposal(db, ctx, accounting_proposal_id)

    def change() -> None:
        """Links the two.

        :raises AccountingError: When no entry was chosen or it does not fit.
        """
        entry = load_entry(db, ctx, read_id(entry_id, "entry_id"))
        proposals.link(
            db, ctx.group, row.id, entry, ctx.user, version=read_number(version, "version")
        )

    return page_change(request, db, _target(ctx, row), change, _("Mit der Buchung verknüpft."))
