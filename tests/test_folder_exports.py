# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F811 - the folder fixtures are imported and then named as test arguments
"""Tests for large downloads of Meine Mappe that a worker builds in the background (#408).

A download above ``SYNC_MAX_BYTES`` that is not cached becomes a ``FolderExport`` job; the member
waits on a progress page (web) or polls a status route (API) until ``run_one`` has built the file.
The tests force the background path by lowering the limits, drive the worker with a session
factory inside the test transaction and check the isolation of jobs between members, setlists and
groups. S3 is simulated with moto, as in ``tests/test_scaling.py``. PDFs are synthetic, clubs
and people are invented (Beispielstadt, Musterhausen).
"""

import io
import threading
import time
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws
from pypdf import PdfReader
from sqlalchemy import Connection, func, select, update
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_setlist, make_user
from tests.helpers import log_in
from tests.test_import_jobs import SlowJobs
from tests.test_links import own_app
from tests.test_my_folder import (  # noqa: F401 - pytest fixtures shared with the folder tests
    group,
    setlist,
    trumpeter,
)
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.filestore import file_store, forget_stores, staging_path
from tutti.forscore import read_setlist_export
from tutti.models import (
    FolderExport,
    FolderExportFormat,
    FolderExportStatus,
    Group,
    MemberInstrument,
    Role,
    ScoreFile,
    ScoreSet,
    Setlist,
    UsageDaily,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.importer.service import stop_workers
from tutti.modules.noten.folder import jobs
from tutti.modules.noten.folder.forscore import _build_lock, part_choices
from tutti.storage import score_file_key

BASE = "/g/beispiel/folder"
API = "/api/v1/g/beispiel/folder"
BUCKET = "tutti-test"


@pytest.fixture
def factory(db_connection: Connection) -> sessionmaker[Session]:
    """Session factory for the worker that stays inside the rolled-back test transaction.

    :param db_connection: Connection with the outer test transaction.
    :return: Factory whose sessions only release savepoints on commit.
    """
    return sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sends every download to the worker by making the synchronous limit zero.

    :param monkeypatch: Replaces the limit for the test.
    """
    monkeypatch.setattr(jobs, "SYNC_MAX_BYTES", 0)


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Installs a fake IdP for the API.

    :param app: App under test.
    :param settings: Settings of the test.
    :return: The IdP that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def headers_for(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the bearer header of a user.

    :param idp: Fake IdP.
    :param user: The user.
    :return: Header with the token.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email))


def all_jobs(db: Session) -> list[FolderExport]:
    """Lists every job in the database, oldest first.

    :param db: Database session.
    :return: The jobs.
    """
    db.expire_all()
    return list(db.scalars(select(FolderExport).order_by(FolderExport.created_at)))


def downloads(db: Session, group: Group) -> int:
    """Sums the counted downloads of a group.

    :param db: Database session.
    :param group: The group.
    :return: Counter ``downloads`` over all days.
    """
    db.expire_all()
    return db.scalar(
        select(func.coalesce(func.sum(UsageDaily.value), 0)).where(
            UsageDaily.group_id == group.id, UsageDaily.metric == "downloads"
        )
    )


def make_job(
    db: Session,
    group: Group,
    user: User,
    setlist: Setlist,
    **values: object,
) -> FolderExport:
    """Inserts a queued job directly, without a request.

    :param db: Database session, committed at the end.
    :param group: Group of the job.
    :param user: Member who owns the job.
    :param setlist: Setlist of the job.
    :param values: Column values that replace the defaults.
    :return: The job.
    """
    fields: dict[str, object] = {
        "group_id": group.id,
        "user_id": user.id,
        "setlist_id": setlist.id,
        "format": FolderExportFormat.PDF,
        "cache_key": "0" * 64,
        "total_files": 1,
    }
    fields.update(values)
    job = FolderExport(**fields)
    db.add(job)
    db.commit()
    return job


def request_download(client: TestClient, setlist: Setlist, query: str = "") -> str:
    """Asks for a download that goes to the worker and returns the path of the progress page.

    :param client: Logged-in client.
    :param setlist: Setlist of the folder.
    :param query: Query string of the download, for example ``?format=zip``.
    :return: Path of the progress page from the redirect.
    """
    response = client.get(f"{BASE}/{setlist.id}/download{query}", follow_redirects=False)
    assert response.status_code == 303
    return response.headers["location"]


def disposition_name(response) -> str:  # noqa: ANN001 - httpx response
    """Reads the file name out of ``Content-Disposition``.

    :param response: Response of a download.
    :return: The decoded name.
    """
    header = response.headers["content-disposition"]
    return unquote(header.split("''", 1)[1]) if "''" in header else header


# --- web: progress page and download ---------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_large_download_redirects_to_the_progress_page_and_queues_a_job(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """Above the limit the download answers 303 to the job page and a queued job holds the count."""
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{setlist.id}/download", follow_redirects=False)

    (job,) = all_jobs(db_session)
    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/{setlist.id}/exports/{job.id}"
    assert job.status == FolderExportStatus.QUEUED
    assert job.format == FolderExportFormat.PDF
    assert job.user_id == trumpeter.id and job.total_files >= 1


@pytest.mark.usefixtures("background")
def test_small_download_stays_synchronous(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    trumpeter: User,
    setlist: Setlist,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Below the limit the file comes in the request and no job is created."""
    monkeypatch.setattr(jobs, "SYNC_MAX_BYTES", 10**9)
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{setlist.id}/download")

    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    assert all_jobs(db_session) == []


@pytest.mark.usefixtures("background")
def test_progress_page_is_full_and_htmx_gets_only_the_polling_partial(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    """The page renders in full, the htmx request gets the status block that polls while queued."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist)

    full = client.get(page_url)
    partial = client.get(page_url, headers={"HX-Request": "true"})

    assert full.status_code == 200 and "<html" in full.text and 'id="folder-export"' in full.text
    assert partial.status_code == 200 and "<html" not in partial.text
    assert 'id="folder-export"' in partial.text and "hx-get" in partial.text
    # The spoken status goes out-of-band into the live region that the full page keeps in place
    assert 'id="folder-export-live"' in partial.text and "hx-swap-oob" in partial.text
    assert 'id="folder-export-live"' in full.text and "hx-swap-oob" not in full.text


@pytest.mark.usefixtures("background")
def test_file_is_404_until_the_job_is_done(
    client: TestClient, settings: Settings, trumpeter: User, setlist: Setlist
) -> None:
    """The file route does not hand out anything for a queued job."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist)

    assert client.get(f"{page_url}/file").status_code == 404


@pytest.mark.usefixtures("background")
def test_finished_pdf_job_offers_the_link_and_serves_a_valid_pdf_that_is_counted(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """After the worker ran, the page links the file, which is the merged PDF and counts once."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist)
    assert downloads(db_session, group) == 0  # queueing is not a download

    assert jobs.run_one(factory, settings) is True
    page = client.get(page_url)
    partial = client.get(page_url, headers={"HX-Request": "true"})
    response = client.get(f"{page_url}/file")

    assert f"{page_url}/file" in page.text and "hx-get" not in partial.text
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    assert "Mappe_Fr%C3%BChjahrskonzert.pdf" in response.headers["content-disposition"]
    reader = PdfReader(io.BytesIO(response.content))
    assert len(reader.pages) == 2  # trumpet 2 of the march, as in the synchronous download
    assert downloads(db_session, group) == 1
    (job,) = all_jobs(db_session)
    assert job.status == FolderExportStatus.DONE and job.done_files == job.total_files


@pytest.mark.usefixtures("background")
def test_finished_zip_job_serves_a_zip(
    client: TestClient,
    settings: Settings,
    factory: sessionmaker[Session],
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A ZIP job ends in the same ZIP the synchronous download would send."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist, "?format=zip")

    jobs.run_one(factory, settings)
    response = client.get(f"{page_url}/file")

    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(response.content)).namelist() == [
        "01_A-1_Marsch_Trompete in B 2.pdf"
    ]
    assert disposition_name(response).endswith(".zip")


@pytest.mark.usefixtures("background")
def test_finished_forscore_job_serves_a_readable_4ss(
    client: TestClient,
    settings: Settings,
    factory: sessionmaker[Session],
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A forScore job with PDFs is built by the worker and reads back with the member's part."""
    log_in(client, trumpeter, settings)
    response = client.get(f"{BASE}/{setlist.id}/forscore.4ss?pdfs=true", follow_redirects=False)
    assert response.status_code == 303
    page_url = response.headers["location"]

    jobs.run_one(factory, settings)
    file = client.get(f"{page_url}/file")

    assert file.status_code == 200
    assert disposition_name(file).endswith(".4ss")
    read = read_setlist_export(file.content, setlist.name)
    assert [f.metadata.title for f in read.files] == ["Marsch – Trompete in B 2"]


@pytest.mark.usefixtures("background")
def test_forscore_without_pdfs_never_goes_to_the_worker(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """``pdfs=false`` builds in the request, even above the limit, and queues nothing."""
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{setlist.id}/forscore.4ss?pdfs=false", follow_redirects=False)

    assert response.status_code == 200
    assert len(read_setlist_export(response.content, setlist.name).files) == 0
    assert all_jobs(db_session) == []
    assert downloads(db_session, group) == 0  # a download without PDFs is not counted


# --- reuse and limits --------------------------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_second_request_for_the_same_content_reuses_the_job(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """The same member asking twice for the same content lands on the same job row."""
    log_in(client, trumpeter, settings)

    first = request_download(client, setlist)
    second = request_download(client, setlist)

    assert first == second
    assert len(all_jobs(db_session)) == 1


@pytest.mark.usefixtures("background")
def test_other_format_gets_its_own_job(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """PDF and ZIP are different content and so different jobs."""
    log_in(client, trumpeter, settings)

    assert request_download(client, setlist) != request_download(client, setlist, "?format=zip")

    assert len(all_jobs(db_session)) == 2


@pytest.mark.usefixtures("background")
def test_download_above_the_background_limit_is_409_without_a_job(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    trumpeter: User,
    setlist: Setlist,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parts too large even for the worker are refused with 409 and the German reason."""
    monkeypatch.setattr(jobs, "BACKGROUND_MAX_BYTES", 1)
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{setlist.id}/download", follow_redirects=False)

    assert response.status_code == 409
    assert jobs.TOO_LARGE in response.text
    assert all_jobs(db_session) == []


# --- isolation ---------------------------------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_job_of_another_member_of_the_group_is_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A colleague in the same group neither sees the page nor gets the finished file."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist)
    jobs.run_one(factory, settings)
    colleague = make_user(db_session, "Kollegin")
    add_member(db_session, group, colleague, Role.MEMBER)
    client.cookies.clear()
    log_in(client, colleague, settings)

    assert client.get(page_url).status_code == 404
    assert client.get(page_url, headers={"HX-Request": "true"}).status_code == 404
    assert client.get(f"{page_url}/file").status_code == 404


def test_job_under_another_setlist_is_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """The setlist in the path must be the one of the job."""
    other = make_setlist(db_session, group, "Herbstkonzert")
    job = make_job(db_session, group, trumpeter, setlist, status=FolderExportStatus.DONE)
    log_in(client, trumpeter, settings)

    assert client.get(f"{BASE}/{other.id}/exports/{job.id}").status_code == 404
    assert client.get(f"{BASE}/{other.id}/exports/{job.id}/file").status_code == 404


def test_job_of_another_group_is_404(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """A job of Musterhausen is unknown in the group Beispielstadt, even for its own owner."""
    other_group = make_group(db_session, "musterhausen")
    other_setlist = make_setlist(db_session, other_group, "Sommerfest")
    job = make_job(db_session, other_group, trumpeter, other_setlist)
    log_in(client, trumpeter, settings)

    assert client.get(f"{BASE}/{setlist.id}/exports/{job.id}").status_code == 404
    assert client.get(f"{BASE}/{other_setlist.id}/exports/{job.id}").status_code == 404


def test_job_with_a_chosen_part_is_403_without_the_right_to_choose(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A member without ``noten.schreiben`` cannot use a job that names a part."""
    key = part_choices(setlist)[0].key
    job = make_job(db_session, group, trumpeter, setlist, part=key, status=FolderExportStatus.DONE)
    log_in(client, trumpeter, settings)

    assert client.get(f"{BASE}/{setlist.id}/exports/{job.id}").status_code == 403
    assert client.get(f"{BASE}/{setlist.id}/exports/{job.id}/file").status_code == 403


@pytest.mark.usefixtures("background")
def test_notenwart_with_a_chosen_part_gets_a_job_and_the_file(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    setlist: Setlist,
) -> None:
    """A Notenwart may choose a part; the job keeps it and the worker builds that part."""
    keeper = make_user(db_session, "Notenwart")
    add_member(db_session, group, keeper, Role.EDITOR, extra_roles=())
    horn = next(c.key for c in part_choices(setlist) if c.label == "Horn in F")
    log_in(client, keeper, settings)

    page_url = request_download(client, setlist, f"?part={horn}")
    jobs.run_one(factory, settings)
    response = client.get(f"{page_url}/file")

    (job,) = all_jobs(db_session)
    assert job.part == horn
    assert response.status_code == 200
    assert len(PdfReader(io.BytesIO(response.content)).pages) == 4 + 1  # march horn + polka horn


# --- worker ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_missing_part_file_fails_the_job_with_a_german_message(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A part file gone from the store marks the job failed; the worker does not raise."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist)
    for stored in db_session.scalars(select(ScoreFile)):
        directory = settings.data_dir / str(stored.score_set.group_id) / str(stored.score_set_id)
        (directory / stored.stored_name).unlink(missing_ok=True)

    assert jobs.run_one(factory, settings) is True

    (job,) = all_jobs(db_session)
    assert job.status == FolderExportStatus.FAILED
    assert job.message == jobs.FILE_MISSING
    assert job.finished_at is not None
    page = client.get(page_url)
    assert jobs.FILE_MISSING in page.text
    assert client.get(f"{page_url}/file").status_code == 404


def test_run_one_on_an_empty_queue_does_nothing(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    """Without queued jobs ``run_one`` reports that nothing was done."""
    assert jobs.run_one(factory, settings) is False


def test_stale_running_job_is_queued_again(
    db_session: Session, group: Group, trumpeter: User, setlist: Setlist
) -> None:
    """A running job whose heartbeat is older than ``STALE_AFTER`` goes back to the queue."""
    job = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.RUNNING, attempts=1, done_files=5,
        heartbeat_at=utc_now() - jobs.STALE_AFTER - timedelta(minutes=1),
    )  # fmt: skip

    assert jobs.requeue_stale(db_session) == 1

    db_session.refresh(job)
    assert job.status == FolderExportStatus.QUEUED and job.done_files == 0


def test_fresh_running_job_is_left_alone(
    db_session: Session, group: Group, trumpeter: User, setlist: Setlist
) -> None:
    """A job with a recent heartbeat is not touched."""
    job = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.RUNNING, attempts=1, heartbeat_at=utc_now(),
    )  # fmt: skip

    assert jobs.requeue_stale(db_session) == 0

    db_session.refresh(job)
    assert job.status == FolderExportStatus.RUNNING


def test_stale_job_fails_after_the_last_attempt(
    db_session: Session, group: Group, trumpeter: User, setlist: Setlist
) -> None:
    """After ``MAX_ATTEMPTS`` tries a silent job fails with the German message."""
    job = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.RUNNING, attempts=jobs.MAX_ATTEMPTS,
        heartbeat_at=utc_now() - jobs.STALE_AFTER - timedelta(minutes=1),
    )  # fmt: skip

    assert jobs.requeue_stale(db_session) == 1

    db_session.refresh(job)
    assert job.status == FolderExportStatus.FAILED
    assert job.message == jobs.ABANDONED and job.finished_at is not None


def test_purge_deletes_old_finished_and_failed_jobs_and_keeps_fresh_ones(
    db_session: Session, settings: Settings, group: Group, trumpeter: User, setlist: Setlist
) -> None:
    """Jobs past ``KEEP_JOBS`` go, fresh and unfinished ones stay."""
    now = utc_now()
    old = now - jobs.KEEP_JOBS - timedelta(days=1)
    old_done = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.DONE, created_at=old, finished_at=old,
    )  # fmt: skip
    old_failed = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.FAILED, created_at=old, finished_at=old,
    )  # fmt: skip
    fresh_done = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.DONE, finished_at=now,
    )  # fmt: skip
    old_queued = make_job(db_session, group, trumpeter, setlist, created_at=old)
    ids = (old_done.id, old_failed.id, fresh_done.id, old_queued.id)

    deleted = jobs.purge_old_exports(db_session, settings, now=now)

    left = {job.id for job in all_jobs(db_session)}
    assert deleted == 2
    assert left == {ids[2], ids[3]}


# --- expired file ------------------------------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_expired_file_shows_the_again_button_and_file_is_404(
    client: TestClient,
    settings: Settings,
    factory: sessionmaker[Session],
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A done job whose cache file is gone asks to request the download again."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, setlist)
    jobs.run_one(factory, settings)
    for cached in (settings.data_dir).rglob("cache/folders/*.pdf"):
        cached.unlink()

    page = client.get(page_url)

    assert "Erneut anfordern" in page.text
    assert f"{BASE}/{setlist.id}/download?format=pdf" in page.text
    assert f"{page_url}/file" not in page.text
    assert client.get(f"{page_url}/file").status_code == 404


@pytest.mark.usefixtures("background")
def test_new_request_after_expiry_queues_a_new_job(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A finished job whose file expired is not reused; the member gets a fresh one."""
    log_in(client, trumpeter, settings)
    first = request_download(client, setlist)
    jobs.run_one(factory, settings)
    for cached in settings.data_dir.rglob("cache/folders/*.pdf"):
        cached.unlink()

    second = request_download(client, setlist)

    assert first != second
    assert len(all_jobs(db_session)) == 2


# --- API ---------------------------------------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_api_background_answers_202_with_the_job_and_location(
    client: TestClient, idp: FakeIdp, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """With ``background=true`` the API answers 202 with the job description and its address."""
    response = client.get(
        f"{API}/{setlist.id}/download?background=true", headers=headers_for(idp, trumpeter)
    )

    (job,) = all_jobs(db_session)
    body = response.json()
    assert response.status_code == 202
    assert response.headers["location"] == f"{API}/{setlist.id}/exports/{job.id}"
    assert body["id"] == str(job.id) and body["status"] == "queued"
    assert body["format"] == "pdf" and body["part"] is None
    assert body["done_files"] == 0 and body["total_files"] == job.total_files
    assert body["status_path"] == response.headers["location"]
    assert body["file_path"] is None


@pytest.mark.usefixtures("background")
def test_api_status_and_file_follow_the_worker(
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    factory: sessionmaker[Session],
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """``file_path`` is empty while the job waits and set after ``run_one``; the file is a PDF."""
    headers = headers_for(idp, trumpeter)
    location = client.get(f"{API}/{setlist.id}/download?background=true", headers=headers).headers[
        "location"
    ]
    before = client.get(location, headers=headers)
    early = client.get(f"{location}/file", headers=headers)

    jobs.run_one(factory, settings)
    after = client.get(location, headers=headers)
    file = client.get(f"{location}/file", headers=headers)

    assert before.status_code == 200 and before.json()["file_path"] is None
    assert early.status_code == 404
    assert after.json()["status"] == "done" and after.json()["file_path"] == f"{location}/file"
    assert file.status_code == 200 and file.headers["content-type"] == "application/pdf"
    assert len(PdfReader(io.BytesIO(file.content)).pages) == 2


@pytest.mark.usefixtures("background")
def test_api_forscore_background_answers_202(
    client: TestClient, idp: FakeIdp, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """The forScore route takes the same opt-in and reports the format ``forscore``."""
    response = client.get(
        f"{API}/{setlist.id}/forscore?background=true", headers=headers_for(idp, trumpeter)
    )

    assert response.status_code == 202
    assert response.json()["format"] == "forscore"
    assert len(all_jobs(db_session)) == 1


@pytest.mark.usefixtures("background")
def test_api_without_background_sends_the_file_even_above_the_limit(
    client: TestClient, idp: FakeIdp, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """Without the opt-in the behaviour is unchanged: 200 with the file, no job."""
    response = client.get(f"{API}/{setlist.id}/download", headers=headers_for(idp, trumpeter))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert len(PdfReader(io.BytesIO(response.content)).pages) == 2
    assert all_jobs(db_session) == []


@pytest.mark.usefixtures("background")
def test_api_job_of_another_user_is_404(
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """Another member of the group gets 404 for status and file of someone else's job."""
    location = client.get(
        f"{API}/{setlist.id}/download?background=true", headers=headers_for(idp, trumpeter)
    ).headers["location"]
    jobs.run_one(factory, settings)
    other = make_user(db_session, "Kollege")
    add_member(db_session, group, other, Role.MEMBER)
    headers = headers_for(idp, other)

    assert client.get(location, headers=headers).status_code == 404
    assert client.get(f"{location}/file", headers=headers).status_code == 404


# --- S3 ----------------------------------------------------------------------------------------


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Starts a simulated S3 with an empty bucket.

    :param monkeypatch: Sets dummy credentials, so boto3 never looks for real ones.
    :return: Iterator for the lifetime of the simulation.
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
        yield
    forget_stores()


def test_s3_worker_uploads_and_the_response_comes_from_the_bucket(
    s3: None,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
    tmp_path: Path,
) -> None:
    """With S3 the worker puts the file under ``store_key`` and any instance can send it."""
    s3_settings = settings.model_copy(
        update={
            "storage_backend": "s3",
            "s3_bucket": BUCKET,
            "s3_prefix": "tutti",
            "s3_region": "eu-central-1",
            "data_dir": tmp_path / "instance",
        }
    )
    store = file_store(s3_settings)
    # The parts live in the bucket with S3, move the synthetic ones there
    for stored in db_session.scalars(select(ScoreFile)):
        score_set = db_session.get_one(ScoreSet, stored.score_set_id)
        directory = settings.data_dir / str(score_set.group_id) / str(score_set.id)
        source = directory / stored.stored_name
        copy = staging_path(s3_settings, ".pdf")
        copy.write_bytes(source.read_bytes())
        store.save(score_file_key(score_set.group_id, score_set.id, stored.stored_name), copy)
    job = make_job(
        db_session, group, trumpeter, setlist, format=FolderExportFormat.PDF, total_files=1
    )

    assert jobs.run_one(factory, s3_settings) is True

    db_session.refresh(job)
    key = jobs.store_key(job)
    assert job.status == FolderExportStatus.DONE, job.message
    assert key == f"{group.id}/cache/folders/{job.cache_key}.pdf"
    assert store.size(key) is not None
    local = jobs.cache_file(s3_settings, group.id, job.format, job.cache_key)
    assert local.is_file()  # publish keeps the cache file

    local.unlink()
    assert jobs.export_ready(s3_settings, job) is True
    request = Request({"type": "http", "method": "GET", "headers": [], "query_string": b""})
    response = jobs.export_response(request, s3_settings, job, "application/pdf", "Mappe.pdf")
    assert response.status_code == 200
    assert response.headers["etag"] == f'"{job.cache_key}"'
    assert "attachment" in response.headers["content-disposition"]
    body = b"".join(
        chunk if isinstance(chunk, bytes) else chunk.encode() for chunk in _body_chunks(response)
    )
    assert len(PdfReader(io.BytesIO(body)).pages) == 2


def _body_chunks(response) -> Iterator[bytes]:  # noqa: ANN001 - starlette response
    """Reads the body of a streaming or plain response.

    :param response: Response from ``export_response``.
    :return: The body in chunks.
    """
    import asyncio  # noqa: PLC0415 - only this helper needs it

    iterator = getattr(response, "body_iterator", None)
    if iterator is None:
        yield bytes(response.body)
        return

    async def collect() -> list[bytes]:
        """Drains the async body iterator.

        :return: The chunks.
        """
        return [chunk async for chunk in iterator]

    yield from asyncio.run(collect())


# --- open job limit ----------------------------------------------------------------------------


def fill_open_jobs(
    db: Session, group: Group, user: User, setlist: Setlist, statuses: list[FolderExportStatus]
) -> None:
    """Gives a member jobs in the given states, each for other content.

    :param db: Database session.
    :param group: Group of the jobs.
    :param user: Member who owns them.
    :param setlist: Setlist of the jobs.
    :param statuses: One job per state.
    """
    formats = [FolderExportFormat.PDF, FolderExportFormat.ZIP, FolderExportFormat.FORSCORE]
    for number, state in enumerate(statuses):
        make_job(
            db, group, user, setlist,
            status=state, format=formats[number % 3], cache_key=f"{number + 1:x}" * 64,
            part=f"fake-part-{number}",
        )  # fmt: skip


@pytest.mark.usefixtures("background")
def test_fourth_open_job_of_a_member_is_409_too_many(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """With ``MAX_OPEN_JOBS`` queued or running jobs a new request gets 409 and no new job."""
    states = [FolderExportStatus.QUEUED, FolderExportStatus.RUNNING, FolderExportStatus.QUEUED]
    assert len(states) == jobs.MAX_OPEN_JOBS
    fill_open_jobs(db_session, group, trumpeter, setlist, states)
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{setlist.id}/download", follow_redirects=False)

    assert response.status_code == 409
    assert jobs.TOO_MANY.format(max=jobs.MAX_OPEN_JOBS) in response.text
    assert len(all_jobs(db_session)) == jobs.MAX_OPEN_JOBS


@pytest.mark.usefixtures("background")
def test_finished_jobs_do_not_count_against_the_open_limit(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """A done job frees its place: two open plus one done still allow a new job."""
    states = [FolderExportStatus.QUEUED, FolderExportStatus.RUNNING, FolderExportStatus.DONE]
    fill_open_jobs(db_session, group, trumpeter, setlist, states)
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{setlist.id}/download", follow_redirects=False)

    assert response.status_code == 303
    assert len(all_jobs(db_session)) == 4


@pytest.mark.usefixtures("background")
def test_open_limit_of_one_member_does_not_block_another(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """Another member (a Notenwart choosing a part) still gets a job while the trumpeter is full."""
    fill_open_jobs(db_session, group, trumpeter, setlist, [FolderExportStatus.QUEUED] * 3)
    keeper = make_user(db_session, "Notenwart")
    add_member(db_session, group, keeper, Role.EDITOR, extra_roles=())
    horn = next(c.key for c in part_choices(setlist) if c.label == "Horn in F")
    log_in(client, keeper, settings)

    response = client.get(f"{BASE}/{setlist.id}/download?part={horn}", follow_redirects=False)

    assert response.status_code == 303


# --- API: background after the build -----------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_api_background_after_the_build_sends_the_cached_file_with_the_job_etag(
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """After the build ``background=true`` sends the job file (200, same ETag), no new variant."""
    headers = headers_for(idp, trumpeter)
    first = client.get(f"{API}/{setlist.id}/download?background=true", headers=headers)
    assert first.status_code == 202
    jobs.run_one(factory, settings)
    (job,) = all_jobs(db_session)
    directory = settings.data_dir / str(group.id) / "cache" / "folders"
    before = sorted(p.name for p in directory.iterdir())

    second = client.get(f"{API}/{setlist.id}/download?background=true", headers=headers)

    assert second.status_code == 200
    assert second.headers["etag"] == f'"{job.cache_key}"'
    assert len(PdfReader(io.BytesIO(second.content)).pages) == 2
    assert sorted(p.name for p in directory.iterdir()) == before == [f"{job.cache_key}.pdf"]


# --- forscore limit counts queued jobs ---------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_web_forscore_job_uses_the_limit_so_the_second_request_is_429(
    settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """With ``forscore=1/60`` the first export with PDFs is queued (303), the second gets 429."""
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="forscore=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, trumpeter, settings)
        url = f"{BASE}/{setlist.id}/forscore.4ss?pdfs=true"
        answers = [limited.get(url, follow_redirects=False).status_code for _ in range(2)]

    assert answers == [303, 429]
    assert len(all_jobs(db_session)) == 1


@pytest.mark.usefixtures("background")
def test_api_forscore_job_uses_the_limit_so_the_second_request_is_429(
    settings: Settings, db_session: Session, trumpeter: User, setlist: Setlist
) -> None:
    """The API with ``background=true`` answers 202 first and 429 for the next within the limit."""
    fake = FakeIdp()
    application = own_app(
        settings, db_session, fake, rate_limits_enabled=True, rate_limits="forscore=1/60"
    )
    headers = headers_for(fake, trumpeter)

    with TestClient(application) as limited:
        url = f"{API}/{setlist.id}/forscore?pdfs=true&background=true"
        answers = [limited.get(url, headers=headers).status_code for _ in range(2)]

    assert answers == [202, 429]
    assert len(all_jobs(db_session)) == 1


@pytest.mark.usefixtures("background")
def test_folder_without_parts_is_409_and_does_not_use_up_the_forscore_limit(
    settings: Settings, db_session: Session, group: Group, setlist: Setlist
) -> None:
    """A member without instruments gets 409 (never 429) and the limit stays free for later."""
    member = make_user(db_session, "Ohne Instrument")
    membership = add_member(db_session, group, member, Role.MEMBER)
    application = own_app(
        settings, db_session, FakeIdp(), rate_limits_enabled=True, rate_limits="forscore=1/60"
    )

    with TestClient(application) as limited:
        log_in(limited, member, settings)
        url = f"{BASE}/{setlist.id}/forscore.4ss?pdfs=true"
        empty = [limited.get(url, follow_redirects=False).status_code for _ in range(3)]
        trumpet = instrument_named(db_session, "Trompete")
        db_session.add(
            MemberInstrument(
                membership_id=membership.id, instrument_id=trumpet.id, tuning="B", part="2"
            )
        )
        db_session.commit()
        db_session.expire_all()
        later = limited.get(url, follow_redirects=False).status_code

    assert empty == [409, 409, 409]
    assert later == 303


# --- final state belongs to the attempt --------------------------------------------------------


def test_reporter_writes_are_ignored_after_another_worker_took_over(
    db_session: Session,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """``_Reporter`` writes progress for its attempt only; a changed ``attempts`` mutes it."""
    make_job(db_session, group, trumpeter, setlist, total_files=5)
    job = jobs.claim_next(db_session)
    assert job is not None
    reporter = jobs._Reporter(factory, job.id, job.attempts)  # noqa: SLF001

    reporter(2, 2)
    assert all_jobs(db_session)[0].done_files == 2
    beat = all_jobs(db_session)[0].heartbeat_at
    db_session.execute(
        update(FolderExport).where(FolderExport.id == job.id).values(attempts=job.attempts + 1)
    )
    db_session.commit()
    reporter(4, 4)
    reporter.beat()

    (after,) = all_jobs(db_session)
    assert after.done_files == 2 and after.heartbeat_at == beat
    assert after.status == FolderExportStatus.RUNNING


@pytest.mark.usefixtures("background")
def test_worker_that_lost_its_job_does_not_write_the_final_state(
    db_session: Session,
    settings: Settings,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If another attempt took over during the build, the first one leaves the job running."""
    job = make_job(db_session, group, trumpeter, setlist)

    def taken_over(db: Session, settings: Settings, running: FolderExport, report: object) -> None:
        """Simulates ``requeue_stale`` and another ``claim_next`` during the build.

        :param db: Unused session of the worker.
        :param settings: Unused settings.
        :param running: The job of this attempt.
        :param report: Unused progress callback.
        """
        with factory() as other:
            other.execute(
                update(FolderExport)
                .where(FolderExport.id == running.id)
                .values(attempts=FolderExport.attempts + 1)
            )
            other.commit()

    monkeypatch.setattr(jobs, "build_export", taken_over)

    assert jobs.run_one(factory, settings) is True

    db_session.refresh(job)
    assert job.status == FolderExportStatus.RUNNING
    assert job.attempts == 2 and job.finished_at is None


@pytest.mark.usefixtures("background")
def test_heartbeat_updates_the_job_while_the_build_runs(
    db_session: Session,
    settings: Settings,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A build without progress still moves ``heartbeat_at`` forward through ``_Heartbeat``."""
    job = make_job(db_session, group, trumpeter, setlist)
    monkeypatch.setattr(jobs, "HEARTBEAT_INTERVAL", 0.05)
    monkeypatch.setattr(jobs, "build_export", lambda *args, **kwargs: time.sleep(0.3))

    jobs.run_one(factory, settings)

    db_session.refresh(job)
    assert job.status == FolderExportStatus.DONE
    assert job.heartbeat_at > job.started_at


# --- SET NULL and purge ------------------------------------------------------------------------


def test_deleting_the_setlist_keeps_the_job_and_a_queued_one_fails_with_nothing_left(
    db_session: Session,
    settings: Settings,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """Without its setlist the job stays with ``setlist_id`` empty and the worker fails it."""
    job = make_job(db_session, group, trumpeter, setlist)
    db_session.delete(setlist)
    db_session.commit()
    db_session.refresh(job)
    assert job.setlist_id is None and job.user_id == trumpeter.id

    jobs.run_one(factory, settings)

    db_session.refresh(job)
    assert job.status == FolderExportStatus.FAILED and job.message == jobs.NOTHING_LEFT


def test_deleting_the_user_keeps_the_job_and_a_queued_one_fails_as_not_a_member(
    db_session: Session,
    settings: Settings,
    factory: sessionmaker[Session],
    group: Group,
    trumpeter: User,
    setlist: Setlist,
) -> None:
    """Without its user the job stays with ``user_id`` empty and the worker fails it."""
    job = make_job(db_session, group, trumpeter, setlist)
    db_session.delete(trumpeter)
    db_session.commit()
    db_session.refresh(job)
    assert job.user_id is None and job.setlist_id == setlist.id

    jobs.run_one(factory, settings)

    db_session.refresh(job)
    assert job.status == FolderExportStatus.FAILED and job.message == jobs.NOT_A_MEMBER


def test_purge_deletes_the_bucket_copy_of_an_old_job_whose_setlist_was_deleted(
    s3: None,
    settings: Settings,
    db_session: Session,
    group: Group,
    trumpeter: User,
    setlist: Setlist,
    tmp_path: Path,
) -> None:
    """With S3 the purge removes the job and its file in the bucket although the setlist is gone."""
    s3_settings = settings.model_copy(
        update={
            "storage_backend": "s3",
            "s3_bucket": BUCKET,
            "s3_prefix": "tutti",
            "s3_region": "eu-central-1",
            "data_dir": tmp_path / "instance",
        }
    )
    old = utc_now() - jobs.KEEP_JOBS - timedelta(days=1)
    job = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.DONE, cache_key="a" * 64, created_at=old, finished_at=old,
    )  # fmt: skip
    db_session.delete(setlist)
    db_session.commit()
    store = file_store(s3_settings)
    upload = staging_path(s3_settings, ".pdf")
    upload.write_bytes(b"%PDF-1.4 synthetic")
    key = jobs.store_key(job)
    store.save(key, upload)
    assert store.size(key) is not None

    deleted = jobs.purge_old_exports(db_session, s3_settings)

    assert deleted == 1 and all_jobs(db_session) == []
    assert store.size(key) is None


def test_purge_keeps_a_job_created_long_ago_but_finished_just_now(
    db_session: Session, settings: Settings, group: Group, trumpeter: User, setlist: Setlist
) -> None:
    """The age counts from ``finished_at``: a long-waiting job keeps its file for the full time."""
    old = utc_now() - jobs.KEEP_JOBS - timedelta(days=30)
    job = make_job(
        db_session, group, trumpeter, setlist,
        status=FolderExportStatus.DONE, created_at=old, finished_at=utc_now(),
    )  # fmt: skip

    assert jobs.purge_old_exports(db_session, settings) == 0

    assert [j.id for j in all_jobs(db_session)] == [job.id]


# --- forScore build lock -----------------------------------------------------------------------


def test_build_lock_is_one_per_target_file(tmp_path: Path) -> None:
    """The same target always gets the same lock, another target gets its own."""
    first, second = tmp_path / "a.4ss", tmp_path / "b.4ss"

    assert _build_lock(first) is _build_lock(first)
    assert _build_lock(first) is not _build_lock(second)


def test_stopping_the_export_worker_finishes_the_running_build(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    """The export thread stops like the import threads (#371): the build in progress finishes."""
    builds = SlowJobs()
    monkeypatch.setattr(jobs, "run_one", builds)
    worker = jobs.ExportWorker(sessionmaker(), settings)
    worker.start()
    assert builds.wait_for(1)

    threading.Timer(0.2, builds.release.set).start()
    finished = stop_workers([worker], timeout=10)

    assert finished
    assert (builds.calls, builds.finished) == (1, 1)
