# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the entries below ``/g/{slug}/accounting`` (#694).

Journal with filters and sums, a page per entry, the form for a new, copied or changed entry and
the ledger of a money account. Reading needs the read permission of the module (checked by the
registry), every change ``buchhaltung.buchen``. The form is a page: a refused one is shown again
with what was typed (``entry_form.py``), and its uploads are stored before anything else, so a
photo is never taken twice because of a wrong amount. The API does the same (``entries_api.py``).
"""

import uuid
from contextlib import suppress
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.date_limits import day_problem
from tutti.db import DbSession
from tutti.error_codes import is_outdated
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, format_day
from tutti.models import (
    AccountingBankTransaction,
    AccountingDocumentKind,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingProposal,
    BankTransactionStatus,
    EntryDirection,
    EntryStatus,
    LedgerKind,
    Sphere,
)
from tutti.modules.buchhaltung import (
    audit_texts,
    bank_matching,
    bank_rules,
    donations,
    entries,
    entry_form,
    journal,
    labels,
    proposal_list,
    proposals,
    reversal,
)
from tutti.modules.buchhaltung.access import (
    AUDIT,
    WRITE,
    AccountingWriteAccess,
    account_scope,
    book_group_ids,
)
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.audit_view import entry_audit
from tutti.modules.buchhaltung.audits import MAX_TEXT, label_of, notes_of
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.document_routes import load_document, store_uploads
from tutti.modules.buchhaltung.documents import DocumentValues
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.ledgers import ledger_accounts
from tutti.modules.buchhaltung.money_accounts import find_money_account, list_money_accounts
from tutti.modules.buchhaltung.reading import read_amount, read_day, read_id, read_number
from tutti.modules.buchhaltung.tax import RULES
from tutti.modules.buchhaltung.years import list_years
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])

Param = Annotated[str, Query(max_length=100)]
FormValues = Annotated[entry_form.EntryForm, Depends(entry_form.posted_form)]
Uploads = Annotated[list[UploadFile], Depends(entry_form.posted_files)]


def books_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the books.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash.
    :return: ``/g/<slug>/accounting…``.
    """
    return f"/g/{ctx.group.slug}/accounting{page}"


def render(
    request: Request, ctx: GroupContext, name: str, status_code: int = 200, **values: object
) -> HTMLResponse:
    """Renders a page of the entries.

    :param request: Current request.
    :param ctx: Group context.
    :param name: File name of the template.
    :param status_code: Status of the answer.
    :param values: Values of the page.
    :return: The page; buttons to change something only show for whoever may.
    """
    return templates.TemplateResponse(
        request,
        f"buchhaltung/{name}",
        {
            "ctx": ctx,
            "base": books_path(ctx),
            "can_write": ctx.can(WRITE),
            "labels": labels,
            "tax_labels": {key: rule.label for key, rule in RULES.items()},
            **values,
        },
        status_code=status_code,
    )


def load_entry(db: Session, ctx: GroupContext, accounting_entry_id: uuid.UUID) -> AccountingEntry:
    """Loads the entry of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param accounting_entry_id: Id from the path.
    :return: The entry with lines and receipts.
    :raises HTTPException: 404 for an entry of another club.
    """
    try:
        return journal.find_entry(db, account_scope(ctx), accounting_entry_id)
    except UnknownObjectError as error:
        raise not_found() from error


def changeable(entry: AccountingEntry) -> bool:
    """Tells whether an entry can still be changed in the form.

    :param entry: Entry loaded with ``journal.loaded``.
    :return: ``False`` for a locked or reversed entry and for a reversal.
    """
    return not (entry.locked_at or entry.reversal_of_id or entry.reversed_by)


# ---- journal -------------------------------------------------------------------------------


def choice(kind: type, text: str) -> object | None:
    """Reads a value of a filter; anything unknown does not filter.

    :param kind: Enumeration, ``uuid.UUID`` or ``date.fromisoformat``.
    :param text: Text of the query.
    :return: The value or ``None``.
    """
    with suppress(ValueError):
        return kind(text) if text else None
    return None


def _period(
    years: list[AccountingFiscalYear], chosen: str, starts_on: str, ends_on: str
) -> tuple[str, date | None, date | None]:
    """Finds the days the journal shows.

    :param years: Fiscal years, the newest first.
    :param chosen: Id of a year, ``all`` or empty.
    :param starts_on: First day of the query.
    :param ends_on: Last day of the query.
    :return: Value of the select, first and last day. Without a choice it is the current fiscal
        year, unless days are given: they count alone.
    """
    first, last = choice(date.fromisoformat, starts_on), choice(date.fromisoformat, ends_on)
    year = next((row for row in years if str(row.id) == chosen), None)
    if year is None and chosen != "all" and not (first or last):
        year = journal.current_year(years)
    if year is None:
        return "all", first, last
    return (
        str(year.id),
        max(first, year.starts_on) if first else year.starts_on,
        min(last, year.ends_on) if last else year.ends_on,
    )


@router.get("/entries", response_class=HTMLResponse)
def journal_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Param = "",
    year: Param = "",
    starts_on: Param = "",
    ends_on: Param = "",
    money: Param = "",
    ledger: Param = "",
    center: Param = "",
    sphere: Param = "",
    direction: Param = "",
    status: Param = "",
    without_document: Param = "",
    tax_misfit: Param = "",
    changeable: Param = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Shows the entries that match the filters with their sums.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param q: Search text.
    :param year: Id of a fiscal year or ``all``; the current one without it.
    :param starts_on: First day.
    :param ends_on: Last day.
    :param money: Money account.
    :param ledger: Ledger account.
    :param center: Cost center.
    :param sphere: Sphere, ``none`` for lines without one.
    :param direction: Income, expense or transfer.
    :param status: Draft or booked.
    :param without_document: Not empty for entries without a receipt.
    :param tax_misfit: Not empty for entries whose tax key does not fit the VAT status.
    :param changeable: Not empty for entries that can still be changed.
    :param page: Page from 1.
    :return: The page.
    """
    account_id = account_scope(ctx)
    years = list_years(db, account_id)
    shown_year, first, last = _period(years, year, starts_on, ends_on)
    wanted = journal.EntryFilter(
        text=q,
        starts_on=first,
        ends_on=last,
        money_account_id=choice(uuid.UUID, money),
        ledger_account_id=choice(uuid.UUID, ledger),
        cost_center_id=choice(uuid.UUID, center),
        sphere=choice(Sphere, sphere),
        without_sphere=sphere == journal.NO_SPHERE,
        direction=choice(EntryDirection, direction),
        status=choice(EntryStatus, status),
        without_document=bool(without_document),
        tax_misfit=bool(tax_misfit),
        changeable=bool(changeable),
    )
    more = {
        "starts_on": starts_on,
        "ends_on": ends_on,
        "ledger": ledger,
        "center": center,
        "sphere": sphere,
        "direction": direction,
        "without_document": without_document and "1",
        "tax_misfit": tax_misfit and "1",
        "changeable": changeable and "1",
    }
    filters = {"q": q.strip(), "money": money, "status": status, **more}
    filters = {name: value for name, value in filters.items() if value}
    return render(
        request,
        ctx,
        "entries.html",
        result=journal.list_entries(db, account_id, wanted, page),
        wanted=wanted,
        years=years,
        shown_year=shown_year,
        filters=filters,
        more=any(more.values()),
        query=urlencode({"year": shown_year, **filters}),
        money_rows=[row.money for row in list_money_accounts(db, account_id)],
        ledger_rows=[
            row for row in ledger_accounts(db, account_id) if row.kind != LedgerKind.MONEY
        ],
        center_rows=[row.center for row in list_cost_centers(db, account_id)],
    )


# ---- form ----------------------------------------------------------------------------------


def _transaction(
    db: Session, ctx: GroupContext, form: entry_form.EntryForm
) -> AccountingBankTransaction | None:
    """Loads the transaction of the bank a new entry is made from.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The form.
    :return: The transaction, ``None`` for an entry without one.
    :raises HTTPException: 404 for one of another club.
    """
    if not form.transaction_id:
        return None
    try:
        return bank_matching.find_transaction(
            db, account_scope(ctx), read_id(form.transaction_id, "transaction_id")
        )
    except AccountingError as error:
        raise not_found() from error


def _proposals(
    db: Session, ctx: GroupContext, form: entry_form.EntryForm
) -> list[AccountingProposal]:
    """Loads the open proposals a new entry covers.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The form.
    :return: The one it is made from first; one that is done meanwhile is left out.
    """
    wanted = [choice(uuid.UUID, each) for each in (form.proposal_id, *form.also_id) if each]
    found = [proposals.find_open(db, account_scope(ctx), each) for each in wanted if each]
    return [each for each in found if each is not None]


def _other_total(form: entry_form.EntryForm, rows: list[AccountingProposal]) -> Decimal | None:
    """Compares the amount of the form with that of the purchases it covers.

    :param form: The form.
    :param rows: Their proposals.
    :return: The sum of the purchases when it is another one, e.g. because a purchase was changed
        after the entry that is being corrected.
    """
    total = sum((row.amount for row in rows), Decimal())
    with suppress(AccountingError):
        if rows and form.amount and read_amount(form.amount, "") != total:
            return total
    return None


def _form_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: entry_form.EntryForm,
    entry: AccountingEntry | None = None,
    error: AccountingError | None = None,
) -> HTMLResponse:
    """Renders the form of an entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What the fields show.
    :param entry: The entry to change, ``None`` for a new one.
    :param error: Why the form was refused.
    :return: The page, with the status of the refusal.
    """
    transaction = None if entry else _transaction(db, ctx, form)
    waiting = [] if entry else _proposals(db, ctx, form)
    if form.also_id:
        # What is still open, as it is now: the page shows it with its amount, so the next try
        # stands on what somebody saw
        others = [row for row in waiting if str(row.id) != form.proposal_id]
        form = replace(
            form,
            also_id=[str(row.id) for row in others],
            also_version=[str(row.change_seq) for row in others],
        )
    return render(
        request,
        ctx,
        "entry_form.html",
        error.status if error else 200,
        form=form,
        entry=entry,
        errors=entry_form.errors_of(form, error),
        outdated=bool(entry and error and is_outdated(error)),
        choices=entry_form.choices(db, account_scope(ctx), form, entry, transaction=transaction),
        limits=entries.TEXT_LIMITS,
        transaction=transaction,
        views=proposal_list.describe(db, ctx, waiting),
        other_total=_other_total(form, waiting),
        max_rule_text=bank_rules.TEXT_LENGTH,
    )


def _upload_values(form: entry_form.EntryForm, count: int) -> DocumentValues:
    """Guesses what is known about the receipts uploaded with an entry.

    :param form: The form.
    :param count: How many files come with it.
    :return: Date and issuer of the form, the amount for a single file; whatever cannot be read is
        left out, so is a day of a year that cannot be meant; the form itself is checked afterwards.
    """
    day = amount = None
    with suppress(AccountingError):
        day = read_day(form.document_date, "")
    if day is not None and day_problem(day):
        day = None
    with suppress(AccountingError):
        amount = read_amount(form.amount, "") if count == 1 else None
    if amount is not None and not (0 < amount < 10**7 and amount == round(amount, 2)):
        amount = None
    return DocumentValues(
        AccountingDocumentKind.INVOICE, day, amount, form.counterparty.strip()[:200]
    )


def _create(
    request: Request, ctx: GroupContext, db: Session, form: entry_form.EntryForm
) -> AccountingEntry:
    """Creates the entry of the form, assigns its transaction and remembers how it was booked.

    :param request: Current request, for the key of the bank data.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: The form.
    :return: The draft, flushed.
    :raises AccountingError: When something is not allowed.
    """
    values = entry_form.read_entry(form)
    transaction = _transaction(db, ctx, form)
    entry = bank_matching.create_entry(
        db,
        ctx.group,
        values,
        ctx.user,
        [transaction.id] if transaction else [],
        read_id(form.proposal_id, "proposal_id") if form.proposal_id else None,
        read_number(form.proposal_version, "proposal_id") if form.proposal_version else None,
    )
    if len(form.also_id) != len(form.also_version):
        raise UnknownObjectError
    for each, seen in zip(form.also_id, form.also_version, strict=True):
        # One that was booked elsewhere or changed is refused, its amount is part of this entry
        proposals.link(
            db,
            ctx.group,
            read_id(each, "proposal_id"),
            entry,
            ctx.user,
            attach=False,
            version=read_number(seen, "proposal_id"),
        )
    if transaction and form.remember and values.lines:
        if form.remember == "text" and not form.remember_text.strip():
            raise AccountingError(_("Bitte gib den Suchtext der Regel ein."), field="remember_text")
        bank_rules.remember(
            db,
            request.app.state.settings,
            transaction,
            values.lines[0].ledger_account_id,
            values.lines[0].cost_center_id,
            form.remember_text if form.remember == "text" else "",
        )
    return entry


def _save(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: entry_form.EntryForm,
    uploads: list[UploadFile],
    book: bool,
    entry: AccountingEntry | None = None,
) -> HTMLResponse | RedirectResponse:
    """Saves the form: receipts first, then the entry, then books it when asked for.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param form: What was typed.
    :param uploads: New receipts.
    :param book: Whether to book it at once; a refusal then saves only the receipts.
    :param entry: The entry to change, ``None`` for a new one.
    :return: Redirect to the entry, or the form again with the reason.
    """
    entry_id = entry.id if entry else None
    values = _upload_values(form, len(uploads))
    stored, problems = store_uploads(request, ctx, db, uploads, values)
    form = replace(form, document_ids=[*form.document_ids, *(str(row.id) for row in stored)])
    try:
        if problems:
            raise AccountingError(" ".join(problems), field="files")
        if entry_id is None:
            entry = _create(request, ctx, db, form)
        else:
            new = entry_form.read_entry(form)
            entry = load_entry(db, ctx, entry_id)
            version = read_number(form.version, "version")
            entry = entries.update_entry(db, ctx.group, entry, new, version)
        if book:
            entry = entries.book_entry(db, ctx.group, entry, ctx.user)
    except UnknownObjectError as error:
        db.rollback()
        raise not_found() from error
    except AccountingError as error:
        db.rollback()
        current = load_entry(db, ctx, entry_id) if entry_id else None
        return _form_page(request, ctx, db, form, current, error)
    db.commit()
    message = _("Gespeichert.")
    if book:
        message = _("Gebucht als %(number)s.") % {"number": entry.display_number}
    elif entry.status == EntryStatus.DRAFT:
        message = _("Entwurf gespeichert.")
    flash(request, message)
    if entry.booked_on > today():
        # Allowed, but mostly a slip: the balances of the start page leave it out until then
        flash(
            request,
            _("Das Datum %(day)s liegt in der Zukunft. Im Bestand zählt die Buchung erst dann.")
            % {"day": format_day(entry.booked_on)},
            "warning",
        )
    if entry_id is None and form.transaction_id:
        # On with the next transaction of the bank
        return redirect_to(books_path(ctx, "/bank"))
    if entry_id is None and form.proposal_id:
        return redirect_to(books_path(ctx, "/proposals"))
    return redirect_to(books_path(ctx, f"/entries/{entry.id}"))


@router.get("/entries/new", response_class=HTMLResponse, response_model=None)
def new_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    copy: uuid.UUID | None = None,
    correct: uuid.UUID | None = None,
    document: uuid.UUID | None = None,
    transaction: uuid.UUID | None = None,
    proposal: uuid.UUID | None = None,
) -> HTMLResponse | RedirectResponse:
    """Shows the form for a new entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param copy: Entry to start from, without its days, numbers and receipts.
    :param correct: Reversed entry to enter again, with its days and receipts.
    :param document: Receipt to start from.
    :param transaction: Transaction of the bank to start from.
    :param proposal: Proposal of another module to start from, or the one the transaction pays.
    :return: The form, or a redirect when transaction or proposal are done already.
    """
    if transaction:
        row = _transaction(db, ctx, entry_form.EntryForm(transaction_id=str(transaction)))
        if row.status != BankTransactionStatus.OPEN:
            flash(request, _("Dieser Umsatz ist schon zugeordnet."), "danger", refused=False)
            return redirect_to(books_path(ctx, f"/bank/transactions/{row.id}"))
        form = entry_form.transaction_form(
            row,
            bank_rules.rule_for(db, request.app.state.settings, row),
            proposals.find_open(db, account_scope(ctx), proposal) if proposal else None,
        )
    elif proposal:
        waiting = proposals.find_open(db, account_scope(ctx), proposal)
        if waiting is None:
            flash(request, _("Dieser Vorschlag ist schon erledigt."), "danger", refused=False)
            return redirect_to(books_path(ctx, "/proposals"))
        form = entry_form.proposal_form(db, waiting)
    elif correct:
        form = entry_form.correction_of(db, load_entry(db, ctx, correct))
    elif copy:
        form = entry_form.copy_of(db, load_entry(db, ctx, copy))
    else:
        row = load_document(db, ctx, document) if document else None
        form = entry_form.new_form(db, account_scope(ctx), row.document if row else None)
    return _form_page(request, ctx, db, form)


@router.post("/entries", response_model=None)
def add_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    form: FormValues,
    uploads: Uploads,
    book: Annotated[str, Form(max_length=8)] = "",
) -> HTMLResponse | RedirectResponse:
    """Creates a draft or books at once.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param form: The form.
    :param uploads: New receipts.
    :param book: Not empty when the button "Buchen" was used.
    :return: Redirect to the entry, or the form again.
    """
    return _save(request, ctx, db, form, uploads, bool(book))


@router.get("/entries/{accounting_entry_id}/edit", response_class=HTMLResponse, response_model=None)
def edit_entry(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, accounting_entry_id: uuid.UUID
) -> HTMLResponse | RedirectResponse:
    """Shows the form of an entry.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :return: The form, or a redirect to the entry when it cannot be changed any more.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    if not changeable(entry):
        flash(request, _("Diese Buchung lässt sich nicht mehr ändern."), "danger", refused=False)
        return redirect_to(books_path(ctx, f"/entries/{entry.id}"))
    return _form_page(request, ctx, db, entry_form.form_of(db, entry), entry)


@router.post("/entries/{accounting_entry_id}", response_model=None)
def change_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_entry_id: uuid.UUID,
    form: FormValues,
    uploads: Uploads,
    book: Annotated[str, Form(max_length=8)] = "",
) -> HTMLResponse | RedirectResponse:
    """Changes an entry, and books a draft when asked for.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :param form: The form.
    :param uploads: New receipts.
    :param book: Not empty when the button "Buchen" was used.
    :return: Redirect to the entry, or the form again.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    return _save(request, ctx, db, form, uploads, bool(book), entry)


# ---- entry ---------------------------------------------------------------------------------


@router.get("/entries/{accounting_entry_id}", response_class=HTMLResponse)
def entry_page(
    request: Request, ctx: GroupAccess, db: DbSession, accounting_entry_id: uuid.UUID
) -> HTMLResponse:
    """Shows an entry with its lines and receipts.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :return: The page.
    """
    return render_entry(request, ctx, db, load_entry(db, ctx, accounting_entry_id))


def render_entry(
    request: Request,
    ctx: GroupContext,
    db: Session,
    entry: AccountingEntry,
    audit_error: AccountingError | None = None,
    audit_text: str = "",
    audit_seen: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page of an entry, also for a refused form of the audit on it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param entry: The entry.
    :param audit_error: Why a note or an answer was refused.
    :param audit_text: What was typed there, shown again.
    :param audit_seen: State the refused form was made on, by the names of its fields; None for the
        state of now.
    :return: The page, with the status of the refusal.
    """
    return render(
        request,
        ctx,
        "entry.html",
        audit_error.status if audit_error else 200,
        entry=entry,
        audit_error=str(audit_error) if audit_error else "",
        audit_text=audit_text,
        audit_seen=audit_seen or {},
        audit=entry_audit(
            db, entry, ctx.user.id, can_audit=ctx.can(AUDIT), can_write=ctx.can(WRITE)
        ),
        mark_states=audit_texts.MARK_STATES,
        note_kinds=audit_texts.NOTE_KINDS,
        notes_of=notes_of,
        label_of=label_of,
        max_audit_text=MAX_TEXT,
        sources=proposal_list.describe(db, ctx, entry.proposals),
        gifts=donations.list_donations(db, entry.account_id, entry_id=entry.id).rows,
        donatable=ctx.can(WRITE) and donations.suits(db, entry),
        draft=entry.status == EntryStatus.DRAFT,
        editable=ctx.can(WRITE) and changeable(entry),
        reversible=ctx.can(WRITE)
        and entry.status == EntryStatus.BOOKED
        and not entry.reversal_of_id
        and not entry.reversed_by,
        # The day of the reversal: today, for a later entry its own
        reversal_day=max(today(), entry.booked_on),
        max_reversal_reason=reversal.MAX_REASON,
        max_reason=entries.TEXT_LIMITS["no_document_reason"],
    )


@router.post("/entries/{accounting_entry_id}/book", response_model=None)
def book_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_entry_id: uuid.UUID,
    version: Annotated[str, Form(max_length=20)] = "",
    no_document_reason: Annotated[str, Form(max_length=1000)] = "",
) -> RedirectResponse:
    """Books a draft.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :param version: Version the page showed.
    :param no_document_reason: Why there is no receipt.
    :return: Redirect to the entry with a toast.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    return page_change(
        request,
        db,
        books_path(ctx, f"/entries/{entry.id}"),
        lambda: entries.book_entry(
            db,
            ctx.group,
            entry,
            ctx.user,
            read_number(version, "version"),
            no_document_reason=no_document_reason,
        ),
        _("Gebucht."),
        # The dialog of an entry with a receipt asks for no text
        keep_text=bool(no_document_reason.strip()),
    )


@router.post("/entries/{accounting_entry_id}/delete", response_model=None)
def delete_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_entry_id: uuid.UUID,
    version: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Deletes a draft; its receipts go back to the inbox.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :param version: Version the page showed.
    :return: Redirect to the journal with a toast.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    return page_change(
        request,
        db,
        books_path(ctx, "/entries"),
        lambda: entries.delete_draft(db, ctx.group, entry, read_number(version, "version")),
        _("Entwurf gelöscht."),
    )


@router.post("/entries/{accounting_entry_id}/reverse", response_model=None)
def reverse_entry(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_entry_id: uuid.UUID,
    version: Annotated[str, Form(max_length=20)] = "",
    booked_on: Annotated[str, Form(max_length=20)] = "",
    reason: Annotated[str, Form(max_length=1000)] = "",
) -> RedirectResponse:
    """Takes a booked entry back with a reversal.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :param version: Version the page showed.
    :param booked_on: Day of the reversal.
    :param reason: Why.
    :return: Redirect to the entry, which offers to enter the right one.
    """
    entry = load_entry(db, ctx, accounting_entry_id)
    return page_change(
        request,
        db,
        books_path(ctx, f"/entries/{entry.id}"),
        lambda: reversal.reverse_entry(
            db,
            ctx.group,
            entry,
            read_day(booked_on, "booked_on"),
            reason,
            ctx.user,
            read_number(version, "version"),
        ),
        _("Storniert."),
        keep_text=True,
    )


@router.get("/entries/{accounting_entry_id}/history", response_class=HTMLResponse)
def entry_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    accounting_entry_id: uuid.UUID,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of an entry.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page.
    :return: The part.
    """
    kind = history_kind_for(ctx, ENTRY_KIND)
    entry = load_entry(db, ctx, accounting_entry_id)
    return render_history(
        request,
        db,
        ctx,
        kind,
        entry.id,
        url=books_path(ctx, f"/entries/{entry.id}/history"),
        event=event,
        page=page,
        per_page=per_page,
        group_ids=book_group_ids(db, ctx),
    )


@router.post("/entries/{accounting_entry_id}/history", response_model=None)
def add_entry_correction(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    accounting_entry_id: uuid.UUID,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of an entry; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param accounting_entry_id: The entry.
    :param note: Text of the correction.
    :return: Redirect to the entry.
    """
    kind = history_kind_for(ctx, ENTRY_KIND, write=True)
    entry = load_entry(db, ctx, accounting_entry_id)
    if note.strip():
        add_correction(db, ctx, kind, entry.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(books_path(ctx, f"/entries/{entry.id}#verlauf"))


# ---- ledger of a money account -------------------------------------------------------------


@router.get("/money-accounts/{money_account_id}", response_class=HTMLResponse)
def ledger_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    money_account_id: uuid.UUID,
    year: Param = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Shows what was booked on a money account in a fiscal year with the running balance.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param money_account_id: The money account.
    :param year: Id of a fiscal year; the current one without it.
    :param page: Page from 1.
    :return: The page.
    """
    account_id = account_scope(ctx)
    try:
        money = find_money_account(db, account_id, money_account_id).money
    except UnknownObjectError as error:
        raise not_found() from error
    years = list_years(db, account_id)
    chosen = next((row for row in years if str(row.id) == year), journal.current_year(years))
    return render(
        request,
        ctx,
        "ledger.html",
        money=money,
        years=years,
        year=chosen,
        ledger=journal.money_ledger(db, money, chosen, page) if chosen else None,
    )
