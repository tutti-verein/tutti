# SPDX-License-Identifier: AGPL-3.0-or-later
"""Queue and worker of the import assistant: uploads become jobs, a worker processes them.

The queue is the table ``import_jobs`` (no Redis): ``claim_next`` serves the groups in turn (the
oldest job of the group that waited longest since its last job, see ``claim_next``) with
``FOR UPDATE SKIP LOCKED``, so any number of workers can run without taking the same job twice and
a big upload of one group does not hold up the others. A
job that stays ``running`` without a heartbeat belongs to a worker that died (restart, crash) and
is queued again, up to ``MAX_ATTEMPTS``. The worker runs as a thread of the app process (see
``ImportWorker``); the same loop can serve a separate process from the same image.

What a job does with its PDF is ``process_job``; later steps of the assistant (text recognition,
assignment of parts) are added there. Rights are not checked here, callers have loaded the group
of an editor.
"""

import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Protocol

import pymupdf
from sqlalchemy import ColumnElement, Select, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.i18n import N_, _
from tutti.models import (
    Account,
    AccountState,
    Group,
    ImportJob,
    ImportJobStatus,
    ImportPage,
    ImportPart,
    QuotaMetric,
    ScoreSet,
)
from tutti.models.base import utc_now
from tutti.modules.importer.assignment import (
    assign_pages,
    group_parts,
    load_candidates,
)
from tutti.modules.importer.forscore import forscore_parts, forscore_suggestion, keep_tuning
from tutti.modules.importer.recognition import (
    OcrFunction,
    OcrUnavailableError,
    PageText,
    read_document,
    run_tesseract,
)
from tutti.modules.importer.suggestions import find_in_catalog, source_lines, suggest_metadata
from tutti.modules.importer.vision import (
    VisionAnswer,
    VisionClient,
    refine,
    render_header_png,
    vision_enabled,
)
from tutti.observability import IMPORT_FAILED, IMPORT_PAGES
from tutti.quotas.usage import book, ensure_room, remaining
from tutti.stats.daily import bump
from tutti.storage import store_pdf

logger = logging.getLogger(__name__)

# A running job reports every few seconds; without a sign of life for this long it is taken back
STALE_AFTER = timedelta(minutes=5)
MAX_ATTEMPTS = 3
# Key of the advisory lock the workers take while claiming a job ("nw-import" as a number)
CLAIM_LOCK = 0x6E772D696D706F72
# Messages of the worker are stored German (``ImportJob.message``) and marked with ``N_``;
# ``display_message`` translates them for the list and the API
ABANDONED = N_("Die Verarbeitung wurde unterbrochen und zu oft wiederholt.")


def import_key(group_id: uuid.UUID, job_id: uuid.UUID) -> str:
    """Builds the key prefix of the files of an import job.

    :param group_id: Group of the job.
    :param job_id: The job.
    :return: Key ``<group_id>/imports/<job_id>``.
    """
    return f"{group_id}/imports/{job_id}"


def import_directory(data_dir: Path, group_id: uuid.UUID, job_id: uuid.UUID) -> Path:
    """Returns where the local backend keeps the files of an import job.

    :param data_dir: Root directory for uploaded files.
    :param group_id: Group of the job.
    :param job_id: The job.
    :return: Path ``data_dir/<group_id>/imports/<job_id>``.
    """
    return data_dir / import_key(group_id, job_id)


@contextmanager
def job_pdf(settings: Settings, job: ImportJob) -> Iterator[Path]:
    """Gives a local file with the PDF of a job, wherever the store keeps it.

    The web instance stores the upload and a worker in another process or container reads it, so
    both go through the file store.

    :param settings: Settings naming the file store.
    :param job: The job.
    :return: Context manager yielding the path.
    :raises FileNotFoundError: When the PDF is missing.
    """
    key = f"{import_key(job.group_id, job.id)}/{job.stored_name}"
    with file_store(settings).local_path(key) as path:
        yield path


def create_job(
    db: Session,
    settings: Settings,
    group_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    upload: BinaryIO,
    target_score_set_id: uuid.UUID | None = None,
    *,
    source_metadata: dict[str, Any] | None = None,
    setlist_id: uuid.UUID | None = None,
    setlist_placeholder: str | None = None,
) -> ImportJob:
    """Stores an uploaded PDF and queues a job for it.

    :param db: Database session, committed at the end.
    :param settings: Settings with the data directory and ``MAX_UPLOAD_MB``.
    :param group_id: Group that owns the job; the file never lands outside of it.
    :param user_id: User who uploaded.
    :param filename: Name of the upload, kept only for display (shortened, no path).
    :param upload: Readable stream of the upload.
    :param target_score_set_id: Score set the parts should go to; the caller checked the group.
    :param source_metadata: forScore fields of the PDF (``forscore.fields.metadata_json``, #390).
    :param setlist_id: Draft setlist of a forScore upload, of the same group.
    :param setlist_placeholder: Text of the hint line in that setlist that stands for the PDF.
    :return: The queued job.
    :raises tutti.storage.RejectedUploadError: When the file is too large or no valid PDF.
    :raises tutti.quotas.usage.QuotaExceededError: When the account has used up its storage
        or the import pages of the month.
    """
    account_id = db.scalar(select(Group.account_id).where(Group.id == group_id))
    for metric in (QuotaMetric.STORAGE, QuotaMetric.IMPORT_PAGES):
        ensure_room(db, settings, account_id, metric)
    job_id = uuid.uuid4()
    prefix = import_key(group_id, job_id)
    try:
        stored = store_pdf(upload, settings, prefix, settings.max_upload_mb * 1024 * 1024)
    except Exception:
        file_store(settings).delete_prefix(prefix)
        raise
    job = ImportJob(
        id=job_id,
        group_id=group_id,
        created_by_id=user_id,
        filename=Path(filename.replace("\\", "/")).name[:200] or "Import.pdf",
        stored_name=stored.stored_name,
        sha256=stored.sha256,
        size_bytes=stored.size_bytes,
        page_count=stored.page_count,
        target_score_set_id=target_score_set_id,
        source_metadata=source_metadata,
        setlist_id=setlist_id,
        setlist_placeholder=setlist_placeholder,
        message=N_("Wartet auf die Verarbeitung"),
    )
    db.add(job)
    db.commit()
    return job


def group_score_set(
    db: Session, group_id: uuid.UUID, score_set_id: uuid.UUID | None
) -> ScoreSet | None:
    """Looks up a score set, only if it belongs to the group.

    :param db: Database session.
    :param group_id: The group the score set must belong to.
    :param score_set_id: Id to look up, may be ``None``.
    :return: The score set, ``None`` for no id, an unknown id or one of another group.
    """
    if score_set_id is None:
        return None
    return db.scalar(
        select(ScoreSet).where(ScoreSet.id == score_set_id, ScoreSet.group_id == group_id)
    )


def review_target_sets(
    db: Session, job: ImportJob, piece_id: uuid.UUID | None = None
) -> list[ScoreSet]:
    """Lists the score sets the review offers first: the chosen target, then those of the piece.

    :param db: Database session.
    :param job: A job of the group.
    :param piece_id: Piece to offer, by default the suggested piece of the job; a forScore job
        looks again at the review (``forscore.catalog_piece_id``).
    :return: The job's target (if it still exists) followed by the group's score sets of the
        suggested piece, without duplicates.
    """
    found: list[ScoreSet] = []
    target = group_score_set(db, job.group_id, job.target_score_set_id)
    if target is not None:
        found.append(target)
    piece_id = piece_id or job.suggested_piece_id
    if piece_id:
        of_piece = db.scalars(
            select(ScoreSet)
            .where(ScoreSet.group_id == job.group_id, ScoreSet.piece_id == piece_id)
            .order_by(ScoreSet.archive_number)
        )
        found.extend(s for s in of_piece if s not in found)
    return found


def preview_png(settings: Settings, job: ImportJob, page_number: int, dpi: int = 60) -> bytes:
    """Renders a page of a job's PDF as a small PNG for the review.

    :param settings: Settings holding the data directory.
    :param job: The job.
    :param page_number: 1-based page number.
    :param dpi: Resolution, small by default because the review shows thumbnails.
    :return: PNG bytes.
    :raises IndexError: When the PDF has no such page.
    """
    with job_pdf(settings, job) as path, pymupdf.open(path) as document:
        if not 1 <= page_number <= document.page_count:
            raise IndexError(page_number)
        return (
            document[page_number - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY).tobytes("png")
        )


def lock_job(db: Session, job: ImportJob) -> uuid.UUID | None:
    """Locks the row of a job until the end of the transaction.

    Confirming, deleting by hand and the nightly cleanup take this lock, so only one of them
    works on a job and its PDF; the others wait and then find the row gone.

    :param db: Database session.
    :param job: The job.
    :return: Its id, ``None`` when another transaction has deleted it meanwhile.
    """
    return db.scalar(select(ImportJob.id).where(ImportJob.id == job.id).with_for_update())


def delete_job(db: Session, settings: Settings, job: ImportJob) -> None:
    """Deletes a job with its file; a job someone else deleted meanwhile is left alone.

    :param db: Database session, committed at the end.
    :param settings: Settings holding the data directory.
    :param job: A job that is not running.
    """
    prefix = import_key(job.group_id, job.id)
    if lock_job(db, job) is None:
        # Deleted by a parallel request or the nightly cleanup; deleting again would book the
        # storage twice
        db.rollback()
        return
    db.delete(job)
    db.commit()
    file_store(settings).delete_prefix(prefix)


# Jobs the retention may delete; queued and running jobs are never touched
FINISHED = (ImportJobStatus.DONE, ImportJobStatus.FAILED)


def _finished_on() -> ColumnElement[datetime]:
    """End of a finished job, the creation time for an old job without ``finished_at``.

    :return: SQL expression of the time the retention counts from.
    """
    return func.coalesce(ImportJob.finished_at, ImportJob.created_at)


def deletion_due(settings: Settings, job: ImportJob) -> datetime | None:
    """Tells when the nightly run deletes a job that nobody confirmed (#357).

    The cleanup runs at start and then once a day (``QUOTA_RECONCILE``), so a job goes at the first
    run after this time, never before.

    :param settings: Settings holding ``IMPORT_RETENTION_DAYS`` and ``QUOTA_RECONCILE``.
    :param job: The job.
    :return: Time from which the job may be deleted, ``None`` for a job that stays (queued,
        running, no retention configured, or no nightly run that would delete it).
    """
    if (
        settings.import_retention_days <= 0
        or not settings.quota_reconcile
        or job.status not in FINISHED
    ):
        return None
    return (job.finished_at or job.created_at) + timedelta(days=settings.import_retention_days)


def purge_old_jobs(db: Session, settings: Settings, now: datetime | None = None) -> int:
    """Deletes finished and failed jobs older than ``IMPORT_RETENTION_DAYS`` with their files.

    Confirmed imports are gone already (``confirm_import`` deletes the job), so this only meets
    jobs nobody reviewed and failed ones. Each job goes through ``delete_job`` like a manual
    delete, so the storage counter follows. Several instances may run this at once: a job another
    instance holds is skipped, one it deleted meanwhile is no longer found.

    :param db: Database session, committed after every job.
    :param settings: Settings holding the retention and the file store.
    :param now: Current time, for tests.
    :return: Number of jobs deleted.
    """
    days = settings.import_retention_days
    if days <= 0:
        return 0
    cutoff = (now or utc_now()) - timedelta(days=days)
    old = (ImportJob.status.in_(FINISHED), _finished_on() < cutoff)
    job_ids = db.scalars(select(ImportJob.id).where(*old)).all()
    deleted = 0
    for job_id in job_ids:
        job = db.scalar(
            select(ImportJob).where(ImportJob.id == job_id, *old).with_for_update(skip_locked=True)
        )
        if job is None:
            continue
        try:
            delete_job(db, settings, job)
        except Exception:  # noqa: BLE001 - one broken file must not keep the others for a day
            logger.exception("Deleting import job %s failed", job_id)
            db.rollback()
            continue
        deleted += 1
    db.commit()
    if deleted:
        logger.info("Deleted %s import job(s) older than %s days", deleted, days)
    return deleted


def requeue_stale(db: Session) -> int:
    """Takes back running jobs whose worker has gone silent.

    Jobs that were tried ``MAX_ATTEMPTS`` times fail instead of looping forever.

    :param db: Database session, committed here.
    :return: Number of jobs touched.
    """
    cutoff = utc_now() - STALE_AFTER
    stale = db.scalars(
        select(ImportJob)
        .where(ImportJob.status == ImportJobStatus.RUNNING, ImportJob.heartbeat_at < cutoff)
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        if job.attempts >= MAX_ATTEMPTS:
            job.status, job.message, job.finished_at = ImportJobStatus.FAILED, ABANDONED, utc_now()
        else:
            job.status, job.progress, job.message = ImportJobStatus.QUEUED, 0, N_("Wartet erneut")
    db.commit()
    return len(stale)


def _account_of(db: Session, job: ImportJob) -> uuid.UUID:
    """Finds the account of the group a job belongs to.

    :param db: Database session.
    :param job: The import job.
    :return: Id of the account.
    :raises LookupError: when the group is gone, so no synonym ends up without an account.
    """
    account_id = db.scalar(select(Group.account_id).where(Group.id == job.group_id))
    if account_id is None:
        raise LookupError(f"group {job.group_id} of job {job.id} does not exist")
    return account_id


def count_finished(db: Session, job: ImportJob) -> None:
    """Counts a processed job for the statistics: its pages and how long it waited and ran.

    :param db: Database session, the caller commits.
    :param job: The finished job.
    """
    account_id = _account_of(db, job)
    wait = (job.started_at - job.created_at).total_seconds() if job.started_at else 0
    run = (job.finished_at - job.started_at).total_seconds() if job.started_at else 0
    for metric, amount in (
        ("import_jobs", 1),
        ("import_pages", job.page_count),
        ("import_wait_seconds", round(wait)),
        ("import_run_seconds", round(run)),
    ):
        bump(db, account_id, job.group_id, metric, amount)


def queue_order(max_running_per_group: int) -> Select:
    """Builds the order in which the queued jobs are served, fair between groups.

    Jobs are ranked within their group by age. The first jobs of all groups come before any
    second job, and among them the group whose last job started longest ago (or never) comes
    first. So every group gets a worker after at most one job of each other waiting group.
    Groups that already run ``max_running_per_group`` jobs wait (0 means no limit).

    :param max_running_per_group: ``IMPORT_MAX_RUNNING_PER_GROUP``.
    :return: Select of ``id`` and the ranking columns ``turn``, ``last_start`` and ``created_at``.
    """
    started = (
        select(ImportJob.group_id, func.max(ImportJob.started_at).label("last_start"))
        .group_by(ImportJob.group_id)
        .subquery()
    )
    running = (
        select(ImportJob.group_id, func.count().label("running"))
        .where(ImportJob.status == ImportJobStatus.RUNNING)
        .group_by(ImportJob.group_id)
        .subquery()
    )
    query = (
        select(
            ImportJob.id,
            func.row_number()
            .over(partition_by=ImportJob.group_id, order_by=(ImportJob.created_at, ImportJob.id))
            .label("turn"),
            started.c.last_start,
            ImportJob.created_at,
        )
        .join(Group, Group.id == ImportJob.group_id)
        .join(Account, Account.id == Group.account_id)
        .outerjoin(started, started.c.group_id == ImportJob.group_id)
        .outerjoin(running, running.c.group_id == ImportJob.group_id)
        # Jobs of a read-only account or one marked for deletion wait instead of using CPU
        .where(ImportJob.status == ImportJobStatus.QUEUED, Account.state == AccountState.ACTIVE)
    )
    if max_running_per_group > 0:
        query = query.where(func.coalesce(running.c.running, 0) < max_running_per_group)
    return query


def claim_next(db: Session, max_running_per_group: int = 0) -> ImportJob | None:
    """Takes the next job in fair order and marks it as running, safely against other workers.

    An advisory lock makes the claims of all workers take turns, so the limit per group holds
    exactly; the lock only lasts the short claiming transaction. ``SKIP LOCKED`` stays as a guard.

    :param db: Database session, committed here.
    :param max_running_per_group: Running jobs a group may have at most, 0 for no limit.
    :return: The claimed job, ``None`` when no job may start.
    """
    requeue_stale(db)
    db.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK)))
    ranked = queue_order(max_running_per_group).subquery()
    job = db.scalar(
        select(ImportJob)
        .join(ranked, ranked.c.id == ImportJob.id)
        .order_by(
            ranked.c.turn,
            ranked.c.last_start.asc().nulls_first(),
            ranked.c.created_at,
            ranked.c.id,
        )
        .limit(1)
        .with_for_update(of=ImportJob, skip_locked=True)
    )
    if job is None:
        db.rollback()
        return None
    now = utc_now()
    job.status, job.started_at, job.heartbeat_at = ImportJobStatus.RUNNING, now, now
    job.attempts += 1
    job.progress, job.message = 0, N_("Wird verarbeitet")
    db.commit()
    return job


def queue_positions(db: Session, group_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """Numbers the waiting jobs of one group in the order they will be processed.

    The position counts only the group's own jobs: with the fair order another group's upload
    never pushes them back by more than one job per waiting group, and the jobs of other groups
    are none of its business.

    :param db: Database session.
    :param group_id: The group.
    :return: Job id mapped to its position, starting at 1.
    """
    ids = db.scalars(
        select(ImportJob.id)
        .where(ImportJob.group_id == group_id, ImportJob.status == ImportJobStatus.QUEUED)
        .order_by(ImportJob.created_at, ImportJob.id)
    )
    return {job_id: position for position, job_id in enumerate(ids, start=1)}


def report(db: Session, job: ImportJob, progress: int, message: str) -> None:
    """Stores progress and a sign of life of a running job.

    :param db: Database session, committed here.
    :param job: The running job.
    :param progress: Percent, 0 to 100.
    :param message: Short German text for the list.
    """
    job.progress = max(0, min(100, progress))
    job.message = message
    job.heartbeat_at = utc_now()
    db.commit()


# "Seite 3 von 12 gelesen", the progress message of the reading step
PAGE_PROGRESS = re.compile(r"^Seite (\d+) von (\d+) gelesen$")


def display_message(message: str) -> str:
    """Translates a stored message of a job for the list.

    :param message: ``ImportJob.message`` as stored, German.
    :return: The message in the language of the request; unknown texts stay as they are.
    """
    match = PAGE_PROGRESS.match(message)
    if match:
        return _("Seite {done} von {total} gelesen").format(
            done=match.group(1), total=match.group(2)
        )
    return _(message) if message else ""


class JobFailedError(Exception):
    """A job cannot be done; the message is German (marked with ``N_``) and shown in the list."""


def recognize_pages(
    db: Session, settings: Settings, job: ImportJob, ocr: OcrFunction | None = None
) -> None:
    """Reads the header text of every page and stores it, replacing an earlier attempt.

    :param db: Database session of the worker.
    :param settings: Settings holding the data directory.
    :param job: The running job.
    :param ocr: Function that reads a PNG, Tesseract by default (looked up when called, so tests
        can replace ``run_tesseract`` of this module).
    :raises JobFailedError: When a scan needs OCR and Tesseract is not installed.
    """
    db.execute(delete(ImportPage).where(ImportPage.job_id == job.id))

    def step(done: int, total: int) -> None:
        """Reports the share of pages read, reserving the first and last percent for the rest.

        :param done: Pages finished.
        :param total: Pages in the PDF.
        """
        report(db, job, 1 + 98 * done // total, f"Seite {done} von {total} gelesen")

    try:
        with job_pdf(settings, job) as pdf:
            pages = read_document(str(pdf), ocr or run_tesseract, step)
    except OcrUnavailableError as error:
        raise JobFailedError(N_("Die Texterkennung (Tesseract) ist nicht installiert.")) from error
    db.add_all(
        ImportPage(
            job_id=job.id,
            page_number=page.page_number,
            header_text=page.text,
            source=page.source,
            rotation=page.rotation,
        )
        for page in pages
    )
    db.commit()


def assign_parts(
    db: Session, settings: Settings, job: ImportJob, vision: VisionClient | None = None
) -> None:
    """Assigns the recognized pages to parts and stores them, replacing an earlier attempt.

    With the optional vision fallback configured, the header crops of uncertain pages are judged by
    the endpoint; its answers stay suggestions (see ``vision``).

    :param db: Database session of the worker.
    :param settings: Settings, they decide whether the vision fallback is used at all.
    :param job: The running job whose pages were read.
    :param vision: Client for the fallback, built from the settings when left out; tests pass one
        with a fake transport.
    """
    pages = db.scalars(
        select(ImportPage).where(ImportPage.job_id == job.id).order_by(ImportPage.page_number)
    ).all()
    texts = [PageText(p.page_number, p.header_text, p.source, p.rotation) for p in pages]
    candidates = load_candidates(db, _account_of(db, job))
    assignments = assign_pages(texts, candidates, job.filename)
    suggested: set[int] = set()
    if vision_enabled(settings):
        client = vision or VisionClient(settings)
        with job_pdf(settings, job) as pdf:
            rotations = {p.page_number: p.rotation for p in pages}
            account_id = _account_of(db, job)
            allowance = remaining(db, settings, account_id, QuotaMetric.VISION_PAGES)
            asked = 0

            def ask_page(page_number: int) -> VisionAnswer | None:
                """Asks the endpoint about the header of one page, a failure means "no suggestion".

                :param page_number: 1-based page number.
                :return: The answer, ``None`` when the endpoint could not help.
                """
                nonlocal asked
                if allowance is not None and asked >= allowance:
                    # The vision pages of the month are used up: the page stays uncertain
                    return None
                try:
                    png = render_header_png(pdf, page_number, rotations.get(page_number, 0))
                except Exception:  # noqa: BLE001 - a page that cannot be drawn just stays uncertain
                    logger.warning("Page %s could not be rendered for vision", page_number)
                    return None
                asked += 1
                return client.ask(png, candidates)

            assignments, suggested = refine(assignments, candidates, ask_page)
            if asked:
                book(db, account_id, QuotaMetric.VISION_PAGES, asked, group_id=job.group_id)
    db.execute(delete(ImportPart).where(ImportPart.job_id == job.id))
    db.add_all(
        ImportPart(
            job_id=job.id,
            position=position,
            instrument_id=group.instrument_id,
            tuning=group.tuning,
            part=str(group.part_number) if group.part_number is not None else None,
            pages=group.pages,
            confidence=group.confidence,
            uncertain=group.uncertain,
            vision_suggested=bool(suggested.intersection(group.pages)),
        )
        for position, group in enumerate(group_parts(assignments))
    )
    db.commit()


def suggest_for(db: Session, job: ImportJob) -> None:
    """Suggests title, composer and arranger from the score page (or the first page).

    The suggestion is stored on the job and never applied; a hit in the catalog is remembered so
    the review can offer the existing piece.

    :param db: Database session of the worker.
    :param job: The running job whose pages and parts are stored.
    """
    pages = db.scalars(
        select(ImportPage).where(ImportPage.job_id == job.id).order_by(ImportPage.page_number)
    ).all()
    candidates = load_candidates(db, _account_of(db, job))
    score_ids = {c.instrument_id for c in candidates if c.is_score}
    score_pages = [
        page
        for part in db.scalars(select(ImportPart).where(ImportPart.job_id == job.id))
        if part.instrument_id in score_ids
        for page in part.pages
    ]
    texts = [PageText(p.page_number, p.header_text, p.source, p.rotation) for p in pages]
    suggestion = suggest_metadata(source_lines(texts, score_pages), candidates)
    account_id = db.scalar(select(Group.account_id).where(Group.id == job.group_id))
    hit = find_in_catalog(db, suggestion, account_id)
    job.suggested_title = suggestion.title
    job.suggested_composer = suggestion.composer
    job.suggested_arranger = suggestion.arranger
    job.suggestion_confidence = suggestion.confidence or None
    job.suggested_piece_id = hit.piece_id if hit else None
    db.commit()


def process_job(db: Session, settings: Settings, job: ImportJob) -> None:
    """Does the work of one job: reads the header text of its pages, then assigns the parts.

    :param db: Database session of the worker.
    :param settings: Settings holding the data directory.
    :param job: The claimed job.
    :raises JobFailedError: When the job cannot be done for a known reason.
    """
    recognize_pages(db, settings, job)
    report(db, job, 99, N_("Stimmen werden zugeordnet"))
    assign_parts(db, settings, job)
    suggest_for(db, job)
    if job.source_metadata:
        use_forscore_fields(db, job)


def use_forscore_fields(db: Session, job: ImportJob) -> None:
    """Replaces the guesses from the page headers by what forScore says about the PDF (#390).

    The part comes from label and title when an instrument fits them, otherwise the recognized
    parts stay; title, composer and arranger always come from forScore.

    :param db: Database session of the worker.
    :param job: The running job with ``source_metadata``, its parts already assigned.
    """
    account_id = _account_of(db, job)
    candidates = load_candidates(db, account_id)
    parts = forscore_parts(job, candidates, job.page_count)
    if parts:
        recognized = db.scalars(select(ImportPart).where(ImportPart.job_id == job.id)).all()
        keep_tuning(parts[0], recognized)
        db.execute(delete(ImportPart).where(ImportPart.job_id == job.id))
        db.add_all(parts)
    suggestion = forscore_suggestion(job, candidates)
    hit = find_in_catalog(db, suggestion, account_id)
    job.suggested_title = suggestion.title
    job.suggested_composer = suggestion.composer
    job.suggested_arranger = suggestion.arranger
    job.suggestion_confidence = suggestion.confidence
    job.suggested_piece_id = hit.piece_id if hit else None
    db.commit()


def run_one(factory: sessionmaker[Session], settings: Settings) -> bool:
    """Claims and processes one job; a failure marks the job and never stops the worker.

    :param factory: Session factory of the app.
    :param settings: Settings of the app.
    :return: ``True`` when a job was processed, ``False`` when the queue was empty.
    """
    with factory() as db:
        job = claim_next(db, settings.import_max_running_per_group)
        if job is None:
            return False
        try:
            process_job(db, settings, job)
        except JobFailedError as error:
            db.rollback()
            job.status, job.message = ImportJobStatus.FAILED, str(error)
            IMPORT_FAILED.inc()
        except Exception:  # noqa: BLE001 - one broken PDF must not stop the queue
            logger.exception("Import job %s failed", job.id)
            db.rollback()
            job.status, job.message = (
                ImportJobStatus.FAILED,
                N_("Die Verarbeitung ist fehlgeschlagen."),
            )
            IMPORT_FAILED.inc()
        else:
            job.status, job.progress, job.message = ImportJobStatus.DONE, 100, N_("Fertig")
            IMPORT_PAGES.inc(job.page_count)
        job.finished_at = utc_now()
        db.commit()
        if job.status == ImportJobStatus.DONE:
            try:
                count_finished(db, job)
                db.commit()
            except Exception:  # noqa: BLE001 - a statistics error must not undo the import
                logger.exception("Counting import job %s failed", job.id)
                db.rollback()
    return True


class ImportWorker:
    """Runs ``run_one`` in a loop on a daemon thread until stopped."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        on_idle: Callable[[], None] | None = None,
        on_round: Callable[[], None] | None = None,
    ) -> None:
        """Prepares the worker; ``start`` begins the loop.

        :param factory: Session factory of the app.
        :param settings: Settings with the poll interval.
        :param on_idle: Called when the queue was empty, tests use it to observe the loop.
        :param on_round: Called after every round, the worker process keeps its heartbeat with it.
        """
        self.factory = factory
        self.settings = settings
        self.on_idle = on_idle
        self.on_round = on_round
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="import-worker", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """Asks the loop to end and lets the job in progress finish.

        Waits at most ``IMPORT_STOP_TIMEOUT_SECONDS``, see ``stop_workers``.
        """
        stop_workers([self], self.settings.import_stop_timeout_seconds)

    def request_stop(self) -> None:
        """Lets the loop take no further job; the job in progress runs on."""
        self._stop.set()

    def wait(self, timeout: float) -> bool:
        """Waits for the loop to end.

        :param timeout: Seconds to wait at most, a negative value does not wait.
        :return: True when the loop has ended, False when a job is still running.
        """
        self._thread.join(timeout=max(timeout, 0))
        return not self._thread.is_alive()

    def _loop(self) -> None:
        """Processes jobs as long as there are any, then waits for the poll interval."""
        while not self._stop.is_set():
            try:
                worked = run_one(self.factory, self.settings)
            except Exception:  # noqa: BLE001 - a database hiccup must not kill the thread
                logger.exception("Import worker could not reach the queue")
                worked = False
            if self.on_round:
                self.on_round()
            if not worked:
                if self.on_idle:
                    self.on_idle()
                self._stop.wait(self.settings.import_poll_seconds)


class StoppableWorker(Protocol):
    """A worker thread ``stop_workers`` can stop: the import worker or the export worker (#408)."""

    def request_stop(self) -> None:
        """Lets the loop take no further job."""

    def wait(self, timeout: float) -> bool:
        """Waits for the loop to end.

        :param timeout: Seconds to wait at most.
        :return: True when the loop has ended.
        """


def stop_workers(workers: Sequence[StoppableWorker], timeout: float) -> bool:
    """Stops worker threads together and lets their jobs in progress finish (#371).

    All of them stop taking jobs at once and share one deadline, so several threads do not add up
    their waits. A job still running at the deadline ends with the process; the queue restarts it
    after ``STALE_AFTER`` without progress, like after a crash.

    :param workers: The worker threads of this process.
    :param timeout: Seconds to wait at most for all of them.
    :return: True when every loop has ended in time.
    """
    for worker in workers:
        worker.request_stop()
    deadline = time.monotonic() + timeout
    finished = True
    for worker in workers:
        finished = worker.wait(deadline - time.monotonic()) and finished
    if not finished:
        logger.warning(
            "Import worker stopped after %s s with a job still running; the queue restarts it",
            timeout,
        )
    return finished
