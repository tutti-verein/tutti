# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the nightly deletion of old import jobs (#357): purge, due date, housekeeping, list."""

import io
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_score_files import make_pdf
from tutti import modules
from tutti.clock import to_local
from tutti.config import Settings
from tutti.models import Group, ImportJob, ImportJobStatus, QuotaMetric, Role, User
from tutti.models.base import utc_now
from tutti.modules.importer import MODULE
from tutti.modules.importer.service import (
    create_job,
    delete_job,
    deletion_due,
    import_directory,
    purge_old_jobs,
)
from tutti.quotas.reconcile import run_housekeeping
from tutti.quotas.usage import current

BASE = "/g/beispiel/admin/imports"
DAYS = 30


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in, with the import module on.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = ["noten", "import"]
    db_session.commit()
    return group


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def make_job(
    db: Session,
    settings: Settings,
    group: Group,
    user: User,
    status: ImportJobStatus,
    age_days: int,
    *,
    finished: bool = True,
) -> ImportJob:
    """Creates a job with its file and sets status and age.

    :param db: Database session.
    :param settings: Settings holding the data directory.
    :param group: Group of the job.
    :param user: Uploader.
    :param status: Status to set.
    :param age_days: How many days ago the job was created and finished.
    :param finished: Whether ``finished_at`` is set (old jobs may lack it).
    :return: The job.
    """
    name = f"{status.value}-{age_days}.pdf"
    job = create_job(db, settings, group.id, user.id, name, io.BytesIO(make_pdf(1, marker=name)))
    then = utc_now() - timedelta(days=age_days)
    job.status, job.created_at = status, then
    job.finished_at = then if finished else None
    db.commit()
    return job


def test_purge_deletes_old_finished_jobs_with_files_and_keeps_the_rest(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """Old done and failed jobs and their files go; young and unfinished jobs stay."""
    settings.import_retention_days = DAYS
    old_done = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 40)
    old_failed = make_job(db_session, settings, group, editor, ImportJobStatus.FAILED, 40)
    young = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 5)
    queued = make_job(db_session, settings, group, editor, ImportJobStatus.QUEUED, 400)
    running = make_job(db_session, settings, group, editor, ImportJobStatus.RUNNING, 400)
    gone = [import_directory(settings.data_dir, group.id, j.id) for j in (old_done, old_failed)]
    kept = [import_directory(settings.data_dir, group.id, j.id) for j in (young, queued, running)]
    assert all(path.exists() for path in gone + kept)

    assert purge_old_jobs(db_session, settings) == 2

    left = set(db_session.scalars(select(ImportJob.id)))
    assert left == {young.id, queued.id, running.id}
    assert not any(path.exists() for path in gone)
    assert all(path.exists() for path in kept)


def test_purge_with_retention_zero_deletes_nothing(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """``IMPORT_RETENTION_DAYS=0`` means never delete, however old a job is."""
    settings.import_retention_days = 0
    job = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 1000)

    assert purge_old_jobs(db_session, settings) == 0
    assert db_session.get(ImportJob, job.id) is not None
    assert import_directory(settings.data_dir, group.id, job.id).exists()


def test_purge_counts_from_created_at_when_finished_at_is_missing(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """A failed job without ``finished_at`` is deleted by its creation time."""
    settings.import_retention_days = DAYS
    job = make_job(db_session, settings, group, editor, ImportJobStatus.FAILED, 60, finished=False)
    fresh = make_job(db_session, settings, group, editor, ImportJobStatus.FAILED, 2, finished=False)

    assert purge_old_jobs(db_session, settings) == 1
    assert db_session.get(ImportJob, job.id) is None
    assert db_session.get(ImportJob, fresh.id) is not None


def test_purge_uses_the_given_time(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """A job is kept until ``now`` is past its finish time plus the retention."""
    settings.import_retention_days = DAYS
    job = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 10)

    assert purge_old_jobs(db_session, settings, now=utc_now()) == 0
    assert purge_old_jobs(db_session, settings, now=utc_now() + timedelta(days=21)) == 1
    assert db_session.get(ImportJob, job.id) is None


def test_deletion_due_is_none_for_jobs_that_stay(settings: Settings) -> None:
    """Queued and running jobs, a retention of 0 and no nightly run give no deletion date."""
    settings.import_retention_days = DAYS
    settings.quota_reconcile = True
    now = utc_now()
    for status in (ImportJobStatus.QUEUED, ImportJobStatus.RUNNING):
        assert deletion_due(settings, ImportJob(status=status, created_at=now)) is None

    settings.import_retention_days = 0
    done = ImportJob(status=ImportJobStatus.DONE, created_at=now, finished_at=now)
    assert deletion_due(settings, done) is None

    # Without QUOTA_RECONCILE the cleanup never runs, so the list must not promise a date
    settings.import_retention_days = DAYS
    settings.quota_reconcile = False
    assert deletion_due(settings, done) is None


def test_deletion_due_adds_the_retention_to_the_end_of_the_job(settings: Settings) -> None:
    """The date is ``finished_at`` plus the days, or ``created_at`` plus the days without it."""
    settings.import_retention_days = DAYS
    settings.quota_reconcile = True
    created = datetime(2026, 1, 1, 12, 0, tzinfo=utc_now().tzinfo)
    finished = created + timedelta(days=2)
    done = ImportJob(status=ImportJobStatus.DONE, created_at=created, finished_at=finished)
    failed = ImportJob(status=ImportJobStatus.FAILED, created_at=created, finished_at=None)

    assert deletion_due(settings, done) == finished + timedelta(days=DAYS)
    assert deletion_due(settings, failed) == created + timedelta(days=DAYS)


def test_importer_module_housekeeping_purges_old_jobs(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """The import module announces a housekeeping that deletes old finished jobs."""
    settings.import_retention_days = DAYS
    job = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 40)
    assert MODULE.housekeeping is not None

    assert MODULE.housekeeping(db_session, settings) == 1
    assert db_session.get(ImportJob, job.id) is None


def test_housekeeping_continues_after_a_failing_module(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, settings: Settings
) -> None:
    """A module whose housekeeping raises is logged and the others still run."""
    calls: list[str] = []

    def broken(db: object, settings: object) -> None:
        """Fails like a module with a database error would.

        :param db: Session, unused.
        :param settings: Settings, unused.
        :raises RuntimeError: Always.
        """
        calls.append("broken")
        raise RuntimeError("boom")

    def fine(db: object, settings: object) -> None:
        """Records the call.

        :param db: Session, unused.
        :param settings: Settings, unused.
        """
        calls.append("fine")

    fakes = (
        SimpleNamespace(key="none", housekeeping=None),
        SimpleNamespace(key="broken", housekeeping=broken),
        SimpleNamespace(key="fine", housekeeping=fine),
    )
    monkeypatch.setattr(modules, "MODULES", fakes)

    def factory() -> AbstractContextManager[object]:
        """Gives a stand-in session, the fake modules ignore it.

        :return: Context manager yielding a plain object.
        """
        return nullcontext(object())

    run_housekeeping(factory, settings)  # type: ignore[arg-type]

    assert calls == ["broken", "fine"]
    assert "Housekeeping of module broken failed" in caplog.text


def test_list_shows_the_deletion_date_of_finished_jobs_only(
    client: TestClient, db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """The list names the day a done job is deleted and says nothing for a queued one."""
    settings.import_retention_days = DAYS
    settings.quota_reconcile = True
    done = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 5)
    queued = make_job(db_session, settings, group, editor, ImportJobStatus.QUEUED, 5)
    log_in(client, editor, settings)

    html = client.get(BASE).text
    day = to_local(done.finished_at + timedelta(days=DAYS)).strftime("%d.%m.%Y")

    assert f"wird ab dem {day} automatisch gelöscht" in html
    assert html.count("automatisch gelöscht") == 1
    assert queued.filename in html


def test_list_shows_no_date_without_retention(
    client: TestClient, db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """With retention 0 nothing is deleted, so the list shows no date."""
    settings.import_retention_days = 0
    settings.quota_reconcile = True
    make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 5)
    log_in(client, editor, settings)

    assert "automatisch gelöscht" not in client.get(BASE).text


def test_list_shows_no_date_without_the_nightly_run(
    client: TestClient, db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """With QUOTA_RECONCILE off nothing deletes old jobs, so the list shows no date."""
    settings.import_retention_days = DAYS
    settings.quota_reconcile = False
    make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 5)
    log_in(client, editor, settings)

    assert "automatisch gelöscht" not in client.get(BASE).text


def test_delete_job_leaves_a_job_alone_that_is_gone_already(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """A job another request deleted meanwhile is skipped instead of failing or booking twice."""
    job = make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 5)
    before = current(db_session, group.account_id, QuotaMetric.STORAGE)
    db_session.execute(sa_delete(ImportJob).where(ImportJob.id == job.id))

    delete_job(db_session, settings, job)

    assert current(db_session, group.account_id, QuotaMetric.STORAGE) <= before


def test_purge_lowers_the_storage_counter(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    """Deleting an old job through the purge releases its bytes from the storage counter."""
    settings.import_retention_days = DAYS
    # Other tests of the same worker may leave bytes on the shared default account
    start = current(db_session, group.account_id, QuotaMetric.STORAGE)
    make_job(db_session, settings, group, editor, ImportJobStatus.DONE, 40)
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) > start

    purge_old_jobs(db_session, settings)

    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == start
