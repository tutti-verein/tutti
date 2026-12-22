# SPDX-License-Identifier: AGPL-3.0-or-later
"""Comparison of the counters with the files and tables, once at start and then every night.

Bookings follow the rows that cause them, but a crash between file and row, a delete done by the
database (a whole group removed) or a bug can let a counter drift. This job recomputes the storage
counter (score files, inventory attachments, project documents, documents of committee meetings,
running imports, logos and fonts of the groups, pictures of the slip templates of the list to
bring, photos and certificates of the member records) from what really exists and books the
difference. Members and groups are counted from the tables whenever they are asked for, the
monthly counters are only ever booked. A difference is logged, so drift gets noticed instead of
hidden.
"""

import logging
import threading
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import FileStore, file_store, purge_local_files
from tutti.models import (
    Account,
    CommitteeDocument,
    Group,
    ImportJob,
    InventoryAttachment,
    PlanningAttachment,
    PlanningBringSlipTemplate,
    QuotaMetric,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterPersonQualification,
    ScoreFile,
    ScoreSet,
)
from tutti.print_design import print_logo_name
from tutti.quotas.usage import book, current, lock_counter
from tutti.stats.daily import snapshot_all

logger = logging.getLogger(__name__)

RECONCILE_INTERVAL_SECONDS = 24 * 60 * 60


def asset_bytes(store: FileStore, group: Group) -> int:
    """Sums the sizes of the logo (with its print PNG, #681) and the heading font of a group.

    :param store: The file store.
    :param group: The group.
    :return: Size in bytes, missing files count as zero.
    """
    total = 0
    names = [group.logo_path, group.print_heading_font_path]
    if group.logo_path:
        names.append(print_logo_name(group.logo_path))
    for name in names:
        if name:
            total += store.size(f"{group.id}/{name}") or 0
    return total


def slip_picture_bytes(db: Session, store: FileStore, group: Group) -> int:
    """Sums the sizes of the pictures of the slip templates of a group (#608) in the file store.

    :param db: Database session.
    :param store: The file store.
    :param group: The group.
    :return: Size in bytes, missing files count as zero.
    """
    names = db.scalars(
        select(PlanningBringSlipTemplate.image_name).where(
            PlanningBringSlipTemplate.group_id == group.id,
            PlanningBringSlipTemplate.image_name.is_not(None),
        )
    )
    # The prefix of ``bring_slips.slip_template_prefix``, written out: the core imports no
    # module code
    prefix = f"{group.id}/organisation/slip-templates"
    return sum(store.size(f"{prefix}/{name}") or 0 for name in names)


def storage_total(db: Session, store: FileStore, account_id: uuid.UUID) -> int:
    """Computes the storage an account really uses.

    :param db: Database session.
    :param store: The file store with the logos and fonts.
    :param account_id: The account.
    :return: Bytes of score files, receipts, inventory attachments, project documents (#449),
        documents of committee meetings (#592), running imports, logos, fonts and pictures of
        slip templates (#608), photos (#716) and certificates (#717) of the member records.
    """
    files = db.scalar(
        select(func.coalesce(func.sum(ScoreFile.size_bytes), 0))
        .join(ScoreSet, ScoreSet.id == ScoreFile.score_set_id)
        .join(Group, Group.id == ScoreSet.group_id)
        .where(Group.account_id == account_id)
    )
    receipts = db.scalar(
        select(func.coalesce(func.sum(ScoreSet.receipt_size_bytes), 0))
        .join(Group, Group.id == ScoreSet.group_id)
        .where(Group.account_id == account_id)
    )
    imports = db.scalar(
        select(func.coalesce(func.sum(ImportJob.size_bytes), 0))
        .join(Group, Group.id == ImportJob.group_id)
        .where(Group.account_id == account_id)
    )
    attachments = db.scalar(
        select(
            func.coalesce(
                func.sum(InventoryAttachment.size_bytes + InventoryAttachment.preview_size_bytes), 0
            )
        )
        .join(Group, Group.id == InventoryAttachment.group_id)
        .where(Group.account_id == account_id)
    )
    documents = db.scalar(
        select(
            func.coalesce(
                func.sum(PlanningAttachment.size_bytes + PlanningAttachment.preview_size_bytes), 0
            )
        )
        .join(Group, Group.id == PlanningAttachment.group_id)
        .where(Group.account_id == account_id)
    )
    committee_documents = db.scalar(
        select(
            func.coalesce(
                func.sum(CommitteeDocument.size_bytes + CommitteeDocument.preview_size_bytes), 0
            )
        )
        .join(Group, Group.id == CommitteeDocument.group_id)
        .where(Group.account_id == account_id)
    )
    photos = db.scalar(
        select(func.coalesce(func.sum(RegisterPerson.photo_size_bytes), 0)).where(
            RegisterPerson.account_id == account_id
        )
    )
    certificates = db.scalar(
        select(func.coalesce(func.sum(RegisterPersonHonour.certificate_size_bytes), 0)).where(
            RegisterPersonHonour.account_id == account_id
        )
    )
    proofs = db.scalar(
        select(func.coalesce(func.sum(RegisterPersonQualification.proof_size_bytes), 0)).where(
            RegisterPersonQualification.account_id == account_id
        )
    )
    groups = db.scalars(select(Group).where(Group.account_id == account_id)).all()
    return (
        int(files)
        + int(receipts)
        + int(imports)
        + int(attachments)
        + int(documents)
        + int(committee_documents)
        + int(photos)
        + int(certificates)
        + int(proofs)
        + sum(asset_bytes(store, group) for group in groups)
        + sum(slip_picture_bytes(db, store, group) for group in groups)
    )


def refresh_storage(db: Session, store: FileStore, account_id: uuid.UUID) -> int:
    """Sets the storage counter of an account to what really exists.

    Also used right after a logo or font changed, which no row event sees.

    :param db: Database session, the caller commits.
    :param store: The file store with the logos and fonts.
    :param account_id: The account.
    :return: The difference that was booked, zero when the counter was right.
    """
    # Hold the counter while comparing, so a parallel upload cannot make the difference wrong
    lock_counter(db, account_id, QuotaMetric.STORAGE)
    difference = storage_total(db, store, account_id) - current(db, account_id, QuotaMetric.STORAGE)
    if difference:
        book(db, account_id, QuotaMetric.STORAGE, difference, ref="reconcile")
    return difference


def reconcile_all(db: Session, store: FileStore) -> None:
    """Recomputes the counters of every account and logs what was off.

    :param db: Database session, committed here.
    :param store: The file store with the logos and fonts.
    """
    for account_id in db.scalars(select(Account.id)).all():
        try:
            difference = refresh_storage(db, store, account_id)
            db.commit()
        except Exception:
            # One account must not keep the others from being corrected
            db.rollback()
            logger.exception("Reconciling the quota of account %s failed", account_id)
            continue
        if difference:
            logger.warning(
                "Storage counter of account %s was off by %s bytes", account_id, difference
            )


def run_housekeeping(
    session_factory: Callable[[], AbstractContextManager[Session]], settings: Settings
) -> None:
    """Runs the nightly cleanup each module announces (``ModuleSpec.housekeeping``).

    Each module gets a session of its own; a failing module is logged and the next one runs.

    :param session_factory: Factory for the session of each module.
    :param settings: Settings passed on to the modules.
    """
    # Imported here: the module registry imports parts of the core that import this file
    from tutti.modules import MODULES

    for module in MODULES:
        if module.housekeeping is None:
            continue
        try:
            with session_factory() as db:
                module.housekeeping(db, settings)
        except Exception:
            logger.exception("Housekeeping of module %s failed", module.key)


def start_reconcile_worker(
    session_factory: Callable[[], AbstractContextManager[Session]], settings: Settings
) -> Callable[[], None]:
    """Starts a thread that reconciles the counters and writes the statistics at start and daily.

    Before that it runs the nightly cleanup of the modules (``run_housekeeping``); afterwards it
    clears old local files (S3 read cache, staging) of this instance.

    :param session_factory: Factory for the session of each run.
    :param settings: Settings naming the file store and the data directory.
    :return: Function that stops the thread.
    """
    stop = threading.Event()

    def run() -> None:
        """Reconciles until stopped; a failed run is logged and tried again the next day."""
        while not stop.is_set():
            run_housekeeping(session_factory, settings)
            try:
                with session_factory() as db:
                    reconcile_all(db, file_store(settings))
            except Exception:
                logger.exception("Quota reconciliation failed")
            try:
                with session_factory() as db:
                    snapshot_all(db)
            except Exception:
                logger.exception("Writing the statistics failed")
            try:
                purge_local_files(settings)
            except Exception:
                logger.exception("Clearing local files failed")
            stop.wait(RECONCILE_INTERVAL_SECONDS)

    thread = threading.Thread(target=run, name="quota-reconcile", daemon=True)
    thread.start()

    def stop_worker() -> None:
        """Stops the thread."""
        stop.set()

    return stop_worker
