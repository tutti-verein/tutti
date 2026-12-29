# SPDX-License-Identifier: AGPL-3.0-or-later
"""The books of a load-test club, written in bulk (#692).

A real club makes a few hundred entries a year. The rows are inserted directly instead of through
the services: booking one by one would take a lock and several queries each. Everything is derived
from the position of the row, so no random numbers change. Invented texts only.
"""

import hashlib
import io
import uuid
from collections.abc import Callable, Sequence
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from tutti.clock import now, today
from tutti.config import Settings
from tutti.filestore import FileStore
from tutti.groups.roles import create_standard_roles, set_standard_role, standard_role
from tutti.loadtest.identities import friends_slug
from tutti.models import (
    Account,
    AccountingAudit,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingBankImport,
    AccountingBankLink,
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonor,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingProposal,
    AccountingRecurringEntry,
    AccountingRecurringLine,
    AccountingVatPeriod,
    AuditMarkState,
    AuditSampleKind,
    BankFileFormat,
    BankTransactionStatus,
    DonationKind,
    DonationReceiptKind,
    EntryDirection,
    EntryStatus,
    ExpenseStatus,
    FiscalYearStatus,
    Group,
    LedgerKind,
    Membership,
    MoneyAccountKind,
    ProposalStatus,
    RecurringRhythm,
    Role,
    TaxKey,
    User,
    VatStatus,
)
from tutti.modules.buchhaltung import expenses, sources
from tutti.modules.buchhaltung.audit import entry_digest
from tutti.modules.buchhaltung.bank_files import fingerprint
from tutti.modules.buchhaltung.books import account_of
from tutti.modules.buchhaltung.books_admin import create_books
from tutti.modules.buchhaltung.charts import SKR42, chart_accounts, chart_groups
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.ledger_groups import SIDES, side_of
from tutti.modules.buchhaltung.locking import lock_until
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.tax import effective_key, rate_of, split_amount
from tutti.storage import accounting_document_key

# Days the entries are spread over, counted back from today: about three fiscal years
BOOKING_DAYS = 900
# Every how-manyth entry has a second line, and a receipt with a file of its own
SPLIT_EVERY = 4
RECEIPT_EVERY = 8
# The newest entries are drafts
DRAFTS = 5
# The last months stay open; everything before is locked (#695)
OPEN_DAYS = 90
# Payments that come again (#1004), all due later, so the nightly run finds nothing to do
RECURRING = 12
# Every how-manyth entry of the bank account has its transaction (#696), and how many wait for one
MATCH_EVERY = 2
OPEN_TRANSACTIONS = 40
# Every how-manyth entry paid a claim of a member back (#699), and how many claims still wait
CLAIM_EVERY = 8
OPEN_CLAIMS = 12
# Every how-manyth entry is a donation (#700), every second one confirmed; their donors in turn
DONATION_EVERY = 6
DONORS = 40
COST_CENTERS = ("Orchester", "Jugend", "Sommerfest", "Konzert", "Verwaltung")


# Entries the running audit has drawn (#704), every how-manyth waits for the treasurer
AUDITED = 60
ASK_EVERY = 10
# Purchases of how many days wait as proposals
PROPOSAL_DAYS = 60


def seed_accounting(
    db: Session,
    settings: Settings,
    group: Group,
    count: int,
    store: FileStore,
    pdf: bytes,
    members: Sequence[User],
) -> None:
    """Writes chart, money accounts, cost centers, years, entries and receipts of an account.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store, for the check of the receipts while locking.
    :param group: Leading group of the books.
    :param count: Entries to write.
    :param store: File store for the receipts.
    :param pdf: Content of every receipt.
    :param members: Members of the group, they hand in the expense claims in turn.
    """
    books_id, base, moment = group.books_id, today(), now()
    settings_of(db, books_id).chart = SKR42
    # The account counts for all its books: those of a second legal entity go on (#1390)
    account = db.get_one(Account, account_of(db, books_id))
    seq = account.accounting_change_seq

    def row(**values: object) -> dict[str, object]:
        """Completes a row with what every table of the books has.

        :param values: The other columns.
        :return: The row, with an id and the next change number.
        """
        nonlocal seq
        seq += 1
        return {"id": uuid.uuid4(), "books_id": books_id, "change_seq": seq, **values}

    groups = [
        row(name=wanted.name, direction=wanted.direction, position=place)
        for side in SIDES
        for place, wanted in enumerate(
            (group for group in chart_groups(SKR42) if group.direction == side), start=1
        )
    ]
    db.execute(insert(AccountingLedgerGroup), groups)
    group_ids = {(wanted["direction"], wanted["name"]): wanted["id"] for wanted in groups}
    ledgers = [
        row(
            number=account.number,
            name=account.name,
            kind=account.kind,
            sphere=account.sphere,
            default_tax_key=account.tax_key,
            ledger_group_id=group_ids.get((side_of(account.kind), account.group)),
            from_chart=True,
        )
        for account in chart_accounts(SKR42)
    ]
    by_number = {ledger["number"]: ledger for ledger in ledgers}
    db.execute(insert(AccountingLedgerAccount), ledgers)
    money = [
        row(name=name, kind=kind, ledger_account_id=by_number[number]["id"])
        for name, kind, number in (
            ("Vereinskonto", MoneyAccountKind.BANK, "18000"),
            ("Barkasse", MoneyAccountKind.CASH, "16000"),
        )
    ]
    db.execute(insert(AccountingMoneyAccount), money)
    centers = [
        row(name=name, code=f"K{index + 1}", kind="custom")
        for index, name in enumerate(COST_CENTERS)
    ]
    db.execute(insert(AccountingCostCenter), centers)

    days = [
        base - timedelta(days=(count - index) * BOOKING_DAYS // max(count, 1))
        for index in range(count)
    ]
    years = {
        year: row(
            name=str(year),
            starts_on=base.replace(year=year, month=1, day=1),
            ends_on=base.replace(year=year, month=12, day=31),
            status=FiscalYearStatus.OPEN,
            last_number=0,
        )
        for year in sorted({day.year for day in days} | {base.year})
    }
    chosen = {
        kind: [ledger for ledger in ledgers if ledger["kind"] == kind]
        for kind in (LedgerKind.INCOME, LedgerKind.EXPENSE)
    }
    entries, lines, documents, links = [], [], [], []
    digest = hashlib.sha256(pdf).hexdigest()
    for index, day in enumerate(days):
        income = index % 3 == 0
        kind = LedgerKind.INCOME if income else LedgerKind.EXPENSE
        booked = index < count - DRAFTS
        year = years[day.year]
        if booked:
            year["last_number"] += 1
        amount = Decimal(1000 + index * 37 % 25000) / 100
        entry = row(
            fiscal_year_id=year["id"] if booked else None,
            number=year["last_number"] if booked else None,
            status=EntryStatus.BOOKED if booked else EntryStatus.DRAFT,
            booked_on=day,
            document_date=day - timedelta(days=index % 10),
            counterparty=f"Partner {index % 60 + 1}",
            text=f"Buchung {index + 1}",
            external_reference=f"R-{index + 1:05d}",
            # A booked entry has a receipt or says why there is none (#694)
            no_document_reason="" if index % RECEIPT_EVERY == 0 else "Steht auf dem Kontoauszug",
            money_account_id=money[index % 5 == 0]["id"],
            direction=EntryDirection.IN if income else EntryDirection.OUT,
            amount=amount,
            booked_at=moment if booked else None,
        )
        entries.append(entry)
        split = index % SPLIT_EVERY == 0
        parts = [amount - Decimal("5.00"), Decimal("5.00")] if split else [amount]
        for position, part in enumerate(parts, start=1):
            ledger = chosen[kind][(index + position) % len(chosen[kind])]
            key: TaxKey = effective_key(ledger["default_tax_key"], kind, VatStatus.SMALL_BUSINESS)
            rate = rate_of(key, day)
            net, tax = split_amount(part, key, rate)
            lines.append(
                {
                    "id": uuid.uuid4(),
                    "books_id": books_id,
                    "entry_id": entry["id"],
                    "position": position,
                    "ledger_account_id": ledger["id"],
                    "cost_center_id": centers[(index + position) % len(centers)]["id"],
                    "sphere": ledger["sphere"],
                    "tax_key": key,
                    "tax_rate": rate,
                    "amount": part,
                    "net_amount": net,
                    "tax_amount": tax,
                }
            )
        if index % RECEIPT_EVERY == 0:
            key_name = accounting_document_key(
                account_of(db, books_id), day.year, f"{uuid.uuid4()}.pdf"
            )
            store.write_bytes(key_name, pdf)
            document = row(
                storage_key=key_name,
                filename=f"Beleg-{index + 1}.pdf",
                content_type="application/pdf",
                size=len(pdf),
                sha256=digest,
                kind=AccountingDocumentKind.INVOICE,
                document_date=day,
                amount=amount,
                issuer=f"Partner {index % 60 + 1}",
            )
            documents.append(document)
            links.append(
                {
                    "entry_id": entry["id"],
                    "document_id": document["id"],
                    "books_id": books_id,
                }
            )
    db.execute(insert(AccountingFiscalYear), list(years.values()))
    # Every group is planned in every cost center, so the report has many rows (#701)
    db.execute(
        insert(AccountingBudgetLine),
        [
            {
                "id": uuid.uuid4(),
                "books_id": books_id,
                "fiscal_year_id": year["id"],
                "ledger_group_id": planned["id"],
                "cost_center_id": center["id"],
                "amount": Decimal("1500.00"),
            }
            for year in years.values()
            for center in centers
            for planned in groups
        ],
    )
    # The first year starts with money and a VAT status, so the setup counts as finished (#693)
    first = years[min(years)]
    db.execute(
        insert(AccountingOpeningBalance),
        [
            {
                "id": uuid.uuid4(),
                "books_id": books_id,
                "fiscal_year_id": first["id"],
                "money_account_id": account["id"],
                "amount": Decimal("1000.00"),
            }
            for account in money
        ],
    )
    db.add(
        AccountingVatPeriod(
            books_id=books_id, valid_from=first["starts_on"], status=VatStatus.SMALL_BUSINESS
        )
    )
    for model, rows in (
        (AccountingEntry, entries),
        (AccountingEntryLine, lines),
        (AccountingDocument, documents),
        (AccountingEntryDocument, links),
    ):
        if rows:
            db.execute(insert(model), rows)
    _bank_rows(db, books_id, money[0]["id"], entries, documents)
    paid_back: list[dict[str, object]] = []
    accepted: list[dict[str, object]] = []
    for index, entry in enumerate(entries):
        fits = entry["direction"] == EntryDirection.OUT and entry["status"] == EntryStatus.BOOKED
        if not members or index % CLAIM_EVERY != 1 or not fits:
            continue
        day, member = entry["booked_on"], members[len(paid_back) % len(members)]
        claim = row(
            number=len(paid_back) + 1,
            user_id=member.id,
            member_name=member.display_name,
            status=ExpenseStatus.REIMBURSED,
            amount=entry["amount"],
            spent_on=day - timedelta(days=9),
            purpose=f"Einkauf {index + 1}",
            storage_key=accounting_document_key(
                account_of(db, books_id), day.year, f"{uuid.uuid4()}.pdf"
            ),
            filename=f"Bon-{index + 1}.pdf",
            content_type="application/pdf",
            size=len(pdf),
            approved_at=moment,
            done_at=moment,
            told_at=moment,
        )
        store.write_bytes(claim["storage_key"], pdf)
        paid_back.append(claim)
        accepted.append(
            row(
                source_kind=EXPENSE_KIND,
                source_id=claim["id"],
                group_id=group.id,
                direction=EntryDirection.OUT,
                amount=claim["amount"],
                occurred_on=day,
                text=claim["purpose"],
                counterparty=member.display_name,
                status=ProposalStatus.ACCEPTED,
                entry_id=entry["id"],
                decided_at=moment,
            )
        )
    if paid_back:
        db.execute(insert(AccountingExpenseClaim), paid_back)
        db.execute(insert(AccountingProposal), accepted)
    _donation_rows(db, books_id, entries, store, pdf, row)
    costs, rhythms = chosen[LedgerKind.EXPENSE], list(RecurringRhythm)
    for index in range(RECURRING):
        day = base + timedelta(days=10 + 7 * index)
        amount = Decimal(20 + index * 15)
        recurring = AccountingRecurringEntry(
            books_id=books_id,
            name=f"Zahlung {index + 1}",
            rhythm=rhythms[index % len(rhythms)],
            next_on=day,
            due_day=day.day,
            direction=EntryDirection.OUT,
            amount=amount,
            money_account_id=money[0]["id"],
            counterparty=f"Partner {index + 1}",
            text=f"Zahlung {index + 1}",
        )
        ledger = costs[index % len(costs)]
        recurring.lines = [
            AccountingRecurringLine(
                books_id=books_id,
                position=1,
                ledger_account_id=ledger["id"],
                sphere=ledger["sphere"],
                amount=amount,
            )
        ]
        db.add(recurring)
    # The rows above fired no events, so the counter follows by hand
    account.accounting_change_seq = seq
    db.flush()
    if count > DRAFTS:
        # Through the service: checksums and audit log have to be right. No draft may be in it
        newest = min(days[-DRAFTS - 1], base - timedelta(days=OPEN_DAYS))
        lock_until(db, settings, group, newest.replace(day=1) - timedelta(days=1))
    # Purchases of the last weeks wait as proposals (#697), made one by one as in the app. Last,
    # because they take their change numbers from the counter set above
    sources.catch_up(db, settings, group, base - timedelta(days=PROPOSAL_DAYS), base)
    # So are the claims that wait, half of them approved and to be paid. Without an IBAN: the
    # load test runs without a key for bank data
    for index in range(OPEN_CLAIMS if members else 0):
        member = members[index % len(members)]
        claim = expenses.submit(
            db,
            settings,
            books_id,
            member,
            expenses.ClaimValues(
                Decimal(10 + index), base - timedelta(days=index), f"Einkauf {index + 1}"
            ),
            expenses.Upload(io.BytesIO(pdf), f"Bon-{index + 1}.pdf"),
            member,
        )
        if index % 2:
            ledger_id = by_number["68200"]["id"]
            expenses.approve(db, books_id, claim.id, ledger_id, None, members[0])
    _audit_rows(db, books_id)


def seed_friends(
    db: Session,
    settings: Settings,
    account: Account,
    number: int,
    count: int,
    store: FileStore,
    pdf: bytes,
    treasurer: User,
) -> None:
    """Adds a friends' association with books of its own to an account (#1390).

    Its group has nothing but the bookkeeping, so the pages of both groups name whose books they
    show and every query has to tell two sets of books apart.

    :param db: Database session, the caller commits.
    :param settings: Settings of the app.
    :param account: The account, its club has its books already.
    :param number: Number of the test group the account belongs to.
    :param count: Entries to write.
    :param store: File store for the receipts.
    :param pdf: Content of every receipt.
    :param treasurer: Member of the club who keeps these books as well.
    """
    group = Group(
        slug=friends_slug(number), name=f"Lastförderverein {number:03d}", account_id=account.id
    )
    # Nothing of the other modules, not even what new groups start with
    group.enabled_modules = []
    db.add(group)
    db.flush()
    create_standard_roles(db, group)
    membership = Membership(user_id=treasurer.id, group_id=group.id)
    set_standard_role(db, membership, Role.MEMBER)
    membership.roles.append(standard_role(db, group.id, "kassier"))
    db.add(membership)
    db.flush()
    create_books(db, settings, account, f"Förderverein {number:03d}", group)
    seed_accounting(db, settings, group, count, store, pdf, [treasurer])


def _audit_rows(db: Session, books_id: uuid.UUID) -> None:
    """Writes an audit that is going on, of the fiscal year with the most entries (#704).

    :param db: Database session, the caller commits.
    :param books_id: The account.
    """
    year = db.scalars(
        select(AccountingFiscalYear)
        .where(AccountingFiscalYear.books_id == books_id)
        .order_by(AccountingFiscalYear.last_number.desc())
    ).first()
    if year is None or not year.last_number:
        return
    audit = AccountingAudit(
        books_id=books_id,
        fiscal_year_id=year.id,
        starts_on=year.starts_on,
        ends_on=min(year.ends_on, today()),
        first_auditor_name="Kassenprüfer 1",
    )
    db.add(audit)
    db.flush()
    drawn = db.scalars(
        select(AccountingEntry)
        .where(AccountingEntry.fiscal_year_id == year.id, AccountingEntry.number.is_not(None))
        .order_by(AccountingEntry.number)
        .limit(AUDITED)
    ).all()
    db.add(
        AccountingAuditSample(
            books_id=books_id,
            audit_id=audit.id,
            kind=AuditSampleKind.RANDOM,
            seed=1,
            size=AUDITED,
            population=year.last_number,
            drawn=len(drawn),
        )
    )
    moment = now().isoformat()
    for index, entry in enumerate(drawn):
        asked = index % ASK_EVERY == 0
        state = AuditMarkState.QUESTION if asked else AuditMarkState.CHECKED
        note = {"kind": state, "at": moment, "by_id": None, "by_name": audit.first_auditor_name}
        db.add(
            AccountingAuditMark(
                books_id=books_id,
                audit_id=audit.id,
                entry_id=entry.id,
                sampled=True,
                state=state,
                notes=[{**note, "text": "Wofür war das?" if asked else ""}],
                entry_digest=entry_digest(entry),
            )
        )
    db.flush()


def _donation_rows(
    db: Session,
    books_id: uuid.UUID,
    entries: list[dict[str, object]],
    store: FileStore,
    pdf: bytes,
    row: Callable[..., dict[str, object]],
) -> None:
    """Writes donors, donations and receipts (#700) for some of the income.

    :param db: Database session.
    :param books_id: The account.
    :param entries: Entries as they were written.
    :param store: File store for the receipts.
    :param pdf: Content of every receipt.
    :param row: Completes a row, see ``seed_accounting``.
    """
    address = {"street": "Musterweg 1", "postal_code": "12345", "city": "Musterhausen"}
    donors = [row(name=f"Spender {index + 1}", **address) for index in range(DONORS)]
    donations, receipts, items = [], [], []
    numbers: dict[int, int] = {}
    digest = hashlib.sha256(pdf).hexdigest()
    for index, entry in enumerate(entries):
        fits = entry["direction"] == EntryDirection.IN and entry["status"] == EntryStatus.BOOKED
        if index % DONATION_EVERY or not fits:
            continue
        donor, day = donors[len(donations) % DONORS], entry["booked_on"]
        donation = row(
            donor_id=donor["id"],
            kind=DonationKind.MONEY,
            amount=entry["amount"],
            donated_on=day,
            purpose=f"Zweck {index + 1}",
            entry_id=entry["id"],
        )
        donations.append(donation)
        if len(donations) % 2:
            continue
        numbers[day.year] = numbers.get(day.year, 0) + 1
        receipt = {
            "id": uuid.uuid4(),
            "books_id": books_id,
            "year": day.year,
            "number": numbers[day.year],
            "kind": DonationReceiptKind.MONEY,
            "donor_id": donor["id"],
            "donor_name": donor["name"],
            **{f"donor_{name}": value for name, value in address.items()},
            "amount": entry["amount"],
            "period_start": day,
            "period_end": day,
            "issued_on": day,
            "storage_key": accounting_document_key(
                account_of(db, books_id), day.year, f"{uuid.uuid4()}.pdf"
            ),
            "size": len(pdf),
            "sha256": digest,
        }
        store.write_bytes(receipt["storage_key"], pdf)
        receipts.append(receipt)
        items.append(
            {
                "books_id": books_id,
                "receipt_id": receipt["id"],
                "donation_id": donation["id"],
            }
        )
    for model, rows in (
        (AccountingDonor, donors),
        (AccountingDonation, donations),
        (AccountingDonationReceipt, receipts),
        (AccountingDonationReceiptItem, items),
    ):
        if rows:
            db.execute(insert(model), rows)


def _bank_rows(
    db: Session,
    books_id: uuid.UUID,
    money_id: uuid.UUID,
    entries: list[dict[str, object]],
    documents: list[dict[str, object]],
) -> None:
    """Writes a statement with a transaction for half of the entries and some nobody has booked.

    :param db: Database session.
    :param books_id: The account.
    :param money_id: Its bank account.
    :param entries: Rows of the entries, stored already.
    :param documents: Rows of the receipts; the first one stands for the file of the statement.
    """
    known = [row for row in entries if row["money_account_id"] == money_id][::MATCH_EVERY]
    if not known or not documents:
        return
    # Open transactions that fit entries without one, so the page works out suggestions
    others = [row for row in entries if row["money_account_id"] == money_id][1::MATCH_EVERY]
    chosen = [(row, True) for row in known] + [(row, False) for row in others[-OPEN_TRANSACTIONS:]]
    days = [row["booked_on"] for row, _done in chosen]
    turnover = sum(_signed(row) for row, _done in chosen)
    bank_import = AccountingBankImport(
        books_id=books_id,
        money_account_id=money_id,
        document_id=documents[0]["id"],
        file_format=BankFileFormat.CAMT,
        starts_on=min(days),
        ends_on=max(days),
        opening_balance=Decimal("1000.00"),
        closing_balance=Decimal("1000.00") + turnover,
        turnover=turnover,
        transaction_count=len(chosen),
        duplicate_count=0,
        ignored_count=0,
    )
    db.add(bank_import)
    db.flush()
    transactions, links = [], []
    for position, (entry, done) in enumerate(chosen, start=1):
        amount, purpose = _signed(entry), str(entry["external_reference"])
        transactions.append(
            {
                "id": uuid.uuid4(),
                "books_id": books_id,
                "money_account_id": money_id,
                "import_id": bank_import.id,
                "position": position,
                "booked_on": entry["booked_on"],
                "amount": amount,
                "counterparty": entry["counterparty"],
                "purpose": purpose,
                "fingerprint": fingerprint(entry["booked_on"], amount, purpose),
                "status": BankTransactionStatus.MATCHED if done else BankTransactionStatus.OPEN,
            }
        )
        if done:
            links.append(
                {
                    "transaction_id": transactions[-1]["id"],
                    "entry_id": entry["id"],
                    "books_id": books_id,
                }
            )
    db.execute(insert(AccountingBankTransaction), transactions)
    db.execute(insert(AccountingBankLink), links)
    ledger_id = db.scalar(
        select(AccountingLedgerAccount.id)
        .where(
            AccountingLedgerAccount.books_id == books_id,
            AccountingLedgerAccount.kind == LedgerKind.EXPENSE,
        )
        .limit(1)
    )
    for index in range(RECURRING):
        db.add(
            AccountingBankRule(
                books_id=books_id,
                direction=EntryDirection.OUT,
                search_text=f"Partner {index + 1}",
                ledger_account_id=ledger_id,
            )
        )
    db.flush()


def _signed(entry: dict[str, object]) -> Decimal:
    """Gives the amount of an entry the sign the bank shows.

    :param entry: Row of the entry.
    :return: Positive for money in.
    """
    amount = Decimal(str(entry["amount"]))
    return amount if entry["direction"] == EntryDirection.IN else -amount
