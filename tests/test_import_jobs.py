# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the import assistant's upload and job queue: rights, upload, worker, recovery."""

import io
import logging
import threading
import time
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, delete, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, forget_usage, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_score_files import make_pdf
from tutti.background import stop_workers
from tutti.config import Settings
from tutti.main import create_app
from tutti.models import (
    Group,
    ImportJob,
    ImportJobStatus,
    ImportPart,
    Instrument,
    Piece,
    Role,
    ScoreSet,
    User,
)
from tutti.models.base import utc_now
from tutti.modules import MODULES
from tutti.modules.importer import confirm, service
from tutti.modules.importer.confirm import ConfirmInput, PartInput
from tutti.modules.importer.service import (
    MAX_ATTEMPTS,
    ImportWorker,
    claim_next,
    create_job,
    import_directory,
    requeue_stale,
    run_one,
)
from tutti.modules.noten.folder import jobs as folder_jobs

BASE = "/g/beispiel/admin/imports"


@pytest.fixture(autouse=True)
def fake_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replaces Tesseract, which is not installed on every machine that runs the tests.

    :param monkeypatch: Pytest helper.
    """
    monkeypatch.setattr(service, "run_tesseract", lambda png: "Trompete in B")


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    group = make_group(db_session, "beispiel")
    # Groups start with the modules named in the database default; the import is off there
    group.enabled_modules = ["noten", "import"]
    db_session.commit()
    return group


def reload(db: Session, job: ImportJob) -> ImportJob:
    """Reads a job again, because the worker changed it through another session.

    :param db: Database session of the test.
    :param job: Job to refresh.
    :return: The same job with current values.
    """
    db.refresh(job)
    return job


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


def upload(client: TestClient, *pdfs: bytes, names: tuple[str, ...] = ()):
    """Uploads PDFs to the import page.

    :param client: Logged-in client.
    :param pdfs: Contents of the files.
    :param names: File names, ``x<n>.pdf`` by default.
    :return: Response without following the redirect.
    """
    files = [
        ("files", (names[i] if names else f"x{i}.pdf", pdf, "application/pdf"))
        for i, pdf in enumerate(pdfs)
    ]
    return client.post(BASE, files=files, follow_redirects=False)


def jobs(db: Session) -> list[ImportJob]:
    """Lists all jobs in creation order.

    :param db: Database session.
    :return: The jobs.
    """
    return list(db.scalars(select(ImportJob).order_by(ImportJob.created_at)))


# --- rights ----------------------------------------------------------------------------------


def test_only_editors_use_the_import(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    member = make_user(db_session, "Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(BASE).status_code == 403
    assert upload(client, make_pdf()).status_code == 403
    assert jobs(db_session) == []

    log_in(client, make_user(db_session, "Fremd"), settings)
    assert client.get(BASE).status_code == 404


def test_module_off_hides_the_import(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    group.enabled_modules = ["noten"]
    db_session.commit()
    log_in(client, editor, settings)

    assert client.get(BASE).status_code == 404


def test_the_pdf_import_is_an_entry_of_the_menu_of_the_score_archive(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """The import is daily work, so its entry is in the menu "Noten", not in the administration."""
    log_in(client, editor, settings)

    assert (
        'href="/g/beispiel/admin/imports" title="PDF-Import"'
        in client.get("/g/beispiel/scores").text
    )


# --- upload ----------------------------------------------------------------------------------


def test_upload_creates_one_queued_job_per_pdf_inside_the_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    log_in(client, editor, settings)

    response = upload(
        client, make_pdf(2, marker="a"), make_pdf(3, marker="b"), names=("../a.pdf", "b.pdf")
    )

    assert response.status_code == 303
    created = jobs(db_session)
    assert [(j.filename, j.page_count, j.status) for j in created] == [
        ("a.pdf", 2, ImportJobStatus.QUEUED),
        ("b.pdf", 3, ImportJobStatus.QUEUED),
    ]
    for job in created:
        directory = import_directory(settings.data_dir, group.id, job.id)
        assert (directory / job.stored_name).is_file()
        assert job.created_by_id == editor.id and job.group_id == group.id


def test_refused_files_leave_no_job_and_no_file(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    log_in(client, editor, settings)

    not_a_pdf = upload(client, b"no pdf at all")
    too_big = upload(client, make_pdf(1) + b"0" * (2 * 1024 * 1024))

    assert not_a_pdf.status_code == 400
    assert too_big.status_code == 413  # stopped by the body size limit, as for score uploads
    assert "x0.pdf" in not_a_pdf.text
    assert jobs(db_session) == []
    assert not list(settings.data_dir.rglob("*.pdf")) if settings.data_dir.exists() else True


def test_list_page_and_htmx_part_show_progress(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    log_in(client, editor, settings)
    upload(client, make_pdf())

    page = client.get(BASE).text
    part = client.get(f"{BASE}/jobs").text

    assert "x0.pdf" in page and "Wartet" in page and "<progress" in page
    assert 'hx-trigger="every 2s"' in part and "<html" not in part


def test_polling_stops_when_nothing_is_active(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    log_in(client, editor, settings)
    upload(client, make_pdf())
    job = jobs(db_session)[0]
    job.status = ImportJobStatus.DONE
    db_session.commit()

    assert "hx-trigger" not in client.get(f"{BASE}/jobs").text


def test_delete_removes_job_and_file_but_not_while_running(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    log_in(client, editor, settings)
    upload(client, make_pdf())
    job = jobs(db_session)[0]
    directory = import_directory(settings.data_dir, group.id, job.id)
    job.status = ImportJobStatus.RUNNING
    db_session.commit()

    assert client.post(f"{BASE}/{job.id}/delete").status_code == 409

    job.status = ImportJobStatus.FAILED
    db_session.commit()
    assert client.post(f"{BASE}/{job.id}/delete", follow_redirects=False).status_code == 303
    assert jobs(db_session) == [] and not directory.exists()


# --- the worker ------------------------------------------------------------------------------


@pytest.fixture
def factory(db_connection: Connection) -> sessionmaker[Session]:
    """Session factory for the worker that stays inside the rolled-back test transaction.

    :param db_connection: Connection with the outer test transaction.
    :return: Factory whose sessions only release savepoints on commit.
    """
    return sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


def queue(
    db: Session, settings: Settings, group: Group, user: User, name: str = "a.pdf"
) -> ImportJob:
    """Queues a job for a synthetic PDF.

    :param db: Database session.
    :param settings: Settings holding the data directory.
    :param group: Group of the job.
    :param user: Uploader.
    :param name: File name.
    :return: The job.
    """
    return create_job(db, settings, group.id, user.id, name, io.BytesIO(make_pdf(1, marker=name)))


def test_job_runs_once_and_finishes(
    db_session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    group: Group,
    editor: User,
) -> None:
    job = queue(db_session, settings, group, editor)

    assert run_one(factory, settings) is True
    assert run_one(factory, settings) is False  # nothing left, the job is not taken twice

    db_session.refresh(job)
    assert (job.status, job.progress, job.message, job.attempts) == (
        ImportJobStatus.DONE,
        100,
        "Fertig",
        1,
    )
    assert job.started_at is not None and job.finished_at is not None


def test_oldest_job_goes_first(
    db_session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    group: Group,
    editor: User,
) -> None:
    first = queue(db_session, settings, group, editor, "1.pdf")
    second = queue(db_session, settings, group, editor, "2.pdf")

    with factory() as db:
        claimed = claim_next(db)

    assert claimed is not None and claimed.id == first.id
    assert reload(db_session, second).status == ImportJobStatus.QUEUED


def test_failing_job_is_marked_and_the_queue_goes_on(
    db_session: Session,
    factory: sessionmaker[Session],
    settings: Settings,
    group: Group,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = queue(db_session, settings, group, editor, "kaputt.pdf")
    good = queue(db_session, settings, group, editor, "gut.pdf")
    real = service.process_job

    def process(db: Session, settings: Settings, job: ImportJob) -> None:
        if job.filename == "kaputt.pdf":
            raise RuntimeError("boom")
        real(db, settings, job)

    monkeypatch.setattr(service, "process_job", process)

    run_one(factory, settings)
    run_one(factory, settings)

    assert reload(db_session, broken).status == ImportJobStatus.FAILED
    assert reload(db_session, broken).message == "Die Verarbeitung ist fehlgeschlagen."
    assert reload(db_session, good).status == ImportJobStatus.DONE


def test_job_of_a_dead_worker_is_queued_again_then_given_up(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    job = queue(db_session, settings, group, editor)
    job.status, job.attempts = ImportJobStatus.RUNNING, 1
    job.heartbeat_at = utc_now() - timedelta(minutes=10)
    db_session.commit()

    assert requeue_stale(db_session) == 1
    assert reload(db_session, job).status == ImportJobStatus.QUEUED

    job.status, job.attempts = ImportJobStatus.RUNNING, MAX_ATTEMPTS
    job.heartbeat_at = utc_now() - timedelta(minutes=10)
    db_session.commit()
    requeue_stale(db_session)
    assert reload(db_session, job).status == ImportJobStatus.FAILED


def test_running_job_with_a_fresh_heartbeat_is_left_alone(
    db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    job = queue(db_session, settings, group, editor)
    job.status, job.heartbeat_at = ImportJobStatus.RUNNING, utc_now()
    db_session.commit()

    assert requeue_stale(db_session) == 0


def test_two_workers_never_take_the_same_job(migrated_engine, settings: Settings, tmp_path) -> None:
    """Uses real commits on two connections, so it cleans up after itself."""
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with factory() as setup:
        group = make_group(setup, "wettlauf")
        user = make_user(setup, "Notenwart")
        queue(setup, settings, group, user)
        group_id, user_id = group.id, user.id
    try:
        holder = factory()
        # Worker A is in the middle of taking the job: it holds the row lock
        held = holder.scalar(
            select(ImportJob)
            .where(ImportJob.group_id == group_id)
            .with_for_update(skip_locked=True)
        )
        assert held is not None
        with factory() as other:
            assert claim_next(other) is None  # skipped, not waited for and not taken twice
        holder.rollback()
        with factory() as other:
            assert claim_next(other) is not None
        holder.close()
    finally:
        with factory() as cleanup:
            cleanup.delete(cleanup.get(Group, group_id))
            cleanup.execute(delete(User).where(User.id == user_id))
            forget_usage(cleanup)


# Sessions of this database that wait for a lock; other workers have databases of their own
BLOCKED = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


def test_confirming_twice_creates_one_score_set(
    migrated_engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second one waits at the lock while the first cuts the PDF, then the import is gone.

    Uses real commits on two connections, so it cleans up after itself.
    """
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with factory() as setup:
        group = make_group(setup, "doppelt")
        user = make_user(setup, "Notenwart")
        job = queue(setup, settings, group, user)
        job.status, job.page_count = ImportJobStatus.DONE, 1
        setup.commit()
        group_id, job_id, user_id = group.id, job.id, user.id
        stored = import_directory(settings.data_dir, group_id, job_id)
        instrument_id = setup.scalar(select(Instrument.id).where(Instrument.name == "Trompete"))
    assert list(stored.iterdir())
    data = ConfirmInput(title="Doppelt bestätigt", parts=[PartInput(instrument_id, "1", [1])])
    cutting, waiting = threading.Event(), threading.Event()
    real = confirm.cut_pages

    def slow(*args):  # noqa: ANN002, ANN202
        cutting.set()
        assert waiting.wait(timeout=10)
        return real(*args)

    monkeypatch.setattr(confirm, "cut_pages", slow)
    results: list[object] = []

    def run() -> None:
        with factory() as db:
            try:
                results.append(
                    confirm.confirm_import(db, settings, db.get_one(ImportJob, job_id), data)
                )
            except confirm.ConfirmError as error:
                results.append(error)

    try:
        first, second = threading.Thread(target=run), threading.Thread(target=run)
        first.start()
        assert cutting.wait(timeout=10)
        second.start()
        with factory() as watcher:
            for _attempt in range(200):
                if watcher.scalar(text(BLOCKED)):
                    break
                time.sleep(0.05)
        waiting.set()
        first.join()
        second.join()
        # The second answer may be there first, the first one still completes the lineup
        assert {type(result) for result in results} == {ScoreSet, confirm.ImportGoneError}
        assert len(results) == 2
        with factory() as check:
            sets = select(func.count(ScoreSet.id)).where(ScoreSet.group_id == group_id)
            assert check.scalar(sets) == 1
            assert check.get(ImportJob, job_id) is None
        assert not stored.exists() or not list(stored.iterdir())
    finally:
        waiting.set()
        with factory() as cleanup:
            cleanup.delete(cleanup.get(Group, group_id))
            cleanup.flush()
            cleanup.execute(delete(Piece).where(Piece.title == data.title))
            cleanup.execute(delete(User).where(User.id == user_id))
            forget_usage(cleanup)


def test_worker_thread_processes_the_queue(
    factory: sessionmaker[Session],
    db_session: Session,
    settings: Settings,
    group: Group,
    editor: User,
) -> None:
    job = queue(db_session, settings, group, editor)
    idle = threading.Event()
    worker = ImportWorker(
        factory, settings.model_copy(update={"import_poll_seconds": 0.05}), idle.set
    )

    worker.start()
    try:
        assert idle.wait(timeout=10), "the worker never reached an empty queue"
    finally:
        assert stop_workers([worker], timeout=10)

    assert reload(db_session, job).status == ImportJobStatus.DONE


def test_every_import_thread_is_named_by_the_module(settings: Settings) -> None:
    """The module names as many threads as ``IMPORT_WORKER_THREADS`` says, not started yet."""
    importer = next(m for m in MODULES if m.key == "import")

    workers = importer.workers(
        sessionmaker(), settings.model_copy(update={"import_worker_threads": 3})
    )

    assert [worker.name for worker in workers] == ["import-worker"] * 3
    assert not any(worker.healthy for worker in workers)


class SlowJobs:
    """Stands in for ``run_one``: every call is one job that runs until ``release`` is set."""

    def __init__(self) -> None:
        """Starts with no job taken and the release not given."""
        self.taken = threading.Condition()
        self.release = threading.Event()
        self.calls = 0
        self.finished = 0

    def __call__(self, factory: object, settings: Settings) -> bool:
        """Takes a job and works on it until released.

        :param factory: Unused session factory.
        :param settings: Unused settings.
        :return: True, a job was processed.
        """
        with self.taken:
            self.calls += 1
            self.taken.notify_all()
        self.release.wait(timeout=10)
        self.finished += 1
        return True

    def wait_for(self, calls: int) -> bool:
        """Waits until that many jobs are running.

        :param calls: Number of jobs taken so far.
        :return: True when they were taken within 10 seconds.
        """
        with self.taken:
            return self.taken.wait_for(lambda: self.calls >= calls, timeout=10)


def test_stopping_worker_finishes_the_running_job_and_takes_no_new_one(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    jobs = SlowJobs()
    monkeypatch.setattr(service, "run_one", jobs)
    worker = ImportWorker(sessionmaker(), settings)
    worker.start()
    assert jobs.wait_for(1)

    # The job is still running when the stop comes and ends shortly after
    threading.Timer(0.2, jobs.release.set).start()
    finished = stop_workers([worker], timeout=10)

    assert finished
    assert (jobs.calls, jobs.finished) == (1, 1)


def test_stopping_workers_share_one_deadline(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    jobs = SlowJobs()
    monkeypatch.setattr(service, "run_one", jobs)
    workers = [ImportWorker(sessionmaker(), settings) for _ in range(2)]
    for worker in workers:
        worker.start()
    assert jobs.wait_for(2)

    began = time.monotonic()
    try:
        finished = stop_workers(workers, timeout=0.5)
        elapsed = time.monotonic() - began
    finally:
        jobs.release.set()

    assert not finished
    # Waiting one after the other would take twice the timeout
    assert 0.5 <= elapsed < 0.9
    assert all(worker.wait(10) for worker in workers)
    assert jobs.calls == 2


def test_app_stops_all_workers_together(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ending the web process costs one deadline and no worker takes new work meanwhile (#1096)."""
    export, imports = SlowJobs(), SlowJobs()
    monkeypatch.setattr(folder_jobs, "run_one", export)
    monkeypatch.setattr(service, "run_one", imports)
    app = create_app(
        settings.model_copy(update={"import_worker": True, "import_stop_timeout_seconds": 1.0})
    )

    with TestClient(app):
        assert export.wait_for(1) and imports.wait_for(1)
        began = time.monotonic()
        # The import ends while the export still holds up the stop
        threading.Timer(0.3, imports.release.set).start()
    elapsed = time.monotonic() - began
    export.release.set()

    # Less than one deadline each; the number of calls shows that nobody took new work
    assert elapsed < 2.0
    assert (imports.calls, export.calls) == (1, 1)


def test_app_starts_no_module_worker_without_the_setting(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """``IMPORT_WORKER=false`` leaves all module workers to another process and says so."""
    before = {thread.name for thread in threading.enumerate()}

    with caplog.at_level(logging.WARNING, logger="tutti.main"), TestClient(create_app(settings)):
        started = {thread.name for thread in threading.enumerate()} - before

    assert not started & {"import-worker", "export-worker", "committee-reminders"}
    assert "reminders" in caplog.text and "tutti.worker" in caplog.text


def test_a_worker_that_was_replaced_does_not_write_its_result(
    factory: sessionmaker[Session],
    db_session: Session,
    settings: Settings,
    group: Group,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker that stood still for long leaves the job to its successor (#1096)."""
    job = queue(db_session, settings, group, editor)

    def slow(db: Session, conf: Settings, claimed: ImportJob) -> None:
        """Lets another worker claim the job while this one works on it."""
        claimed.attempts += 1
        claimed.message = "Seite 2 von 9 gelesen"
        db.commit()

    monkeypatch.setattr(service, "process_job", slow)

    assert run_one(factory, settings) is True

    current = reload(db_session, job)
    assert (current.status, current.message) == (ImportJobStatus.RUNNING, "Seite 2 von 9 gelesen")
    assert current.finished_at is None


def test_progress_of_a_replaced_worker_ends_its_work(
    factory: sessionmaker[Session],
    db_session: Session,
    settings: Settings,
    group: Group,
    editor: User,
) -> None:
    """The next progress report notices the successor, so no page is overwritten."""
    job = queue(db_session, settings, group, editor)
    with factory() as db:
        claimed = claim_next(db)
        assert claimed is not None
        db.execute(
            update(ImportJob).values(attempts=2).execution_options(synchronize_session=False)
        )
        db.commit()

        with pytest.raises(service.JobTakenOverError):
            service.report(db, claimed, 50, "Seite 1 von 2 gelesen")

    assert reload(db_session, job).progress == 0


@pytest.mark.parametrize("step", [service.assign_parts, service.suggest_for])
def test_a_replaced_worker_leaves_parts_and_suggestions_alone(
    factory: sessionmaker[Session],
    db_session: Session,
    settings: Settings,
    group: Group,
    editor: User,
    step: Callable[..., None],
) -> None:
    """The steps after the last progress report check the attempt as well."""
    job = queue(db_session, settings, group, editor)
    with factory() as db:
        claimed = claim_next(db)
        assert claimed is not None
        db.execute(
            update(ImportJob).values(attempts=2).execution_options(synchronize_session=False)
        )
        db.add(ImportPart(job_id=job.id, position=0, pages=[1], confidence=90, uncertain=False))
        db.commit()
        arguments = (db, settings, claimed) if step is service.assign_parts else (db, claimed)

        with pytest.raises(service.JobTakenOverError):
            step(*arguments)

    stored = db_session.scalars(select(ImportPart).where(ImportPart.job_id == job.id)).all()
    assert [part.confidence for part in stored] == [90]
    assert reload(db_session, job).suggested_title is None


# --- the API ---------------------------------------------------------------------------------


def test_api_upload_list_get_and_delete(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    base = "/api/v1/g/beispiel/imports"

    created = client.post(
        base, files=[("files", ("a.pdf", make_pdf(2), "application/pdf"))], headers=headers
    )
    job_id = created.json()[0]["id"]
    listed = client.get(base, headers=headers).json()["items"]
    single = client.get(f"{base}/{job_id}", headers=headers).json()
    refused = client.post(
        base, files=[("files", ("x.pdf", b"no", "application/pdf"))], headers=headers
    )
    deleted = client.delete(f"{base}/{job_id}", headers=headers)

    assert created.status_code == 201
    assert (single["status"], single["page_count"], single["progress"]) == ("queued", 2, 0)
    assert [j["id"] for j in listed] == [job_id]
    assert refused.status_code == 422
    assert deleted.status_code == 204 and client.get(base, headers=headers).json()["items"] == []


# --- target score set (#165) ---------------------------------------------------------------


def test_list_shows_the_target_and_the_upload_carries_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    target = make_score_set(db_session, group)
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/admin/imports?target={target.id}")
    response = client.post(
        "/g/beispiel/admin/imports",
        data={"target_score_set_id": str(target.id)},
        files=[("files", ("a.pdf", make_pdf(1), "application/pdf"))],
        follow_redirects=False,
    )

    assert 'id="import-target"' in page.text and "Böhmischer Traum" in page.text
    assert response.status_code == 303
    assert [j.target_score_set_id for j in jobs(db_session)] == [target.id]


def test_foreign_or_broken_target_is_ignored_on_the_web(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_score_set(db_session, other)
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/admin/imports?target={foreign.id}")
    broken = client.get("/g/beispiel/admin/imports?target=nonsense")
    client.post(
        "/g/beispiel/admin/imports",
        data={"target_score_set_id": str(foreign.id)},
        files=[("files", ("a.pdf", make_pdf(1), "application/pdf"))],
    )

    assert 'id="import-target"' not in page.text and broken.status_code == 200
    assert [j.target_score_set_id for j in jobs(db_session)] == [None]


def test_api_upload_with_target_and_foreign_target(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    target = make_score_set(db_session, group)
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_score_set(db_session, other)
    base = "/api/v1/g/beispiel/imports"
    files = [("files", ("a.pdf", make_pdf(1), "application/pdf"))]

    ok = client.post(
        base, files=files, data={"target_score_set_id": str(target.id)}, headers=headers
    )
    refused = client.post(
        base, files=files, data={"target_score_set_id": str(foreign.id)}, headers=headers
    )

    assert ok.status_code == 201 and ok.json()[0]["target_score_set_id"] == str(target.id)
    assert refused.status_code == 404
    assert len(jobs(db_session)) == 1
