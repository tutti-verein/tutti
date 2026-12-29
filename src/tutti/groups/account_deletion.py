# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deleting an account for good: groups, rows and files (#356).

The state "zur Löschung" only hides the groups of an account; this step removes everything it
holds. Only the app admin triggers it by hand, for an account in that state, after typing its name,
and never for the last account of the installation. There is no automatic deletion after a
deadline, because Tutti sends no mail that could announce it.

Rows go with the database: deleting the groups cascades (``ON DELETE CASCADE`` on ``group_id``) to
score sets, files, setlists, imports, loans, history, links, inventory and the sync tables;
deleting the account cascades to owners, quota counters, usage events, daily statistics,
synonyms and exports. Two references inside a group have no cascade on purpose (a setlist entry
must not lose its score set, an item not its category, by accident), so setlist entries and
inventory items go first. Pieces of the account's catalog have none either and are deleted
between groups and account. The books of the club (``accounting_*``, #692) have no cascade from the
account at all, nobody should lose them by accident: ``ACCOUNTING_MODELS`` names every table and
they are deleted first, and only when nothing of them still has to be kept or the app admin lifted
that (``retention.py``, #695). The deletes are Core statements on purpose: the mapper events of
quotas, history and sync would only book changes for rows that are about to disappear.

Files go after the commit, so a failed commit leaves the data whole: every group prefix (scores,
imports, logo, font, inventory attachments, the folder cache of the local backend) and the
directory of the account (exports). A group that came from another account may have left a module
export there (#1100): its row goes with the group, so its file is removed, too. With S3 the
instance also removes its own local folder cache; read caches of other instances age out, their
folder caches stay until #360 is done.
"""

import logging
import shutil
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import archive_key, export_directory_key, unfinished_exports
from tutti.groups.account_lock import lock_for_move
from tutti.groups.accounts import AccountError
from tutti.groups.retention import WRONG_NAME, allow_deletion, refusal
from tutti.i18n import N_, _
from tutti.models import (
    Account,
    AccountExport,
    AccountingAudit,
    AccountingAuditLog,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingBankImport,
    AccountingBankLink,
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingBooks,
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingDocument,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonationSettings,
    AccountingDonor,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingExpensePayment,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingPayoutDetails,
    AccountingProposal,
    AccountingProposalAccount,
    AccountingProposalLine,
    AccountingRecurringEntry,
    AccountingRecurringLine,
    AccountingSettings,
    AccountingSyncDeletion,
    AccountingVatPeriod,
    AccountState,
    AccountUsage,
    Group,
    ImportJob,
    ImportJobStatus,
    InventoryItem,
    Piece,
    RegisterPerson,
    SetlistEntry,
    UsageDaily,
)

logger = logging.getLogger(__name__)

# Tables of the books, those that refer to others first
ACCOUNTING_MODELS = (
    AccountingSyncDeletion,
    AccountingAuditMark,
    AccountingAuditSample,
    AccountingAudit,
    AccountingAuditLog,
    AccountingDonationReceiptItem,
    AccountingDonationReceipt,
    AccountingDonation,
    AccountingDonor,
    AccountingDonationSettings,
    AccountingBankLink,
    AccountingBankTransaction,
    AccountingBankImport,
    AccountingBankRule,
    AccountingProposalLine,
    AccountingProposal,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingEntry,
    AccountingRecurringLine,
    AccountingRecurringEntry,
    AccountingDocument,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingExpensePayment,
    AccountingPayoutDetails,
    AccountingOpeningBalance,
    AccountingBudgetLine,
    AccountingMoneyAccount,
    AccountingCostCenter,
    AccountingProposalAccount,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingFiscalYear,
    AccountingVatPeriod,
    AccountingSettings,
    AccountingBooks,
)

NOT_MARKED = N_("Nur Konten im Zustand „Zur Löschung“ lassen sich endgültig löschen.")
LAST_ACCOUNT = N_("Das letzte Konto lässt sich nicht löschen.")
IN_USE = N_("Mit diesem Konto wird gerade noch gearbeitet. Bitte versuche es gleich noch einmal.")
BUSY = N_(
    "Für dieses Konto läuft noch ein Import oder Export. Bitte warte, bis er fertig ist, "
    "und lösche das Konto dann."
)


class AccountGoneError(LookupError):
    """The account was deleted by another request while this one waited for the lock."""


def account_directory_key(account_id: uuid.UUID) -> str:
    """Builds the key prefix of everything stored for an account itself.

    :param account_id: The account.
    :return: Key ``accounts/<account_id>``, the parent of ``export_directory_key``.
    """
    return export_directory_key(account_id).rsplit("/", 1)[0]


@dataclass(frozen=True)
class DeletedAccount:
    """What was removed, for the message after the deletion.

    :ivar name: Name the account had.
    :ivar groups: Number of groups deleted with it.
    """

    name: str
    groups: int


def check_deletable(db: Session, account: Account, confirm_name: str) -> None:
    """Checks the rules before an account is deleted.

    :param db: Database session.
    :param account: The account, locked by the caller.
    :param confirm_name: Name the admin typed to confirm, compared after trimming spaces.
    :raises AccountError: When the account is not marked for deletion, is the last one, the name
        does not match, something of it still has to be kept, or an import or export of the
        account is still at work.
    """
    if account.state != AccountState.DELETION:
        raise AccountError(_(NOT_MARKED))
    if db.scalar(select(func.count()).select_from(Account)) <= 1:
        raise AccountError(_(LAST_ACCOUNT))
    if confirm_name.strip() != account.name:
        raise AccountError(_(WRONG_NAME), "confirm_name")
    if (kept := refusal(db, account)) is not None:
        raise AccountError(kept)
    # A worker still at work would write files below a prefix that is about to go
    busy_import = db.scalar(
        select(ImportJob.id)
        .join(Group, Group.id == ImportJob.group_id)
        .where(Group.account_id == account.id, ImportJob.status == ImportJobStatus.RUNNING)
        .limit(1)
    )
    busy_export = db.scalar(
        select(AccountExport.id)
        .where(
            AccountExport.account_id == account.id,
            *unfinished_exports(),
        )
        .limit(1)
    )
    if busy_import is not None or busy_export is not None:
        raise AccountError(_(BUSY))


# How often a deletion starts anew because somebody has one of its rows. Its groups answer no
# request any more, so only what was under way already and the workers can be in the way
MAX_ROUNDS = 50


def _rows_to_hold(db: Session, account_id: uuid.UUID) -> Iterator[tuple[Select, dict[str, bool]]]:
    """Names the rows a deletion needs for itself, one statement each.

    The account comes first: nobody adds a group or a counter to it once it is held, and a state
    change waits for the deletion. The other accounts only have to stay, two admins deleting the
    last two at once must not both see "another one is left". That is the weakest lock, it keeps
    another deletion away, but nobody who works in the other clubs.

    :param db: Database session.
    :param account_id: The account about to go.
    :return: The statements with the strength of their lock (``with_for_update``); each is read
        once the rows before it are held.
    """
    yield select(Account.id).where(Account.id == account_id), {}
    for each in db.scalars(select(Account.id).where(Account.id != account_id)).all():
        yield select(Account.id).where(Account.id == each), {"read": True, "key_share": True}
    for each in db.scalars(select(Group.id).filter_by(account_id=account_id)).all():
        yield select(Group.id).where(Group.id == each), {}
    counters = select(AccountUsage.metric, AccountUsage.period).filter_by(account_id=account_id)
    for metric, period in db.execute(counters).all():
        counter = {"account_id": account_id, "metric": metric, "period": period}
        yield select(AccountUsage.metric).filter_by(**counter), {}


def _hold(db: Session, account_id: uuid.UUID) -> list[uuid.UUID]:
    """Locks the accounts, the groups and the counters of an account that is about to go.

    No order of its own would do: some hold a group and need the account next, the books hold the
    account and then write a row that refers to a group. So no row is held while this waits, only
    the lock of ``lock_for_move``, which everybody takes before the first row. When a row is taken,
    all are given back, the one is waited for alone, and it starts anew.

    :param db: Database session, the locks hold until the commit.
    :param account_id: The account.
    :return: Ids of its groups.
    :raises AccountError: When somebody had one of the rows ``MAX_ROUNDS`` times in a row.
    :raises AccountGoneError: When another request deleted the account meanwhile.
    """
    for _round in range(MAX_ROUNDS):
        attempt = db.begin_nested()
        for row, strength in _rows_to_hold(db, account_id):
            if db.scalar(row.with_for_update(**strength, skip_locked=True)) is None:
                break
        else:
            attempt.commit()
            return list(db.scalars(select(Group.id).filter_by(account_id=account_id)))
        attempt.rollback()
        # Waits until the row is free, or finds out that it is gone
        turn = db.begin_nested()
        db.execute(row.with_for_update(**strength))
        turn.rollback()
        if db.scalar(select(Account.id).where(Account.id == account_id)) is None:
            raise AccountGoneError
    raise AccountError(_(IN_USE))


def delete_account(
    db: Session, settings: Settings, account: Account, confirm_name: str
) -> DeletedAccount:
    """Deletes an account marked for deletion with all its groups, rows and files.

    :param db: Database session, committed here; the session holds no account objects afterwards.
    :param settings: Settings naming the file store and the data directory.
    :param account: The account to delete.
    :param confirm_name: Name the admin typed to confirm.
    :return: Name of the account and number of deleted groups.
    :raises AccountError: When ``check_deletable`` refuses; nothing has changed then.
    :raises AccountGoneError: When another request deleted the account meanwhile.
    """
    # Before the accounts: a move under way needs one of them last, then its group is gone (#1100)
    lock_for_move(db, account.id)
    # Before its groups are read: one that moves away meanwhile is kept whole
    group_ids = _hold(db, account.id)
    locked = db.scalar(
        select(Account).where(Account.id == account.id).execution_options(populate_existing=True)
    )
    if locked is None:
        raise AccountGoneError
    check_deletable(db, locked, confirm_name)
    account_id, name = locked.id, locked.name
    left_behind = [
        archive_key(export)
        for export in db.scalars(
            select(AccountExport).where(
                AccountExport.group_id.in_(group_ids), AccountExport.account_id != account_id
            )
        )
    ]
    allow_deletion(db)
    books = select(AccountingBooks.id).where(AccountingBooks.account_id == account_id)
    for model in ACCOUNTING_MODELS:
        # By the books, the indexes start with them
        key = AccountingBooks.id if model is AccountingBooks else model.books_id
        db.execute(delete(model).where(key.in_(books)))
    # Rows whose reference inside the group has no cascade go first, the rest cascades
    db.execute(delete(SetlistEntry).where(SetlistEntry.group_id.in_(group_ids)))
    db.execute(delete(InventoryItem).where(InventoryItem.group_id.in_(group_ids)))
    db.execute(delete(Group).where(Group.id.in_(group_ids)))
    # Daily statistics carry group_id without a foreign key (see ``UsageDaily``); rows a moved
    # group left under its former account go here
    db.execute(delete(UsageDaily).where(UsageDaily.group_id.in_(group_ids)))
    # Safety net: delete the people of the member records first, so their periods are gone
    # before the value rows they point at (no cascade on that reference), whatever order the
    # database takes for the account's own cascade
    db.execute(delete(RegisterPerson).where(RegisterPerson.account_id == account_id))
    db.execute(delete(Piece).where(Piece.account_id == account_id))
    db.execute(delete(Account).where(Account.id == account_id))
    db.commit()
    # Objects of the deleted rows must not be used or flushed again
    db.expunge_all()
    logger.info("Account %s deleted with %s group(s)", account_id, len(group_ids))
    remove_files(settings, account_id, group_ids, left_behind)
    return DeletedAccount(name=name, groups=len(group_ids))


def remove_files(
    settings: Settings,
    account_id: uuid.UUID,
    group_ids: list[uuid.UUID],
    archives: Sequence[str] = (),
) -> None:
    """Removes the stored files of a deleted account; failures are logged, never raised.

    :param settings: Settings naming the file store and the data directory.
    :param account_id: The deleted account.
    :param group_ids: Its deleted groups.
    :param archives: Keys of module exports of these groups in the storage of other accounts.
    """
    prefixes = [str(group_id) for group_id in group_ids]
    # Everything of the account itself lies below accounts/<id>: the exports and the photos of the
    # member records (accounts/<id>/register/<person>/, #716), the receipts of the books
    prefixes.append(account_directory_key(account_id))
    for prefix in prefixes:
        try:
            file_store(settings).delete_prefix(prefix)
        except Exception:  # noqa: BLE001 - the rows are gone, a stray file is no reason to fail
            logger.exception("Files below %s could not be removed", prefix)
    for key in archives:
        try:
            file_store(settings).delete(key)
        except Exception:  # noqa: BLE001 - as above
            logger.exception("The archive %s could not be removed", key)
    # Caches of this instance stay below DATA_DIR even with S3 (folder cache of each group)
    for group_id in group_ids:
        shutil.rmtree(settings.data_dir / str(group_id), ignore_errors=True)
