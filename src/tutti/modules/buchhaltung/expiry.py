# SPDX-License-Identifier: AGPL-3.0-or-later
"""How long the books are kept, and deleting a fiscal year afterwards (#695).

Everything of a fiscal year, entries, receipts and log, is kept for ten years from the end of the
calendar year it ends in (§ 147 AO; decision of 11.12.2026: ten years for all of it). Until then
neither the account nor the instance can be deleted (``groups/retention.py`` asks
``books_retention``), unless the app admin lifts it.

Afterwards nothing goes by itself: the nightly housekeeping and the start page tell which years
have expired, and whoever may lock the books deletes the oldest one after typing its name.
"""

import logging
import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from tutti.clock import to_local, today
from tutti.config import Settings
from tutti.db import read_again
from tutti.file_cleanup import delete_after_commit
from tutti.filestore import file_store
from tutti.groups.retention import Retention, allow_deletion, forbid_deletion
from tutti.i18n import _, ngettext
from tutti.models import (
    AccountingAudit,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingBankImport,
    AccountingBankTransaction,
    AccountingDocument,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonor,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingFiscalYear,
    AccountingOpeningBalance,
    AccountingProposal,
    AccountingSettings,
    ExpenseStatus,
    FiscalYearStatus,
    ObjectEvent,
)
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.books import books_of
from tutti.modules.buchhaltung.documents import keep_sources
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history import DOCUMENT_KIND, DONATION_KIND, ENTRY_KIND
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.years import find_year, list_years

logger = logging.getLogger(__name__)

RETENTION_YEARS = 10


def retain_until(year: AccountingFiscalYear) -> date:
    """Computes how long a fiscal year has to be kept.

    :param year: The year.
    :return: Last day.
    """
    return date(year.ends_on.year + RETENTION_YEARS, 12, 31)


def books_retention(db: Session, books_id: uuid.UUID) -> Retention | None:
    """Tells whether some books have to be kept.

    :param db: Database session.
    :param books_id: The books.
    :return: Reason and last day, ``None`` when nothing is booked in a year that still counts.
    """
    kept = [
        year
        for year in list_years(db, books_id)
        if year.last_number and retain_until(year) >= today()
    ]
    # The club has to keep a copy of every donation receipt as well (§ 50 Abs. 7 EStDV, #700)
    issued_on = db.scalar(
        select(func.max(AccountingDonationReceipt.issued_on)).where(
            AccountingDonationReceipt.books_id == books_id
        )
    )
    receipts_until = date(issued_on.year + RETENTION_YEARS, 12, 31) if issued_on else None
    if receipts_until is not None and (
        receipts_until < today() or (kept and receipts_until <= retain_until(kept[0]))
    ):
        receipts_until = None
    if not kept:
        reason = _("Buchhaltung, Zuwendungsbestätigungen")
        return Retention(reason, receipts_until) if receipts_until else None
    names = ", ".join(year.name for year in reversed(kept))
    reason = ngettext(
        "Buchhaltung, Geschäftsjahr %(names)s", "Buchhaltung, Geschäftsjahre %(names)s", len(kept)
    ) % {"names": names}
    return Retention(reason, receipts_until or retain_until(kept[0]))


def account_retentions(db: Session, account_id: uuid.UUID) -> list[Retention]:
    """Tells what of all the books of an account has to be kept, for its deletion.

    :param db: Database session.
    :param account_id: The account.
    :return: One reason per set of books that somebody has to keep, the main ones first. Further
        books name their legal entity.
    """
    kept = []
    for books in books_of(db, account_id):
        retention = books_retention(db, books.id)
        if retention is None:
            continue
        reason = f"{books.name}: {retention.reason}" if books.name else retention.reason
        kept.append(Retention(reason, retention.until))
    return kept


def note_retention(db: Session, account_id: uuid.UUID, lifted: bool) -> None:
    """Writes into the audit logs that the app admin lifted or restored the retention.

    :param db: Database session.
    :param account_id: The account.
    :param lifted: Whether deleting is allowed from now on.
    """
    action = "retention_lifted" if lifted else "retention_restored"
    for books in books_of(db, account_id):
        if db.get(AccountingSettings, books.id) is not None:
            lock_books(db, books.id)
            audit.log(db, books.id, action, audit.BOOKS_KIND, None, "", {})


def expired_years(db: Session, books_id: uuid.UUID) -> Sequence[AccountingFiscalYear]:
    """Lists the fiscal years that no longer have to be kept.

    :param db: Database session.
    :param books_id: The books.
    :return: Years, the oldest first.
    """
    return [year for year in reversed(list_years(db, books_id)) if retain_until(year) < today()]


def delete_expired_year(
    db: Session, settings: Settings, books_id: uuid.UUID, year_id: uuid.UUID, confirm_name: str
) -> str:
    """Deletes the oldest fiscal year after its retention, with everything only it needed.

    Entries, their receipts and proposals, the expense claims they paid, donations and donation
    receipts that are old enough, the opening balances, the statements of the bank, the audits with
    their reports and the history go. A receipt that also belongs to an entry of a later
    year stays, and a later reversal loses its reference, not its text. Of the audit log the rows go
    whose own ten years are over.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param books_id: The books.
    :param year_id: Id of the year.
    :param confirm_name: Name of the year as typed.
    :return: Name of the deleted year.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is not the oldest one, still has to be kept, is not closed, has
        an open reversal, or the name does not match.
    """
    lock_books(db, books_id)
    year = find_year(db, books_id, year_id)
    read_again(db, year)
    years, name = list_years(db, books_id), year.name
    if retain_until(year) >= today():
        raise AccountingError(_("Dieses Geschäftsjahr muss noch aufbewahrt werden."), 409)
    if year is not years[-1]:
        raise AccountingError(
            _("Lösche zuerst das Geschäftsjahr %(name)s.") % {"name": years[-1].name}, 409
        )
    if year.status != FiscalYearStatus.CLOSED:
        raise AccountingError(_("Schließe das Geschäftsjahr zuerst ab."), 409)
    if confirm_name.strip() != name:
        raise AccountingError(
            _("Der eingegebene Name stimmt nicht mit dem Geschäftsjahr überein."),
            field="confirm_name",
        )
    entry = AccountingEntry
    old = select(entry.id).where(entry.fiscal_year_id == year.id)
    if db.scalar(select(exists().where(entry.reversal_of_id.in_(old), entry.locked_at.is_(None)))):
        # Without its reference an open reversal would be an entry with a negative amount
        raise AccountingError(
            _("Schreibe zuerst die Stornobuchungen zu diesem Geschäftsjahr fest."), 409
        )
    allow_deletion(db)
    statements = _delete_statements(db, year)
    _delete_audits(db, settings, year)
    claims = _claims_of(db, year)
    _delete_donations(db, settings, year)
    counts = _delete_entries(db, settings, year)
    _delete_claims(db, settings, year.books_id, claims)
    counts["documents"] += _delete_files(db, settings, statements)
    for balance in db.scalars(
        select(AccountingOpeningBalance).where(AccountingOpeningBalance.fiscal_year_id == year.id)
    ):
        db.delete(balance)
    db.flush()
    db.delete(year)
    db.flush()
    anchor = _delete_log(db, books_id, years[-2].starts_on if len(years) > 1 else today())
    forbid_deletion(db)
    data = {**counts, **({"anchor": anchor} if anchor else {})}
    audit.log(db, books_id, "year_deleted", audit.YEAR_KIND, year_id, name, data)
    return name


def _delete_audits(db: Session, settings: Settings, year: AccountingFiscalYear) -> None:
    """Deletes the audits of a fiscal year with their reports, they name its entries (#704).

    :param db: Database session that may delete.
    :param settings: Settings naming the file store.
    :param year: The year.
    """
    audits = db.scalars(
        select(AccountingAudit).where(AccountingAudit.fiscal_year_id == year.id)
    ).all()
    ids = [row.id for row in audits]
    for part in (AccountingAuditMark, AccountingAuditSample):
        db.execute(delete(part).where(part.audit_id.in_(ids)))
    delete_after_commit(
        db, file_store(settings), [row.storage_key for row in audits if row.storage_key]
    )
    for row in audits:
        db.delete(row)
    db.flush()


def _delete_statements(db: Session, year: AccountingFiscalYear) -> list[uuid.UUID]:
    """Deletes the statements of the bank up to the end of a fiscal year.

    A statement that goes on into the next year stays, without its transactions of this one.

    :param db: Database session that may delete.
    :param year: The year.
    :return: Receipts the deleted statements came from.
    """
    statement, row = AccountingBankImport, AccountingBankTransaction
    old = db.scalars(
        select(statement).where(
            statement.books_id == year.books_id, statement.ends_on <= year.ends_on
        )
    ).all()
    document_ids = [each.document_id for each in old]
    db.execute(delete(row).where(row.books_id == year.books_id, row.booked_on <= year.ends_on))
    # A later transaction that came with an old file cannot exist: the file ends before it
    for each in old:
        db.delete(each)
    db.flush()
    return document_ids


def _delete_files(db: Session, settings: Settings, document_ids: Sequence[uuid.UUID]) -> int:
    """Deletes the receipts of deleted statements and donations nothing else refers to.

    :param db: Database session that may delete.
    :param settings: Settings naming the file store.
    :param document_ids: The receipts; the ones that went with the entries are gone already.
    :return: Number of receipts deleted.
    """
    document, link = AccountingDocument, AccountingEntryDocument
    rows = db.scalars(
        select(document).where(
            document.id.in_(document_ids),
            ~exists().where(link.document_id == document.id),
            ~exists().where(AccountingBankImport.document_id == document.id),
            ~exists().where(AccountingDonation.document_id == document.id),
        )
    ).all()
    _forget(db, DOCUMENT_KIND, [row.id for row in rows])
    delete_after_commit(
        db, file_store(settings), [row.storage_key for row in rows if row.storage_key]
    )
    for row in rows:
        db.delete(row)
    db.flush()
    return len(rows)


def _forget(db: Session, kind: str, ids: Sequence[uuid.UUID]) -> None:
    """Deletes the history of objects that go.

    :param db: Database session that may delete.
    :param kind: Kind of the objects.
    :param ids: Their ids.
    """
    db.execute(delete(ObjectEvent).where(ObjectEvent.kind == kind, ObjectEvent.object_id.in_(ids)))


def _delete_entries(db: Session, settings: Settings, year: AccountingFiscalYear) -> dict[str, int]:
    """Deletes the entries of a fiscal year with the receipts and proposals only they needed.

    :param db: Database session that may delete.
    :param settings: Settings naming the file store.
    :param year: The year.
    :return: Number of entries and receipts deleted.
    """
    entry, link, document = AccountingEntry, AccountingEntryDocument, AccountingDocument
    entry_ids = select(entry.id).where(entry.fiscal_year_id == year.id)
    entries = db.scalars(select(entry).where(entry.fiscal_year_id == year.id)).all()
    documents = db.scalars(
        select(document).where(
            document.id.in_(select(link.document_id).where(link.entry_id.in_(entry_ids))),
            ~exists().where(link.document_id == document.id, link.entry_id.not_in(entry_ids)),
            # A statement that goes on into the next year keeps its file
            ~exists().where(AccountingBankImport.document_id == document.id),
            # So does a thing somebody gave whose receipt still counts
            ~exists().where(AccountingDonation.document_id == document.id),
        )
    ).all()
    # A receipt a later entry needs loses its proposal, by which a source that deletes the file
    # would find it (#697), so it gets a copy of its own now
    going = {row.id for row in documents}
    keys = db.execute(
        select(document.id, document.source_storage_key)
        .join(AccountingProposal, AccountingProposal.document_id == document.id)
        .where(AccountingProposal.entry_id.in_(entry_ids), document.source_storage_key.is_not(None))
    ).tuples()
    keep_sources(db, settings, [key for row_id, key in keys if key and row_id not in going])
    for proposal in db.scalars(
        select(AccountingProposal).where(AccountingProposal.entry_id.in_(entry_ids))
    ):
        db.delete(proposal)
    for proposal in db.scalars(
        select(AccountingProposal).where(
            AccountingProposal.document_id.in_([row.id for row in documents])
        )
    ):
        proposal.document_id = None
    for reversal in db.scalars(select(entry).where(entry.reversal_of_id.in_(entry_ids))):
        reversal.reversal_of_id = None
    for row in db.scalars(select(link).where(link.entry_id.in_(entry_ids))):
        db.delete(row)
    db.flush()
    _forget(db, ENTRY_KIND, [row.id for row in entries])
    _forget(db, DOCUMENT_KIND, [row.id for row in documents])
    delete_after_commit(
        db, file_store(settings), [row.storage_key for row in documents if row.storage_key]
    )
    for row in (*entries, *documents):
        db.delete(row)
    db.flush()
    return {"entries": len(entries), "documents": len(documents)}


def _expired_receipts(books_id: uuid.UUID, first_kept: date) -> ColumnElement[bool]:
    """Builds the condition for receipts nobody has to keep any more.

    :param books_id: The books.
    :param first_kept: First day of issue that still counts.
    :return: Condition on ``AccountingDonationReceipt``; what a kept receipt replaced stays with it,
        however often it was replaced.
    """
    receipt, older = AccountingDonationReceipt, aliased(AccountingDonationReceipt)
    kept = (
        select(receipt.id, receipt.replaces_id)
        .where(receipt.books_id == books_id, receipt.issued_on >= first_kept)
        .cte("kept", recursive=True)
    )
    kept = kept.union(select(older.id, older.replaces_id).where(older.id == kept.c.replaces_id))
    return and_(
        receipt.books_id == books_id,
        receipt.issued_on < first_kept,
        receipt.id.not_in(select(kept.c.id)),
    )


def _delete_donations(db: Session, settings: Settings, year: AccountingFiscalYear) -> None:
    """Deletes donation receipts whose ten years are over, and what only they needed (#700).

    A receipt counts from the end of the year it was issued in, often one later than its donations;
    those stay with it and only lose their entry.

    :param db: Database session that may delete, the entries of the year are still there.
    :param settings: Settings naming the file store.
    :param year: The fiscal year that goes.
    """
    receipt, item = AccountingDonationReceipt, AccountingDonationReceiptItem
    donation, donor = AccountingDonation, AccountingDonor
    mine = _expired_receipts(year.books_id, date(today().year - RETENTION_YEARS, 1, 1))
    receipts = db.scalars(select(receipt).where(mine)).all()
    ids = [row.id for row in receipts]
    delete_after_commit(db, file_store(settings), [row.storage_key for row in receipts])
    for row in db.scalars(select(item).where(item.receipt_id.in_(ids))).all():
        db.delete(row)
    db.flush()
    # The newest first: a receipt that names an older one goes before it
    for row in sorted(receipts, key=lambda row: (row.created_at, row.number), reverse=True):
        db.delete(row)
        db.flush()
    donations = db.scalars(
        select(donation).where(
            donation.books_id == year.books_id,
            donation.donated_on <= year.ends_on,
            ~exists().where(item.donation_id == donation.id),
        )
    ).all()
    _forget(db, DONATION_KIND, [row.id for row in donations])
    donor_ids = {row.donor_id for row in donations} | {row.donor_id for row in receipts}
    document_ids = [row.document_id for row in donations if row.document_id]
    for gift in donations:
        db.delete(gift)
    db.flush()
    for giver in db.scalars(
        select(donor).where(
            donor.id.in_(donor_ids),
            ~exists().where(donation.donor_id == donor.id),
            ~exists().where(receipt.donor_id == donor.id),
        )
    ).all():
        db.delete(giver)
    db.flush()
    _delete_files(db, settings, document_ids)


def _claims_of(db: Session, year: AccountingFiscalYear) -> Sequence[AccountingExpenseClaim]:
    """Finds the expense claims nobody needs without a fiscal year (#699).

    :param db: Database session.
    :param year: The year, its entries still there.
    :return: Claims paid with one of its entries, and those that ended without an entry by then.
    """
    claim, proposal, entry = AccountingExpenseClaim, AccountingProposal, AccountingEntry
    paid = (
        select(proposal.source_id)
        .join(entry, entry.id == proposal.entry_id)
        .where(proposal.source_kind == EXPENSE_KIND, entry.fiscal_year_id == year.id)
    )
    ended = claim.status.in_((ExpenseStatus.REJECTED, ExpenseStatus.DONATED))
    rows = db.scalars(
        select(claim).where(claim.books_id == year.books_id, or_(claim.id.in_(paid), ended))
    ).all()
    return [
        row
        for row in rows
        if row.status == ExpenseStatus.REIMBURSED
        or (row.done_at is not None and to_local(row.done_at).date() <= year.ends_on)
    ]


def _delete_claims(
    db: Session,
    settings: Settings,
    books_id: uuid.UUID,
    claims: Sequence[AccountingExpenseClaim],
) -> None:
    """Deletes expense claims with their receipts and history, and payment files left without any.

    :param db: Database session that may delete; the entries are gone.
    :param settings: Settings naming the file store.
    :param books_id: The books.
    :param claims: The claims.
    """
    if not claims:
        return
    keys = [row.storage_key for row in claims]
    keep_sources(db, settings, keys)
    _forget(db, EXPENSE_KIND, [row.id for row in claims])
    delete_after_commit(db, file_store(settings), keys)
    payment_ids = {row.payment_id for row in claims if row.payment_id}
    for row in claims:
        db.delete(row)
    db.flush()
    payment, claim = AccountingExpensePayment, AccountingExpenseClaim
    for row in db.scalars(
        select(payment).where(
            payment.books_id == books_id,
            payment.id.in_(payment_ids),
            ~exists().where(claim.payment_id == payment.id),
        )
    ).all():
        db.delete(row)
    db.flush()


def _delete_log(db: Session, books_id: uuid.UUID, next_start: date) -> str | None:
    """Deletes the start of the audit log that no longer has to be kept.

    :param db: Database session that may delete.
    :param books_id: The books.
    :param next_start: First day of the oldest year left, its entries need their rows.
    :return: Hash of the last deleted row, the next one follows on it; ``None`` when none went.
    """
    row = AccountingAuditLog
    first_kept = min(date(today().year - RETENTION_YEARS, 1, 1), next_start)
    mine = row.books_id == books_id
    # Only a piece from the start: the chain has no holes
    keep_from = db.scalar(
        select(func.min(row.seq)).where(mine, func.date(row.occurred_at) >= first_kept)
    )
    gone = (mine, row.seq < keep_from) if keep_from is not None else (mine,)
    anchor = db.scalar(select(row.hash).where(*gone).order_by(row.seq.desc()).limit(1))
    db.execute(delete(row).where(*gone))
    return anchor if keep_from is not None else None


def nightly(db: Session, settings: Settings) -> int:
    """Checks the books of every club and logs what somebody has to look at.

    :param db: Database session, committed after every account.
    :param settings: Settings of the app.
    :return: Number of clubs whose books are not what was locked.
    """
    broken = 0
    for books_id in db.scalars(select(AccountingSettings.books_id)).all():
        if audit.check_books(db, books_id) is not None:
            broken += 1
        for year in expired_years(db, books_id):
            logger.info("Fiscal year %s of books %s no longer has to be kept", year.id, books_id)
        db.commit()
    return broken
