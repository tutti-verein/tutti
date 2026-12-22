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
between groups and account. The deletes are Core statements on
purpose: the mapper events of quotas, history and sync would only book changes for rows that are
about to disappear.

Files go after the commit, so a failed commit leaves the data whole: every group prefix (scores,
imports, logo, font, inventory attachments, the folder cache of the local backend) and the
directory of the account (exports). With S3 the instance also removes its own local folder
cache; read caches of other instances age out, their folder caches stay until #360 is done.
"""

import logging
import shutil
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import export_directory_key
from tutti.groups.accounts import AccountError
from tutti.i18n import N_, _
from tutti.models import (
    Account,
    AccountExport,
    AccountState,
    ExportState,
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

NOT_MARKED = N_("Nur Konten im Zustand „Zur Löschung“ lassen sich endgültig löschen.")
LAST_ACCOUNT = N_("Das letzte Konto lässt sich nicht löschen.")
WRONG_NAME = N_("Der eingegebene Name stimmt nicht mit dem Namen des Kontos überein.")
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
        does not match, or an import or export of the account is still at work.
    """
    if account.state != AccountState.DELETION:
        raise AccountError(_(NOT_MARKED))
    if db.scalar(select(func.count()).select_from(Account)) <= 1:
        raise AccountError(_(LAST_ACCOUNT))
    if confirm_name.strip() != account.name:
        raise AccountError(_(WRONG_NAME))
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
            AccountExport.state.in_((ExportState.QUEUED, ExportState.RUNNING)),
        )
        .limit(1)
    )
    if busy_import is not None or busy_export is not None:
        raise AccountError(_(BUSY))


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
    # All accounts are locked, in a fixed order: two admins deleting the last two accounts at
    # once must not both see "another one is left", and a state change waits for the deletion
    db.execute(select(Account.id).order_by(Account.id).with_for_update())
    locked = db.scalar(
        select(Account).where(Account.id == account.id).execution_options(populate_existing=True)
    )
    if locked is None:
        raise AccountGoneError
    check_deletable(db, locked, confirm_name)
    account_id, name = locked.id, locked.name
    # Locked, so a group moved to another account at the same time is either gone or kept whole
    group_ids: list[uuid.UUID] = list(
        db.scalars(select(Group.id).where(Group.account_id == account_id).with_for_update())
    )
    piece_ids = select(Piece.id).where(Piece.account_id == account_id)
    # Rows whose reference inside the group has no cascade go first, the rest cascades
    db.execute(delete(SetlistEntry).where(SetlistEntry.group_id.in_(group_ids)))
    db.execute(delete(InventoryItem).where(InventoryItem.group_id.in_(group_ids)))
    db.execute(delete(Group).where(Group.id.in_(group_ids)))
    # Daily statistics carry group_id without a foreign key (see ``UsageDaily``); rows a moved
    # group left under its former account go here
    db.execute(delete(UsageDaily).where(UsageDaily.group_id.in_(group_ids)))
    # A job of another account may still suggest a piece of this one (#359); it loses the hint
    db.execute(
        update(ImportJob)
        .where(ImportJob.suggested_piece_id.in_(piece_ids))
        .values(suggested_piece_id=None)
    )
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
    remove_files(settings, account_id, group_ids)
    return DeletedAccount(name=name, groups=len(group_ids))


def remove_files(settings: Settings, account_id: uuid.UUID, group_ids: list[uuid.UUID]) -> None:
    """Removes the stored files of a deleted account; failures are logged, never raised.

    :param settings: Settings naming the file store and the data directory.
    :param account_id: The deleted account.
    :param group_ids: Its deleted groups.
    """
    prefixes = [str(group_id) for group_id in group_ids]
    # Everything of the account itself lies below accounts/<id>: the exports and the photos of the
    # member records (accounts/<id>/register/<person>/, #716)
    prefixes.append(account_directory_key(account_id))
    for prefix in prefixes:
        try:
            file_store(settings).delete_prefix(prefix)
        except Exception:  # noqa: BLE001 - the rows are gone, a stray file is no reason to fail
            logger.exception("Files below %s could not be removed", prefix)
    # Caches of this instance stay below DATA_DIR even with S3 (folder cache of each group)
    for group_id in group_ids:
        shutil.rmtree(settings.data_dir / str(group_id), ignore_errors=True)
