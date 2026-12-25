# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the module Buchhaltung (#692): the books of the demo club.

The books belong to the account and are led by Beispielstadt, so they are written once and in
German. They hold the shipped chart of accounts, a bank account and a cash box with their opening
balances, a cost center of each kind (the band, the summer festival, the youth work) and the
entries of the last weeks: membership fees, a sponsor, the summer festival split over three
accounts and two cost centers, a purchase with its invoice, software from abroad whose tax the
club owes itself, a ticket sale with a fee kept back, cash brought to the bank, a finished and an
unfinished draft. The month of the oldest entries is locked, and the rent booked twice in it is
taken back by a reversal (#695). Booked entries without a receipt say why, and an invoice and the
photo of a till receipt wait in the inbox (#694). What the groups of the club bought in the modules
Noten and Inventar is proposed (#697): one purchase is booked with its invoice, a repair got dearer
after it was booked, one is rejected, the others wait, one of them with its payment. Two payments
come again (#1004): the rent has made its latest draft, the insurance waits for its date, and the
paused magazine has an end. A bank statement of the last weeks is imported (#696): some
transactions are assigned, one became an entry with a rule for the next one, the others wait with
and without a suggestion. What members paid for the club waits for the treasurer, is paid or done
(``auslagen.py``, #699), and who gave something to the club gets a receipt for it (``spenden.py``,
#700); one more donation waits in the statement. The year has a budget (#701) for groups of
accounts and single ones: something is exceeded, something nearly used up, and the festival shows
plan and actual on its page in the organisation. The year before is closed and full of entries
(``vorjahr.py``, #703), the reports compare with it.

Names, numbers and amounts are invented. The day of every entry counts back from today, each
calendar year they touch gets a fiscal year. Running it again changes nothing.
"""

import io
import uuid
from calendar import monthrange
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AccountingCostCenter,
    AccountingDocumentKind,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingProposal,
    EntryDirection,
    Group,
    InventoryMaintenance,
    LedgerKind,
    MoneyAccountKind,
    PlanningProject,
    RecurringRhythm,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import bank_matching, bank_rules, entry_form, proposals, sources
from tutti.modules.buchhaltung.bank_imports import import_statement
from tutti.modules.buchhaltung.budget import create_line
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.cost_centers import create_cost_center
from tutti.modules.buchhaltung.documents import (
    DocumentValues,
    link_document,
    store_document,
)
from tutti.modules.buchhaltung.entries import EntryValues, LineValues, book_entry, create_entry
from tutti.modules.buchhaltung.ledger_groups import list_groups
from tutti.modules.buchhaltung.ledgers import create_ledger_account, load_chart
from tutti.modules.buchhaltung.locking import lock_until
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.recurring import RecurringValues, create_recurring
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.setup import set_vat_status
from tutti.modules.buchhaltung.start import prepare_books
from tutti.modules.buchhaltung.years import create_fiscal_year
from tutti.modules.inventar.accounting import MAINTENANCE_SOURCE
from tutti.modules.noten.accounting import SCORE_SET_SOURCE
from tutti.seed.auslagen import seed_expenses
from tutti.seed.pruefung import seed_audits
from tutti.seed.samples import photo_jpeg, receipt_pdf, statement_camt
from tutti.seed.spenden import seed_donations
from tutti.seed.vorjahr import BAND, YOUTH, seed_year_before
from tutti.seed.vorjahr import FESTIVAL as FEST

# Example IBAN of the documentation of the standard, belongs to nobody
DEMO_IBAN = "DE89370400440532013000"
# Further ones, for the other side of transactions
SHOP_IBAN = "DE75512108001245126199"
MEMBER_IBAN = "DE02120300000000202051"
# What lay there when the first entries of the last weeks were made, the end of the year before
BANK_OPENING, CASH_OPENING = Decimal("4210.55"), Decimal("185.20")
# What the books say about the bank account before the first transaction of the statement, without
# the purchases paid before
STATEMENT_OPENING = Decimal("5092.55")
FESTIVAL = "Sommerfest Beispielstadt"
# Oldest entry in days before today, decides which fiscal years the books need
FIRST_DAY = 80


def seed_accounting(db: Session, settings: Settings, group: Group) -> None:
    """Writes the books of the demo club; books that exist are left alone.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the key for the IBAN.
    :param group: Leading group of the books.
    """
    account_id = group.account_id
    if db.scalar(
        select(AccountingFiscalYear.id).where(AccountingFiscalYear.account_id == account_id)
    ):
        return
    base = today()
    prepare_books(db, group)
    load_chart(db, account_id, SKR42)
    ledger = {
        row.number: row
        for row in db.scalars(
            select(AccountingLedgerAccount).where(AccountingLedgerAccount.account_id == account_id)
        )
    }
    oldest = (base - timedelta(days=FIRST_DAY)).year
    before = create_fiscal_year(db, account_id, oldest - 1)
    years = [create_fiscal_year(db, account_id, year) for year in sorted({oldest, base.year})]
    set_vat_status(db, account_id, VatStatus.SMALL_BUSINESS, before.starts_on)
    bank = create_money_account(
        db,
        settings,
        account_id,
        name="Vereinskonto",
        kind=MoneyAccountKind.BANK,
        ledger_account_id=ledger["18000"].id,
        # Without a key the demo shows the bank account without its number
        iban=DEMO_IBAN if data_crypto.available(settings) else "",
    )
    cash = create_money_account(
        db,
        settings,
        account_id,
        name="Barkasse",
        kind=MoneyAccountKind.CASH,
        ledger_account_id=ledger["16000"].id,
    )
    band = db.scalar(
        select(AccountingCostCenter).where(
            AccountingCostCenter.account_id == account_id,
            AccountingCostCenter.group_id == group.id,
        )
    )
    youth = create_cost_center(db, account_id, name="Jugendarbeit", code="JUGEND")
    project = db.scalar(
        select(PlanningProject).where(
            PlanningProject.group_id == group.id, PlanningProject.name == FESTIVAL
        )
    )
    festival = create_cost_center(db, account_id, name=FESTIVAL, code="FEST", project=project)
    # Something archived on every list of the setup (#693)
    create_cost_center(db, account_id, name="Altes Probelokal", code="LOKAL-ALT").archived = True
    create_ledger_account(
        db, account_id, number="69990", name="Vereinszeitung", kind=LedgerKind.EXPENSE
    ).archived = True

    def line(
        number: str,
        amount: str,
        center: object = band,
        sphere: Sphere | None = None,
        tax_key: TaxKey | None = None,
    ) -> LineValues:
        """Builds a line from the number of its ledger account.

        :param number: Number of the ledger account.
        :param amount: Gross amount.
        :param center: Cost center.
        :param sphere: Sphere when it differs from the usual one.
        :param tax_key: Tax key when it differs from the usual one.
        :return: The line.
        """
        return LineValues(
            ledger_account_id=ledger[number].id,
            amount=Decimal(amount),
            cost_center_id=center.id,
            sphere=sphere,
            tax_key=tax_key,
        )

    # The festival of the year before is no part of the project, whose budget adds up all years
    last_festival = create_cost_center(
        db, account_id, name=f"{FESTIVAL} {before.name}", code=f"FEST-{before.name}"
    )
    seed_year_before(
        db,
        settings,
        group,
        before,
        (bank, BANK_OPENING),
        (cash, CASH_OPENING),
        lambda number, amount, key: line(
            number, amount, {BAND: band, YOUTH: youth, FEST: last_festival}[key]
        ),
    )
    last_festival.archived = True

    def entry(days: int, direction: EntryDirection, amount: str, text: str, **values: object):  # noqa: ANN202
        """Creates a draft some days before today.

        :param days: Days before today.
        :param direction: Direction.
        :param amount: Amount.
        :param text: Text of the entry.
        :param values: Further values of ``EntryValues``; the bank account unless named.
        :return: The draft.
        """
        values.setdefault("money_account_id", bank.id)
        return create_entry(
            db,
            group,
            EntryValues(
                booked_on=base - timedelta(days=days),
                direction=direction,
                amount=Decimal(amount),
                text=text,
                **values,
            ),
        )

    def invoice(issuer: str, number: str, day: date, position: str, amount: str):  # noqa: ANN202
        """Stores an invented invoice.

        :param issuer: Who wrote it.
        :param number: Its number.
        :param day: Its date.
        :param position: What was bought.
        :param amount: Amount in euros.
        :return: The receipt.
        """
        shown = f"{amount.replace('.', ',')} €"
        return store_document(
            db,
            settings,
            group,
            io.BytesIO(receipt_pdf(issuer, number, [(position, shown)])),
            f"Rechnung-{number}.pdf",
            DocumentValues(AccountingDocumentKind.INVOICE, day, Decimal(amount), issuer),
        )

    money_in, money_out = EntryDirection.IN, EntryDirection.OUT
    # In the order of their days, so the numbers follow the calendar
    fees = entry(
        FIRST_DAY,
        money_in,
        "1240.00",
        "Mitgliedsbeiträge",
        no_document_reason="Steht auf dem Kontoauszug",
        lines=(line("40000", "1120.00"), line("40000", "120.00", youth)),
    )
    book_entry(db, group, fees)
    rent, twice = (
        entry(
            FIRST_DAY,
            money_out,
            "120.00",
            "Miete für das Probelokal",
            counterparty="Gemeinde Beispielstadt",
            no_document_reason="Mietvertrag liegt im Vereinsordner",
            lines=(line("63080", "120.00"),),
        )
        for _ in range(2)
    )
    book_entry(db, group, rent)
    book_entry(db, group, twice)
    day = base - timedelta(days=66)
    uniforms = entry(
        62,
        money_out,
        "238.00",
        "Hemden für neue Mitglieder",
        document_date=day,
        external_reference="2041",
        counterparty="Trachtenhaus Muster",
        lines=(line("68501", "238.00"),),
    )
    link_document(
        db, group, uniforms, invoice("Trachtenhaus Muster", "2041", day, "7 Hemden", "238.00")
    )
    book_entry(db, group, uniforms)
    # The month of the oldest entries: over for at least 50 days, so nothing that follows is in it
    first = base - timedelta(days=FIRST_DAY)
    lock_until(db, settings, group, first.replace(day=monthrange(first.year, first.month)[1]))
    paid = _seed_proposals(db, settings, group, years[0].starts_on)
    paid += seed_expenses(db, settings, group)
    # Came in, so it raises what was there before the statement
    paid -= seed_donations(db, settings, group)
    reverse_entry(db, group, twice, base - timedelta(days=40), "Miete doppelt gebucht")
    takings = entry(
        34,
        money_in,
        "2486.50",
        "Einnahmen am Sommerfest",
        money_account_id=cash.id,
        no_document_reason="Zählprotokoll liegt im Ordner der Festkasse",
        lines=(
            line("42051", "1310.00", festival),
            line("42052", "986.50", festival),
            line("42070", "190.00", youth),
        ),
    )
    book_entry(db, group, takings)
    deposit = entry(
        32,
        EntryDirection.TRANSFER,
        "2300.00",
        "Festeinnahmen eingezahlt",
        money_account_id=cash.id,
        transfer_money_account_id=bank.id,
        no_document_reason="Umbuchung zwischen eigenen Konten",
    )
    book_entry(db, group, deposit)
    day = base - timedelta(days=25)
    software = entry(
        25,
        money_out,
        "24.00",
        "Notensatzprogramm, ein Jahr",
        document_date=day,
        external_reference="INV-88120",
        counterparty="Scoreware Example Ltd.",
        # The invoice comes from abroad without VAT, the club owes the tax itself
        lines=(line("64950", "24.00", tax_key=TaxKey.REVERSE_CHARGE),),
    )
    link_document(
        db,
        group,
        software,
        invoice("Scoreware Example Ltd.", "INV-88120", day, "Licence, 1 year", "24.00"),
    )
    book_entry(db, group, software)
    tickets = entry(
        12,
        money_in,
        "392.40",
        "Kartenvorverkauf Herbstkonzert, Gebühr einbehalten",
        counterparty="Ticketbüro Beispielstadt",
        no_document_reason="Steht auf dem Kontoauszug",
        lines=(
            line("42010", "400.00"),
            line("68550", "-7.60", sphere=Sphere.PURPOSE_BUSINESS),
        ),
    )
    book_entry(db, group, tickets)
    # Drafts: one that only has to be booked, one somebody noted down quickly
    entry(
        5,
        money_in,
        "150.00",
        "Anzeige im Programmheft",
        counterparty="Bäckerei Muster",
        lines=(line("42110", "150.00"),),
    )
    entry(2, money_out, "31.90", "Getränke für die Probe", money_account_id=cash.id)
    # Payments that come again; the rent was due a week ago, so its draft is there already
    for name, rhythm, due, values, paused, ends_on in (
        (
            "Miete Probelokal",
            RecurringRhythm.MONTHLY,
            base - timedelta(days=7),
            {
                "amount": Decimal("120.00"),
                "text": "Miete für das Probelokal",
                "counterparty": "Gemeinde Beispielstadt",
                "no_document_reason": "Mietvertrag liegt im Vereinsordner",
                "lines": (line("63080", "120.00"),),
            },
            False,
            None,
        ),
        (
            "Versicherung der Instrumente",
            RecurringRhythm.YEARLY,
            base + timedelta(days=45),
            {
                "amount": Decimal("312.40"),
                "text": "Instrumentenversicherung, Jahresbeitrag",
                "counterparty": "Versicherung Muster",
                "lines": (line("64000", "312.40"),),
            },
            False,
            None,
        ),
        (
            "Fachzeitschrift",
            RecurringRhythm.QUARTERLY,
            base + timedelta(days=20),
            {
                "amount": Decimal("18.90"),
                "text": "Abonnement der Fachzeitschrift",
                "counterparty": "Verlag Muster",
                "lines": (line("68200", "18.90"),),
            },
            True,
            base + timedelta(days=400),
        ),
    ):
        create_recurring(
            db,
            group,
            RecurringValues(
                name,
                rhythm,
                EntryValues(booked_on=due, direction=money_out, money_account_id=bank.id, **values),
                ends_on=ends_on,
                paused=paused,
            ),
        )
    # The inbox: receipts somebody uploaded that nobody has booked yet
    invoice(
        "Notenversand Muster", "2077", base - timedelta(days=4), "Partitur und Stimmen", "64.50"
    )
    store_document(
        db,
        settings,
        group,
        io.BytesIO(photo_jpeg("Kassenbon", (214, 209, 196))),
        "Foto-Kassenbon.jpg",
        DocumentValues(AccountingDocumentKind.RECEIPT, base - timedelta(days=2), Decimal("31.90")),
    )

    # The statement of the last weeks; the tickets and the rent wait with a good suggestion
    moves = [
        (base - timedelta(days=days), *rest)
        for days, *rest in (
            (32, "2300.00", "Stadtkapelle Beispielstadt", "", "Bargeldeinzahlung Sommerfest"),
            (25, "-24.00", "Scoreware Example Ltd.", "", "INV-88120"),
            (20, "-6.90", "", "", "Kontoführung, Preis für den Monat"),
            (14, "40.00", "Erika Beispiel", MEMBER_IBAN, "Mitgliedsbeitrag"),
            (12, "392.40", "Ticketbüro Beispielstadt", "", "Vorverkauf Herbstkonzert"),
            (9, "-42.00", "Notenversand Muster", SHOP_IBAN, "Noten, Ihre Bestellung"),
            (7, "-120.00", "Gemeinde Beispielstadt", "", "Miete Probelokal"),
            (4, "-64.50", "Notenversand Muster", SHOP_IBAN, "Rechnung 2077"),
            (3, "75.00", "Familie Beispiel", MEMBER_IBAN, "Spende für die Jugend"),
            (1, "-6.90", "", "", "Kontoführung, Preis für den Monat"),
        )
    ]
    statement = statement_camt(DEMO_IBAN, STATEMENT_OPENING - paid, moves)
    imported = import_statement(db, settings, group, bank.id, statement, "Kontoauszug.xml")
    wanted = bank_matching.TransactionFilter(import_id=imported.id)
    # The newest first
    rows = list(reversed(bank_matching.list_transactions(db, account_id, wanted).rows))
    bank_matching.match(db, group, [rows[0].id], [deposit.id])
    bank_matching.match(db, group, [rows[1].id], [software.id])
    charge = EntryValues(
        booked_on=rows[2].booked_on,
        direction=money_out,
        amount=Decimal("6.90"),
        text="Kontoführung",
        money_account_id=bank.id,
        no_document_reason="Steht auf dem Kontoauszug",
        lines=(line("68550", "6.90"),),
    )
    book_entry(
        db, group, bank_matching.create_entry(db, group, charge, transaction_ids=[rows[2].id])
    )
    bank_rules.remember(db, settings, rows[2], ledger["68550"].id, band.id, "Kontoführung")
    _seed_budget(db, account_id, years[-1].id, ledger, {"": band, "J": youth, "F": festival})
    db.flush()
    # Early in a year nothing is booked in it yet
    newest = max((year for year in years if year.last_number), key=lambda year: year.starts_on)
    seed_audits(db, settings, group, before, newest)


# Plans of the demo club: cost center, number of a ledger account or name of a group, euros, note
BUDGET = (
    ("", "Mitgliedsbeiträge", "1300", ""),
    ("", "Konzerte und Auftritte", "2800", "Herbstkonzert und Adventsspielen"),
    ("", "42110", "450", "Drei Anzeigen im Programmheft"),
    ("", "Noten und Instrumente", "900", ""),
    ("", "Uniformen und Kleidung", "250", "Nur neue Mitglieder"),
    ("", "Räume und Energie", "1440", "120 € im Monat"),
    ("", "64000", "320", ""),
    ("", "68550", "12", "Vor der Preiserhöhung der Bank geplant"),
    ("J", "Mitgliedsbeiträge", "120", ""),
    ("J", "Unterricht und Ausbildung", "600", ""),
    ("J", "Aus- und Fortbildung", "350", "Jugendleiterkurs"),
    ("F", "Festbetrieb", "2500", ""),
    ("F", "Konzerte und Feste", "1100", "Wareneinkauf, Zelt und Musik"),
)


def _seed_budget(
    db: Session,
    account_id: uuid.UUID,
    year_id: uuid.UUID,
    ledger: Mapping[str, AccountingLedgerAccount],
    centers: Mapping[str, AccountingCostCenter],
) -> None:
    """Plans the current fiscal year (#701).

    :param db: Database session.
    :param account_id: The account.
    :param year_id: The year.
    :param ledger: Ledger accounts by number.
    :param centers: Cost centers by the short form in ``BUDGET``.
    """
    # No name of the shipped chart is on both sides
    groups = {row.group.name: row.group.id for row in list_groups(db, account_id)}
    for center, target, amount, note in BUDGET:
        group_id = groups.get(target)
        create_line(
            db,
            account_id,
            year_id,
            amount=Decimal(amount),
            ledger_account_id=ledger[target].id if group_id is None else None,
            ledger_group_id=group_id,
            cost_center_id=centers[center].id,
            note=note,
        )


def _purchase(db: Session, group_ids: Iterable[uuid.UUID], day: date, kind: str):  # noqa: ANN202
    """Finds the proposal of a purchase of the demo data.

    :param db: Database session.
    :param group_ids: Groups it may be of.
    :param day: Day of the purchase.
    :param kind: Kind of its source.
    :return: The proposal, ``None`` when the group has none, e.g. with another set of modules.
    """
    return db.scalar(
        select(AccountingProposal)
        .where(
            AccountingProposal.group_id.in_(group_ids),
            AccountingProposal.occurred_on == day,
            AccountingProposal.source_kind == kind,
        )
        .order_by(AccountingProposal.text, AccountingProposal.id)
        .limit(1)
    )


def _pay(db: Session, group: Group, proposal: AccountingProposal, booked_on: date) -> None:
    """Books a proposal the way its form does, without a change.

    :param db: Database session.
    :param group: Leading group.
    :param proposal: The open proposal.
    :param booked_on: Day of the payment.
    """
    bank = db.scalar(
        select(AccountingMoneyAccount.id).where(
            AccountingMoneyAccount.account_id == group.account_id,
            AccountingMoneyAccount.kind == MoneyAccountKind.BANK,
        )
    )
    form = entry_form.proposal_form(db, proposal)
    values = replace(
        entry_form.read_entry(replace(form, money_account_id=str(bank))),
        booked_on=booked_on,
        no_document_reason="" if proposal.document_id else "Rechnung liegt im Werkstattordner",
    )
    entry = bank_matching.create_entry(db, group, values, proposal_id=proposal.id)
    book_entry(db, group, entry)


def _seed_proposals(db: Session, settings: Settings, group: Group, first: date) -> Decimal:
    """Proposes what the groups of the club bought and decides on three of the purchases (#697).

    An overture with its invoice is booked, the service of a clarinet is booked and got dearer
    afterwards, a purchase of another group is rejected. The rest waits.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param first: First day of the books.
    :return: What was paid from the bank account.
    """
    base, paid = today(), Decimal(0)
    sources.catch_up(db, settings, group, first, base)
    others = select(Group.id).where(Group.account_id == group.account_id, Group.id != group.id)
    overture = _purchase(db, [group.id], base - timedelta(days=60), SCORE_SET_SOURCE)
    # After the locked month, see ``lock_until`` in ``seed_accounting``
    if overture is not None:
        _pay(db, group, overture, base - timedelta(days=49))
        paid += overture.amount
    # The day of ``seed_inventory``
    serviced_on = max(base - timedelta(days=40), date(base.year, 1, 1))
    service = _purchase(db, [group.id], serviced_on, MAINTENANCE_SOURCE)
    if service is not None:
        _pay(db, group, service, min(serviced_on + timedelta(days=2), base))
        paid += service.amount
        record = db.get(InventoryMaintenance, service.source_id)
        record.cost, record.invoice_number = Decimal("71.50"), "HM-2288"
        db.flush()
    elsewhere = _purchase(db, db.scalars(others), base - timedelta(days=60), SCORE_SET_SOURCE)
    if elsewhere is not None:
        proposals.reject(db, group.account_id, elsewhere.id, "War schon vor der Umstellung gebucht")
    return paid
