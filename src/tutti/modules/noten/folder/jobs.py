# SPDX-License-Identifier: AGPL-3.0-or-later
"""Large downloads of "Meine Mappe" built by a worker in the background (#408).

A repertoire folder of 60 pieces quickly holds a few hundred MB of parts. Built inside the
request it would run into the timeouts of reverse proxies, nothing would show progress (the
server sends no byte until the file is complete, an iPad hardly shows downloads), and a broken
connection would throw the work away. So a download above ``SYNC_MAX_BYTES`` that is not in the
cache yet becomes a job (``FolderExport``):

- The request plans the folder as usual and queues a job, or finds the one the member queued
  before for the same content (same cache key), and sends the member to a progress page.
- A worker (a thread of the app with ``IMPORT_WORKER``, or ``python -m tutti.worker``) takes the
  oldest job with ``FOR UPDATE SKIP LOCKED``, plans the folder again from the database (the
  member's instruments, or the part a Notenwart chose) and builds it with the same functions as
  the request (``cached_folder``, ``cached_forscore``) into the same cache. It reports the files
  written so far, the page polls them ("PDF 37 von 120").
- When it is done the page shows the download link; the file is the cache file, so a second
  member with the same parts gets it at once without a job.
- With ``STORAGE_BACKEND=s3`` every instance has a cache of its own, so the worker also puts the
  file into the bucket under the same key as its cache path (``<group>/cache/…``); an instance
  without the file in its cache sends it from there (``export_response``).

Jobs are only seen by the member who asked; a job whose worker went silent is queued again up
to ``MAX_ATTEMPTS`` times, and finished jobs go after ``KEEP_JOBS`` (``purge_old_exports`` in the
nightly housekeeping), when their file has expired from the cache as well.
"""

import logging
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload, sessionmaker

from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import FileStore, file_store, staging_path
from tutti.i18n import N_, _, current_language, reset_language, set_language
from tutti.models import (
    FolderExport,
    FolderExportFormat,
    FolderExportStatus,
    Group,
    Membership,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistKind,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.noten.folder.forscore import (
    ForscoreTooLargeError,
    PartChoice,
    cached_forscore,
    choice_for,
    forscore_cache_directory,
    forscore_cache_key,
    plan_forscore,
)
from tutti.modules.noten.folder.service import (
    FOLDER_CACHE_MAX_AGE,
    FolderFileMissingError,
    FolderPlan,
    cached_folder,
    folder_cache_directory,
    folder_cache_key,
    plan_folder,
)
from tutti.modules.noten.setlists.toc import build_toc
from tutti.parts import OwnPart
from tutti.storage import score_file_key

logger = logging.getLogger(__name__)

# Downloads up to this size (sum of the stored parts) are built in the request, as before; a
# setlist of 30 pieces stays below it and builds in a few seconds (measured in #408: ~11 MB/s)
SYNC_MAX_BYTES = 30 * 1024 * 1024
# Largest download the worker builds; a repertoire of 100-200 pieces with one part each lies at
# 100-300 MB (#408). The merged PDF passes through memory once, the ZIP and the forScore export
# are streamed
BACKGROUND_MAX_BYTES = 500 * 1024 * 1024
# A running job whose heartbeat is older belongs to a worker that died (restart, crash)
STALE_AFTER = timedelta(minutes=5)
# Tries before a job fails for good, so a file that kills the worker cannot loop forever
MAX_ATTEMPTS = 3
# Finished and failed jobs stay as long as their file stays in the cache
KEEP_JOBS = FOLDER_CACHE_MAX_AGE
# Seconds between two progress reports to the database
REPORT_INTERVAL = 1.0
# Seconds between two signs of life of a running build, also while it saves or uploads one large
# file without progress; well below ``STALE_AFTER``
HEARTBEAT_INTERVAL = 60.0
# Jobs a member may have queued or running at once, so nobody fills the disk with builds
MAX_OPEN_JOBS = 3

ABANDONED = N_("Der Bau wurde mehrmals unterbrochen. Bitte versuche es später noch einmal.")
FAILED = N_("Die Mappe konnte nicht gebaut werden.")
TOO_LARGE = N_("Die Stimmen sind zusammen zu groß für einen Download.")
FILE_MISSING = N_("Eine Datei fehlt im Speicher. Bitte melde das deinem Notenwart.")
NOT_A_MEMBER = N_("Du bist nicht mehr Mitglied der Gruppe.")
NOTHING_LEFT = N_("Die Mappe enthält keine Stimmen mehr.")
PART_GONE = N_("Diese Stimme gibt es in der Setlist nicht mehr.")
TOO_MANY = N_("Es sind schon {max} Mappen für dich in Arbeit. Warte, bis eine davon fertig ist.")

# File endings of the cache files per format
SUFFIXES = {
    FolderExportFormat.PDF: "pdf",
    FolderExportFormat.ZIP: "zip",
    FolderExportFormat.FORSCORE: "4ss",
}


class ExportFailedError(Exception):
    """A job cannot be built; the message is German and shown on the progress page."""


def plan_download(
    store: FileStore,
    group: Group,
    setlist: Setlist,
    own: Sequence[OwnPart],
    since: date | None = None,
) -> FolderPlan:
    """Plans a download of a folder; a repertoire folder starts with its table of contents.

    A partial folder (``since``) keeps the table of the whole folder: it is the current list to
    print. In forScore it comes as a PDF of its own; whether forScore replaces the table of the
    last full export or adds a second one is still to be checked on a device (#408).

    :param store: Storage of the instance, for logo and heading font of the table.
    :param group: Group of the setlist.
    :param setlist: Setlist with entries loaded.
    :param own: Parts that go into the folder.
    :param since: Only pieces added on or after this day, ``None`` for all.
    :return: The plan.
    """
    toc = None
    if setlist.kind == SetlistKind.REPERTOIRE:
        toc = build_toc(store, group, setlist, today())
    return plan_folder(setlist, own, toc, since)


def store_paths(store: FileStore, files: ExitStack) -> Callable[[ScoreSet, ScoreFile], Path]:
    """Builds the function that maps a part to a local file with its content.

    :param store: Storage of the instance.
    :param files: Holds the local copies of the parts (S3) until the download is written.
    :return: Function of score set and file to a local path.
    """

    def path_of(score_set: ScoreSet, score_file: ScoreFile) -> Path:
        """Maps a part to a local file with its content.

        :param score_set: Score set of the part.
        :param score_file: The part.
        :return: Local path, valid until the download is built.
        :raises FileNotFoundError: When the part is missing in the store.
        """
        key = score_file_key(score_set.group_id, score_set.id, score_file.stored_name)
        return files.enter_context(store.local_path(key))

    return path_of


def cache_key_of(plan: FolderPlan, fmt: FolderExportFormat, group_name: str) -> str:
    """Names the cache file a download of this plan ends up in.

    :param plan: Plan of the folder.
    :param fmt: What is built.
    :param group_name: Name of the group, the library of a forScore export.
    :return: The cache key.
    """
    if fmt == FolderExportFormat.FORSCORE:
        return forscore_cache_key(plan_forscore(plan, group_name))
    return folder_cache_key(plan, fmt.value)


def cache_file(settings: Settings, group_id: uuid.UUID, fmt: FolderExportFormat, key: str) -> Path:
    """Finds where the cache keeps a built download.

    :param settings: Settings with the data directory.
    :param group_id: Group of the folder.
    :param fmt: What was built.
    :param key: Its cache key.
    :return: Path of the cache file, which may not exist (yet or any more).
    """
    if fmt == FolderExportFormat.FORSCORE:
        directory = forscore_cache_directory(settings.data_dir, group_id)
    else:
        directory = folder_cache_directory(settings.data_dir, group_id)
    return directory / f"{key}.{SUFFIXES[fmt]}"


def store_key(job: FolderExport) -> str:
    """Names the built file of a job in the file store: its cache path below ``DATA_DIR``.

    :param job: The job.
    :return: Key like ``<group>/cache/folders/<cache_key>.pdf``.
    """
    directory = "forscore" if job.format == FolderExportFormat.FORSCORE else "folders"
    return f"{job.group_id}/cache/{directory}/{job.cache_key}.{SUFFIXES[job.format]}"


def needs_background(
    settings: Settings, group: Group, plan: FolderPlan, fmt: FolderExportFormat
) -> bool:
    """Tells whether a download is too large for the request and not built yet.

    :param settings: Settings with the data directory.
    :param group: Group of the folder.
    :param plan: Plan of the folder.
    :param fmt: What is asked for.
    :return: ``True`` when it goes to the worker.
    """
    if plan.size_bytes <= SYNC_MAX_BYTES:
        return False
    key = cache_key_of(plan, fmt, group.name)
    return not cache_file(settings, group.id, fmt, key).is_file()


def queue_export(
    db: Session,
    settings: Settings,
    group: Group,
    user: User,
    plan: FolderPlan,
    fmt: FolderExportFormat,
    part: str | None,
) -> FolderExport:
    """Queues the build of a large download, or returns the job of the member for the same file.

    :param db: Database session, committed here.
    :param settings: Settings with the data directory.
    :param group: Group of the folder.
    :param user: Member who asks.
    :param plan: Plan of the folder, with at least one part.
    :param fmt: What is built.
    :param part: Part a Notenwart chose, ``None`` for the own instruments.
    :return: The new job, or the open or finished one with the same content.
    :raises ExportFailedError: When the parts together exceed ``BACKGROUND_MAX_BYTES`` or the
        member already has ``MAX_OPEN_JOBS`` other jobs queued or running.
    """
    if plan.size_bytes > BACKGROUND_MAX_BYTES:
        raise ExportFailedError(_(TOO_LARGE))
    setlist = plan.setlist
    key = cache_key_of(plan, fmt, group.name)
    earlier = db.scalars(
        select(FolderExport)
        .where(
            FolderExport.group_id == setlist.group_id,
            FolderExport.user_id == user.id,
            FolderExport.setlist_id == setlist.id,
            FolderExport.format == fmt,
            FolderExport.cache_key == key,
            # The key covers the content; the day also names the file
            FolderExport.since.is_not_distinct_from(plan.since),
            FolderExport.status != FolderExportStatus.FAILED,
        )
        .order_by(FolderExport.created_at.desc(), FolderExport.id.desc())
    ).all()
    for job in earlier:
        # A finished job counts only while its file is still in the cache
        if job.status != FolderExportStatus.DONE or export_ready(settings, job):
            return job
    open_jobs = db.scalar(
        select(func.count())
        .select_from(FolderExport)
        .where(
            FolderExport.user_id == user.id,
            FolderExport.status.in_((FolderExportStatus.QUEUED, FolderExportStatus.RUNNING)),
        )
    )
    if open_jobs >= MAX_OPEN_JOBS:
        raise ExportFailedError(_(TOO_MANY).format(max=MAX_OPEN_JOBS))
    job = FolderExport(
        group_id=setlist.group_id,
        user_id=user.id,
        setlist_id=setlist.id,
        format=fmt,
        part=part or None,
        since=plan.since,
        cache_key=key,
        language=current_language(),
        total_files=plan.file_count,
    )
    db.add(job)
    db.commit()
    return job


def export_of_user(
    db: Session, group: Group, user: User, export_id: uuid.UUID
) -> FolderExport | None:
    """Loads a job of the member in the group.

    :param db: Database session.
    :param group: Group of the request.
    :param user: Member of the request.
    :param export_id: Id from the path.
    :return: The job, ``None`` for a job of another member or group.
    """
    return db.scalar(
        select(FolderExport).where(
            FolderExport.id == export_id,
            FolderExport.group_id == group.id,
            FolderExport.user_id == user.id,
        )
    )


def export_file(settings: Settings, job: FolderExport) -> Path | None:
    """Finds the built file of a finished job in the cache of this instance.

    :param settings: Settings with the data directory.
    :param job: The job.
    :return: The cache file, ``None`` while it is not done or when this cache lacks it.
    """
    if job.status != FolderExportStatus.DONE:
        return None
    path = cache_file(settings, job.group_id, job.format, job.cache_key)
    return path if path.is_file() else None


def export_ready(settings: Settings, job: FolderExport) -> bool:
    """Tells whether the file of a job can be sent, from this cache or the bucket.

    :param settings: Settings with data directory and storage backend.
    :param job: The job.
    :return: ``True`` when ``export_response`` finds the file.
    """
    if export_file(settings, job) is not None:
        return True
    if job.status != FolderExportStatus.DONE or settings.storage_backend != "s3":
        return False
    return file_store(settings).size(store_key(job)) is not None


def export_response(
    request: Request,
    settings: Settings,
    job: FolderExport,
    media_type: str,
    filename: str,
) -> Response:
    """Sends the file of a finished job, resumable with ``Range``.

    :param request: The request, its ``Range`` header is honoured.
    :param settings: Settings with data directory and storage backend.
    :param job: The finished job.
    :param media_type: Media type of the file.
    :param filename: Download name.
    :return: The response.
    :raises FileNotFoundError: When neither this cache nor the bucket has the file.
    """
    headers = {
        "Cache-Control": "private, no-store",
        # The cache key names the content, a resumed download stays on the same file
        "ETag": f'"{job.cache_key}"',
    }
    local = export_file(settings, job)
    if local is not None:
        return FileResponse(
            local,
            media_type=media_type,
            headers=headers,
            filename=filename,
            content_disposition_type="attachment",
        )
    if job.status != FolderExportStatus.DONE or settings.storage_backend != "s3":
        raise FileNotFoundError(store_key(job))
    return file_store(settings).response(request, store_key(job), media_type, headers, filename)


def publish(settings: Settings, store: FileStore, job: FolderExport, built: Path) -> None:
    """Puts a built file into the bucket, where every instance finds it (S3 only).

    With the local backend all instances share ``DATA_DIR`` and the cache file is enough.

    :param settings: Settings with the storage backend.
    :param store: The file store.
    :param job: The job with its final cache key.
    :param built: The cache file, which stays where it is.
    """
    if settings.storage_backend != "s3":
        return
    # ``save`` removes its source, so the upload gets a copy and the cache keeps the file
    copy = staging_path(settings, built.suffix)
    shutil.copyfile(built, copy)
    store.save(store_key(job), copy)


def requeue_stale(db: Session) -> int:
    """Takes back running jobs whose worker has gone silent.

    Jobs that were tried ``MAX_ATTEMPTS`` times fail instead of looping forever.

    :param db: Database session, committed here.
    :return: Number of jobs touched.
    """
    stale = db.scalars(
        select(FolderExport)
        .where(
            FolderExport.status == FolderExportStatus.RUNNING,
            FolderExport.heartbeat_at < utc_now() - STALE_AFTER,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        if job.attempts >= MAX_ATTEMPTS:
            job.status, job.message = FolderExportStatus.FAILED, ABANDONED
            job.finished_at = utc_now()
        else:
            job.status, job.done_files = FolderExportStatus.QUEUED, 0
    db.commit()
    return len(stale)


def claim_next(db: Session) -> FolderExport | None:
    """Takes the oldest queued job and marks it as running, safely against other workers.

    :param db: Database session, committed here.
    :return: The claimed job, ``None`` when the queue is empty.
    """
    requeue_stale(db)
    job = db.scalar(
        select(FolderExport)
        .where(FolderExport.status == FolderExportStatus.QUEUED)
        .order_by(FolderExport.created_at, FolderExport.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        db.rollback()
        return None
    now = utc_now()
    job.status, job.started_at, job.heartbeat_at = FolderExportStatus.RUNNING, now, now
    job.attempts += 1
    job.done_files, job.message = 0, None
    db.commit()
    return job


def _own_parts(db: Session, job: FolderExport, setlist: Setlist) -> list[OwnPart]:
    """Finds the parts of the job again: the chosen part or the member's instruments now.

    :param db: Database session.
    :param job: The job.
    :param setlist: Its setlist.
    :return: The parts for ``plan_folder``.
    :raises ExportFailedError: When the member left the group or the chosen part is gone.
    """
    if job.user_id is None:
        raise ExportFailedError(_(NOT_A_MEMBER))
    if job.part:
        choice: PartChoice | None = choice_for(setlist, job.part)
        if choice is None:
            raise ExportFailedError(_(PART_GONE))
        return [choice]
    membership = db.scalar(
        select(Membership)
        .where(Membership.group_id == job.group_id, Membership.user_id == job.user_id)
        .options(selectinload(Membership.instruments))
    )
    if membership is None:
        raise ExportFailedError(_(NOT_A_MEMBER))
    return list(membership.instruments)


def _load_setlist(db: Session, job: FolderExport) -> Setlist:
    """Loads the setlist of a job with what the plan needs.

    :param db: Database session.
    :param job: The job.
    :return: The setlist.
    :raises ExportFailedError: When it was deleted meanwhile (``setlist_id`` is then empty).
    """
    setlist = db.scalar(
        select(Setlist)
        .where(Setlist.id == job.setlist_id, Setlist.group_id == job.group_id)
        .options(
            selectinload(Setlist.entries)
            .selectinload(SetlistEntry.score_set)
            .selectinload(ScoreSet.piece),
        )
    )
    if setlist is None:
        raise ExportFailedError(_(NOTHING_LEFT))
    return setlist


def build_export(
    db: Session, settings: Settings, job: FolderExport, report: Callable[[int, int], None]
) -> None:
    """Plans the folder of a job again and builds it into the cache.

    The folder may have changed since the request (a new piece, other instruments); the job then
    builds the current state and takes over its cache key, so the link always gives what the
    folder holds now.

    :param db: Database session.
    :param settings: Settings of the app.
    :param job: The running job; ``cache_key`` and ``total_files`` are updated.
    :param report: Told the files written so far and in all.
    :raises ExportFailedError: When nothing can be built (see the messages above).
    """
    setlist = _load_setlist(db, job)
    group = db.get_one(Group, job.group_id)
    store = file_store(settings)
    plan = plan_download(store, group, setlist, _own_parts(db, job, setlist), job.since)
    if not plan.available:
        raise ExportFailedError(_(NOTHING_LEFT))
    if plan.size_bytes > BACKGROUND_MAX_BYTES:
        raise ExportFailedError(_(TOO_LARGE))
    job.cache_key = cache_key_of(plan, job.format, group.name)
    job.total_files = plan.file_count
    db.commit()
    total = job.total_files

    def progress(done: int) -> None:
        """Passes the files written so far on.

        :param done: Files written so far.
        """
        report(done, total)

    files = ExitStack()
    path_of = store_paths(store, files)
    try:
        with files:
            if job.format == FolderExportFormat.FORSCORE:
                export = plan_forscore(plan, group.name)
                directory = forscore_cache_directory(settings.data_dir, job.group_id)
                built = cached_forscore(export, directory, path_of, BACKGROUND_MAX_BYTES, progress)
            else:
                directory = folder_cache_directory(settings.data_dir, job.group_id)
                built = cached_folder(plan, job.format.value, directory, path_of, progress=progress)
    except ForscoreTooLargeError as error:
        raise ExportFailedError(_(TOO_LARGE)) from error
    except FolderFileMissingError as error:
        raise ExportFailedError(_(FILE_MISSING)) from error
    publish(settings, store, job, built)


class _Reporter:
    """Writes the progress of a running job, at most once per ``REPORT_INTERVAL``.

    Uses a session of its own, so a report never commits or expires the objects the build works
    with. Every write is bound to the attempt that claimed the job: once ``requeue_stale`` gave
    the job to another worker, this one no longer touches it.
    """

    def __init__(self, factory: sessionmaker[Session], job_id: uuid.UUID, attempt: int) -> None:
        """Remembers where to write.

        :param factory: Session factory of the app.
        :param job_id: The running job.
        :param attempt: ``attempts`` of the job when this worker claimed it.
        """
        self.factory = factory
        self.job_id = job_id
        self.attempt = attempt
        self.last = 0.0
        # The heartbeat thread and the build both write
        self._lock = threading.Lock()

    def _write(self, **values: object) -> None:
        """Updates the job while it is still this worker's.

        :param values: Columns to set besides ``heartbeat_at``.
        """
        with self._lock, self.factory() as db:
            db.execute(
                update(FolderExport)
                .where(
                    FolderExport.id == self.job_id,
                    FolderExport.status == FolderExportStatus.RUNNING,
                    FolderExport.attempts == self.attempt,
                )
                .values(heartbeat_at=utc_now(), **values)
            )
            db.commit()

    def __call__(self, done: int, total: int) -> None:
        """Stores progress and a sign of life, unless the last report was just now.

        :param done: Files written so far.
        :param total: Files in all.
        """
        now = time.monotonic()
        if now - self.last < REPORT_INTERVAL and done < total:
            return
        self.last = now
        self._write(done_files=done, total_files=total)

    def beat(self) -> None:
        """Stores only a sign of life."""
        self._write()


class _Heartbeat:
    """Keeps a job alive while it builds, also through long steps without progress.

    Saving a merged PDF of 500 MB or uploading it to S3 reports no file for minutes; without
    this thread ``requeue_stale`` would hand the job to a second worker.
    """

    def __init__(self, reporter: _Reporter) -> None:
        """Prepares the thread; use as context manager.

        :param reporter: Writes the sign of life.
        """
        self.reporter = reporter
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="export-heartbeat", daemon=True)

    def __enter__(self) -> "_Heartbeat":
        """Starts the thread.

        :return: The heartbeat.
        """
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        """Stops the thread and waits for it."""
        self._stop.set()
        self._thread.join(timeout=10)

    def _loop(self) -> None:
        """Writes a sign of life every ``HEARTBEAT_INTERVAL`` until stopped."""
        while not self._stop.wait(HEARTBEAT_INTERVAL):
            try:
                self.reporter.beat()
            except Exception:  # noqa: BLE001 - a missed beat must not end the build
                logger.warning("Heartbeat of folder export %s failed", self.reporter.job_id)


def run_one(factory: sessionmaker[Session], settings: Settings) -> bool:
    """Claims and builds one job; a failure marks the job and never stops the worker.

    The final state is written only while the job is still this worker's attempt, so a worker
    that was taken for dead cannot overwrite the result of the one that took over.

    :param factory: Session factory of the app.
    :param settings: Settings of the app.
    :return: ``True`` when a job was processed, ``False`` when the queue was empty.
    """
    with factory() as db:
        job = claim_next(db)
        if job is None:
            return False
        job_id, attempt = job.id, job.attempts
        reporter = _Reporter(factory, job_id, attempt)
        values: dict[str, object]
        # The worker has no request: the job carries the language of the member who asked, so
        # the table of contents and the cache key match what that member's next request expects
        language = set_language(job.language)
        try:
            with _Heartbeat(reporter):
                build_export(db, settings, job, reporter)
        except ExportFailedError as error:
            db.rollback()
            values = {"status": FolderExportStatus.FAILED, "message": str(error)}
        except Exception:  # noqa: BLE001 - one broken folder must not stop the queue
            logger.exception("Folder export %s failed", job_id)
            db.rollback()
            values = {"status": FolderExportStatus.FAILED, "message": FAILED}
        else:
            values = {"status": FolderExportStatus.DONE, "done_files": FolderExport.total_files}
        finally:
            reset_language(language)
        db.execute(
            update(FolderExport)
            .where(
                FolderExport.id == job_id,
                FolderExport.status == FolderExportStatus.RUNNING,
                FolderExport.attempts == attempt,
            )
            .values(finished_at=utc_now(), **values)
        )
        db.commit()
    return True


def purge_old_exports(db: Session, settings: Settings, now: datetime | None = None) -> int:
    """Deletes finished and failed jobs once their file would have left the cache too.

    With S3 the copy in the bucket goes as well, once no remaining job points to it; the local
    caches expire on their own (``purge_cache``).

    :param db: Database session, committed here.
    :param settings: Settings with the storage backend.
    :param now: Current time, for tests.
    :return: Number of jobs deleted.
    """
    cutoff = (now or utc_now()) - KEEP_JOBS
    old = db.scalars(
        select(FolderExport).where(
            FolderExport.status.in_((FolderExportStatus.DONE, FolderExportStatus.FAILED)),
            # A job that waited long and just finished keeps its file for the full time
            FolderExport.finished_at < cutoff,
        )
    ).all()
    keys = {store_key(job) for job in old if job.status == FolderExportStatus.DONE}
    for job in old:
        db.delete(job)
    db.commit()
    if settings.storage_backend == "s3" and keys:
        kept = db.scalars(
            select(FolderExport).where(FolderExport.status == FolderExportStatus.DONE)
        ).all()
        store = file_store(settings)
        for key in keys - {store_key(job) for job in kept}:
            store.delete(key)
    return len(old)


class ExportWorker:
    """Runs ``run_one`` in a loop on a daemon thread until stopped."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        on_round: Callable[[], None] | None = None,
    ) -> None:
        """Prepares the worker; ``start`` begins the loop.

        :param factory: Session factory of the app.
        :param settings: Settings with the poll interval (``IMPORT_POLL_SECONDS``).
        :param on_round: Called after every round, the worker process keeps its heartbeat with it.
        """
        self.factory = factory
        self.settings = settings
        self.on_round = on_round
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="export-worker", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """Asks the loop to end and lets the job in progress finish.

        Waits at most ``IMPORT_STOP_TIMEOUT_SECONDS`` like the import worker (#371). A build still
        running then ends with the process; the queue restarts it after ``STALE_AFTER``.
        """
        self.request_stop()
        self.wait(self.settings.import_stop_timeout_seconds)

    def request_stop(self) -> None:
        """Lets the loop take no further job; the job in progress runs on."""
        self._stop.set()

    def wait(self, timeout: float) -> bool:
        """Waits for the loop to end, so ``stop_workers`` can stop it with the import threads.

        :param timeout: Seconds to wait at most, a negative value does not wait.
        :return: True when the loop has ended, False when a job is still running.
        """
        self._thread.join(timeout=max(timeout, 0))
        return not self._thread.is_alive()

    def _loop(self) -> None:
        """Builds jobs as long as there are any, then waits for the poll interval."""
        while not self._stop.is_set():
            try:
                worked = run_one(self.factory, self.settings)
            except Exception:  # noqa: BLE001 - a database hiccup must not kill the thread
                logger.exception("Export worker could not reach the queue")
                worked = False
            if self.on_round:
                self.on_round()
            if not worked:
                self._stop.wait(self.settings.import_poll_seconds)
