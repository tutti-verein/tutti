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
from tutti.models import (
    Group,
    ImportJob,
    ImportJobStatus,
    Piece,
    ScoreSet,
)
from tutti.seed import seed


def test_seed_only_adds_missing_groups(db_session: Session, settings: Settings) -> None:
    """An existing group is skipped, the German and the English pieces are created once."""
    make_group(db_session, "musterhausen", "Brassband Musterhausen")

    assert seed(db_session, settings) == 2
    assert count(db_session, Piece) == 10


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

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unexpected error after the files are written."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.seed_history", broken)

    with pytest.raises(RuntimeError):
        seed(db_session, settings)

    assert count(db_session, Group) == 0
    assert count(db_session, ScoreSet) == 0
    assert not any(path.is_file() for path in settings.data_dir.rglob("*.pdf"))


def test_failed_import_keeps_the_rest_of_the_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sample import is optional: it ends as failed, the groups are there."""

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unreadable PDF."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.importer.process_job", broken)

    assert seed(db_session, settings) == 3
    jobs = db_session.scalars(select(ImportJob)).all()
    # Beispielstadt and Exampleton get an import job
    assert len(jobs) == 2
    assert {job.status for job in jobs} == {ImportJobStatus.FAILED}
    assert count(db_session, ScoreSet) == 15
