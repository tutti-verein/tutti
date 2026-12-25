# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the review of an import: previews, corrections, saving, synonyms, rights, API."""

import io
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
)
from sqlalchemy import Connection, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_import_recognition import text_pdf
from tests.test_lineup import add_file
from tutti.config import Settings
from tutti.models import (
    Group,
    ImportJob,
    ImportJobStatus,
    ImportPart,
    Instrument,
    InstrumentSynonym,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    User,
)
from tutti.modules.importer import confirm
from tutti.modules.importer.confirm import cut_pages
from tutti.modules.importer.service import create_job, import_directory, run_one
from tutti.modules.noten.scores.lineup import (
    LineupError,
    LineupInput,
    parts_overview,
    set_lineup,
)
from tutti.modules.noten.scores.service import download_filename
from tutti.storage import score_set_directory

BASE = "/g/beispiel/admin/imports"
PAGES = [
    "Partitur\nEgerländer Musikantenmarsch\nKomp.: Ernst Mosch",
    "Trompete in B 1",
    "Seite 2 Fortsetzung",
    "Trompete in B 2",
    "Posaune",
]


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
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def prepared(
    db_session: Session,
    db_connection,
    settings: Settings,
    group: Group,
    editor: User,
    tmp_path: Path,
) -> Callable[..., ImportJob]:
    """Provides a function that uploads a synthetic PDF and lets the worker process it.

    :param db_session: Database session of the test.
    :param db_connection: Connection with the outer test transaction.
    :param settings: Settings of the app.
    :param group: Group of the test.
    :param editor: Uploader.
    :param tmp_path: Temporary directory for the source PDF.
    :return: Function returning the finished job.
    """
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )

    def make(headers: list[str] = PAGES, name: str = "satz.pdf") -> ImportJob:
        path = text_pdf(tmp_path / name, headers)
        job = create_job(
            db_session, settings, group.id, editor.id, name, io.BytesIO(path.read_bytes())
        )
        run_one(factory, settings)
        db_session.refresh(job)
        return job

    return make


def parts_of(db: Session, job: ImportJob) -> list[ImportPart]:
    """Lists the parts of a job in order.

    :param db: Database session.
    :param job: The job.
    :return: Its parts.
    """
    return list(
        db.scalars(
            select(ImportPart).where(ImportPart.job_id == job.id).order_by(ImportPart.position)
        )
    )


def form_for(job: ImportJob, parts: list[ImportPart], **overrides: str) -> dict[str, str]:
    """Builds the review form exactly as the page would send it, unchanged.

    :param job: The job.
    :param parts: Its parts.
    :param overrides: Fields to replace or add.
    :return: Form fields.
    """
    form = {
        "title": job.suggested_title or "",
        "composer": job.suggested_composer or "",
        "arranger": "",
        "archive_number": "",
        "target": "",
    }
    for part in parts:
        form[f"part_{part.id}_instrument"] = str(part.instrument_id or "")
        form[f"part_{part.id}_part"] = part.part or ""
        form[f"part_{part.id}_tuning"] = part.tuning or ""
        for page in part.pages:
            form[f"page_{page}_part"] = str(part.id)
    for part in parts:
        if part.instrument_id is None:
            form[f"part_{part.id}_discard"] = "on"  # a title page has no instrument; drop it
    form.update(overrides)
    return form


def instrument(db: Session, name: str) -> Instrument:
    """Looks up an instrument of the base list.

    :param db: Database session.
    :param name: Exact name.
    :return: The instrument.
    """
    return db.scalar(select(Instrument).where(Instrument.name == name))


# --- the review page -------------------------------------------------------------------------


def test_review_shows_parts_suggestions_and_previews(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{job.id}").text

    assert job.status is ImportJobStatus.DONE
    assert "Egerländer Musikantenmarsch" in page and "Ernst Mosch" in page
    assert page.count('name="part_') >= 4 * len(parts_of(db_session, job))
    assert f"{BASE}/{job.id}/pages/2/preview.png" in page
    assert "nur ein Vorschlag" in page and "Notensatz anlegen" in page


def test_preview_is_a_png_and_unknown_pages_are_404(
    client: TestClient, settings: Settings, editor: User, prepared
) -> None:
    job = prepared()
    log_in(client, editor, settings)

    ok = client.get(f"{BASE}/{job.id}/pages/1/preview.png")

    assert ok.status_code == 200 and ok.content.startswith(b"\x89PNG")
    assert ok.headers["cache-control"].startswith("private")
    assert client.get(f"{BASE}/{job.id}/pages/99/preview.png").status_code == 404
    assert client.get(f"{BASE}/{job.id}/pages/0/preview.png").status_code == 404


def test_review_of_an_unfinished_job_is_409(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    job.status = ImportJobStatus.QUEUED
    db_session.commit()
    log_in(client, editor, settings)

    assert client.get(f"{BASE}/{job.id}").status_code == 409
    assert client.post(f"{BASE}/{job.id}/confirm", data={}).status_code == 409


def test_members_cannot_review(
    client: TestClient, settings: Settings, group: Group, prepared, db_session: Session
) -> None:
    job = prepared()
    member = make_user(db_session, "Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(f"{BASE}/{job.id}").status_code == 403
    assert client.post(f"{BASE}/{job.id}/confirm", data={}).status_code == 403


def test_looking_at_the_review_saves_nothing(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    log_in(client, editor, settings)

    client.get(f"{BASE}/{job.id}")

    assert db_session.scalar(select(ScoreSet)) is None and db_session.get(ImportJob, job.id)


# --- confirming ------------------------------------------------------------------------------


def test_a_page_that_is_no_number_is_left_out(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    """ "²" passes ``str.isdigit`` but is no number; the form never sends it (#1085)."""
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts, **{"page_²_part": str(parts[0].id)}),
        follow_redirects=False,
    )

    assert response.status_code == 303


def test_confirm_creates_the_score_set_with_cut_parts(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)
    directory = import_directory(settings.data_dir, group.id, job.id)
    # The editor gives the trumpet parts their tuning in the review form
    trumpets = {
        f"part_{p.id}_tuning": "B"
        for p in parts
        if p.instrument_id == instrument(db_session, "Trompete").id
    }

    response = client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts, archive_number="M-7", **trumpets),
        follow_redirects=False,
    )

    assert response.status_code == 303
    score_set = db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id))
    assert response.headers["location"] == f"/g/beispiel/scores/{score_set.id}?voices=all"
    assert (score_set.piece.title, score_set.piece.composer, score_set.archive_number) == (
        "Egerländer Musikantenmarsch",
        "Ernst Mosch",
        "M-7",
    )
    files = sorted(score_set.files, key=lambda f: f.sort_key)
    assert [(f.label, f.page_count) for f in files] == [
        ("Partitur/Direktion", 1),
        ("Trompete in B 1", 2),
        ("Trompete in B 2", 1),
        ("Posaune", 1),
    ]
    stored = score_set_directory(settings.data_dir, group.id, score_set.id)
    for score_file in files:
        assert len(PdfReader(stored / score_file.stored_name).pages) == score_file.page_count
    # The download name is built at delivery from archive number, title and part
    trumpet = next(f for f in files if f.label == "Trompete in B 1")
    assert (
        download_filename(score_set, trumpet)
        == "M-7_Egerländer Musikantenmarsch_Trompete in B 1.pdf"
    )
    assert db_session.get(ImportJob, job.id) is None and not directory.exists()
    # The lineup comes from the cut parts (#903), so the new set is complete
    assert score_set.status.value == "complete"


def test_a_review_with_more_than_1000_fields_is_saved(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    """A long score sends a field per page, more than Starlette accepts by default (#1083)."""
    job = prepared()
    log_in(client, editor, settings)
    form = form_for(job, parts_of(db_session, job))
    form.update({f"page_{page}_part": "" for page in range(1000, 2200)})

    response = client.post(f"{BASE}/{job.id}/confirm", data=form, follow_redirects=False)

    assert response.status_code == 303, response.text[:300]
    assert db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id)) is not None


def test_score_part_gets_the_score_role_and_no_part_or_tuning(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    score = next(
        p for p in parts if p.instrument_id == instrument(db_session, "Partitur/Direktion").id
    )
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts, **{f"part_{score.id}_part": "3", f"part_{score.id}_tuning": "B"}),
    )

    saved = db_session.scalar(select(ScoreFile).where(ScoreFile.role == ScoreFileRole.SCORE))
    assert saved is not None and saved.part is None and saved.tuning is None


def test_corrected_instrument_and_part_are_saved(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    wrong = next(p for p in parts if p.part == "2")
    tuba = instrument(db_session, "Tuba")
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(
            job,
            parts,
            **{f"part_{wrong.id}_instrument": str(tuba.id), f"part_{wrong.id}_part": "4"},
        ),
    )

    corrected = db_session.scalar(select(ScoreFile).where(ScoreFile.instrument_id == tuba.id))
    assert corrected is not None and corrected.part == "4"


def test_confirmed_correction_becomes_a_synonym(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared(["Titelseite", "Basstrompete 1", "Basstrompete 2"])
    parts = parts_of(db_session, job)
    target = next(p for p in parts if p.pages[0] == 2)
    trumpet = instrument(db_session, "Trompete")
    form = form_for(job, parts, title="Test", **{f"part_{target.id}_instrument": str(trumpet.id)})
    form[f"part_{target.id}_synonym"] = "Basstrompete"
    form[f"part_{target.id}_learn"] = "on"
    log_in(client, editor, settings)

    client.post(f"{BASE}/{job.id}/confirm", data=form)

    learned = db_session.scalar(
        select(InstrumentSynonym).where(InstrumentSynonym.synonym == "Basstrompete")
    )
    assert learned is not None and learned.instrument_id == trumpet.id


def test_no_synonym_without_the_checkbox_and_none_twice(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared(["Titelseite", "Posaune"])
    parts = parts_of(db_session, job)
    target = next(p for p in parts if p.pages[0] == 2)
    form = form_for(job, parts, title="Test")
    form[f"part_{target.id}_synonym"] = "Zugposaune"  # exists as a synonym already
    log_in(client, editor, settings)

    client.post(f"{BASE}/{job.id}/confirm", data=form)
    assert (
        db_session.scalars(
            select(InstrumentSynonym).where(InstrumentSynonym.synonym == "Zugposaune")
        )
        .all()
        .__len__()
        == 1
    )

    other = prepared(["Titelseite", "Posaune"], "zwei.pdf")
    parts = parts_of(db_session, other)
    form = form_for(other, parts, title="Test 2")
    form[f"part_{parts[-1].id}_synonym"] = "zugposaune"
    form[f"part_{parts[-1].id}_learn"] = "on"
    client.post(f"{BASE}/{other.id}/confirm", data=form)

    count = db_session.scalars(
        select(InstrumentSynonym).where(InstrumentSynonym.synonym.ilike("zugposaune"))
    ).all()
    assert len(count) == 1


def test_discarded_parts_and_pages_are_left_out(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    posaune = next(p for p in parts if p.instrument_id == instrument(db_session, "Posaune").id)
    # Read before the confirmation, it deletes the parts
    first_pages = len(next(p for p in parts if p.part == "1").pages)
    form = form_for(job, parts)
    form[f"part_{posaune.id}_discard"] = "on"
    form["page_3_part"] = ""  # the follow-up page of trumpet 1 is dropped
    log_in(client, editor, settings)

    client.post(f"{BASE}/{job.id}/confirm", data=form)

    labels = {f.instrument.name for f in db_session.scalars(select(ScoreFile))}
    assert "Posaune" not in labels
    saved = next(f for f in db_session.scalars(select(ScoreFile)) if f.part == "1")
    assert saved.page_count == first_pages - 1


def test_pages_can_move_between_parts(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    second_trumpet = next(p for p in parts if p.part == "2")
    form = form_for(job, parts)
    form["page_3_part"] = str(second_trumpet.id)  # belongs to trumpet 2 after all
    log_in(client, editor, settings)

    client.post(f"{BASE}/{job.id}/confirm", data=form)

    pages = {f.part: f.page_count for f in db_session.scalars(select(ScoreFile)) if f.part}
    assert pages == {"1": 1, "2": 2}


def test_nothing_is_saved_when_all_parts_are_discarded_or_input_is_wrong(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    everything_gone = form_for(job, parts, **{f"part_{p.id}_discard": "on" for p in parts})
    no_title = form_for(job, parts, title=" ")
    no_instrument = form_for(job, parts, **{f"part_{parts[1].id}_instrument": ""})
    errors = [
        client.post(f"{BASE}/{job.id}/confirm", data=data)
        for data in (everything_gone, no_title, no_instrument)
    ]

    assert [r.status_code for r in errors] == [400, 400, 400]
    assert (
        "mindestens eine" in errors[0].text
        and "Titel" in errors[1].text
        and "Instrument" in errors[2].text
    )
    # Each at its field (#1264); that no part is left is about no single one
    assert [list(refused_fields(r.text)) for r in errors] == [
        [],
        ["title"],
        [f"part_{parts[1].id}_instrument"],
    ]
    assert 'data-nw-refusal="parts-error"' in errors[0].text
    assert db_session.scalar(select(ScoreSet)) is None
    assert db_session.get(ImportJob, job.id) is not None
    assert not (score_set_directory(settings.data_dir, group.id, group.id)).exists()


def test_error_keeps_the_input_in_the_form(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{job.id}/confirm", data=form_for(job, parts, title="", composer="Meine Eingabe")
    )

    assert response.status_code == 400 and "Meine Eingabe" in response.text


def test_taken_archive_number_saves_nothing_and_leaves_no_files(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    make_score_set(db_session, group, "Anderes", archive_number="M-7")
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{job.id}/confirm", data=form_for(job, parts, archive_number="M-7")
    )

    assert response.status_code == 400 and "Archivnummer" in response.text
    assert db_session.get(ImportJob, job.id) is not None
    leftovers = [
        p for p in (settings.data_dir / str(group.id)).rglob("*.pdf") if "imports" not in p.parts
    ]
    assert leftovers == []


def test_parts_can_be_added_to_an_existing_score_set(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    existing = make_score_set(
        db_session, group, "Egerländer Musikantenmarsch", composer="Ernst Mosch"
    )
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts, target=f"set:{existing.id}"),
        follow_redirects=False,
    )

    assert response.headers["location"].startswith(f"/g/beispiel/scores/{existing.id}")
    db_session.refresh(existing)
    assert len(existing.files) == 4
    assert len(db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).all()) == 1


@pytest.fixture
def deleted_after_saving(
    db_connection: Connection, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another session deletes the score set once the import is saved, before its lineup is.

    :param db_connection: Connection with the outer test transaction.
    :param group: Group of the test.
    :param monkeypatch: For the step in between.
    """
    complete = confirm.complete_lineup

    def late(*args: Any, **kwargs: Any) -> None:
        """Deletes the score set, then completes its lineup.

        :param args: Arguments of ``complete_lineup``.
        :param kwargs: Its named arguments.
        """
        with sessionmaker(db_connection, join_transaction_mode="create_savepoint")() as other:
            for score_set in other.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)):
                other.delete(score_set)
            other.commit()
        complete(*args, **kwargs)

    monkeypatch.setattr(confirm, "complete_lineup", late)


@pytest.mark.usefixtures("deleted_after_saving")
def test_a_score_set_deleted_right_after_the_import_is_no_error_page(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    """The import is done and gone, the list of the imports says what happened."""
    job = prepared()
    form = form_for(job, parts_of(db_session, job))
    log_in(client, editor, settings)

    page = client.post(f"{BASE}/{job.id}/confirm", data=form)

    assert page.status_code == 200 and page.url.path == BASE
    assert "nw-toast-warning" in page.text and "Notensatz wurde inzwischen gelöscht" in page.text
    assert db_session.scalars(select(ImportJob.id)).all() == []


@pytest.mark.usefixtures("deleted_after_saving")
def test_api_names_a_score_set_deleted_right_after_the_import(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    prepared,
    db_session: Session,
) -> None:
    """404 like any import that is gone, with a text that tells the difference."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    job = prepared()
    part = next(p for p in parts_of(db_session, job) if p.instrument_id is not None)
    answer = client.post(
        f"/api/v1/g/beispiel/imports/{job.id}/confirm",
        json={
            "title": "Marsch",
            "parts": [{"instrument_id": str(part.instrument_id), "pages": part.pages}],
        },
        headers=bearer(idp.token(sub=editor.oidc_subject, email=editor.email)),
    )
    assert answer.status_code == 404
    detail = answer.json()["detail"]
    assert detail["code"] == "already_done"
    assert "Notensatz wurde inzwischen gelöscht" in detail["message"]


def test_a_part_the_score_set_has_already_is_not_added_twice(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    job = prepared(["Titelseite", "Posaune"])
    parts = parts_of(db_session, job)
    existing = make_score_set(db_session, group, "Test")
    log_in(client, editor, settings)
    form = form_for(job, parts, target=f"set:{existing.id}")
    client.post(f"{BASE}/{job.id}/confirm", data=form)
    again = prepared(["Titelseite", "Posaune"], "zwei.pdf")

    client.post(
        f"{BASE}/{again.id}/confirm",
        data=form_for(again, parts_of(db_session, again), target=f"set:{existing.id}"),
    )

    db_session.refresh(existing)
    assert len(existing.files) == 1  # the same Posaune part came twice and was saved once


def test_existing_piece_is_used_for_a_new_score_set(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    other = make_score_set(
        db_session,
        make_group(db_session, "andere"),
        "Egerländer Musikantenmarsch",
        composer="Ernst Mosch",
    )
    job = prepared()
    db_session.refresh(job)
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts, target=f"piece:{other.piece_id}", title="ignoriert"),
    )

    mine = db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id))
    assert mine.piece_id == other.piece_id


def test_score_set_of_another_group_cannot_be_the_target(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    foreign = make_score_set(db_session, make_group(db_session, "fremd"), "Fremd")
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{job.id}/confirm", data=form_for(job, parts, target=f"set:{foreign.id}")
    )

    assert response.status_code == 400 and "nicht zu dieser Gruppe" in response.text
    assert foreign.files == []


# --- the API ---------------------------------------------------------------------------------


def test_api_review_and_confirm(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    prepared,
    db_session: Session,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    job = prepared()
    base = f"/api/v1/g/beispiel/imports/{job.id}"

    review = client.get(f"{base}/review", headers=headers).json()
    shares = [review["suggestion_confidence"], *(part["confidence"] for part in review["parts"])]
    # Shares are decimal text like every number with decimal places (#1275)
    assert shares == ["0.9", "1.0", "0.9", "1.0", "1.0"]
    preview = client.get(f"{base}/pages/1/preview.png", headers=headers)
    confirmed = client.post(
        f"{base}/confirm",
        json={
            "title": review["suggested_title"],
            "composer": review["suggested_composer"],
            "archive_number": "A-9",
            "parts": [
                {
                    "instrument_id": p["instrument_id"],
                    "part": p["part"],
                    "tuning": p["tuning"],
                    "pages": p["pages"],
                }
                for p in review["parts"]
            ],
        },
        headers=headers,
    )

    assert review["suggested_title"] == "Egerländer Musikantenmarsch"
    assert [p["pages"] for p in review["parts"]][:2] == [[1], [2, 3]]
    assert any(i["name"] == "Posaune" for i in review["instruments"])
    assert preview.status_code == 200 and preview.content.startswith(b"\x89PNG")
    assert confirmed.status_code == 201
    saved = db_session.get(ScoreSet, confirmed.json()["score_set_id"])
    assert saved.archive_number == "A-9" and len(saved.files) == 4
    assert client.get(f"{base}/review", headers=headers).status_code == 404  # the import is gone


def test_api_confirm_takes_the_parts_of_the_review(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    prepared,
    db_session: Session,
) -> None:
    """The parts of the review go into the confirmation as they came."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    job = prepared()
    base = f"/api/v1/g/beispiel/imports/{job.id}"

    review = client.get(f"{base}/review", headers=headers).json()
    trumpets = [p for p in review["parts"] if p["part"] in ("1", "2")]
    confirmed = client.post(
        f"{base}/confirm",
        json={
            "title": "Marsch",
            "parts": [
                {
                    "instrument_id": p["instrument_id"],
                    "part": p["part"],
                    "tuning": p["tuning"],
                    "pages": p["pages"],
                }
                for p in trumpets
            ],
        },
        headers=headers,
    )

    assert [p["part"] for p in trumpets] == ["1", "2"]
    assert confirmed.status_code == 201
    saved = db_session.get(ScoreSet, confirmed.json()["score_set_id"])
    assert sorted(f.part for f in saved.files) == ["1", "2"]


def test_api_confirm_rejects_bad_input(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    prepared,
    db_session: Session,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    job = prepared()
    base = f"/api/v1/g/beispiel/imports/{job.id}"

    response = client.post(
        f"{base}/confirm",
        json={"title": "X", "parts": [{"instrument_id": None, "pages": [1]}]},
        headers=headers,
    )
    page_outside = client.post(
        f"{base}/confirm",
        json={
            "title": "X",
            "parts": [{"instrument_id": str(instrument(db_session, "Tuba").id), "pages": [99]}],
        },
        headers=headers,
    )

    assert response.status_code == 422 and page_outside.status_code == 422
    assert "99" in page_outside.json()["detail"]["message"]
    assert db_session.scalar(select(ScoreSet)) is None


# --- target score set (#165) ---------------------------------------------------------------


def test_chosen_target_is_offered_first_and_preselected(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    unrelated = make_score_set(db_session, group, "Böhmischer Traum")
    job = prepared()
    job.target_score_set_id = unrelated.id
    db_session.commit()
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{job.id}").text

    chosen = f'<option value="set:{unrelated.id}" selected>'
    assert chosen in page
    assert 'id="target-search"' in page and f"{BASE}/{job.id}/targets" in page


def test_without_target_or_suggestion_a_new_piece_is_preselected(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    job.suggested_piece_id = None
    db_session.commit()
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{job.id}").text

    assert '<option value="" selected>Neues Stück anlegen' in page


def test_search_finds_any_score_set_of_the_group_and_nothing_else(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    make_score_set(db_session, group, "Böhmischer Traum", composer="Norbert Gälle")
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    make_score_set(db_session, other, "Böhmischer Zauber")
    job = prepared()
    log_in(client, editor, settings)

    hit = client.get(f"{BASE}/{job.id}/targets", params={"q": "boehmischer"})
    miss = client.get(f"{BASE}/{job.id}/targets", params={"q": "zzzzqqq"})

    assert hit.status_code == 200
    assert "Böhmischer Traum" in hit.text and "Böhmischer Zauber" not in hit.text
    assert hit.text.index("Böhmischer Traum") < hit.text.index("Neues Stück anlegen")
    assert "Kein Notensatz gefunden" in miss.text and "Neues Stück anlegen" in miss.text


def test_search_is_for_editors_only(
    client: TestClient, settings: Settings, db_session: Session, group: Group, prepared
) -> None:
    job = prepared()
    member = make_user(db_session, "Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(f"{BASE}/{job.id}/targets").status_code == 403


def test_api_review_offers_the_chosen_target_and_confirm_accepts_any_set(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    target = make_score_set(db_session, group, "Böhmischer Traum")
    job = prepared()
    job.target_score_set_id = target.id
    db_session.commit()

    review = client.get(f"/api/v1/g/beispiel/imports/{job.id}/review", headers=headers).json()

    assert review["job"]["target_score_set_id"] == str(target.id)
    assert review["target_score_sets"][0]["id"] == str(target.id)


def test_confirm_recalculates_the_status_of_a_set_with_lineup(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    existing = make_score_set(
        db_session, group, "Egerländer Musikantenmarsch", composer="Ernst Mosch"
    )
    set_lineup(
        db_session, existing, [LineupInput(instrument(db_session, "Trompete").id, "B", ("1", "2"))]
    )
    assert existing.status is ScoreSetStatus.MISSING
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts, target=f"set:{existing.id}"),
        follow_redirects=False,
    )

    db_session.refresh(existing)
    assert existing.status is ScoreSetStatus.COMPLETE


def test_a_part_can_be_joined_to_the_part_before(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    parts = parts_of(db_session, job)
    first_trumpet = next(p for p in parts if p.part == "1")
    second_trumpet = next(p for p in parts if p.part == "2")
    form = form_for(job, parts)
    # The editor says trumpet 2 is only the next page(s) of trumpet 1
    form[f"part_{second_trumpet.id}_merge"] = "on"
    # Read before the confirmation, it deletes the parts
    pages = len(first_trumpet.pages) + len(second_trumpet.pages)
    log_in(client, editor, settings)

    response = client.post(f"{BASE}/{job.id}/confirm", data=form, follow_redirects=False)

    assert response.status_code == 303
    files = [f for f in db_session.scalars(select(ScoreFile)) if f.part]
    assert [(f.part, f.page_count) for f in files] == [("1", pages)]


def test_joined_parts_chain_to_the_first_part_that_is_not_joined(
    client: TestClient, settings: Settings, editor: User, prepared, db_session: Session
) -> None:
    job = prepared()
    parts = [p for p in parts_of(db_session, job) if p.instrument_id is not None]
    form = form_for(job, parts)
    for later in parts[1:]:
        form[f"part_{later.id}_merge"] = "on"
    # Read before the confirmation, it deletes the parts
    pages = sum(len(p.pages) for p in parts)
    log_in(client, editor, settings)

    response = client.post(f"{BASE}/{job.id}/confirm", data=form, follow_redirects=False)

    assert response.status_code == 303
    files = list(db_session.scalars(select(ScoreFile)))
    assert [f.page_count for f in files] == [pages]


def test_confirming_a_gone_import_leads_to_the_list(
    client: TestClient, settings: Settings, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The browser shows the answer to the second click, by then the import is a score set."""
    group = make_group(db_session, "beispiel")
    group.enabled_modules = ["noten", "import"]
    db_session.commit()
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    job = create_job(
        db_session, settings, group.id, user.id, "a.pdf", io.BytesIO(shared_resources_pdf(1))
    )
    job.status, job.page_count = ImportJobStatus.DONE, 1
    db_session.commit()
    monkeypatch.setattr("tutti.modules.importer.confirm.lock_job", lambda db, job: None)
    log_in(client, user, settings)

    answer = client.post(f"{BASE}/{job.id}/confirm", data=form_for(job, []), follow_redirects=False)

    assert (answer.status_code, answer.headers["location"]) == (303, BASE)
    assert "inzwischen bestätigt oder gelöscht" in client.get(BASE).text


def test_confirm_can_return_to_the_imports(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    """The second button saves the score set and leads back to the imports (#253)."""
    job = prepared()
    parts = parts_of(db_session, job)
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{job.id}/confirm",
        data={**form_for(job, parts, archive_number="M-8"), "after": "imports"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/admin/imports"
    assert db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id)) is not None


def test_review_offers_both_ways_after_confirming(
    client: TestClient, settings: Settings, editor: User, prepared
) -> None:
    """The review names both targets, the score set first so Enter keeps opening it."""
    job = prepared()
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{job.id}").text

    assert page.index('value="score_set"') < page.index('value="imports"')
    assert "Anlegen und weiter importieren" in page
    # The first "after" button is the hidden duplicate Enter triggers, not the visible one
    buttons = re.findall(r"<button[^>]*name=\"after\"[^>]*>", page)
    assert 'aria-hidden="true"' in buttons[0] and 'value="score_set"' in buttons[0]
    assert "btn-primary" not in buttons[0]
    assert "btn-primary" in buttons[-1] and 'value="score_set"' in buttons[-1]
    primary = page.index('btn btn-primary" name="after"')
    assert primary > page.index("Anlegen und weiter importieren")


def shared_resources_pdf(
    pages: int,
    page_content: str = "q /Fm{number} Do Q",
    extra_forms: dict[str, bytes] | None = None,
) -> bytes:
    """Builds a PDF whose pages share one resource dictionary listing a large form per page.

    :param pages: Number of pages, each with its own form ``/Fm<n>``.
    :param page_content: Content of every page, ``{number}`` is the page index.
    :param extra_forms: Further forms without resources of their own, by name without slash.
    """
    writer = PdfWriter()
    forms = DictionaryObject()
    for number in range(pages):
        form = DecodedStreamObject()
        form.set_data(b"0 0 m 10 10 l S\n" + b"%" + bytes([65 + number]) * 50_000 + b"\n")
        form[NameObject("/Type")] = NameObject("/XObject")
        form[NameObject("/Subtype")] = NameObject("/Form")
        form[NameObject("/BBox")] = ArrayObject(
            [FloatObject(0), FloatObject(0), FloatObject(10), FloatObject(10)]
        )
        forms[NameObject(f"/Fm{number}")] = writer._add_object(form)
    for name, data in (extra_forms or {}).items():
        form = DecodedStreamObject()
        form.set_data(data)
        form[NameObject("/Type")] = NameObject("/XObject")
        form[NameObject("/Subtype")] = NameObject("/Form")
        form[NameObject("/BBox")] = ArrayObject(
            [FloatObject(0), FloatObject(0), FloatObject(10), FloatObject(10)]
        )
        forms[NameObject(f"/{name}")] = writer._add_object(form)
    resources = writer._add_object(DictionaryObject({NameObject("/XObject"): forms}))
    for number in range(pages):
        page = writer.add_blank_page(width=100, height=100)
        content = DecodedStreamObject()
        content.set_data(page_content.format(number=number).encode())
        page[NameObject("/Contents")] = writer._add_object(content)
        page[NameObject("/Resources")] = resources
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_cut_pages_drops_the_forms_of_other_pages(tmp_path: Path) -> None:
    """A part cut from a collection with shared resources keeps only what its pages draw."""
    source = io.BytesIO(shared_resources_pdf(6))
    target = tmp_path / "stimme.pdf"

    _checksum, size, page_count = cut_pages(source, [2, 3], target)

    assert page_count == 2
    assert size < 2 * 50_000 + 20_000
    reader = PdfReader(target)
    drawn = [sorted(page["/Resources"]["/XObject"].keys()) for page in reader.pages]
    assert drawn == [["/Fm1"], ["/Fm2"]]


def test_cut_pages_keeps_what_a_form_without_resources_draws(tmp_path: Path) -> None:
    """A form without resources of its own draws from the page, its scans stay with the part."""
    source = io.BytesIO(
        shared_resources_pdf(
            3, "q /Wrap{number} Do Q", {f"Wrap{n}": f"/Fm{n} Do".encode() for n in range(3)}
        )
    )
    target = tmp_path / "stimme.pdf"

    cut_pages(source, [2], target)

    page = PdfReader(target).pages[0]
    assert sorted(page["/Resources"]["/XObject"].keys()) == ["/Fm1", "/Wrap1"]


def test_cut_pages_keeps_all_resources_when_nothing_drawn_is_found(tmp_path: Path) -> None:
    """Without any ``Do`` (a damaged stream, for example) nothing is dropped."""
    source = io.BytesIO(shared_resources_pdf(3, "q Q"))
    target = tmp_path / "stimme.pdf"

    cut_pages(source, [1], target)

    page = PdfReader(target).pages[0]
    assert sorted(page["/Resources"]["/XObject"].keys()) == ["/Fm0", "/Fm1", "/Fm2"]


def shape_of_lineup(db: Session, score_set: ScoreSet) -> dict[tuple[str, str | None], list[str]]:
    """Describes the lineup of a score set by instrument name and tuning.

    :param db: Database session.
    :param score_set: The score set.
    :return: Parts of each line.
    """
    db.refresh(score_set)
    return {(e.instrument.name, e.tuning): list(e.parts) for e in score_set.lineup}


def test_confirm_merges_the_lineup_of_an_existing_set(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    existing = make_score_set(
        db_session, group, "Egerländer Musikantenmarsch", composer="Ernst Mosch"
    )
    flugel, tuba = instrument(db_session, "Flügelhorn"), instrument(db_session, "Tuba")
    set_lineup(
        db_session,
        existing,
        [LineupInput(flugel.id, "B", ("1", "2")), LineupInput(tuba.id, "B", ("1", "2", "3"))],
    )
    job = prepared()
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts_of(db_session, job), target=f"set:{existing.id}"),
        follow_redirects=False,
    )

    lines = shape_of_lineup(db_session, existing)
    # New instruments are added, rows kept on purpose (nothing imported for them) stay as they are
    assert lines[("Trompete", "B")] == ["1", "2"]
    assert "Posaune" in {name for name, _ in lines}
    assert lines[("Flügelhorn", "B")] == ["1", "2"]
    assert lines[("Tuba", "B")] == ["1", "2", "3"]
    assert existing.status is ScoreSetStatus.INCOMPLETE
    overview = parts_overview(existing, existing.files, [])
    assert "Sonstiges" not in [group.title for group in overview.groups]


def test_confirm_gives_a_new_set_its_lineup_from_the_files(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    job = prepared()
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts_of(db_session, job)),
        follow_redirects=False,
    )

    created = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).one()
    lines = shape_of_lineup(db_session, created)
    assert lines[("Trompete", "B")] == ["1", "2"]
    assert "Posaune" in {name for name, _ in lines}
    assert created.status is ScoreSetStatus.COMPLETE


def test_confirm_leaves_a_gap_of_an_untouched_row_alone(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    existing = make_score_set(db_session, group, "Egerländer Musikantenmarsch")
    flugel = instrument(db_session, "Flügelhorn")
    set_lineup(db_session, existing, [LineupInput(flugel.id, "B", ("1", "3"))])
    for number in (1, 3):
        add_file(db_session, existing, "Flügelhorn", number, "B")
    job = prepared()
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts_of(db_session, job), target=f"set:{existing.id}"),
        follow_redirects=False,
    )

    lines = shape_of_lineup(db_session, existing)
    assert lines[("Flügelhorn", "B")] == ["1", "3"]
    assert lines[("Trompete", "B")] == ["1", "2"]
    # The gap in the Flügelhorn row is wanted: every listed part is there, nothing is missing
    assert existing.status is ScoreSetStatus.COMPLETE


def test_confirm_into_a_set_without_lineup_keeps_it_empty(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    existing = make_score_set(db_session, group, "Egerländer Musikantenmarsch")
    status_before = existing.status
    job = prepared()
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts_of(db_session, job), target=f"set:{existing.id}"),
        follow_redirects=False,
    )

    assert shape_of_lineup(db_session, existing) == {}
    assert existing.status is status_before


@pytest.mark.parametrize(
    "error", [LineupError("too long"), IntegrityError("INSERT", {}, Exception("duplicate"))]
)
def test_confirm_survives_a_lineup_that_cannot_be_completed(
    client: TestClient,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    """The import is gone by then, so an error page would only send the editor back for nothing."""
    existing = make_score_set(db_session, group, "Egerländer Musikantenmarsch")
    set_lineup(
        db_session, existing, [LineupInput(instrument(db_session, "Tuba").id, "B", ("1", "2"))]
    )
    job = prepared()
    log_in(client, editor, settings)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr("tutti.modules.importer.confirm.merge_lineup_from_files", broken)

    response = client.post(
        f"{BASE}/{job.id}/confirm",
        data=form_for(job, parts_of(db_session, job), target=f"set:{existing.id}"),
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.refresh(existing)
    assert len(existing.files) == 4


def test_api_confirm_of_a_gone_import_is_not_found(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    prepared,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """400 would tell the app that the import is still there for another try."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    job = prepared()
    monkeypatch.setattr("tutti.modules.importer.confirm.lock_job", lambda db, job: None)

    answer = client.post(
        f"/api/v1/g/beispiel/imports/{job.id}/confirm",
        json={"title": "Marsch", "parts": []},
        headers=bearer(idp.token(sub=editor.oidc_subject, email=editor.email)),
    )

    assert answer.status_code == 404
    assert "inzwischen bestätigt oder gelöscht" in answer.json()["detail"]["message"]


def test_api_confirm_into_an_existing_set_merges_the_lineup(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    editor: User,
    group: Group,
    prepared,
    db_session: Session,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    existing = make_score_set(db_session, group, "Egerländer Musikantenmarsch")
    set_lineup(
        db_session, existing, [LineupInput(instrument(db_session, "Flügelhorn").id, "B", ("1",))]
    )
    job = prepared()
    base = f"/api/v1/g/beispiel/imports/{job.id}"
    review = client.get(f"{base}/review", headers=headers).json()

    confirmed = client.post(
        f"{base}/confirm",
        json={
            "target_score_set_id": str(existing.id),
            "parts": [
                {
                    "instrument_id": p["instrument_id"],
                    "part": p["part"],
                    "tuning": p["tuning"],
                    "pages": p["pages"],
                }
                for p in review["parts"]
                if p["instrument_id"]
            ],
        },
        headers=headers,
    )

    assert confirmed.status_code == 201
    lines = shape_of_lineup(db_session, existing)
    assert lines[("Trompete", "B")] == ["1", "2"] and ("Flügelhorn", "B") in lines
    assert "Posaune" in {name for name, _ in lines}
    assert existing.status is ScoreSetStatus.INCOMPLETE
