# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing and cancelling donation receipts (#700).

The kind of a donation decides the template: money and a waived expense get "Geldzuwendung", a thing
gets "Sachzuwendung", several of the first two of one year can share a collective receipt. A thing
is never part of one.

What was issued stays. The PDF is stored with its checksum, name and address are frozen in the row,
and the database refuses every change (migration 0145). A mistake is cancelled with a reason; the
receipt that follows names the one it replaces. Both are kept for ten years.

A receipt is valid without a signature by hand only when all it confirms is money: R 10b.1 Abs. 4
Satz 3 EStR leaves out things and waived expenses, so those are printed and signed.

Only what is certain gets a receipt: the club may issue one (``donation_setup.problems``), the
address is complete, and money is booked. Nothing here commits.
"""

import hashlib
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from tutti.clock import today
from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.mail import mail_enabled, single_address
from tutti.models import (
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonor,
    DonationKind,
    DonationOrigin,
    DonationReceiptKind,
    Group,
    QuotaMetric,
    ReceiptMail,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import audit, donation_pdf, donation_setup, donations
from tutti.modules.buchhaltung.donation_setup import DonationSetup
from tutti.modules.buchhaltung.donations import DonationRow
from tutti.modules.buchhaltung.donors import HOME, missing_address
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import lock_books
from tutti.print_design import picture_png
from tutti.quotas.usage import ensure_room
from tutti.storage import accounting_document_key

logger = logging.getLogger(__name__)

PAGE_SIZE = 50
MAX_REASON = 300
# Donors one request issues receipts for; each one draws a PDF while the books are locked
MAX_DONORS = 100
# Receipts one file for printing holds
MAX_MERGED = 1000


@dataclass(frozen=True)
class Skipped:
    """A donor or a donation that gets no receipt.

    :param donor: The donor.
    :param reason: Why, for the user.
    :param donation_id: The donation, ``None`` when it is about the donor.
    """

    donor: AccountingDonor
    reason: str
    donation_id: uuid.UUID | None = None


@dataclass(frozen=True)
class IssueResult:
    """What issuing the receipts of a year did.

    :param receipts: The new receipts.
    :param skipped: What got none.
    :param remaining: Donors left for the next request.
    """

    receipts: Sequence[AccountingDonationReceipt]
    skipped: Sequence[Skipped]
    remaining: int = 0


@dataclass(frozen=True)
class ReceiptPage:
    """One page of the receipts.

    :param rows: Receipts, the newest first.
    :param total: Number of matching receipts.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[AccountingDonationReceipt]
    total: int
    page: int
    pages: int


# ---- read ----------------------------------------------------------------------------------


def _loaded() -> tuple:
    """Lists what a page shows of a receipt, loaded with it.

    :return: Options for the query.
    """
    receipt = AccountingDonationReceipt
    return (
        joinedload(receipt.donor),
        joinedload(receipt.issued_by),
        joinedload(receipt.cancelled_by),
        joinedload(receipt.replaces),
        selectinload(receipt.donations),
    )


def list_receipts(
    db: Session,
    account_id: uuid.UUID,
    *,
    year: int | None = None,
    donor_id: uuid.UUID | None = None,
    text: str = "",
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> ReceiptPage:
    """Lists the issued receipts, also the cancelled ones.

    :param db: Database session.
    :param account_id: The account.
    :param year: Only receipts for donations of this year.
    :param donor_id: Only those of a donor.
    :param text: Part of the donor's name on the receipt, or its number.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Receipts per page.
    :return: The page.
    """
    receipt = AccountingDonationReceipt
    conditions: list[ColumnElement[bool]] = [receipt.account_id == account_id]
    if year is not None:
        conditions.append(receipt.year == year)
    if donor_id is not None:
        conditions.append(receipt.donor_id == donor_id)
    if text := text.strip():
        conditions.append(
            or_(
                receipt.donor_name.icontains(text, autoescape=True),
                donations.receipt_label().icontains(text, autoescape=True),
            )
        )
    total = db.scalar(select(func.count()).select_from(receipt).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(receipt)
        .where(*conditions)
        .options(*_loaded())
        .order_by(receipt.year.desc(), receipt.number.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ReceiptPage(rows, total, page, pages)


def find_receipt(
    db: Session, account_id: uuid.UUID, receipt_id: uuid.UUID
) -> AccountingDonationReceipt:
    """Loads a receipt of the club.

    :param db: Database session.
    :param account_id: The account.
    :param receipt_id: Its id.
    :return: The receipt, freshly read, with its donations.
    :raises UnknownObjectError: When the club has none with this id.
    """
    receipt = AccountingDonationReceipt
    row = db.scalar(
        select(receipt)
        .where(receipt.id == receipt_id, receipt.account_id == account_id)
        .options(*_loaded())
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise UnknownObjectError
    return row


def replaced_by(
    db: Session, receipt: AccountingDonationReceipt
) -> Sequence[AccountingDonationReceipt]:
    """Finds the receipts that took the place of a cancelled one.

    :param db: Database session.
    :param receipt: The receipt.
    :return: Usually one or none; several when a collective one was split.
    """
    return db.scalars(
        select(AccountingDonationReceipt)
        .where(AccountingDonationReceipt.replaces_id == receipt.id)
        .order_by(AccountingDonationReceipt.created_at)
    ).all()


def filename(receipt: AccountingDonationReceipt) -> str:
    """Names the download.

    :param receipt: The receipt.
    :return: For example ``ZB-2026-0001.pdf``; a cancelled one says so.
    """
    return f"{receipt.label}{'-storniert' if receipt.cancelled_at else ''}.pdf"


def read_pdf(settings: Settings, receipt: AccountingDonationReceipt) -> bytes:
    """Reads the stored PDF and compares it with its checksum.

    :param settings: Settings naming the file store.
    :param receipt: The receipt.
    :return: The PDF exactly as it was issued.
    :raises AccountingError: When the file is gone or is not what was issued.
    """
    try:
        with file_store(settings).local_path(receipt.storage_key) as path:
            content = path.read_bytes()
    except OSError:
        content = b""
    if hashlib.sha256(content).hexdigest() != receipt.sha256:
        logger.error("File of donation receipt %s is missing or was changed", receipt.id)
        raise AccountingError(
            _("Die Datei von %(receipt)s fehlt oder wurde verändert.") % {"receipt": receipt.label},
            409,
            api_code="file_damaged",
        )
    return content


def merged_pdf(db: Session, settings: Settings, account_id: uuid.UUID, year: int) -> bytes | None:
    """Puts the valid receipts of a year into one file, for printing and signing.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param year: Year of the donations.
    :return: The PDF, ``None`` when there are none.
    :raises AccountingError: When a file is missing or there are too many.
    """
    receipt = AccountingDonationReceipt
    rows = db.scalars(
        select(receipt)
        .where(
            receipt.account_id == account_id, receipt.year == year, receipt.cancelled_at.is_(None)
        )
        .order_by(receipt.number)
        .limit(MAX_MERGED + 1)
    ).all()
    if len(rows) > MAX_MERGED:
        raise AccountingError(
            _("Mehr als %(max)s Bestätigungen passen nicht in eine Datei.") % {"max": MAX_MERGED},
            409,
            api_code="limit_reached",
        )
    return donation_pdf.merge([read_pdf(settings, row) for row in rows]) if rows else None


# ---- issue ---------------------------------------------------------------------------------


def _refuse_setup(setup: DonationSetup) -> None:
    """Refuses to issue anything while the club may not.

    :param setup: Settings of the club.
    :raises AccountingError: With the first reason.
    """
    found = donation_setup.problems(setup)
    if found:
        raise AccountingError(found[0], 409)


def blocked(row: DonationRow) -> str:
    """Says why a donation cannot be confirmed now.

    :param row: The donation.
    :return: The reason for the user, empty when it can.
    """
    if row.receipt is not None:
        return _("Schon mit %(receipt)s bestätigt.") % {"receipt": row.receipt.label}
    if missing_address(row.donation.donor):
        return _("Die Anschrift des Spenders ist nicht vollständig.")
    if not row.booked:
        return _("Der Geldeingang ist noch nicht gebucht.")
    return ""


def form_of(kind: DonationKind) -> DonationReceiptKind:
    """Chooses the template for a single donation.

    :param kind: Kind of the donation.
    :return: The template; doing without a refund is a gift of money (§ 10b Abs. 3 S. 5 EStG).
    """
    return (
        DonationReceiptKind.IN_KIND if kind == DonationKind.IN_KIND else DonationReceiptKind.MONEY
    )


def issue(
    db: Session,
    settings: Settings,
    group: Group,
    donation_id: uuid.UUID,
    user: User,
    version: int | None = None,
) -> AccountingDonationReceipt:
    """Issues the receipt for one donation.

    :param db: Database session.
    :param settings: Settings naming the file store and the quotas.
    :param group: Leading group.
    :param donation_id: The donation.
    :param user: Who issues it.
    :param version: Change number the page showed.
    :return: The receipt, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When the club may not issue one or something is missing.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    row = donations.lock_donation(db, group.account_id, donation_id, version)
    setup = donation_setup.read_setup(db, group.account_id)
    _refuse_setup(setup)
    if reason := blocked(row):
        raise AccountingError(reason, 409)
    return _issue(db, settings, group, setup, form_of(row.donation.kind), [row], user)


def issue_year(
    db: Session,
    settings: Settings,
    group: Group,
    year: int,
    user: User,
    donor_id: uuid.UUID | None = None,
) -> IssueResult:
    """Issues what is still missing for a year: one receipt per donor, one more for each thing.

    Two or more gifts of money share a collective receipt, a single one gets the plain form.

    :param db: Database session.
    :param settings: Settings naming the file store and the quotas.
    :param group: Leading group.
    :param year: Calendar year of the donations.
    :param user: Who issues them.
    :param donor_id: Only for this donor, ``None`` for all.
    :return: The new receipts and what got none; at most ``MAX_DONORS`` donors at once.
    :raises AccountingError: When the club may not issue receipts.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    account_id = group.account_id
    lock_books(db, account_id)
    setup = donation_setup.read_setup(db, account_id)
    _refuse_setup(setup)
    donation = AccountingDonation
    ids = db.scalars(
        select(donation.id).where(
            donation.account_id == account_id,
            donations.of_year(year),
            ~donations.confirmed(),
            *((donation.donor_id == donor_id,) if donor_id is not None else ()),
        )
    ).all()
    by_donor: dict[uuid.UUID, list[DonationRow]] = {}
    for row in donations.load_rows(db, ids):
        by_donor.setdefault(row.donation.donor_id, []).append(row)
    receipts: list[AccountingDonationReceipt] = []
    skipped: list[Skipped] = []
    done = remaining = 0
    for rows in sorted(by_donor.values(), key=lambda rows: rows[0].donation.donor.name.casefold()):
        ready = []
        for row in rows:
            if reason := blocked(row):
                skipped.append(Skipped(row.donation.donor, reason, row.donation.id))
            else:
                ready.append(row)
        if not ready:
            continue
        if done == MAX_DONORS:
            remaining += 1
            continue
        done += 1
        money = [row for row in ready if row.donation.kind != DonationKind.IN_KIND]
        if money:
            form = DonationReceiptKind.COLLECTIVE if len(money) > 1 else DonationReceiptKind.MONEY
            receipts.append(_issue(db, settings, group, setup, form, money, user))
        receipts += [
            _issue(db, settings, group, setup, DonationReceiptKind.IN_KIND, [row], user)
            for row in ready
            if row.donation.kind == DonationKind.IN_KIND
        ]
    return IssueResult(receipts, skipped, remaining)


def _next_number(db: Session, account_id: uuid.UUID, year: int) -> int:
    """Finds the next number of a year; numbers of cancelled receipts are not used again.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param year: Year of the donations.
    :return: The number.
    """
    receipt = AccountingDonationReceipt
    last = db.scalar(
        select(func.max(receipt.number)).where(
            receipt.account_id == account_id, receipt.year == year
        )
    )
    return (last or 0) + 1


def _replaced(rows: Sequence[DonationRow]) -> AccountingDonationReceipt | None:
    """Finds the cancelled receipt a new one takes the place of.

    :param rows: The donations it confirms, none of them with a valid receipt.
    :return: The one cancelled last, ``None`` when they were never confirmed.
    """
    former = [receipt for row in rows for receipt in row.receipts]
    return max(former, key=lambda receipt: receipt.cancelled_at or receipt.created_at, default=None)


def donor_lines(donor: AccountingDonor) -> list[str]:
    """Writes name and address of a donor as the receipt shows them.

    :param donor: The donor.
    :return: A line each; the country only when it is not Germany.
    """
    lines = [donor.name, donor.street, f"{donor.postal_code} {donor.city}"]
    country = (donor.country or "").strip()
    return [*lines, country] if country.casefold() not in HOME else lines


def _gift(donation: AccountingDonation) -> donation_pdf.Gift:
    """Reads what the receipt prints of a donation.

    :param donation: The donation.
    :return: Its values.
    """
    return donation_pdf.Gift(
        kind=donation.kind,
        amount=donation.amount,
        donated_on=donation.donated_on,
        description=donation.description,
        age=donation.age,
        condition=donation.condition,
        purchase_price=donation.purchase_price,
        origin=donation.origin,
        valuation=donation.valuation,
        has_document=donation.document_id is not None,
    )


def _sheet(
    settings: Settings,
    setup: DonationSetup,
    *,
    kind: DonationReceiptKind,
    label: str,
    donor: Sequence[str],
    gifts: Sequence[donation_pdf.Gift],
    period: tuple[date, date],
    replaces: str = "",
    sample: bool = False,
    with_signature: bool = True,
) -> donation_pdf.Sheet:
    """Puts together what a receipt says.

    :param settings: Settings naming the file store.
    :param setup: Settings of the club.
    :param kind: The template.
    :param label: Running number.
    :param donor: Name and address of the donor.
    :param gifts: The donations.
    :param period: First and last day.
    :param replaces: Number of the receipt it takes the place of.
    :param sample: Whether it is only a specimen.
    :param with_signature: Whether the picture of the signature may be printed.
    :return: The content.
    :raises AccountingError: When the picture of the signature cannot be read.
    """
    row, books = setup.donations, setup.books
    signature = None
    machine = with_signature and all(gift.kind == DonationKind.MONEY for gift in gifts)
    if machine and donation_setup.machine_ready(row) and row.signature_key:
        signature = picture_png(
            file_store(settings), row.signature_key, donation_setup.SIGNATURE_EDGE
        )
        if signature is None:
            raise AccountingError(
                _("Das Bild der Unterschrift lässt sich nicht lesen. Bitte lade es neu hoch."),
                409,
                api_code="file_damaged",
            )
    assert row.notice_kind is not None and row.notice_date is not None
    return donation_pdf.Sheet(
        kind=kind,
        label=label,
        club=[row.club_name, row.street, f"{row.postal_code} {row.city}"],
        donor=donor,
        gifts=gifts,
        period=period,
        issued_on=today(),
        purposes=row.purposes,
        notice_kind=row.notice_kind,
        notice_date=row.notice_date,
        notice_period=row.notice_period,
        # The wording says "des Finanzamtes" itself
        tax_office=books.tax_office.removeprefix("Finanzamt").strip() or books.tax_office,
        tax_number=books.tax_number,
        fees_deductible=row.fees_deductible,
        place=row.city,
        replaces=replaces,
        machine_reported_on=row.machine_reported_on if signature else None,
        signature=signature,
        signer=row.signer,
        sample=sample,
    )


def _issue(
    db: Session,
    settings: Settings,
    group: Group,
    setup: DonationSetup,
    kind: DonationReceiptKind,
    rows: Sequence[DonationRow],
    user: User,
) -> AccountingDonationReceipt:
    """Draws, stores and records a receipt.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store and the quotas.
    :param group: Leading group.
    :param setup: Settings of the club, checked.
    :param kind: The template.
    :param rows: Donations of one donor and one year, all of them can be confirmed.
    :param user: Who issues it.
    :return: The receipt, flushed.
    :raises AccountingError: When the picture of the signature cannot be read.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    account_id = group.account_id
    ensure_room(db, settings, account_id, QuotaMetric.STORAGE)
    gifts = sorted((row.donation for row in rows), key=lambda each: (each.donated_on, each.id))
    donor, year = gifts[0].donor, gifts[0].donated_on.year
    first, last = gifts[0].donated_on, gifts[-1].donated_on
    if kind == DonationReceiptKind.COLLECTIVE:
        first, last = date(year, 1, 1), min(date(year, 12, 31), today())
    number, former = _next_number(db, account_id, year), _replaced(rows)
    receipt = AccountingDonationReceipt(
        id=uuid.uuid4(),
        account_id=account_id,
        year=year,
        number=number,
        kind=kind,
        donor_id=donor.id,
        donor_name=donor.name,
        donor_street=donor.street,
        donor_postal_code=donor.postal_code,
        donor_city=donor.city,
        donor_country=donor.country,
        amount=sum(each.amount for each in gifts),
        period_start=first,
        period_end=last,
        issued_on=today(),
        issued_by_id=user.id,
        issued_by_name=user.display_name[:200],
        replaces_id=former.id if former else None,
    )
    sheet = _sheet(
        settings,
        setup,
        kind=kind,
        label=receipt.label,
        donor=donor_lines(donor),
        gifts=[_gift(each) for each in gifts],
        period=(first, last),
        replaces=former.label if former else "",
    )
    content, store = donation_pdf.render_receipt(sheet), file_store(settings)
    key = accounting_document_key(account_id, today().year, f"{uuid.uuid4()}.pdf")
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, content)
    receipt.storage_key, receipt.size = key, len(content)
    receipt.sha256 = hashlib.sha256(content).hexdigest()
    receipt.machine_made = sheet.machine_reported_on is not None
    db.add(receipt)
    db.flush()
    for each in gifts:
        db.add(
            AccountingDonationReceiptItem(
                receipt_id=receipt.id, donation_id=each.id, account_id=account_id
            )
        )
        donations.record(db, group, each, "receipt_issued", {"part": receipt.label})
    db.flush()
    audit.log(
        db,
        account_id,
        "receipt_issued",
        audit.RECEIPT_KIND,
        receipt.id,
        receipt.label,
        {
            "kind": kind,
            "amount": receipt.amount,
            "donations": len(gifts),
            "sha256": receipt.sha256,
            **({"replaces": former.label} if former else {}),
        },
    )
    return receipt


# Fictional donations of the specimen
SAMPLE_GIFTS = {
    DonationReceiptKind.MONEY: (
        donation_pdf.Gift(DonationKind.MONEY, Decimal(150), date(2026, 3, 2)),
    ),
    DonationReceiptKind.COLLECTIVE: (
        donation_pdf.Gift(DonationKind.MONEY, Decimal(100), date(2026, 3, 2)),
        donation_pdf.Gift(DonationKind.EXPENSE_WAIVER, Decimal(48), date(2026, 6, 14)),
    ),
    DonationReceiptKind.IN_KIND: (
        donation_pdf.Gift(
            kind=DonationKind.IN_KIND,
            amount=Decimal(750),
            donated_on=date(2026, 3, 2),
            description="Tenorhorn in B, Seriennummer 12345",
            age="12 Jahre",
            condition="gebraucht, gut spielbar",
            purchase_price=Decimal(2400),
            origin=DonationOrigin.PRIVATE,
            valuation="Schätzung eines Musikhauses",
            has_document=True,
        ),
    ),
}


def sample(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    kind: DonationReceiptKind,
    *,
    with_signature: bool = False,
) -> bytes:
    """Draws a specimen with the settings of the club, so somebody can check them before use.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param kind: The template.
    :param with_signature: Whether the caller may see the picture of the signature.
    :return: The PDF, marked "MUSTER"; nothing is stored.
    :raises AccountingError: While something is missing in the settings.
    """
    setup = donation_setup.read_setup(db, account_id)
    _refuse_setup(setup)
    return donation_pdf.render_receipt(
        _sheet(
            settings,
            setup,
            kind=kind,
            label="ZB-2026-0000",
            donor=["Erika Beispiel", "Hauptstraße 5", "12345 Beispielstadt"],
            gifts=SAMPLE_GIFTS[kind],
            period=(date(2026, 1, 1), date(2026, 12, 31)),
            sample=True,
            with_signature=with_signature,
        )
    )


# ---- cancel --------------------------------------------------------------------------------


def _lock_receipt(
    db: Session, account_id: uuid.UUID, receipt_id: uuid.UUID
) -> AccountingDonationReceipt:
    """Locks a receipt and then the books.

    The worker holds a receipt while it sends the mail and needs the books afterwards. So the
    receipt always comes first, and nobody blocks the books while a mail goes out.

    :param db: Database session.
    :param account_id: The account.
    :param receipt_id: Its id.
    :return: The receipt, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    """
    receipt = AccountingDonationReceipt
    db.execute(
        select(receipt.id)
        .where(receipt.id == receipt_id, receipt.account_id == account_id)
        .with_for_update()
    )
    lock_books(db, account_id)
    return find_receipt(db, account_id, receipt_id)


def cancel(
    db: Session, group: Group, receipt_id: uuid.UUID, reason: str, user: User
) -> AccountingDonationReceipt:
    """Cancels a receipt; it stays with its number, its donations can be confirmed again.

    :param db: Database session.
    :param group: Leading group.
    :param receipt_id: The receipt.
    :param reason: Why it was wrong.
    :param user: Who cancels it.
    :return: The receipt, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: Without a reason or when it is cancelled already.
    """
    receipt = _lock_receipt(db, group.account_id, receipt_id)
    if receipt.cancelled_at is not None:
        raise AccountingError(
            _("Diese Bestätigung ist schon storniert."), 409, api_code="already_done"
        )
    reason = " ".join(reason.split())
    if not reason:
        raise AccountingError(_("Bitte gib einen Grund an."), field="reason")
    if len(reason) > MAX_REASON:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": MAX_REASON},
            field="reason",
        )
    receipt.cancelled_at, receipt.cancelled_by_id = utc_now(), user.id
    receipt.cancel_reason = reason
    if receipt.mail_state == ReceiptMail.QUEUED:
        receipt.mail_state = ReceiptMail.NONE
    for donation in receipt.donations:
        # The donation changes with it, a page that shows it as confirmed is out of date
        donation.updated_at = utc_now()
        donations.record(db, group, donation, "receipt_cancelled", {"part": receipt.label})
    db.flush()
    audit.log(
        db,
        group.account_id,
        "receipt_cancelled",
        audit.RECEIPT_KIND,
        receipt.id,
        receipt.label,
        {"reason": reason},
    )
    return receipt


# ---- mail ----------------------------------------------------------------------------------


def mail_blocked(settings: Settings, receipt: AccountingDonationReceipt) -> str:
    """Says why a receipt cannot be sent by mail.

    :param settings: Settings with the relay.
    :param receipt: The receipt.
    :return: The reason for the user, empty when it can.
    """
    if receipt.cancelled_at is not None:
        return _("Diese Bestätigung ist storniert.")
    if not receipt.machine_made:
        return _(
            "Diese Bestätigung braucht eine Unterschrift von Hand. Bitte drucke sie aus und gib "
            "sie unterschrieben weiter."
        )
    if not mail_enabled(settings):
        return _("Der E-Mail-Versand ist auf dieser Instanz nicht eingerichtet.")
    return ""


def queue_mail(
    db: Session, settings: Settings, account_id: uuid.UUID, receipt_id: uuid.UUID, to: str = ""
) -> AccountingDonationReceipt:
    """Puts a receipt into the queue of the worker, also a second time.

    :param db: Database session.
    :param settings: Settings with the relay.
    :param account_id: The account.
    :param receipt_id: The receipt.
    :param to: Address, empty for the one of the donor.
    :return: The receipt, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it cannot be sent, or for a bad address.
    """
    receipt = _lock_receipt(db, account_id, receipt_id)
    if reason := mail_blocked(settings, receipt):
        raise AccountingError(reason, 409)
    address = to.strip() or receipt.donor.email
    if not address or len(address) > 254 or not single_address(address):
        raise AccountingError(_("Bitte gib eine gültige E-Mail-Adresse ein."), field="email")
    _queue(receipt, address)
    db.flush()
    return receipt


def _queue(receipt: AccountingDonationReceipt, address: str) -> None:
    """Marks a receipt for the worker (``donation_mail.py``).

    :param receipt: The receipt.
    :param address: Where to.
    """
    receipt.mail_state, receipt.mail_to, receipt.mail_tries = ReceiptMail.QUEUED, address, 0


def unsent(account_id: uuid.UUID, year: int) -> ColumnElement[bool]:
    """Builds the condition for receipts "send all" is about.

    :param account_id: The account.
    :param year: Year of the donations.
    :return: Condition on ``AccountingDonationReceipt``: valid, machine-made and never sent.
    """
    receipt = AccountingDonationReceipt
    return and_(
        receipt.account_id == account_id,
        receipt.year == year,
        receipt.cancelled_at.is_(None),
        receipt.machine_made,
        receipt.mail_state.in_((ReceiptMail.NONE, ReceiptMail.FAILED)),
    )


def count_unsent(db: Session, account_id: uuid.UUID, year: int) -> int:
    """Counts the receipts "send all" would send.

    :param db: Database session.
    :param account_id: The account.
    :param year: Year of the donations.
    :return: Those of donors with an email address.
    """
    receipt, donor = AccountingDonationReceipt, AccountingDonor
    return (
        db.scalar(
            select(func.count())
            .select_from(receipt)
            .join(donor, donor.id == receipt.donor_id)
            .where(unsent(account_id, year), donor.email != "")
        )
        or 0
    )


def queue_year(
    db: Session, settings: Settings, account_id: uuid.UUID, year: int
) -> tuple[int, int]:
    """Queues every receipt of a year that was not sent yet.

    :param db: Database session.
    :param settings: Settings with the relay.
    :param account_id: The account.
    :param year: Year of the donations.
    :return: Number of queued receipts, and of those whose donor has no address.
    :raises AccountingError: Without a relay.
    """
    if not mail_enabled(settings):
        raise AccountingError(
            _("Der E-Mail-Versand ist auf dieser Instanz nicht eingerichtet."),
            409,
            api_code="mail_not_configured",
        )
    # The receipts first, see ``_lock_receipt``
    db.execute(
        select(AccountingDonationReceipt.id)
        .where(unsent(account_id, year))
        .order_by(AccountingDonationReceipt.number)
        .with_for_update()
    )
    lock_books(db, account_id)
    rows = db.scalars(
        select(AccountingDonationReceipt)
        .where(unsent(account_id, year))
        .options(joinedload(AccountingDonationReceipt.donor))
        .execution_options(populate_existing=True)
    ).all()
    queued = 0
    for row in rows:
        if row.donor.email:
            _queue(row, row.donor.email)
            queued += 1
    db.flush()
    return queued, len(rows) - queued
