# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the fair import queue: groups take turns, a limit per group, positions per group."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_import_jobs import (  # noqa: F401 - pytest fixtures shared with the queue tests
    editor,
    factory,
    fake_ocr,
    group,
    queue,
)
from tutti.config import Settings
from tutti.models import Group, ImportJob, ImportJobStatus, Role, User
from tutti.modules.importer.service import claim_next, queue_positions


def _other_group(db: Session) -> tuple[Group, User]:
    """Creates a second group with the import switched on and an editor.

    :param db: Database session of the test.
    :return: The group and its editor.
    """
    other = make_group(db, "musterhausen")
    other.enabled_modules = ["noten", "import"]
    user = make_user(db, "Notenwart Musterhausen")
    add_member(db, other, user, Role.EDITOR)
    db.commit()
    return other, user


def _serve(factory: sessionmaker[Session], limit: int = 0) -> ImportJob | None:  # noqa: F811
    """Claims the next job like a worker and finishes it at once.

    :param factory: Session factory inside the test transaction.
    :param limit: ``IMPORT_MAX_RUNNING_PER_GROUP``.
    :return: The job, ``None`` when none may start.
    """
    with factory() as db:
        job = claim_next(db, limit)
        if job is not None:
            job.status = ImportJobStatus.DONE
            db.commit()
        return job


def test_big_upload_of_one_group_does_not_hold_up_another(
    db_session: Session,
    factory: sessionmaker[Session],  # noqa: F811
    settings: Settings,
    group: Group,  # noqa: F811
    editor: User,  # noqa: F811
) -> None:
    big = [queue(db_session, settings, group, editor, f"{n}.pdf") for n in range(4)]
    other, other_editor = _other_group(db_session)
    late = queue(db_session, settings, other, other_editor, "spaet.pdf")

    served = [_serve(factory).id for _ in range(5)]

    # The other group waits for at most one job of the big upload
    assert served == [big[0].id, late.id, big[1].id, big[2].id, big[3].id]
    assert _serve(factory) is None


def test_group_without_a_recent_job_goes_first(
    db_session: Session,
    factory: sessionmaker[Session],  # noqa: F811
    settings: Settings,
    group: Group,  # noqa: F811
    editor: User,  # noqa: F811
) -> None:
    queue(db_session, settings, group, editor, "1.pdf")
    assert _serve(factory) is not None
    older = queue(db_session, settings, group, editor, "2.pdf")
    other, other_editor = _other_group(db_session)
    newer = queue(db_session, settings, other, other_editor, "3.pdf")

    assert _serve(factory).id == newer.id
    assert _serve(factory).id == older.id


def test_limit_of_running_jobs_per_group(
    db_session: Session,
    factory: sessionmaker[Session],  # noqa: F811
    settings: Settings,
    group: Group,  # noqa: F811
    editor: User,  # noqa: F811
) -> None:
    first = queue(db_session, settings, group, editor, "1.pdf")
    queue(db_session, settings, group, editor, "2.pdf")
    with factory() as db:
        assert claim_next(db, 1).id == first.id  # stays running

    with factory() as db:
        assert claim_next(db, 1) is None  # the group has its one running job
    other, other_editor = _other_group(db_session)
    waiting = queue(db_session, settings, other, other_editor, "3.pdf")
    with factory() as db:
        assert claim_next(db, 1).id == waiting.id
    # Without a limit a second worker may take the next job of the same group
    with factory() as db:
        assert claim_next(db, 0) is not None


def test_queue_position_counts_only_the_own_group(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    editor: User,  # noqa: F811
    client: TestClient,
) -> None:
    other, other_editor = _other_group(db_session)
    queue(db_session, settings, other, other_editor, "fremd.pdf")
    first = queue(db_session, settings, group, editor, "1.pdf")
    second = queue(db_session, settings, group, editor, "2.pdf")

    assert queue_positions(db_session, group.id) == {first.id: 1, second.id: 2}

    log_in(client, editor, settings)
    page = client.get("/g/beispiel/admin/imports/jobs").text
    assert "Platz 2 in der Warteschlange" in page
    assert "Platz 3" not in page
