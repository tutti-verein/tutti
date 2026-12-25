# SPDX-License-Identifier: AGPL-3.0-or-later
"""The form of an entry (#694): what was typed, what it offers and how it is read.

The form is a page of its own, because a split entry with receipts does not fit a dialog. A refused
form is shown again with everything that was typed, so ``EntryForm`` keeps plain texts;
``read_entry`` turns them into the values of the service. The browser helps with
``static/js/accounting-entry.js``: it only looks up what ``script_data`` says and shows net and
tax, the server decides.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Annotated, Any

from fastapi import File, Form, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.forms import errors_at
from tutti.i18n import _
from tutti.models import (
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingCostCenter,
    AccountingDocument,
    AccountingEntry,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingProposal,
    CostCenterKind,
    EntryDirection,
    LedgerKind,
    ProposalStatus,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import labels
from tutti.modules.buchhaltung.bank_rules import TEXT_LENGTH
from tutti.modules.buchhaltung.cost_centers import list_cost_centers
from tutti.modules.buchhaltung.documents import list_documents
from tutti.modules.buchhaltung.entries import TEXT_LIMITS, EntryValues, LineValues, values_of
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.ledgers import ledger_accounts
from tutti.modules.buchhaltung.money_accounts import list_money_accounts
from tutti.modules.buchhaltung.reading import (
    read_amount,
    read_choice,
    read_day,
    read_id,
    read_optional,
)
from tutti.modules.buchhaltung.setup import locked_until, vat_periods, vat_status_on
from tutti.modules.buchhaltung.tax import RULES, ZERO, effective_key, keys_for, tax_values
from tutti.purchase import format_cost

# Kinds of ledger accounts a line may name, in the order of the select; money is the money account
LINE_KINDS = (
    LedgerKind.EXPENSE,
    LedgerKind.ASSET,
    LedgerKind.INCOME,
    LedgerKind.TRANSIT,
    LedgerKind.TAX,
)
# Input of a line by the name of its value in the service
LINE_INPUTS = {
    "ledger_account_id": "line_ledger",
    "amount": "line_amount",
    "tax_key": "line_tax",
    "sphere": "line_sphere",
    "cost_center_id": "line_center",
    "text": "line_text",
}
# Receipts of the inbox the form offers, the newest first
INBOX_SIZE = 20
# First year whose rates the browser gets; older receipts take those of this year
FIRST_RATES = 2020


@dataclass(frozen=True)
class LineForm:
    """What was typed into a line."""

    ledger: str = ""
    amount: str = ""
    center: str = ""
    tax: str = ""
    sphere: str = ""
    text: str = ""

    @property
    def empty(self) -> bool:
        """Tells whether the line was left out; a cost center alone does not count.

        :return: Whether neither account, amount nor text is there.
        """
        return not (self.ledger or self.amount.strip() or self.text.strip())


@dataclass(frozen=True)
class EntryForm:
    """What was typed into the form; the names are those of ``EntryValues``."""

    booked_on: str = ""
    direction: str = EntryDirection.OUT.value
    amount: str = ""
    money_account_id: str = ""
    transfer_money_account_id: str = ""
    document_date: str = ""
    service_date: str = ""
    document_number: str = ""
    external_reference: str = ""
    counterparty: str = ""
    text: str = ""
    no_document_reason: str = ""
    version: str = ""
    lines: Sequence[LineForm] = field(default_factory=lambda: (LineForm(),))
    document_ids: Sequence[str] = ()
    # Only for a new entry (#696): transaction and proposal it is made from, and what to remember
    transaction_id: str = ""
    proposal_id: str = ""
    proposal_version: str = ""
    # Other proposals the entry covers, those of a collective invoice that is entered again (#697)
    also_id: Sequence[str] = ()
    also_version: Sequence[str] = ()
    remember: str = ""
    remember_text: str = ""


Text = Annotated[str, Form(max_length=1000)]
Texts = Annotated[list[Annotated[str, Form(max_length=1000)]] | None, Form(max_length=100)]


def posted_form(
    booked_on: Text = "",
    direction: Text = "",
    amount: Text = "",
    money_account_id: Text = "",
    transfer_money_account_id: Text = "",
    document_date: Text = "",
    service_date: Text = "",
    document_number: Text = "",
    external_reference: Text = "",
    counterparty: Text = "",
    text: Text = "",
    no_document_reason: Text = "",
    version: Text = "",
    line_ledger: Texts = None,
    line_amount: Texts = None,
    line_center: Texts = None,
    line_tax: Texts = None,
    line_sphere: Texts = None,
    line_text: Texts = None,
    document_id: Texts = None,
    transaction_id: Text = "",
    proposal_id: Text = "",
    proposal_version: Text = "",
    also_id: Texts = None,
    also_version: Texts = None,
    remember: Text = "",
    remember_text: Text = "",
) -> EntryForm:
    """Collects the fields of the form; every line sends each of its fields, in the same order.

    :param booked_on: Day of the payment.
    :param direction: Income, expense or transfer.
    :param amount: Amount of the entry.
    :param money_account_id: Money account.
    :param transfer_money_account_id: Target of a transfer.
    :param document_date: Date on the receipt.
    :param service_date: Day of the service.
    :param document_number: Own number of the receipt.
    :param external_reference: Invoice number.
    :param counterparty: Who paid or got the money.
    :param text: What it was for.
    :param no_document_reason: Why there is no receipt.
    :param version: Version of the entry the form was opened with.
    :param line_ledger: Ledger account by line.
    :param line_amount: Amount by line.
    :param line_center: Cost center by line.
    :param line_tax: Tax key by line, empty for the usual one.
    :param line_sphere: Sphere by line, empty for the usual one.
    :param line_text: Text by line.
    :param document_id: Receipts that are ticked.
    :param transaction_id: Transaction of the bank a new entry is made from.
    :param proposal_id: Proposal a new entry is made from.
    :param proposal_version: Change number of the proposal the form was filled from.
    :param also_id: Other proposals it covers.
    :param also_version: Their change numbers.
    :param remember: ``iban`` or ``text`` to make a rule from the first line, empty for none.
    :param remember_text: Text the rule looks for.
    :return: The form.
    """
    columns = [
        column or []
        for column in (line_ledger, line_amount, line_center, line_tax, line_sphere, line_text)
    ]
    count = max(len(column) for column in columns)
    rows = [
        LineForm(*(column[index] if index < len(column) else "" for column in columns))
        for index in range(count)
    ]
    return EntryForm(
        booked_on=booked_on,
        direction=direction,
        amount=amount,
        money_account_id=money_account_id,
        transfer_money_account_id=transfer_money_account_id,
        document_date=document_date,
        service_date=service_date,
        document_number=document_number,
        external_reference=external_reference,
        counterparty=counterparty,
        text=text,
        no_document_reason=no_document_reason,
        version=version,
        lines=[row for row in rows if not row.empty] or [LineForm()],
        document_ids=document_id or [],
        transaction_id=transaction_id,
        proposal_id=proposal_id,
        proposal_version=proposal_version,
        also_id=also_id or [],
        also_version=also_version or [],
        remember=remember,
        remember_text=remember_text,
    )


def posted_files(
    photos: Annotated[list[UploadFile] | None, File()] = None,
    files: Annotated[list[UploadFile] | None, File()] = None,
) -> list[UploadFile]:
    """Collects the uploads of both file fields, camera and files; an empty field sends no name.

    :param photos: Taken with the camera of a phone.
    :param files: Chosen from the device.
    :return: The uploads.
    """
    return [upload for upload in [*(photos or []), *(files or [])] if upload.filename]


# ---- reading -------------------------------------------------------------------------------


def _read_lines(form: EntryForm, amount: Decimal) -> tuple[LineValues, ...]:
    """Reads the lines; one without an amount gets what the others leave over.

    :param form: The form.
    :param amount: Amount of the entry.
    :return: The lines.
    :raises AccountingError: When something is no number or two lines have no amount.
    """
    rows = [(index, row) for index, row in enumerate(form.lines) if not row.empty]
    amounts = {
        index: read_amount(row.amount, f"line_amount#{index}")
        for index, row in rows
        if row.amount.strip()
    }
    open_rows = [index for index, _row in rows if index not in amounts]
    if len(open_rows) > 1:
        raise AccountingError(
            _("Bitte gib in jeder Zeile einen Betrag ein, höchstens eine darf leer bleiben."),
            field=f"line_amount#{open_rows[1]}",
        )
    rest = amount - sum(amounts.values(), ZERO)
    if open_rows and not rest:
        raise AccountingError(
            _("Für die Zeile ohne Betrag bleibt nichts übrig."), field=f"line_amount#{open_rows[0]}"
        )
    return tuple(
        LineValues(
            ledger_account_id=read_id(row.ledger, f"line_ledger#{index}"),
            amount=amounts.get(index, rest),
            tax_key=read_optional(TaxKey, row.tax, f"line_tax#{index}"),
            sphere=read_optional(Sphere, row.sphere, f"line_sphere#{index}"),
            cost_center_id=read_id(row.center, f"line_center#{index}") if row.center else None,
            text=row.text,
        )
        for index, row in rows
    )


def read_entry(form: EntryForm) -> EntryValues:
    """Turns the form into the values of the service.

    :param form: The form.
    :return: The values with all ticked receipts.
    :raises AccountingError: When a field cannot be read; it names the field.
    """
    direction = read_choice(EntryDirection, form.direction, "direction")
    transfer = direction == EntryDirection.TRANSFER
    amount = read_amount(form.amount, "amount")
    return EntryValues(
        booked_on=read_day(form.booked_on, "booked_on"),
        direction=direction,
        amount=amount,
        money_account_id=read_id(form.money_account_id, "money_account_id"),
        # Fields the direction hides may still be filled, they do not count
        transfer_money_account_id=read_id(
            form.transfer_money_account_id, "transfer_money_account_id"
        )
        if transfer
        else None,
        document_date=read_day(form.document_date, "document_date") if form.document_date else None,
        service_date=read_day(form.service_date, "service_date") if form.service_date else None,
        document_number=form.document_number,
        external_reference=form.external_reference,
        counterparty=form.counterparty,
        text=form.text,
        no_document_reason=form.no_document_reason,
        lines=() if transfer else _read_lines(form, amount),
        document_ids=[read_id(each, "document_id") for each in form.document_ids],
    )


def input_of(form: EntryForm, field: str) -> str:
    """Finds the input a value stands in that the service refused.

    :param form: The form; reading it left out the lines that were empty.
    :param field: Name of the value, those of a line with its place: ``lines.2.amount``.
    :return: Name of the input, for a line with its place: ``line_amount#2``.
    """
    if field == "lines" and all(row.empty for row in form.lines):
        return "line_ledger"  # nothing was chosen yet, the first line is the place to start
    head, _dot, rest = field.partition(".")
    place, _dot, name = rest.partition(".")
    if head != "lines" or name not in LINE_INPUTS:
        return field
    return f"{LINE_INPUTS[name]}#{place}"


def errors_of(form: EntryForm, error: AccountingError | None) -> dict[str, str]:
    """Puts what the service refused to the inputs of the form.

    :param form: The form that was sent.
    :param error: The refusal or ``None``.
    :return: Messages by the input they belong to, ``form`` for one about the entry as a whole.
    """
    if error is None or not error.field:
        return errors_at(error)
    # Text and tick to remember a line of the statement share one spot of the form
    place = "remember_text" if error.field == "search_text" else input_of(form, error.field)
    return errors_at(error, {error.field: place})


# ---- filling -------------------------------------------------------------------------------


def _plain(value: object) -> str:
    """Writes a day or an id for a field of the form.

    :param value: The value or ``None``.
    :return: Its text, empty for none.
    """
    return str(value) if value else ""


def form_of(db: Session, entry: AccountingEntry) -> EntryForm:
    """Fills the form with an entry to change.

    :param db: Database session.
    :param entry: The entry with lines and receipts.
    :return: The form. Tax key and sphere are only named where they differ from the usual ones of
        the ledger account on that day, so they follow when another account is chosen.
    """
    values = values_of(entry)
    status = vat_status_on(db, entry.account_id, values.tax_day)
    single = len(values.lines) == 1 and values.lines[0].amount == values.amount
    return EntryForm(
        booked_on=_plain(values.booked_on),
        direction=values.direction.value,
        amount=format_cost(values.amount),
        money_account_id=str(values.money_account_id),
        transfer_money_account_id=_plain(values.transfer_money_account_id),
        document_date=_plain(values.document_date),
        service_date=_plain(values.service_date),
        document_number=values.document_number,
        external_reference=values.external_reference,
        counterparty=values.counterparty,
        text=values.text,
        no_document_reason=values.no_document_reason,
        version=str(entry.version),
        lines=[
            LineForm(
                ledger=str(line.ledger_account_id),
                # A single line follows the amount of the entry
                amount="" if single else format_cost(line.amount),
                center=_plain(line.cost_center_id),
                tax=""
                if line.tax_key == effective_key(ledger.default_tax_key, ledger.kind, status)
                else line.tax_key.value,
                sphere="" if line.sphere in (None, ledger.sphere) else line.sphere.value,
                text=line.text,
            )
            for line in entry.lines
            for ledger in [line.ledger_account]
        ]
        or [LineForm()],
        document_ids=[str(document.id) for document in entry.documents],
    )


def correction_of(db: Session, entry: AccountingEntry) -> EntryForm:
    """Fills the form with a reversed entry, to enter it again the right way (#695).

    :param db: Database session.
    :param entry: The reversed entry with its lines and receipts.
    :return: The form with everything it had, also the proposals it covered. When its day is
        locked meanwhile, the entry is made today and the old day stays as the day of the service,
        which decides about the VAT.
    """
    waiting = db.scalars(
        select(AccountingProposal)
        .where(
            AccountingProposal.entry_id == entry.id,
            AccountingProposal.status == ProposalStatus.OPEN,
        )
        .order_by(AccountingProposal.created_at, AccountingProposal.id)
    ).all()
    form = form_of(db, entry)
    if waiting:
        form = replace(
            form,
            proposal_id=str(waiting[0].id),
            proposal_version=str(waiting[0].change_seq),
            also_id=[str(row.id) for row in waiting[1:]],
            also_version=[str(row.change_seq) for row in waiting[1:]],
        )
    last = locked_until(db, entry.account_id)
    if last is None or entry.booked_on > last:
        return replace(form, version="")
    service = form.service_date or ("" if entry.document_date else _plain(entry.booked_on))
    return replace(form, version="", booked_on=today().isoformat(), service_date=service)


def copy_of(db: Session, entry: AccountingEntry) -> EntryForm:
    """Fills the form with a copy: the same thing again, today and with a receipt of its own.

    :param db: Database session.
    :param entry: The entry with its lines.
    :return: The form without days, numbers and receipts. A usual tax key stays the usual one, also
        when the VAT status has changed since; one that was chosen on purpose is kept.
    """
    form = form_of(db, entry)
    if entry.amount < 0:
        # The copy of a reversal is the positive entry again
        turned = [
            replace(line, amount=line.amount and format_cost(-row.amount))
            for line, row in zip(form.lines, entry.lines, strict=False)
        ]
        # A transfer has no line, its form keeps the empty one
        form = replace(form, lines=turned or form.lines)
    return replace(
        form,
        booked_on=today().isoformat(),
        amount=format_cost(abs(entry.amount)),
        document_date="",
        service_date="",
        document_number="",
        external_reference="",
        version="",
        document_ids=[],
    )


def new_form(
    db: Session, account_id: uuid.UUID, document: AccountingDocument | None = None
) -> EntryForm:
    """Fills the form for a new entry, with what is known about a receipt.

    :param db: Database session.
    :param account_id: The account.
    :param document: Receipt the entry is made from.
    :return: The form; it starts with the money account that was used last.
    """
    last = db.scalar(
        select(AccountingEntry.money_account_id)
        .join(AccountingMoneyAccount, AccountingMoneyAccount.id == AccountingEntry.money_account_id)
        .where(AccountingEntry.account_id == account_id, AccountingMoneyAccount.archived.is_(False))
        .order_by(AccountingEntry.created_at.desc())
        .limit(1)
    )
    form = EntryForm(booked_on=today().isoformat(), money_account_id=str(last or ""))
    if document is None:
        return form
    return replace(
        form,
        amount=format_cost(document.amount),
        document_date=_plain(document.document_date),
        counterparty=document.issuer,
        document_ids=[str(document.id)],
    )


def _proposed_lines(proposal: AccountingProposal) -> list[LineForm]:
    """Fills the lines with those of a proposal.

    :param proposal: The proposal.
    :return: Its lines, a single one without its amount because it follows the entry.
    """
    single = len(proposal.lines) == 1
    return [
        LineForm(
            ledger=_plain(line.ledger_account_id),
            amount="" if single else format_cost(line.amount),
            center=_plain(line.cost_center_id),
            tax=line.tax_key.value if line.tax_key else "",
            sphere=line.sphere.value if line.sphere else "",
            text=line.text,
        )
        for line in proposal.lines
    ]


def proposal_form(db: Session, proposal: AccountingProposal) -> EntryForm:
    """Fills the form for an entry made from a proposal of another module (#697).

    :param db: Database session.
    :param proposal: The open proposal.
    :return: The form with the usual ledger account, the cost center and the receipt. The day is
        that of the purchase, or today once its month is locked; the day of the payment is not
        known, whoever books corrects it.
    """
    form, last = new_form(db, proposal.account_id), locked_until(db, proposal.account_id)
    day = proposal.occurred_on
    return replace(
        form,
        booked_on=form.booked_on if day is None or (last and day <= last) else day.isoformat(),
        direction=proposal.direction.value,
        amount=format_cost(proposal.amount),
        money_account_id=_plain(proposal.money_account_id) or form.money_account_id,
        lines=_proposed_lines(proposal) or form.lines,
        **_proposed_texts(proposal),
    )


def _proposed_texts(proposal: AccountingProposal) -> dict[str, Any]:
    """Reads the fields every entry made from a proposal starts with.

    :param proposal: The proposal.
    :return: Values by name of the field.
    """
    document = proposal.document
    return {
        "document_date": _plain(
            (document.document_date if document else None) or proposal.occurred_on
        ),
        "external_reference": proposal.external_reference,
        "counterparty": proposal.counterparty,
        "text": proposal.text[: TEXT_LIMITS["text"]],
        "document_ids": [str(proposal.document_id)] if proposal.document_id else [],
        "proposal_id": str(proposal.id),
        "proposal_version": str(proposal.change_seq),
    }


def transaction_form(
    transaction: AccountingBankTransaction,
    rule: AccountingBankRule | None = None,
    proposal: AccountingProposal | None = None,
) -> EntryForm:
    """Fills the form for an entry made from a transaction of the bank (#696).

    :param transaction: The open transaction.
    :param rule: Rule that fits, brings ledger account and cost center.
    :param proposal: Proposal of another module it pays, brings the lines and the receipt.
    :return: The form. A fee the payment service kept back becomes a line of its own, so the books
        show the full amount and the fee.
    """
    income = transaction.amount > 0
    first = LineForm(
        ledger=str(rule.ledger_account_id) if rule else "",
        center=_plain(rule.cost_center_id) if rule else "",
    )
    lines = [first]
    if proposal is not None:
        lines = _proposed_lines(proposal) or lines
    elif transaction.fee:
        fee = transaction.fee if income else -transaction.fee
        lines = [
            replace(first, amount=format_cost(abs(transaction.amount) - fee)),
            LineForm(amount=format_cost(fee), text=_("Gebühr")),
        ]
    form = EntryForm(
        booked_on=transaction.booked_on.isoformat(),
        direction=(EntryDirection.IN if income else EntryDirection.OUT).value,
        amount=format_cost(abs(transaction.amount)),
        money_account_id=str(transaction.money_account_id),
        counterparty=transaction.counterparty,
        text=transaction.purpose[: TEXT_LIMITS["text"]],
        lines=lines,
        transaction_id=str(transaction.id),
        remember_text=transaction.counterparty[:TEXT_LENGTH],
    )
    if proposal is None:
        return form
    texts = _proposed_texts(proposal)
    return replace(form, **texts | {"counterparty": proposal.counterparty or form.counterparty})


# ---- what the form offers ------------------------------------------------------------------


@dataclass(frozen=True)
class Choices:
    """What the selects of the form offer.

    :param money: Money accounts.
    :param ledgers: Ledger accounts by kind.
    :param centers: Cost centers by kind.
    :param documents: Receipts of the entry and the newest of the inbox.
    :param script: Data for the browser.
    """

    money: Sequence[AccountingMoneyAccount]
    ledgers: dict[LedgerKind, list[AccountingLedgerAccount]]
    centers: dict[CostCenterKind, list[AccountingCostCenter]]
    documents: Sequence[AccountingDocument]
    script: dict[str, object]


def _documents(
    db: Session,
    account_id: uuid.UUID,
    form: EntryForm,
    entry: AccountingEntry | None,
    transaction: AccountingBankTransaction | None = None,
) -> list[AccountingDocument]:
    """Loads the receipts the form shows: the ticked ones and those of the entry, then the inbox.

    :param db: Database session.
    :param account_id: The account.
    :param form: The form.
    :param entry: The entry that is changed; a receipt just unticked can be ticked again.
    :param transaction: Transaction of the bank the entry is made from: its statement is offered
        too, and receipts over its amount come first.
    :return: The receipts; ids of other clubs are left out.
    """
    chosen = {document.id for document in entry.documents} if entry else set()
    for text in form.document_ids:
        try:
            chosen.add(uuid.UUID(text))
        except ValueError:
            continue
    document = AccountingDocument
    ticked = db.scalars(
        select(document)
        .where(document.account_id == account_id, document.id.in_(chosen))
        .order_by(document.created_at, document.id)
    ).all()
    inbox = list_documents(db, account_id, unlinked=True, page_size=INBOX_SIZE).rows
    others = [row.document for row in inbox if row.document.id not in chosen]
    if transaction:
        others.sort(key=lambda row: row.amount != abs(transaction.amount))
        statement = db.get(document, transaction.bank_import.document_id)
        if statement and statement.id not in chosen:
            others.append(statement)
    return [*ticked, *others]


def _script_data(
    db: Session, account_id: uuid.UUID, accounts: Sequence[AccountingLedgerAccount]
) -> dict[str, object]:
    """Collects what the browser needs to show tax key, sphere, net and tax of a line.

    :param db: Database session.
    :param account_id: The account.
    :param accounts: Ledger accounts of the select.
    :return: Usual key by ledger account and VAT status, allowed keys by kind and status, names and
        rates. Only look-ups are left to the browser, the rules stay in ``tax.py``.
    """
    years = range(FIRST_RATES, today().year + 2)
    values = [tax_values(year) for year in years]
    return {
        "ledgers": {
            str(row.id): {
                "kind": row.kind.value,
                "sphere": row.sphere.value if row.sphere else "",
                "keys": {
                    status.value: effective_key(row.default_tax_key, row.kind, status).value
                    for status in VatStatus
                },
            }
            for row in accounts
        },
        "allowed": {
            kind.value: {
                status.value: [key.value for key in keys_for(kind, status)] for status in VatStatus
            }
            for kind in LINE_KINDS
        },
        "keys": {
            key.value: {"label": _(rule.label), "rate": rule.rate or "", "on_top": rule.on_top}
            for key, rule in RULES.items()
        },
        "spheres": {sphere.value: str(label) for sphere, label in labels.SPHERES.items()},
        "without_sphere": [LedgerKind.TRANSIT.value, LedgerKind.TAX.value],
        "periods": [
            {"from": row.valid_from.isoformat(), "status": row.status.value}
            for row in vat_periods(db, account_id)
        ],
        "status": VatStatus.SMALL_BUSINESS.value,
        "first_year": FIRST_RATES,
        "rates": {
            "reduced": [float(each.rate_reduced) for each in values],
            "standard": [float(each.rate_standard) for each in values],
        },
    }


def choices(
    db: Session,
    account_id: uuid.UUID,
    form: EntryForm,
    entry: AccountingEntry | None = None,
    *,
    with_documents: bool = True,
    transaction: AccountingBankTransaction | None = None,
) -> Choices:
    """Loads what the form offers: everything in use, and what it already names.

    :param db: Database session.
    :param account_id: The account.
    :param form: The form.
    :param entry: The entry that is changed.
    :param with_documents: ``False`` for a recurring entry, which has no receipts.
    :param transaction: Transaction of the bank the entry is made from.
    :return: The choices.
    """
    used = {form.money_account_id, form.transfer_money_account_id}
    used |= {line.ledger for line in form.lines} | {line.center for line in form.lines}
    accounts = [
        row
        for row in ledger_accounts(db, account_id)
        if row.kind in LINE_KINDS and (not row.archived or str(row.id) in used)
    ]
    centers = [
        row.center
        for row in list_cost_centers(db, account_id)
        if not row.center.archived or str(row.center.id) in used
    ]
    return Choices(
        money=[
            row.money
            for row in list_money_accounts(db, account_id)
            if not row.money.archived or str(row.money.id) in used
        ],
        ledgers={
            kind: rows
            for kind in LINE_KINDS
            if (rows := [row for row in accounts if row.kind == kind])
        },
        centers={
            kind: rows
            for kind in CostCenterKind
            if (rows := [row for row in centers if row.kind == kind])
        },
        documents=_documents(db, account_id, form, entry, transaction) if with_documents else [],
        script=_script_data(db, account_id, accounts),
    )
