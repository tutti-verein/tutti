# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the bank statements below ``/g/{slug}/accounting/bank`` (#696).

The page "Bankabgleich" shows how every money account stands against its statements and lists the
transactions: a good suggestion is taken over with one tap, everything else is chosen on the page
of the transaction or becomes a new entry (``entry_routes.py``). A CSV file nobody has explained
yet is kept and its columns are asked for once per money account. The rules that fill in an entry
are part of the administration. Reading needs the read permission of the module (checked by the
registry), every change ``buchhaltung.buchen``. The API does the same (``bank_api.py``).
"""

import uuid
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import (
    AccountingBankImport,
    AccountingBankTransaction,
    AccountingMoneyAccount,
    BankTransactionStatus,
    EntryDirection,
    LedgerKind,
)
from tutti.modules.buchhaltung import bank_imports, bank_matching, bank_rules
from tutti.modules.buchhaltung.access import AccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.bank_csv import (
    CsvMapping,
    UnknownColumnsError,
    guess_mapping,
    read_table,
)
from tutti.modules.buchhaltung.bank_files import MAX_FILE_BYTES
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.entry_form import LINE_KINDS
from tutti.modules.buchhaltung.entry_routes import books_path, choice, render
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.ledgers import ledger_accounts
from tutti.modules.buchhaltung.money_accounts import find_money_account, list_money_accounts
from tutti.modules.buchhaltung.reading import read_choice, read_id
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/accounting", tags=["accounting"])

Param = Annotated[str, Query(max_length=100)]
Text = Annotated[str, Form(max_length=1000)]
Ids = Annotated[
    list[Annotated[str, Form(max_length=40)]] | None, Form(max_length=bank_matching.MAX_ASSIGNED)
]
RULES_PAGE = "/setup/bank-rules"
# Rows of an unknown file the page shows to recognise its columns
SAMPLE_ROWS = 5


def load_transaction(
    db: Session, ctx: GroupContext, bank_transaction_id: uuid.UUID
) -> AccountingBankTransaction:
    """Loads the transaction of a path from the books of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param bank_transaction_id: Id from the path.
    :return: The transaction with its entries.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return bank_matching.find_transaction(db, account_scope(ctx), bank_transaction_id)
    except UnknownObjectError as error:
        raise not_found() from error


def _statement_accounts(db: Session, account_id: uuid.UUID) -> list[AccountingMoneyAccount]:
    """Lists the money accounts a statement can be imported into.

    :param db: Database session.
    :param account_id: The account.
    :return: Money accounts in use without cash boxes, by name.
    """
    return [
        row.money
        for row in list_money_accounts(db, account_id)
        if bank_imports.importable(row.money) and not row.money.archived
    ]


# ---- transactions --------------------------------------------------------------------------


@router.get("/bank", response_class=HTMLResponse)
def bank_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Param = "",
    money: Param = "",
    status: Param = "open",
    imported: Annotated[str, Query(alias="import", max_length=100)] = "",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Shows the money accounts against their statements and the transactions.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param q: Search text.
    :param money: Money account.
    :param status: ``open``, ``done`` for assigned ones or ``all``.
    :param imported: Only the transactions of this file.
    :param page: Page from 1.
    :return: The page.
    """
    account_id = account_scope(ctx)
    status = status if status in ("done", "all") else "open"
    wanted = bank_matching.TransactionFilter(
        text=q,
        money_account_id=choice(uuid.UUID, money),
        is_open={"open": True, "done": False}.get(status),
        import_id=choice(uuid.UUID, imported),
    )
    result = bank_matching.list_transactions(db, account_id, wanted, page)
    filters = {"q": q.strip(), "money": money, "import": imported}
    filters = {name: value for name, value in filters.items() if value}
    return render(
        request,
        ctx,
        "bank.html",
        checks=bank_matching.money_checks(db, account_id),
        money_rows=_statement_accounts(db, account_id),
        result=result,
        suggested=bank_matching.suggest(db, account_id, result.rows),
        status=status,
        filters=filters,
        # The tabs keep the filters, the pages the tab as well
        kept=urlencode(filters),
        query=urlencode({"status": status, **filters}),
        path=books_path(ctx, "/bank"),
    )


@router.get("/bank/transactions/{bank_transaction_id}", response_class=HTMLResponse)
def transaction_page(
    request: Request, ctx: GroupAccess, db: DbSession, bank_transaction_id: uuid.UUID
) -> HTMLResponse:
    """Shows a transaction with its entries, or with what could belong to it.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param bank_transaction_id: The transaction.
    :return: The page.
    """
    row = load_transaction(db, ctx, bank_transaction_id)
    is_open = row.status == BankTransactionStatus.OPEN
    return render(
        request,
        ctx,
        "bank_transaction.html",
        row=row,
        is_open=is_open,
        suggested=bank_matching.suggest(db, account_scope(ctx), [row]).get(row.id, []),
        offered=bank_matching.candidates(db, row) if is_open else None,
        others=bank_matching.assigned_with(db, row),
        effect=bank_matching.effect,
        donatable=is_open and row.amount > 0,
        path=books_path(ctx, f"/bank/transactions/{row.id}"),
    )


@router.post("/bank/transactions/{bank_transaction_id}/match", response_model=None)
def match_transaction(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    bank_transaction_id: uuid.UUID,
    entry_id: Ids = None,
    transaction_id: Ids = None,
    back: Annotated[str, Form(max_length=8)] = "",
) -> RedirectResponse:
    """Assigns a transaction to entries.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param bank_transaction_id: The transaction.
    :param entry_id: The entries.
    :param transaction_id: Further transactions they are paid with.
    :param back: ``list`` to go back to the list.
    :return: Redirect to the transaction or the list with a toast.
    """
    row = load_transaction(db, ctx, bank_transaction_id)
    return page_change(
        request,
        db,
        books_path(ctx, "/bank" if back == "list" else f"/bank/transactions/{row.id}"),
        lambda: bank_matching.match(
            db,
            ctx.group,
            [row.id, *(read_id(each, "transaction_id") for each in transaction_id or [])],
            [read_id(each, "entry_id") for each in entry_id or []],
            ctx.user,
        ),
        _("Zugeordnet."),
    )


@router.post("/bank/transactions/{bank_transaction_id}/release", response_model=None)
def release_transaction(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, bank_transaction_id: uuid.UUID
) -> RedirectResponse:
    """Takes an assignment back.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param bank_transaction_id: The transaction.
    :return: Redirect to the transaction with a toast.
    """
    row = load_transaction(db, ctx, bank_transaction_id)
    return page_change(
        request,
        db,
        books_path(ctx, f"/bank/transactions/{row.id}"),
        lambda: bank_matching.release(db, ctx.group, row.id),
        _("Zuordnung gelöst."),
    )


# ---- files ---------------------------------------------------------------------------------


@router.get("/bank/imports", response_class=HTMLResponse)
def imports_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists the imported files.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param page: Page from 1.
    :return: The page.
    """
    account_id = account_scope(ctx)
    return render(
        request,
        ctx,
        "bank_imports.html",
        result=bank_imports.list_imports(db, account_id, page=page),
        money_rows=_statement_accounts(db, account_id),
        path=books_path(ctx, "/bank/imports"),
    )


def _imported(
    request: Request, ctx: GroupContext, db: Session, row: AccountingBankImport
) -> RedirectResponse:
    """Goes to the transactions of a file that was just imported.

    :param request: Current request, takes the toast.
    :param ctx: Group context.
    :param db: Database session.
    :param row: The import, committed.
    :return: Redirect to its open transactions.
    """
    fresh = row.transaction_count - row.duplicate_count
    message = ngettext(
        "%(num)s neuer Umsatz eingelesen.", "%(num)s neue Umsätze eingelesen.", fresh
    ) % {"num": fresh}
    if row.duplicate_count:
        message += " " + ngettext(
            "%(num)s war schon da.", "%(num)s waren schon da.", row.duplicate_count
        ) % {"num": row.duplicate_count}
    claims = bank_imports.find_import(db, account_scope(ctx), row.id).expense_count
    if claims:
        message += " " + ngettext(
            "%(num)s Auslage ist damit erstattet.", "%(num)s Auslagen sind damit erstattet.", claims
        ) % {"num": claims}
    flash(request, message)
    return redirect_to(f"{books_path(ctx, '/bank')}?{urlencode({'import': row.id})}")


@router.post("/bank/imports", response_model=None)
def add_import(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    file: UploadFile | None = None,
    money_account_id: Text = "",
) -> RedirectResponse:
    """Imports a statement.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param file: The file.
    :param money_account_id: Money account it belongs to.
    :return: Redirect to its transactions, to the question about its columns, or back with the
        reason.
    :raises HTTPException: 404 for a money account of another club.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings, name = request.app.state.settings, file.filename if file else None
    content = file.file.read(MAX_FILE_BYTES + 1) if file else b""
    try:
        money_id = read_id(money_account_id, "money_account_id")
        try:
            row = bank_imports.import_statement(
                db, settings, ctx.group, money_id, content, name, ctx.user
            )
        except UnknownColumnsError:
            db.rollback()
            document = bank_imports.store_file(db, settings, ctx.group, content, name, ctx.user)
            db.commit()
            query = urlencode({"money": money_id, "document": document.id})
            return redirect_to(f"{books_path(ctx, '/bank/mapping')}?{query}")
    except (AccountingError, QuotaExceededError) as error:
        db.rollback()
        if isinstance(error, UnknownObjectError):
            raise not_found() from error
        field = error.field if isinstance(error, AccountingError) else "file"
        flash(request, str(error), "danger", field=field)
        return redirect_to(books_path(ctx, "/bank"))
    db.commit()
    return _imported(request, ctx, db, row)


@router.post("/bank/imports/{bank_import_id}/delete", response_model=None)
def delete_import(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, bank_import_id: uuid.UUID
) -> RedirectResponse:
    """Deletes an import with its transactions and its file.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param bank_import_id: The import.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        books_path(ctx, "/bank/imports"),
        lambda: bank_imports.delete_import(
            db, request.app.state.settings, ctx.group, bank_import_id
        ),
        _("Kontoauszug gelöscht."),
    )


# ---- columns of a CSV file -----------------------------------------------------------------


def posted_mapping(
    booked_on: Text = "",
    amount: Text = "",
    amount_in: Text = "",
    amount_out: Text = "",
    value_date: Text = "",
    counterparty: Text = "",
    iban: Text = "",
    purpose: Annotated[list[Annotated[str, Form(max_length=1000)]] | None, Form()] = None,
    booking_text: Text = "",
    reference: Text = "",
    fee: Text = "",
    balance: Text = "",
    currency: Text = "",
    skip_column: Text = "",
    skip_text: Text = "",
) -> CsvMapping:
    """Collects the columns chosen in the form.

    :param booked_on: Day.
    :param amount: Amount with its sign.
    :param amount_in: Money in.
    :param amount_out: Money out.
    :param value_date: Value date.
    :param counterparty: Who paid or got the money.
    :param iban: IBAN of the other side.
    :param purpose: Columns of the purpose.
    :param booking_text: Kind of the transaction.
    :param reference: Unique reference.
    :param fee: Fee.
    :param balance: Balance.
    :param currency: Currency.
    :param skip_column: Column that tells which rows to leave out.
    :param skip_text: What its cell contains then.
    :return: The mapping, not checked yet.
    """
    return CsvMapping(
        booked_on=booked_on,
        amount=amount,
        amount_in=amount_in,
        amount_out=amount_out,
        value_date=value_date,
        counterparty=counterparty,
        iban=iban,
        purpose=tuple(each for each in purpose or [] if each),
        booking_text=booking_text,
        reference=reference,
        fee=fee,
        balance=balance,
        currency=currency,
        skip=((skip_column, skip_text),) if skip_column and skip_text.strip() else (),
    )


def _mapping_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    money_id: uuid.UUID,
    document_id: uuid.UUID,
    mapping: CsvMapping | None = None,
    error: AccountingError | None = None,
) -> HTMLResponse:
    """Renders the question what the columns of a file mean.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param money_id: The money account.
    :param document_id: Receipt with the file.
    :param mapping: What was chosen, ``None`` for a guess.
    :param error: Why the form was refused.
    :return: The page, with the status of the refusal.
    :raises HTTPException: 404 for an object of another club or a file that is no CSV.
    """
    account_id = account_scope(ctx)
    try:
        money = find_money_account(db, account_id, money_id).money
        document, content = bank_imports.stored_content(
            db, request.app.state.settings, account_id, document_id
        )
        table = read_table(content)
    except AccountingError as caught:
        raise not_found() from caught
    return render(
        request,
        ctx,
        "bank_mapping.html",
        error.status if error else 200,
        money=money,
        document=document,
        headers=[header for header in table.headers if header],
        table_headers=table.headers,
        sample=table.rows[:SAMPLE_ROWS],
        mapping=mapping or guess_mapping(table.headers),
        errors=errors_at(error),
        path=books_path(ctx, "/bank/mapping"),
    )


@router.get("/bank/mapping", response_class=HTMLResponse)
def mapping_page(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    money: uuid.UUID,
    document: uuid.UUID,
) -> HTMLResponse:
    """Asks what the columns of an uploaded file mean.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param money: Money account the file is for.
    :param document: Receipt with the file.
    :return: The form with the first rows of the file.
    """
    return _mapping_page(request, ctx, db, money, document)


@router.post("/bank/mapping", response_model=None)
def save_mapping(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    money: Annotated[uuid.UUID, Form()],
    document: Annotated[uuid.UUID, Form()],
    mapping: Annotated[CsvMapping, Depends(posted_mapping)],
) -> HTMLResponse | RedirectResponse:
    """Remembers the columns for the money account and imports the file.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param money: Money account.
    :param document: Receipt with the file.
    :param mapping: The columns.
    :return: Redirect to the transactions, or the form again with the reason.
    """
    try:
        row = bank_imports.import_stored(
            db, request.app.state.settings, ctx.group, money, document, mapping, ctx.user
        )
    except UnknownObjectError as error:
        db.rollback()
        raise not_found() from error
    except AccountingError as error:
        db.rollback()
        return _mapping_page(request, ctx, db, money, document, mapping, error)
    db.commit()
    return _imported(request, ctx, db, row)


# ---- rules ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class RuleForm:
    """What was typed into the dialog of a rule; the names are those of ``RuleValues``."""

    direction: str
    ledger_account_id: str
    cost_center_id: str
    iban: str
    clear_iban: str
    counterparty: str
    search_text: str

    def changes(self) -> dict[str, object]:
        """Reads the form.

        :return: Values by name.
        :raises AccountingError: When something cannot be read.
        """
        return {
            "direction": read_choice(EntryDirection, self.direction, "direction"),
            "ledger_account_id": read_id(self.ledger_account_id, "ledger_account_id"),
            "cost_center_id": read_id(self.cost_center_id, "cost_center_id")
            if self.cost_center_id
            else None,
            "iban": self.iban,
            "counterparty": self.counterparty,
            "search_text": self.search_text,
        }


def posted_rule(
    direction: Text = "",
    ledger_account_id: Text = "",
    cost_center_id: Text = "",
    iban: Text = "",
    clear_iban: Text = "",
    counterparty: Annotated[str, Form(max_length=200)] = "",
    search_text: Text = "",
) -> RuleForm:
    """Collects the fields of the dialog of a rule.

    :param direction: ``in`` or ``out``.
    :param ledger_account_id: Ledger account.
    :param cost_center_id: Cost center, may be empty.
    :param iban: IBAN of the other side; empty keeps a stored one.
    :param clear_iban: Not empty to remove the stored IBAN.
    :param counterparty: Name behind the IBAN.
    :param search_text: Text to look for.
    :return: The form.
    """
    return RuleForm(
        direction, ledger_account_id, cost_center_id, iban, clear_iban, counterparty, search_text
    )


RuleFields = Annotated[RuleForm, Depends(posted_rule)]


@router.get(RULES_PAGE, response_class=HTMLResponse)
def rules_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Lists the rules that fill in the entry of a transaction.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    account_id = account_scope(ctx)
    ledgers = [
        row
        for row in ledger_accounts(db, account_id)
        if row.kind in LINE_KINDS and not row.archived
    ]
    return render(
        request,
        ctx,
        "bank_rules.html",
        rows=bank_rules.list_rules(db, account_id),
        ledgers={
            kind: rows
            for kind in LedgerKind
            if (rows := [row for row in ledgers if row.kind == kind])
        },
        centers=[
            row.center for row in list_cost_centers(db, account_id) if not row.center.archived
        ],
        bank_available=data_crypto.available(request.app.state.settings),
        max_text=bank_rules.TEXT_LENGTH,
        path=books_path(ctx, RULES_PAGE),
    )


@router.post(RULES_PAGE, response_model=None)
def add_rule(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, form: RuleFields
) -> RedirectResponse:
    """Adds a rule.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        books_path(ctx, RULES_PAGE),
        lambda: bank_rules.save_rule(
            db,
            request.app.state.settings,
            account_scope(ctx),
            bank_rules.RuleValues(**form.changes()),
        ),
    )


@router.post(f"{RULES_PAGE}/{{bank_rule_id}}", response_model=None)
def change_rule(
    request: Request,
    ctx: AccountingWriteAccess,
    db: DbSession,
    bank_rule_id: uuid.UUID,
    form: RuleFields,
) -> RedirectResponse:
    """Changes a rule.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param bank_rule_id: The rule.
    :param form: The form.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        books_path(ctx, RULES_PAGE),
        lambda: bank_rules.change_rule(
            db,
            request.app.state.settings,
            account_scope(ctx),
            bank_rule_id,
            {**form.changes(), "clear_iban": bool(form.clear_iban)},
        ),
    )


@router.post(f"{RULES_PAGE}/{{bank_rule_id}}/delete", response_model=None)
def delete_rule(
    request: Request, ctx: AccountingWriteAccess, db: DbSession, bank_rule_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a rule; entries made with it stay.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session of the request.
    :param bank_rule_id: The rule.
    :return: Redirect to the list with a toast.
    """
    return page_change(
        request,
        db,
        books_path(ctx, RULES_PAGE),
        lambda: bank_rules.delete_rule(db, account_scope(ctx), bank_rule_id),
        _("Regel gelöscht."),
    )
