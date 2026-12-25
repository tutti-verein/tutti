# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the forScore setlist export in the import assistant (#390).

An uploaded ``.4ss`` becomes a draft setlist with hint lines and one import job per PDF; the jobs
take title, part and fields from forScore, and confirming one fills the piece and puts the score
set in place of its hint line. All files are built here from invented data.
"""

import gzip
import io
import random
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_setlist, make_user
from tests.helpers import log_in
from tests.test_import_review import form_for, instrument, parts_of
from tests.test_quotas import account_with
from tutti.config import Settings
from tutti.forscore import encode_key, join_composer
from tutti.forscore.archive import archive, gzip_bytes
from tutti.models import (
    Group,
    GroupRole,
    ImportJob,
    ImportJobStatus,
    Piece,
    Role,
    RolePermission,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistStatus,
    User,
)
from tutti.modules.importer import forscore_upload, service
from tutti.modules.importer.forscore import (
    NO_PDF_PREFIX,
    PENDING_PREFIX,
    apply_piece_metadata,
    place_in_setlist,
)
from tutti.modules.importer.forscore_upload import (
    BACKUP_REFUSED,
    GZIP_MAGIC,
    NO_SETLISTS,
    SETLIST_PERMISSION,
)
from tutti.modules.importer.service import create_job, process_job
from tutti.modules.noten.setlists.service import EntryDraft, replace_entries
from tutti.musical_keys import MusicalKey
from tutti.seed.samples import forscore_export, part_pdf

BASE = "/g/beispiel/admin/imports"
API = "/api/v1/g/beispiel/imports"


@pytest.fixture(autouse=True)
def no_tesseract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replaces Tesseract; the synthetic PDFs have a text layer, so it is never needed.

    :param monkeypatch: Pytest helper.
    """
    monkeypatch.setattr(service, "run_tesseract", lambda png: "")


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group with the import module switched on.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = ["noten", "import"]
    db_session.commit()
    return group


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates a Notenwart, who may import and write setlists.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def fields(title: str, label: str, **more: object) -> dict:
    """Builds the forScore fields of one invented PDF.

    :param title: Title in forScore, usually with the part in it.
    :param label: Label, the instrument.
    :param more: Further fields replacing the defaults.
    :return: Field names to values as ``forscore_export`` takes them.
    """
    values = {
        "title": title,
        "composer": join_composer("Erika Muster", "Max Beispiel"),
        "labels": label,
        "genre": "Marsch",
        "keywords": "Marsch, Konzert",
        "minutes": 3,
        "seconds": 25,
        "bpm": 116,
        "signature": "2/4",
        "key": encode_key(MusicalKey.from_code("Eb")),
        "difficulty": 2,
    }
    values.update(more)
    return values


def heading(title: str) -> dict:
    """Builds a separator line of the setlist.

    :param title: Text of the separator.
    :return: The line.
    """
    return {"Title": title, "FilePath": "", "Identifier": f"h-{title}", "Placeholder": 1}


def line(title: str, path: str) -> dict:
    """Builds a piece line of the setlist.

    :param title: Title of the line.
    :param path: Name of its PDF.
    :return: The line.
    """
    return {"Title": title, "FilePath": path, "Identifier": f"l-{title}-{path}"}


def entry_file(path: str, title: str, label: str, header: str, pages: int = 1, **more: object):
    """Builds one PDF of the export with its fields.

    :param path: File name inside the export.
    :param title: Title in forScore.
    :param label: Label of the PDF.
    :param header: Header drawn on each page, what the recognition would read.
    :param pages: Number of pages.
    :param more: Field overrides.
    :return: Tuple for ``forscore_export``.
    """
    return (path, fields(title, label, **more), part_pdf(header, title, pages=pages))


def upload_web(client: TestClient, data: bytes, name: str = "Konzert Beispielstadt.4ss"):
    """Posts a file to the import page.

    :param client: Logged-in client.
    :param data: File content.
    :param name: File name.
    :return: Response without following the redirect.
    """
    files = [("files", (name, data, "application/octet-stream"))]
    return client.post(BASE, files=files, follow_redirects=False)


def jobs_of(db: Session) -> list[ImportJob]:
    """Lists all jobs by file name.

    :param db: Database session.
    :return: The jobs.
    """
    db.expire_all()
    return list(db.scalars(select(ImportJob).order_by(ImportJob.filename)))


def entries_of(db: Session, setlist: Setlist) -> list[SetlistEntry]:
    """Lists the entries of a setlist in order.

    :param db: Database session.
    :param setlist: The setlist.
    :return: Its entries.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(SetlistEntry)
            .where(SetlistEntry.setlist_id == setlist.id)
            .order_by(SetlistEntry.position)
        )
    )


def only_setlist(db: Session) -> Setlist:
    """Returns the one setlist the test created.

    :param db: Database session.
    :return: The setlist.
    """
    return db.scalars(select(Setlist)).one()


def finish(db: Session, settings: Settings, job: ImportJob) -> ImportJob:
    """Processes a job like the worker and marks it done, ready for the review.

    :param db: Database session.
    :param settings: Settings holding the data directory.
    :param job: A queued job.
    :return: The finished job.
    """
    process_job(db, settings, job)
    job.status, job.progress, job.message = ImportJobStatus.DONE, 100, "Fertig"
    db.commit()
    return job


@pytest.fixture
def march(db_session: Session, settings: Settings, client: TestClient, editor: User) -> Callable:
    """Provides a function that uploads an export with two trumpet parts of one march.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :param client: Test client, logged in by this fixture.
    :param editor: Uploader.
    :return: Function returning the finished jobs, part 1 first.
    """

    def make(**more: object) -> list[ImportJob]:
        log_in(client, editor, settings)
        data = forscore_export(
            [
                heading("Erster Teil"),
                line("Beispielmarsch", "m1.pdf"),
                line("Beispielmarsch", "m2.pdf"),
            ],
            [
                entry_file(
                    "m1.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1", **more
                ),
                entry_file(
                    "m2.pdf", "Beispielmarsch Trompete 2", "Trompete", "Trompete in B 2", **more
                ),
            ],
        )
        assert upload_web(client, data).status_code == 303
        return [finish(db_session, settings, job) for job in jobs_of(db_session)]

    return make


# --- upload ----------------------------------------------------------------------------------


def test_upload_creates_planned_setlist_with_hints_and_one_job_per_pdf(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A .4ss makes a planned concert setlist named after the file, hint lines and jobs."""
    log_in(client, editor, settings)
    data = forscore_export(
        [
            heading("Erster Teil"),
            line("Beispielmarsch", "marsch.pdf"),
            line("Abendlied", "abendlied.pdf"),
        ],
        [entry_file("marsch.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1")],
    )

    response = upload_web(client, data)

    assert response.status_code == 303
    setlist = only_setlist(db_session)
    assert (setlist.name, setlist.kind, setlist.status, setlist.group_id) == (
        "Konzert Beispielstadt",
        SetlistKind.EVENT,
        SetlistStatus.PLANNED,
        group.id,
    )
    assert [(e.kind, e.text) for e in entries_of(db_session, setlist)] == [
        (SetlistEntryKind.HEADING, "Erster Teil"),
        (SetlistEntryKind.HEADING, f"{PENDING_PREFIX}Beispielmarsch"),
        (SetlistEntryKind.HEADING, f"{NO_PDF_PREFIX}Abendlied"),
    ]
    (job,) = jobs_of(db_session)
    assert job.source_metadata["title"] == "Beispielmarsch Trompete 1"
    assert job.setlist_id == setlist.id
    assert job.setlist_placeholder == f"{PENDING_PREFIX}Beispielmarsch"
    assert job.status == ImportJobStatus.QUEUED


def test_same_title_twice_gets_distinct_hints_and_same_pdf_twice_shares_one(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """Two PDFs with one title get "(2)"; one PDF in two lines has one hint and one job."""
    log_in(client, editor, settings)
    data = forscore_export(
        [
            line("Marsch", "a.pdf"),
            line("Marsch", "b.pdf"),
            line("Polka", "c.pdf"),
            line("Polka", "c.pdf"),
        ],
        [
            entry_file("a.pdf", "Marsch", "Trompete", "Trompete in B 1"),
            entry_file("b.pdf", "Marsch", "Posaune", "Posaune"),
            entry_file("c.pdf", "Polka", "Tuba", "Tuba"),
        ],
    )

    assert upload_web(client, data).status_code == 303

    texts = [e.text for e in entries_of(db_session, only_setlist(db_session))]
    assert texts == [
        f"{PENDING_PREFIX}Marsch",
        f"{PENDING_PREFIX}Marsch (2)",
        f"{PENDING_PREFIX}Polka",
        f"{PENDING_PREFIX}Polka",
    ]
    assert len(jobs_of(db_session)) == 3


def test_api_upload_returns_forscore_jobs_with_setlist(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session, editor: User
) -> None:
    """The API answers 201 with one job per PDF, source "forscore" and the setlist id."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    data = forscore_export(
        [line("Beispielmarsch", "m.pdf")],
        [entry_file("m.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1")],
    )

    response = client.post(
        API, files=[("files", ("Konzert.4ss", data, "application/octet-stream"))], headers=headers
    )

    assert response.status_code == 201
    (job,) = response.json()
    assert job["source"] == "forscore"
    assert job["setlist_id"] == str(only_setlist(db_session).id)


def test_upload_with_separator_entries_in_files_is_accepted(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """A real forScore export lists a separator in ``files`` with an empty pdfData; the upload is
    accepted (303, no 400), the heading is kept and only the real PDF becomes a job (#769)."""
    log_in(client, editor, settings)
    path, piece_fields, pdf = entry_file(
        "m.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1"
    )
    placeholder = {
        "0F1E2D3C-0000-4000-8000-000000000003|title": "Erster Teil",
        "0F1E2D3C-0000-4000-8000-000000000003|libraries": "Konzert",
        "pdfData": b"",
    }
    piece = {f"{path}|{name}": value for name, value in piece_fields.items()}
    piece["pdfData"] = b"\0" * 16 + pdf
    data = gzip_bytes(
        archive(
            {
                "setlist": [heading("Erster Teil"), line("Beispielmarsch", "m.pdf")],
                "files": [placeholder, piece],
            }
        )
    )

    response = upload_web(client, data)

    assert response.status_code == 303
    setlist = only_setlist(db_session)
    assert [(e.kind, e.text) for e in entries_of(db_session, setlist)] == [
        (SetlistEntryKind.HEADING, "Erster Teil"),
        (SetlistEntryKind.HEADING, f"{PENDING_PREFIX}Beispielmarsch"),
    ]
    assert len(jobs_of(db_session)) == 1


# --- refused uploads -------------------------------------------------------------------------


def test_setlist_export_needs_the_right_to_write_setlists(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session, group: Group
) -> None:
    """Whoever may only use the import gets 403 on web and API; nothing is created."""
    role = GroupRole(group_id=group.id, name="Nur Import")
    role.permissions = [RolePermission(permission="import.verwenden")]
    db_session.add(role)
    user = make_user(db_session, "Helfer")
    membership = add_member(db_session, group, user, Role.MEMBER)
    membership.roles = [role]
    db_session.commit()
    data = forscore_export(
        [line("Beispielmarsch", "m.pdf")],
        [entry_file("m.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1")],
    )
    log_in(client, user, settings)

    web = upload_web(client, data)

    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email))
    api = client.post(
        API, files=[("files", ("Konzert.4ss", data, "application/octet-stream"))], headers=headers
    )
    assert SETLIST_PERMISSION == "noten.schreiben"
    assert web.status_code == 403 and NO_SETLISTS in web.text
    assert api.status_code == 403
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 0
    assert jobs_of(db_session) == []


def test_backup_is_refused_with_a_hint_to_export_the_setlist(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session, editor: User
) -> None:
    """A .4sb gets 400 with the backup message on web and API."""
    log_in(client, editor, settings)

    web = upload_web(client, b"irgendwas", "Sicherung.4sb")

    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    api = client.post(
        API, files=[("files", ("Sicherung.4sb", b"x", "application/octet-stream"))], headers=headers
    )
    assert web.status_code == 400 and BACKUP_REFUSED in web.text
    assert api.status_code == 422 and BACKUP_REFUSED in api.json()["detail"]["message"]
    assert jobs_of(db_session) == []


def test_broken_export_is_refused_and_leaves_no_setlist(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """Gzip data that is no archive gets 400; no setlist and no job exist afterwards."""
    log_in(client, editor, settings)

    response = upload_web(client, gzip.compress(b"kein Archiv"), "kaputt.4ss")

    assert response.status_code == 400
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 0
    assert jobs_of(db_session) == []


def api_post(
    client: TestClient, app: FastAPI, settings: Settings, user: User, data: bytes, name: str
):
    """Posts a file to the import API as the given user.

    :param client: Test client.
    :param app: The app, whose IdP is replaced.
    :param settings: Settings the fake IdP is set up with.
    :param user: Uploader.
    :param data: File content.
    :param name: File name.
    :return: The response.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email))
    files = [("files", (name, data, "application/octet-stream"))]
    return client.post(API, files=files, headers=headers)


def one_pdf_export() -> bytes:
    """Builds an export with one valid PDF.

    :return: The .4ss.
    """
    return forscore_export(
        [line("Beispielmarsch", "m.pdf")],
        [entry_file("m.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1")],
    )


def count_setlists(db: Session) -> int:
    """Counts all setlists.

    :param db: Database session.
    :return: The number.
    """
    return db.scalar(select(func.count()).select_from(Setlist))


def test_export_larger_than_the_upload_limit_is_refused(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session, editor: User
) -> None:
    """A .4ss above MAX_UPLOAD_MB gets 400 (web) or 422 (API); no setlist exists afterwards."""
    app.state.settings = small = settings.model_copy(update={"max_upload_mb": 1})
    log_in(client, editor, small)
    # Random bytes after the gzip magic do not compress and exceed 1 MB
    data = GZIP_MAGIC + random.Random(7).randbytes(1024 * 1024 + 10)

    web = upload_web(client, data)
    api = api_post(client, app, small, editor, data, "Gross.4ss")

    assert web.status_code == 400
    assert api.status_code == 422
    assert count_setlists(db_session) == 0
    assert jobs_of(db_session) == []


def test_broken_pdf_in_the_middle_stops_the_jobs_but_keeps_setlist_and_first_job(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session, editor: User
) -> None:
    """A PDF that is none in the middle: web redirects with "Abgebrochen bei", API says 400."""
    log_in(client, editor, settings)
    good = entry_file("m1.pdf", "Marsch Trompete 1", "Trompete", "Trompete in B 1")
    broken = ("m2.pdf", fields("Marsch Trompete 2", "Trompete"), b"%PDF-1.4 kein echtes PDF")
    data = forscore_export([line("Marsch", "m1.pdf"), line("Marsch", "m2.pdf")], [good, broken])

    web = upload_web(client, data)

    assert web.status_code == 303
    assert "Abgebrochen bei" in client.get(BASE).text
    assert [job.filename for job in jobs_of(db_session)] == ["m1.pdf"]
    assert count_setlists(db_session) == 1

    api = api_post(client, app, settings, editor, data, "Zweiter.4ss")

    assert api.status_code == 422
    assert "m2.pdf" in api.json()["detail"]["message"]
    assert count_setlists(db_session) == 2


def test_gzip_data_is_taken_for_an_export_whatever_the_file_is_called(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """Gzip data named export.pdf is read as a forScore export, not refused as a broken PDF."""
    log_in(client, editor, settings)

    response = upload_web(client, one_pdf_export(), "export.pdf")

    assert response.status_code == 303
    assert only_setlist(db_session).name == "export.pdf"
    assert len(jobs_of(db_session)) == 1


def test_more_pdfs_than_allowed_are_refused_without_setlist_or_job(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Above MAX_PDFS the export gets 400 on the web and 422 on the API and creates nothing."""
    monkeypatch.setattr(forscore_upload, "MAX_PDFS", 1)
    log_in(client, editor, settings)

    web = upload_web(client, quota_export())
    api = api_post(client, app, settings, editor, quota_export(), "Viele.4ss")

    assert web.status_code == 400 and api.status_code == 422
    assert count_setlists(db_session) == 0
    assert jobs_of(db_session) == []


def test_exhausted_quota_before_the_upload_creates_no_setlist(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """With the storage used up already, web and API answer 409 and leave no setlist of hints."""
    app.state.settings = limited = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=0)
    group = make_group(db_session, "beispiel", account=account)
    group.enabled_modules = ["noten", "import"]
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, limited)

    web = upload_web(client, quota_export())
    api = api_post(client, app, limited, user, quota_export(), "Voll.4ss")

    assert web.status_code == 409
    assert api.status_code == 409
    assert api.json()["detail"]["code"] == "quota_exceeded"
    assert count_setlists(db_session) == 0
    assert jobs_of(db_session) == []


def test_web_upload_of_only_an_export_flashes_just_the_forscore_message(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """One .4ss gives exactly one toast, without "0 Datei(en) angenommen"."""
    log_in(client, editor, settings)

    response = upload_web(client, one_pdf_export())

    assert response.status_code == 303
    page = client.get(BASE).text
    assert "Setlist „Konzert Beispielstadt“ angelegt" in page
    assert "Datei(en) angenommen" not in page


# --- processing ------------------------------------------------------------------------------


def test_job_becomes_one_part_with_tuning_from_the_page_header(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """The PDF is one part over all pages: instrument from label and title, tuning from the page."""
    log_in(client, editor, settings)
    data = forscore_export(
        [line("Beispielmarsch", "m.pdf")],
        [entry_file("m.pdf", "Beispielmarsch Trompete 1", "Trompete", "Trompete in B 1", pages=3)],
    )
    upload_web(client, data)

    (job,) = jobs_of(db_session)
    finish(db_session, settings, job)

    part = parts_of(db_session, job)
    assert len(part) == 1
    assert part[0].pages == [1, 2, 3]
    assert part[0].instrument_id == instrument(db_session, "Trompete").id
    assert (part[0].part, part[0].tuning) == ("1", "B")
    assert job.suggested_title == "Beispielmarsch"
    assert (job.suggested_composer, job.suggested_arranger) == ("Erika Muster", "Max Beispiel")
    assert job.suggestion_confidence == 1.0


def test_unknown_label_keeps_the_recognized_parts(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """A label that fits no instrument leaves the parts of the page recognition in place."""
    log_in(client, editor, settings)
    data = forscore_export(
        [line("Abendlied", "a.pdf")],
        [entry_file("a.pdf", "Abendlied Kazoo", "Kazoo", "Posaune", pages=2)],
    )
    upload_web(client, data)

    (job,) = jobs_of(db_session)
    finish(db_session, settings, job)

    parts = parts_of(db_session, job)
    assert [p.instrument_id for p in parts] == [instrument(db_session, "Posaune").id]
    assert job.suggested_title is not None and job.suggestion_confidence == 1.0


# --- confirming ------------------------------------------------------------------------------


def confirm(client: TestClient, db: Session, job: ImportJob, **overrides: str):
    """Confirms a job through the review form unchanged, with the forScore arranger.

    :param client: Logged-in client.
    :param db: Database session.
    :param job: The finished job.
    :param overrides: Form fields to replace.
    :return: The response without following the redirect.
    """
    form = form_for(
        job,
        parts_of(db, job),
        composer=job.suggested_composer or "",
        arranger=job.suggested_arranger or "",
        **overrides,
    )
    return client.post(f"{BASE}/{job.id}/confirm", data=form, follow_redirects=False)


def test_confirm_new_piece_takes_all_forscore_fields(
    client: TestClient, settings: Settings, db_session: Session, march: Callable
) -> None:
    """A new piece gets key, time signature, tempo, duration, genre, tags and difficulty."""
    first, _ = march()

    assert confirm(client, db_session, first).status_code == 303

    piece = db_session.scalars(select(Piece).where(Piece.title == "Beispielmarsch")).one()
    assert piece.musical_key == "Eb"
    assert (piece.time_signature, piece.tempo_bpm, piece.duration_seconds) == ("2/4", 116, 205)
    assert (piece.genre, piece.difficulty) == ("Marsch", "mittel")
    assert sorted(piece.tags) == ["Konzert", "Marsch"]


def test_confirm_into_existing_piece_fills_only_empty_fields(
    client: TestClient, settings: Settings, db_session: Session, group: Group, march: Callable
) -> None:
    """A piece of the account keeps what it has and only gets the empty fields."""
    existing = make_score_set(
        db_session, group, "Beispielmarsch", composer="Erika Muster", genre="Konzertmarsch"
    )
    existing.piece.tempo_bpm = 100
    db_session.commit()
    first, _ = march()

    confirm(client, db_session, first, target=f"piece:{existing.piece_id}")

    db_session.refresh(existing.piece)
    piece = existing.piece
    assert (piece.genre, piece.tempo_bpm) == ("Konzertmarsch", 100)
    assert (piece.musical_key, piece.time_signature, piece.duration_seconds) == ("Eb", "2/4", 205)


def test_reference_catalog_piece_stays_unchanged(db_session: Session, group: Group) -> None:
    """A piece without account (reference catalog) is not changed by forScore fields."""
    piece = Piece(account_id=None, title="Referenzmarsch")
    db_session.add(piece)
    db_session.commit()

    apply_piece_metadata(
        piece, {"genre": "Marsch", "tempo_bpm": 116, "musical_key": "Eb"}, group.account_id
    )

    assert (piece.genre, piece.tempo_bpm, piece.musical_key) == (None, None, None)


def test_confirm_turns_hint_into_piece_entry_even_after_it_was_moved(
    client: TestClient, settings: Settings, db_session: Session, march: Callable
) -> None:
    """The hint is found by its text, so a line moved on the edit page still becomes the set."""
    first, _ = march()
    setlist = only_setlist(db_session)
    entries = entries_of(db_session, setlist)
    moved = next(e for e in entries if e.text == first.setlist_placeholder)
    # The Notenwart moves the line to the end; saving replaces all entries, so the ids change
    reordered = [e for e in entries if e is not moved] + [moved]
    drafts = [EntryDraft(e.kind, e.score_set_id, e.text) for e in reordered]
    old_ids = {e.id for e in entries}
    others = [(e.kind, e.text, None) for e in reordered[:-1]]
    replace_entries(db_session, db_session.get(Setlist, setlist.id), drafts)
    assert {e.id for e in entries_of(db_session, setlist)}.isdisjoint(old_ids)

    assert confirm(client, db_session, first).status_code == 303

    score_set = db_session.scalars(select(ScoreSet)).one()
    assert [(e.kind, e.text, e.score_set_id) for e in entries_of(db_session, setlist)] == [
        *others,
        (SetlistEntryKind.PIECE, None, score_set.id),
    ]


@pytest.mark.parametrize("change", ["played", "deleted"])
def test_confirm_leaves_a_played_setlist_or_deleted_line_alone(
    client: TestClient, settings: Settings, db_session: Session, march: Callable, change: str
) -> None:
    """A played setlist or a deleted hint line stays as it is, confirming still works."""
    first, _ = march()
    setlist = only_setlist(db_session)
    if change == "played":
        setlist.status = SetlistStatus.PLAYED
    else:
        db_session.delete(
            next(e for e in entries_of(db_session, setlist) if e.text == first.setlist_placeholder)
        )
    db_session.commit()
    before = [(e.kind, e.text, e.score_set_id) for e in entries_of(db_session, setlist)]

    response = confirm(client, db_session, first)

    assert response.status_code == 303
    assert db_session.scalars(select(ScoreSet)).one() is not None
    assert [(e.kind, e.text, e.score_set_id) for e in entries_of(db_session, setlist)] == before


def test_second_part_finds_the_piece_the_first_one_created(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    march: Callable,
    editor: User,
) -> None:
    """At the review the second job offers the piece and score set the first confirm created."""
    first, second = march()
    assert second.suggested_piece_id is None
    confirm(client, db_session, first)
    score_set = db_session.scalars(select(ScoreSet)).one()
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))

    review = client.get(f"{API}/{second.id}/review", headers=headers).json()

    assert review["suggested_piece_id"] == str(score_set.piece_id)
    assert [t["id"] for t in review["target_score_sets"]] == [str(score_set.id)]


# --- review ----------------------------------------------------------------------------------


def test_review_page_shows_forscore_card_only_for_forscore_jobs(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    march: Callable,
) -> None:
    """The card "Aus forScore" shows key and setlist link; a plain PDF shows no card."""
    (job, _) = march()
    plain = create_job(
        db_session,
        settings,
        group.id,
        editor.id,
        "normal.pdf",
        io.BytesIO(part_pdf("Posaune", "Abendlied", pages=1)),
    )
    finish(db_session, settings, plain)

    page = client.get(f"{BASE}/{job.id}").text
    plain_page = client.get(f"{BASE}/{plain.id}").text

    assert "Aus forScore" in page and "Es-Dur" in page
    assert f"/g/beispiel/setlists/{job.setlist_id}" in page
    assert "Aus forScore" not in plain_page


def test_api_review_and_job_list_tell_forscore_from_pdf(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    march: Callable,
) -> None:
    """Review "forscore" is filled for forScore jobs and null for PDFs; ``source`` says which."""
    (job, _) = march()
    plain = create_job(
        db_session,
        settings,
        group.id,
        editor.id,
        "normal.pdf",
        io.BytesIO(part_pdf("Posaune", "Abendlied", pages=1)),
    )
    finish(db_session, settings, plain)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))

    forscore_review = client.get(f"{API}/{job.id}/review", headers=headers).json()
    plain_review = client.get(f"{API}/{plain.id}/review", headers=headers).json()

    assert forscore_review["forscore"]["musical_key"] == "Eb"
    assert forscore_review["forscore"]["title"] == "Beispielmarsch Trompete 1"
    assert forscore_review["job"]["source"] == "forscore"
    assert plain_review["forscore"] is None and plain_review["job"]["source"] == "pdf"


# --- quota -----------------------------------------------------------------------------------


def quota_export() -> bytes:
    """Builds an export with two PDFs for the quota tests.

    :return: The .4ss.
    """
    return forscore_export(
        [line("Marsch", "a.pdf"), line("Polka", "b.pdf")],
        [
            entry_file("a.pdf", "Marsch Trompete 1", "Trompete", "Trompete in B 1"),
            entry_file("b.pdf", "Polka Tuba", "Tuba", "Tuba"),
        ],
    )


def test_web_upload_stops_at_a_full_storage_but_keeps_the_setlist(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """When the storage runs out after the first job, the setlist stays and the toast says so."""
    app.state.settings = limited = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=10)
    group = make_group(db_session, "beispiel", account=account)
    group.enabled_modules = ["noten", "import"]
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, limited)

    response = upload_web(client, quota_export())

    assert response.status_code == 303
    assert len(jobs_of(db_session)) == 1
    assert only_setlist(db_session).name == "Konzert Beispielstadt"
    assert "Abgebrochen bei" in client.get(BASE).text


def test_api_upload_answers_409_at_a_full_storage_and_keeps_the_setlist(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """The API answers 409 once the storage is used up; the first job and the setlist remain."""
    app.state.settings = limited = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=10)
    group = make_group(db_session, "beispiel", account=account)
    group.enabled_modules = ["noten", "import"]
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    idp = FakeIdp()
    use_fake_idp(app, limited, idp)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email))

    response = client.post(
        API,
        files=[("files", ("Konzert.4ss", quota_export(), "application/octet-stream"))],
        headers=headers,
    )

    assert response.status_code == 409
    assert len(jobs_of(db_session)) == 1
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 1


def test_place_in_setlist_ignores_a_setlist_of_another_group(db_session: Session) -> None:
    """A job pointing to another group's setlist changes nothing there."""
    own = make_group(db_session, "beispielstadt")
    other = make_group(db_session, "musterhausen")
    setlist = make_setlist(db_session, other)
    hint = f"{PENDING_PREFIX}Beispielmarsch"
    db_session.add(
        SetlistEntry(
            group_id=other.id,
            setlist_id=setlist.id,
            position=0,
            kind=SetlistEntryKind.HEADING,
            text=hint,
        )
    )
    db_session.flush()
    job = ImportJob(group_id=own.id, setlist_id=setlist.id, setlist_placeholder=hint)
    score_set = make_score_set(db_session, own, "Beispielmarsch")

    assert place_in_setlist(db_session, job, score_set) is False
    db_session.expire_all()
    entry = db_session.scalars(
        select(SetlistEntry).where(SetlistEntry.setlist_id == setlist.id)
    ).one()
    assert (entry.kind, entry.text, entry.score_set_id) == (SetlistEntryKind.HEADING, hint, None)
