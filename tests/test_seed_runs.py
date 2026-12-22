# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for runs of the demo seed that need an empty database or a broken step.

``tests/test_seed.py`` checks the seeded data, built once for its module; these tests run the seed
themselves (#564).
"""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group
from tests.test_seed import count
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    Group,
    ImportJob,
    ImportJobStatus,
    Piece,
    ScoreSet,
)
from tutti.seed import GROUPS, seed


@pytest.fixture
def empty_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lets the seed create each group without its content: the group row and nothing else.

    For the tests of which groups and which pieces ``seed`` creates. Building the content of all
    three groups took 20 s per test and proves nothing about that choice (#781); the content is
    checked once in ``tests/test_seed.py``.

    :param monkeypatch: Replaces ``seed_group`` and ``try_import`` in ``tutti.seed``.
    """

    def empty_group(
        db: Session, settings: Settings, slug: str, name: str, pieces: list[Piece], number: int
    ) -> Group:
        """Creates only the group, like ``seed_group`` returns it.

        :param db: Database session.
        :param settings: Unused.
        :param slug: Slug of the new group.
        :param name: Display name of the new group.
        :param pieces: Unused.
        :param number: Unused.
        :return: The new group.
        """
        return make_group(db, slug, name)

    monkeypatch.setattr("tutti.seed.seed_group", empty_group)
    # The import of the full groups has nothing to import into an empty group
    monkeypatch.setattr("tutti.seed.try_import", lambda *args, **kwargs: None)


def only_group(monkeypatch: pytest.MonkeyPatch, slug: str) -> None:
    """Lets the seed know only one of its groups, so a test builds one group's content, not three.

    The failure tests need real content (files, an import job) but not all three groups (#781).

    :param monkeypatch: Replaces ``GROUPS`` in ``tutti.seed``.
    :param slug: Slug of the group that remains.
    """
    monkeypatch.setattr("tutti.seed.GROUPS", [group for group in GROUPS if group[0] == slug])


@pytest.mark.usefixtures("empty_groups")
def test_seed_only_adds_missing_groups(db_session: Session, settings: Settings) -> None:
    """An existing group is skipped, the German and the English pieces are created once."""
    make_group(db_session, "musterhausen", "Brassband Musterhausen")

    assert seed(db_session, settings) == 2
    assert count(db_session, Piece) == 10


@pytest.mark.usefixtures("empty_groups")
def test_seed_creates_pieces_only_in_the_languages_it_needs(
    db_session: Session, settings: Settings
) -> None:
    """With only a German group missing, no English pieces are created (#576)."""
    make_group(db_session, "musterhausen", "Brassband Musterhausen")
    make_group(db_session, "exampleton", "Exampleton Community Band")

    assert seed(db_session, settings) == 1
    titles = set(db_session.scalars(select(Piece.title)))
    assert len(titles) == 5
    assert "March of the Rehearsal Rascals" not in titles


def test_failed_seed_leaves_no_half_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure late in the seed rolls everything back and removes the files it wrote."""
    only_group(monkeypatch, "musterhausen")

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unexpected error after the files are written."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.seed_history", broken)

    with pytest.raises(RuntimeError):
        seed(db_session, settings)

    assert count(db_session, Group) == 0
    assert count(db_session, ScoreSet) == 0
    assert not any(path.is_file() for path in settings.data_dir.rglob("*.pdf"))


@pytest.mark.usefixtures("empty_groups")
def test_failed_seed_removes_the_files_of_every_new_group(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files of all groups created so far go, not only those of the failing one."""
    store = file_store(settings)
    group_ids: list[object] = []

    def group_with_file(
        db: Session, settings: Settings, slug: str, name: str, pieces: list[Piece], number: int
    ) -> Group:
        """Creates the group and writes one file below its id, like the real seed does."""
        group = make_group(db, slug, name)
        group_ids.append(group.id)
        staged = settings.data_dir / f"staged-{slug}"
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"%PDF-1.4 demo")
        store.save(f"{group.id}/part.pdf", staged)
        return group

    def broken(*args: object, **kwargs: object) -> None:
        """Fails after both groups wrote their files."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.seed_group", group_with_file)
    monkeypatch.setattr("tutti.seed.seed_history", broken)

    with pytest.raises(RuntimeError):
        seed(db_session, settings)

    assert len(group_ids) == 3
    # ``make_group`` commits, so only the files show what the seed cleaned up
    assert not any(path.is_file() for path in settings.data_dir.rglob("part.pdf"))


def test_failed_import_keeps_the_rest_of_the_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sample import is optional: it ends as failed, the group is there."""
    only_group(monkeypatch, "beispielstadt")

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unreadable PDF."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.importer.process_job", broken)

    assert seed(db_session, settings) == 1
    jobs = db_session.scalars(select(ImportJob)).all()
    # Beispielstadt gets an import job (Exampleton too, in the full demo)
    assert len(jobs) == 1
    assert {job.status for job in jobs} == {ImportJobStatus.FAILED}
    # Five demo sets and the big one of the concert band (#904)
    assert count(db_session, ScoreSet) == 6
