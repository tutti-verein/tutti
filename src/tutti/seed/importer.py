# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finished import jobs for the demo: a stack of new parts and a forScore setlist for review.

The PDF holds one page per part with a header the recognition reads from the text layer, so no
Tesseract is needed. The jobs run through ``process_job`` like in the worker and end as "Fertig"
on the import page; confirming them is left to the visitor. During the nightly reset the import
worker of the app runs as well; whoever locks a queued job first processes it.

The forScore setlist export (#390) is invented like everything else: a separator, two parts with
key, time signature and tempo, and a line whose PDF is missing. It leaves a draft setlist with
hint lines and two jobs whose review shows the fields from forScore.
"""

import io
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.forscore import SetlistExport, encode_key, join_composer, read_setlist_export
from tutti.models import Group, ImportJob, ImportJobStatus, User
from tutti.models.base import utc_now
from tutti.modules.importer.forscore_upload import import_setlist_export
from tutti.modules.importer.service import count_finished, create_job, process_job
from tutti.musical_keys import MusicalKey
from tutti.seed.members import SUBJECT_PREFIX
from tutti.seed.samples import forscore_export, part_pdf, parts_pdf

# Title on every page; the piece is not in the archive yet
IMPORT_TITLE = "Festmarsch für Beispielstadt"
IMPORT_HEADERS = [
    "Partitur",
    "Flöte 1",
    "Klarinette in B 1",
    "Klarinette in B 2",
    "Trompete in B 1",
    "Tenorhorn 1",
    "Posaune",
    "Tuba",
]

# An invented forScore setlist: name, then per PDF its name, title (with the part, as musicians
# name them in forScore), composer field, label, page header, genre, tempo, time signature, key
FORSCORE_SETLIST = "Frühjahrskonzert aus forScore"
FORSCORE_PIECES = [
    (
        "Beispielmarsch Trompete 1.pdf",
        "Beispielmarsch Trompete 1",
        join_composer("Erika Muster", "Max Beispiel"),
        "Trompete",
        "Trompete in B 1",
        "Marsch",
        116,
        "2/4",
        "Bb",
    ),
    (
        "Polka aus Musterhausen Tenorhorn 1.pdf",
        "Polka aus Musterhausen Tenorhorn 1",
        "Hans Beispiel",
        "Tenorhorn",
        "Tenorhorn 1",
        "Polka",
        132,
        "2/4",
        "Eb",
    ),
]
# A line whose PDF the musician did not export
FORSCORE_MISSING = "Abendlied"


def seed_import(db: Session, settings: Settings, group: Group) -> None:
    """Uploads and processes one import job, which then waits for review.

    :param db: Database session; ``create_job``, ``process_job`` and this function commit.
    :param settings: Settings naming the file store.
    :param group: The demo group, committed.
    :raises JobFailedError: When the recognition fails; the job is then marked as failed.
    """
    # The first invented member is the Notenwart (members.MEMBERS), the job runs in their name
    editor_id = db.scalar(
        select(User.id).where(User.oidc_subject == f"{SUBJECT_PREFIX}{group.slug}:0")
    )
    content = parts_pdf(IMPORT_HEADERS, IMPORT_TITLE)
    job_id = create_job(
        db, settings, group.id, editor_id, "Neue Noten Festmarsch.pdf", io.BytesIO(content)
    ).id
    run_job(db, settings, job_id)
    seed_forscore_import(db, settings, group, editor_id)


def seed_forscore_import(
    db: Session, settings: Settings, group: Group, editor_id: uuid.UUID
) -> None:
    """Uploads an invented forScore setlist export and processes its jobs.

    :param db: Database session; the upload and every job commit.
    :param settings: Settings naming the file store.
    :param group: The demo group, committed.
    :param editor_id: The Notenwart the upload runs in the name of.
    :raises JobFailedError: When a job fails; it is then marked as failed.
    """
    outcome = import_setlist_export(
        db, settings, group.id, editor_id, read_setlist(FORSCORE_SETLIST)
    )
    for job in outcome.jobs:
        run_job(db, settings, job.id)


def read_setlist(name: str) -> SetlistExport:
    """Builds and reads the invented forScore export, the way the upload reads a file.

    :param name: Name of the setlist.
    :return: The read export.
    """
    files = [
        (
            path,
            {
                "title": title,
                "composer": composer,
                "labels": label,
                "genre": genre,
                "bpm": bpm,
                "signature": signature,
                "key": encode_key(MusicalKey.from_code(key)),
                "difficulty": 2,
            },
            part_pdf(header, title, pages=1),
        )
        for path, title, composer, label, header, genre, bpm, signature, key in FORSCORE_PIECES
    ]
    lines = [
        {"Title": "Erster Teil", "FilePath": "", "Identifier": "fs-0", "Placeholder": 1},
        *(
            {"Title": title, "FilePath": path, "Identifier": f"fs-{number}"}
            for number, (path, title, *_) in enumerate(FORSCORE_PIECES, start=1)
        ),
        {"Title": FORSCORE_MISSING, "FilePath": "Abendlied.pdf", "Identifier": "fs-9"},
    ]
    return read_setlist_export(forscore_export(lines, files), name)


def run_job(db: Session, settings: Settings, job_id: uuid.UUID) -> None:
    """Processes one queued job like the worker, unless the worker of the app took it already.

    :param db: Database session; commits.
    :param settings: Settings naming the file store.
    :param job_id: The queued job.
    :raises JobFailedError: When the recognition fails; the job is then marked as failed.
    """
    job = db.scalar(
        select(ImportJob)
        .where(ImportJob.id == job_id, ImportJob.status == ImportJobStatus.QUEUED)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return  # the worker of the app took it and processes it as any other job
    job.status, job.started_at, job.attempts = ImportJobStatus.RUNNING, utc_now(), 1
    try:
        process_job(db, settings, job)
    except Exception:
        db.rollback()
        job.status, job.message = ImportJobStatus.FAILED, "Die Verarbeitung ist fehlgeschlagen."
        job.finished_at = utc_now()
        db.commit()
        raise
    job.status, job.progress, job.message = ImportJobStatus.DONE, 100, "Fertig"
    job.finished_at = utc_now()
    db.commit()
    count_finished(db, job)
    db.commit()
