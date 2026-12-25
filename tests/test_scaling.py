# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for running several instances: file store on S3, two apps on one store, worker, health.

S3 is simulated with moto in the process; no request leaves the machine. Two apps with their own
``DATA_DIR`` but the same bucket and database stand for two containers behind a load balancer.
"""

import io
import os
import threading
import time
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_score_files import make_pdf
from tutti import schema, worker
from tutti.background import BackgroundWorker
from tutti.config import Settings
from tutti.db import get_db
from tutti.filestore import (
    LocalFileStore,
    S3FileStore,
    file_store,
    forget_stores,
    parse_range,
    purge_local_files,
)
from tutti.main import create_app
from tutti.models import ImportJobStatus, Role, ScoreFile, ScoreSet
from tutti.modules.importer import service as import_service
from tutti.modules.importer.service import create_job, run_one
from tutti.modules.noten.folder import jobs as folder_jobs

BUCKET = "tutti-test"


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """Starts a simulated S3 with an empty bucket.

    :param monkeypatch: Sets dummy credentials, so boto3 never looks for real ones.
    :return: Iterator yielding a client of the simulated S3.
    """
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "eu-central-1",
    }.items():
        monkeypatch.setenv(name, value)
    forget_stores()
    with mock_aws():
        client = boto3.client("s3", region_name="eu-central-1")
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-central-1"}
        )
        yield client
    forget_stores()


def s3_settings(settings: Settings, data_dir: Path) -> Settings:
    """Copies the test settings for an instance that keeps its files in the simulated bucket.

    :param settings: Test settings.
    :param data_dir: Local directory of this instance (staging and caches).
    :return: Settings with ``STORAGE_BACKEND=s3``.
    """
    return settings.model_copy(
        update={
            "storage_backend": "s3",
            "s3_bucket": BUCKET,
            "s3_prefix": "tutti",
            "s3_region": "eu-central-1",
            "data_dir": data_dir,
        }
    )


@pytest.fixture
def instance_a(settings: Settings, tmp_path: Path, s3: object) -> Settings:
    """Settings of the first instance.

    :param settings: Test settings.
    :param tmp_path: Temporary directory of the test.
    :param s3: The simulated S3.
    :return: Settings with its own data directory.
    """
    return s3_settings(settings, tmp_path / "a")


@pytest.fixture
def instance_b(settings: Settings, tmp_path: Path, s3: object) -> Settings:
    """Settings of the second instance.

    :param settings: Test settings.
    :param tmp_path: Temporary directory of the test.
    :param s3: The simulated S3.
    :return: Settings with its own data directory.
    """
    return s3_settings(settings, tmp_path / "b")


def app_for(settings: Settings, db_session: Session) -> FastAPI:
    """Builds an app on the shared test database.

    :param settings: Settings of the instance.
    :param db_session: Session of the test, shared like the database of two containers.
    :return: The app.
    """
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    return application


def test_range_header_is_read_like_starlette() -> None:
    assert parse_range(None, 100) is None
    assert parse_range("bytes=10-19", 100) == (10, 19)
    assert parse_range("bytes=90-", 100) == (90, 99)
    assert parse_range("bytes=-5", 100) == (95, 99)
    assert parse_range("bytes=0-500", 100) == (0, 99)
    assert parse_range("bytes=0-1,5-6", 100) is None
    assert parse_range("bytes=100-", 100) is False


def test_s3_store_keeps_reads_and_removes_files(instance_a: Settings, s3: object) -> None:
    store = file_store(instance_a)
    assert isinstance(store, S3FileStore)
    staged = instance_a.data_dir / "x.pdf"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"%PDF-1 eins")

    store.save("g/s/eins.pdf", staged)
    store.write_bytes("g/s/zwei.pdf", b"%PDF-1 zwei")

    assert not staged.exists()
    assert store.size("g/s/eins.pdf") == len(b"%PDF-1 eins")
    assert store.size("g/s/fehlt.pdf") is None
    with store.local_path("g/s/zwei.pdf") as path:
        assert path.read_bytes() == b"%PDF-1 zwei"
    # The prefix keeps the app's objects apart from other data in the bucket
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET)["Contents"]}
    assert keys == {"tutti/g/s/eins.pdf", "tutti/g/s/zwei.pdf"}

    store.delete("g/s/eins.pdf")
    store.write_bytes("g/t/drei.pdf", b"3")
    store.delete_prefix("g/s")
    assert store.size("g/s/zwei.pdf") is None and store.size("g/t/drei.pdf") == 1
    with pytest.raises(FileNotFoundError), store.local_path("g/s/zwei.pdf"):
        pass


def test_read_cache_notices_a_replaced_object(instance_a: Settings) -> None:
    store = file_store(instance_a)
    store.write_bytes("users/u/avatar.png", b"alt")
    with store.local_path("users/u/avatar.png") as path:
        assert path.read_bytes() == b"alt"

    store.write_bytes("users/u/avatar.png", b"neu")

    with store.local_path("users/u/avatar.png") as path:
        assert path.read_bytes() == b"neu"


def test_keys_cannot_leave_the_store(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path)
    for key in ("../x", "/etc/passwd", "a//b", "a/./b", ""):
        with pytest.raises(ValueError):
            store.size(key)


def test_local_files_of_an_instance_are_purged(instance_a: Settings) -> None:
    store = file_store(instance_a)
    store.write_bytes("g/a.pdf", b"x")
    with store.local_path("g/a.pdf") as cached:
        pass
    leftover = instance_a.data_dir / ".staging" / "crash.partial"
    leftover.parent.mkdir(parents=True, exist_ok=True)
    leftover.write_bytes(b"x")

    assert purge_local_files(instance_a, max_age_seconds=3600) == 0
    assert purge_local_files(instance_a, max_age_seconds=-1) == 2
    assert not cached.exists() and not leftover.exists()
    assert store.size("g/a.pdf") == 1  # the store itself is untouched


def test_purge_removes_old_group_caches_and_keeps_fresh_ones(settings: Settings) -> None:
    """Files below ``<group>/cache/*/`` expire after three days, fresh ones stay."""
    directory = settings.data_dir / "6f1c2d3e-0000-4000-8000-000000000001" / "cache" / "parts"
    directory.mkdir(parents=True)
    old = directory / "old.pdf"
    fresh = directory / "fresh.pdf"
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    four_days_ago = time.time() - 4 * 24 * 3600
    os.utime(old, (four_days_ago, four_days_ago))

    removed = purge_local_files(settings)

    assert removed == 1
    assert not old.exists()
    assert fresh.exists()


def test_purge_removes_cache_folders_left_empty(settings: Settings) -> None:
    """A deleted group's cache leaves no empty folders, a folder with a fresh file stays (#360)."""
    gone = settings.data_dir / "6f1c2d3e-0000-4000-8000-000000000002"
    old = gone / "cache" / "parts" / "old.pdf"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x")
    four_days_ago = time.time() - 4 * 24 * 3600
    os.utime(old, (four_days_ago, four_days_ago))
    kept = settings.data_dir / "6f1c2d3e-0000-4000-8000-000000000003" / "cache" / "parts"
    kept.mkdir(parents=True)
    (kept / "fresh.pdf").write_bytes(b"x")

    assert purge_local_files(settings) == 1
    assert not (gone / "cache").exists()
    assert (kept / "fresh.pdf").exists()


def test_purge_removes_old_work_directories_of_exports(settings: Settings) -> None:
    """A hidden work directory left by a crashed forScore export goes, a fresh one stays (#408).

    Visible directories are no work directories and stay untouched.
    """
    cache = settings.data_dir / "6f1c2d3e-0000-4000-8000-000000000004" / "cache" / "forscore"
    old, fresh, visible = cache / ".a.part.x", cache / ".b.part.y", cache / "keep"
    for directory in (old, fresh, visible):
        directory.mkdir(parents=True)
        (directory / "0.pdf").write_bytes(b"x")
    four_days_ago = time.time() - 4 * 24 * 3600
    for directory in (old, visible):
        os.utime(directory, (four_days_ago, four_days_ago))

    assert purge_local_files(settings) == 1
    assert not old.exists()
    assert fresh.exists()
    assert visible.exists()


def test_upload_on_one_instance_downloads_on_the_other(
    instance_a: Settings, instance_b: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session, "Edda")
    add_member(db_session, group, editor, Role.EDITOR)
    score_set = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    content = make_pdf(3, marker="zwei-instanzen")

    with (
        TestClient(app_for(instance_a, db_session)) as client_a,
        TestClient(app_for(instance_b, db_session)) as client_b,
    ):
        log_in(client_a, editor, instance_a)
        log_in(client_b, editor, instance_b)
        uploaded = client_a.post(
            f"/g/beispiel/scores/{score_set.id}/files",
            data={"instrument_id": ""},
            files={"file": ("teil.pdf", content, "application/pdf")},
            follow_redirects=False,
        )
        assert uploaded.status_code == 303
        stored = db_session.query(ScoreFile).filter_by(score_set_id=score_set.id).one()
        path = f"/g/beispiel/scores/{score_set.id}/files/{stored.id}"

        whole = client_b.get(path)
        part = client_b.get(path, headers={"Range": "bytes=10-19"})
        beyond = client_b.get(path, headers={"Range": f"bytes={len(whole.content)}-"})

    # The metadata (#345) is appended as an update, the stored bytes stay in front
    assert whole.status_code == 200 and whole.content.startswith(content)
    assert whole.headers["content-disposition"].startswith("attachment;")
    assert part.status_code == 206 and part.content == content[10:20]
    assert part.headers["content-range"] == f"bytes 10-19/{len(whole.content)}"
    assert beyond.status_code == 416
    # Nothing of the upload stayed on the disk of instance A
    assert not any(p.is_file() for p in (instance_a.data_dir / str(group.id)).rglob("*"))


def test_worker_of_another_instance_processes_the_upload(
    instance_a: Settings,
    instance_b: Settings,
    db_session: Session,
    db_connection: Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(import_service, "run_tesseract", lambda png: "Trompete in B")
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session, "Edda")
    job = create_job(
        db_session, instance_a, group.id, editor.id, "a.pdf", io.BytesIO(make_pdf(2, marker="a"))
    )
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )

    assert run_one(factory, instance_b) is True

    db_session.refresh(job)
    assert job.status == ImportJobStatus.DONE, job.message


def test_score_set_removal_clears_the_bucket(
    instance_a: Settings, db_session: Session, s3: object
) -> None:
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session, "Edda")
    add_member(db_session, group, editor, Role.EDITOR)
    score_set = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    with TestClient(app_for(instance_a, db_session)) as client:
        log_in(client, editor, instance_a)
        client.post(
            f"/g/beispiel/scores/{score_set.id}/files",
            data={"instrument_id": ""},
            files={"file": ("teil.pdf", make_pdf(1), "application/pdf")},
        )
        assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 1

        client.post(f"/g/beispiel/scores/{score_set.id}/delete")

    assert db_session.get(ScoreSet, score_set.id) is None
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 0


def test_health_checks(client: TestClient) -> None:
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ok"}


def test_not_ready_while_the_schema_is_behind(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(schema, "expected_heads", lambda: frozenset({"9999_future"}))

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "reason": "schema"}
    assert client.get("/health/live").status_code == 200


def test_still_ready_when_the_schema_is_ahead(
    app: FastAPI, client: TestClient, db_session: Session
) -> None:
    # Old image during a rollout: the database holds a revision this code has never seen
    app.state.session_factory = lambda: nullcontext(db_session)
    db_session.execute(text("UPDATE alembic_version SET version_num = '9999_future'"))
    db_session.flush()

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_not_ready_when_a_known_revision_is_behind(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A newer branch elsewhere does not hide that this code's own line is behind
    current = set(db_session.scalars(text("SELECT version_num FROM alembic_version")))
    monkeypatch.setattr(schema, "expected_heads", lambda: frozenset({"9999_future"}))
    monkeypatch.setattr(schema, "known_revisions", lambda: frozenset(current | {"9999_future"}))
    db_session.execute(text("INSERT INTO alembic_version VALUES ('8888_elsewhere')"))
    db_session.flush()

    assert schema.schema_problem(db_session) == "schema"


def test_ready_with_an_own_head_next_to_a_newer_branch(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two heads in this code: one is current, the other has moved on to a revision it lacks
    current = set(db_session.scalars(text("SELECT version_num FROM alembic_version")))
    monkeypatch.setattr(schema, "expected_heads", lambda: frozenset(current | {"7777_branch"}))
    monkeypatch.setattr(schema, "known_revisions", lambda: frozenset(current | {"7777_branch"}))
    db_session.execute(text("INSERT INTO alembic_version VALUES ('9999_future')"))
    db_session.flush()

    assert schema.schema_problem(db_session) is None


def test_not_ready_without_any_revision(db_session: Session) -> None:
    db_session.execute(text("DELETE FROM alembic_version"))
    db_session.flush()

    assert schema.schema_problem(db_session) == "schema"


def test_shipped_migrations_are_found(db_session: Session) -> None:
    heads = schema.expected_heads()
    current = set(db_session.scalars(text("SELECT version_num FROM alembic_version")))

    assert heads and current == set(heads)


def test_worker_process_runs_until_stopped(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(worker, "HEARTBEAT_FILE", tmp_path / "alive")
    monkeypatch.setattr(import_service, "run_one", lambda factory, settings: False)
    monkeypatch.setattr(folder_jobs, "run_one", lambda factory, settings: False)
    settings = settings.model_copy(
        update={
            "import_worker_threads": 2,
            "import_poll_seconds": 0.01,
            "import_stop_timeout_seconds": 3,
        }
    )
    stopped: list[tuple[int, float]] = []
    real_stop = worker.stop_workers
    monkeypatch.setattr(
        worker,
        "stop_workers",
        lambda workers, timeout: (
            stopped.append((len(workers), timeout)) or real_stop(workers, timeout)
        ),
    )
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(settings, stop))

    thread.start()
    deadline = time.monotonic() + 10
    while not worker.heartbeat_is_fresh() and time.monotonic() < deadline:
        time.sleep(0.01)
    alive = worker.main(["--check"])
    stop.set()
    thread.join(timeout=15)

    assert alive == 0 and not thread.is_alive()
    # Two import threads, the export thread (#408), the reminder thread (#842), the thread for mails
    # about expense claims (#699) and the register sync thread (#713) share one deadline
    assert stopped == [(6, 3)]
    assert not worker.heartbeat_is_fresh(now=time.time() + worker.HEARTBEAT_MAX_AGE_SECONDS + 1)


def test_stuck_thread_ends_the_sign_of_life_of_the_process(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One thread that stands still is enough for the health check to fail (#1096)."""

    class Stuck(BackgroundWorker):
        """Never comes back from its round until the test ends."""

        name = "stuck"
        max_silence_seconds = 0.0

        def run_round(self) -> bool:
            """Stands still."""
            release.wait(10)
            return False

        def pause_seconds(self) -> float:
            """Waits long after the round."""
            return 60.0

    class Fine(Stuck):
        """Stands still as well, but nobody expects a sign of life from it for long."""

        max_silence_seconds = 60.0

    release = threading.Event()
    monkeypatch.setattr(worker, "HEARTBEAT_FILE", tmp_path / "alive")
    monkeypatch.setattr(worker, "stop_workers", lambda workers, timeout: release.set())
    stop = threading.Event()
    stop.set()

    for threads, alive in ([Fine(), Stuck()], False), ([Fine()], True):
        monkeypatch.setattr("tutti.modules.module_workers", lambda *_, t=threads: t)
        release.clear()
        worker.run(settings, stop)
        assert worker.heartbeat_is_fresh() is alive
