# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools of the import assistant (#861).

Covers ``list_imports``, ``get_import``, ``review_import``, ``confirm_import`` and
``delete_import`` of ``import_tools.py`` against the real API: dry runs write nothing, the real
run writes, an unfinished or running job is refused with 409, a member gets 403 and a job of
another group is a 404. Jobs are inserted directly, the upload stays in the app.
"""

# ruff: noqa: F811
import io
import uuid
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp
from tests.factories import make_group
from tests.test_import_recognition import text_pdf
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.models import Group, ImportJob, ImportJobStatus, Role, ScoreSet
from tutti.modules.importer.service import create_job, run_one

GROUP = {"group": "beispielstadt"}


def make_job(
    db: Session, group: Group, status: ImportJobStatus = ImportJobStatus.DONE
) -> ImportJob:
    """Inserts an import job of a group.

    :param db: Database session, committed at the end.
    :param group: Group owning the job.
    :param status: State of the job.
    :return: The job.
    """
    job = ImportJob(
        group_id=group.id,
        filename="marsch.pdf",
        stored_name=f"{uuid.uuid4()}.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
        status=status,
        suggested_title="Alter Kamerad",
    )
    db.add(job)
    db.commit()
    return job


def test_list_get_and_review(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Jobs are listed and read; the review of a queued job is 409, of a done one the data."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["noten", "import"]
    member(db_session, group, Role.EDITOR, extra_roles=())
    done = make_job(db_session, group)
    queued = make_job(db_session, group, ImportJobStatus.QUEUED)
    with mcp_client(app, settings, db_session, idp) as client:
        listing = run(client, idp, "list_imports", GROUP)
        one = run(client, idp, "get_import", {**GROUP, "job_id": str(done.id)})
        review = run(client, idp, "review_import", {**GROUP, "job_id": str(done.id)})
        early = call_tool(client, token(idp), "review_import", {**GROUP, "job_id": str(queued.id)})
    assert listing["count"] == 2
    assert one["filename"] == "marsch.pdf"
    assert review["suggested_title"] == "Alter Kamerad" and review["instruments"]
    assert "409" in error_text(early)


def test_confirm_dry_run_and_write(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    db_connection: Connection,
    idp: FakeIdp,
    tmp_path: Path,
) -> None:
    """A real job is reviewed and confirmed: the dry run saves nothing, the call makes the set."""
    group = make_group(db_session, "beispielstadt")
    group.enabled_modules = ["noten", "import"]
    membership = member(db_session, group, Role.EDITOR, extra_roles=())
    source = text_pdf(
        tmp_path / "satz.pdf", ["Partitur\nAlter Kamerad\nKomp.: Carl Teike", "Trompete in B 1"]
    )
    job = create_job(
        db_session,
        settings,
        group.id,
        membership.user_id,
        "satz.pdf",
        io.BytesIO(source.read_bytes()),
    )
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    run_one(factory, settings)
    db_session.refresh(job)
    with mcp_client(app, settings, db_session, idp) as client:
        review = run(client, idp, "review_import", {**GROUP, "job_id": str(job.id)})
        parts = [
            {"instrument_id": p["instrument_id"], "part": p["part"], "pages": p["pages"]}
            for p in review["parts"]
        ]
        args = {
            **GROUP,
            "job_id": str(job.id),
            "data": {"title": "Alter Kamerad", "parts": parts},
        }
        plan = run(client, idp, "confirm_import", args)
        assert plan["written"] is False and plan["would_confirm"]["title"] == "Alter Kamerad"
        assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 0
        bad = call_tool(
            client,
            token(idp),
            "confirm_import",
            {**args, "data": {"title": "Alter Kamerad", "parts": []}, "dry_run": False},
        )
        done = run(client, idp, "confirm_import", {**args, "dry_run": False})
    assert "400" in error_text(bad)
    assert done["written"] is True and done["score_set_id"]
    assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 1


def test_delete_import_refuses_running_and_member(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A running job is 409, the dry run names a finished one, a member and a foreign job fail."""
    group = make_group(db_session, "beispielstadt")
    other = make_group(db_session, "musterhausen")
    other.enabled_modules = ["noten", "import"]
    group.enabled_modules = ["noten", "import"]
    member(db_session, group, Role.EDITOR, extra_roles=())
    member(db_session, group, Role.MEMBER, subject=OTHER_SUBJECT, extra_roles=())
    done = make_job(db_session, group)
    running = make_job(db_session, group, ImportJobStatus.RUNNING)
    foreign = make_job(db_session, other)
    with mcp_client(app, settings, db_session, idp) as client:
        busy = call_tool(client, token(idp), "delete_import", {**GROUP, "job_id": str(running.id)})
        not_mine = call_tool(
            client, token(idp), "delete_import", {**GROUP, "job_id": str(foreign.id)}
        )
        plan = run(client, idp, "delete_import", {**GROUP, "job_id": str(done.id)})
        assert plan["would_delete"]["id"] == str(done.id)
        assert db_session.get(ImportJob, done.id) is not None
        removed = run(
            client, idp, "delete_import", {**GROUP, "job_id": str(done.id), "dry_run": False}
        )
        refused = call_tool(client, token(idp, OTHER_SUBJECT), "list_imports", GROUP)
    assert "409" in error_text(busy)
    assert "404" in error_text(not_mine)
    assert removed["written"] is True
    db_session.expire_all()
    assert db_session.get(ImportJob, done.id) is None
    assert "403" in error_text(refused)
