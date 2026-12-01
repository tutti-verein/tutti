# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the suggestions of title, composer and arranger from the first page."""

import io
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.test_import_recognition import text_pdf
from tutti.config import Settings
from tutti.groups.accounts import default_account
from tutti.models import ImportJobStatus, PageTextSource, Role
from tutti.modules.importer.assignment import Candidate, load_candidates
from tutti.modules.importer.recognition import PageText
from tutti.modules.importer.service import create_job, run_one
from tutti.modules.importer.suggestions import (
    Suggestion,
    find_in_catalog,
    source_lines,
    suggest_metadata,
)


@pytest.fixture
def candidates(db_session: Session) -> list[Candidate]:
    """Loads the instrument list of the base data.

    :param db_session: Database session of the test.
    :return: The candidates.
    """
    return load_candidates(db_session)


def suggest(candidates: list[Candidate], *lines: str) -> Suggestion:
    """Runs the heuristic on header lines.

    :param candidates: Instruments.
    :param lines: Header lines.
    :return: The suggestion.
    """
    return suggest_metadata(list(lines), candidates)


def test_labeled_lines_on_separate_lines(candidates: list[Candidate]) -> None:
    result = suggest(candidates, "Böhmischer Traum", "Komp.: Norbert Gälle", "Arr.: Jörg Müller")

    assert (result.title, result.composer, result.arranger) == (
        "Böhmischer Traum",
        "Norbert Gälle",
        "Jörg Müller",
    )
    assert result.confidence == 0.9


def test_both_labels_on_one_line(candidates: list[Candidate]) -> None:
    result = suggest(candidates, "Alte Kameraden", "Komp.: Carl Teike / Arr.: Max Mustermann")

    assert (result.title, result.composer, result.arranger) == (
        "Alte Kameraden",
        "Carl Teike",
        "Max Mustermann",
    )


@pytest.mark.parametrize(
    "line",
    [
        "Komponist: Carl Teike",
        "Komp. Carl Teike",
        "Musik: Carl Teike",
        "von Carl Teike",
        "Composer: Carl Teike",
    ],
)
def test_composer_labels(candidates: list[Candidate], line: str) -> None:
    assert suggest(candidates, "Alte Kameraden", line).composer == "Carl Teike"


@pytest.mark.parametrize(
    "line",
    [
        "Arr.: Max Mustermann",
        "Arrangement: Max Mustermann",
        "Bearb.: Max Mustermann",
        "Bearbeitet von",
    ],
)
def test_arranger_labels(candidates: list[Candidate], line: str) -> None:
    result = suggest(candidates, "Titel Eins", line)

    if line == "Bearbeitet von":
        assert result.arranger is None
    else:
        assert result.arranger == "Max Mustermann"


def test_instrument_and_page_lines_are_no_title(candidates: list[Candidate]) -> None:
    result = suggest(candidates, "Trompete in B 1", "Seite 2", "12", "Egerländer Musikantenmarsch")

    assert result.title == "Egerländer Musikantenmarsch"


def test_title_alone_is_less_sure(candidates: list[Candidate]) -> None:
    result = suggest(candidates, "Egerländer Musikantenmarsch")

    assert result.title == "Egerländer Musikantenmarsch"
    assert result.composer is None and 0 < result.confidence < 0.9


def test_page_without_recognizable_data_gives_nothing(candidates: list[Candidate]) -> None:
    result = suggest(candidates, "Posaune", "2", "-")

    assert result == Suggestion()


def test_empty_page_gives_nothing(candidates: list[Candidate]) -> None:
    assert suggest(candidates) == Suggestion()


def test_score_page_is_preferred_over_the_first_page() -> None:
    pages = [
        PageText(1, "Deckblatt", PageTextSource.TEXT),
        PageText(2, "Partitur\nMarsch", PageTextSource.TEXT),
    ]

    assert source_lines(pages, [2]) == ["Partitur", "Marsch"]
    assert source_lines(pages, []) == ["Deckblatt"]
    assert source_lines([], []) == []


# --- the catalog -----------------------------------------------------------------------------


def test_known_piece_is_offered_instead_of_a_duplicate(db_session: Session) -> None:
    other = make_group(db_session, "andere")
    existing = make_score_set(db_session, other, "Böhmischer Traum", composer="Norbert Gälle")

    hit = find_in_catalog(
        db_session,
        Suggestion("Bohmischer Traum", "Norbert Galle", None, 0.9),
        default_account(db_session).id,
    )

    assert hit is not None and hit.piece_id == existing.piece_id and hit.similarity >= 85


def test_same_title_by_another_composer_is_no_hit(db_session: Session) -> None:
    make_score_set(db_session, make_group(db_session, "andere"), "Marsch", composer="Carl Teike")

    assert (
        find_in_catalog(
            db_session,
            Suggestion("Marsch", "Ernst Mosch", None, 0.9),
            default_account(db_session).id,
        )
        is None
    )


def test_composer_unknown_on_one_side_still_matches(db_session: Session) -> None:
    existing = make_score_set(db_session, make_group(db_session, "andere"), "Alte Kameraden")

    hit = find_in_catalog(
        db_session,
        Suggestion("Alte Kameraden", "Carl Teike", None, 0.9),
        default_account(db_session).id,
    )

    assert hit is not None and hit.piece_id == existing.piece_id


def test_no_title_no_hit(db_session: Session) -> None:
    assert find_in_catalog(db_session, Suggestion(), default_account(db_session).id) is None


def test_unrelated_titles_are_no_hit(db_session: Session) -> None:
    make_score_set(db_session, make_group(db_session, "andere"), "Egerländer Musikantenmarsch")

    assert (
        find_in_catalog(
            db_session,
            Suggestion("Radetzky-Marsch", None, None, 0.7),
            default_account(db_session).id,
        )
        is None
    )


# --- stored by the job -----------------------------------------------------------------------


def test_job_stores_the_suggestion_and_the_catalog_hit(
    db_session: Session, db_connection, settings: Settings, tmp_path: Path
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    existing = make_score_set(
        db_session, make_group(db_session, "andere"), "Alte Kameraden", composer="Carl Teike"
    )
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    path = text_pdf(
        tmp_path / "set.pdf",
        ["Partitur\nAlte Kameraden\nKomp.: Carl Teike\nArr.: Max Mustermann", "Trompete in B 1"],
    )
    job = create_job(
        db_session, settings, group.id, user.id, "set.pdf", io.BytesIO(path.read_bytes())
    )

    run_one(factory, settings)

    db_session.refresh(job)
    assert job.status is ImportJobStatus.DONE
    assert (job.suggested_title, job.suggested_composer, job.suggested_arranger) == (
        "Alte Kameraden",
        "Carl Teike",
        "Max Mustermann",
    )
    assert job.suggestion_confidence == 0.9
    assert job.suggested_piece_id == existing.piece_id


def test_job_without_data_keeps_the_fields_empty(
    db_session: Session, db_connection, settings: Settings, tmp_path: Path
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    path = text_pdf(tmp_path / "set.pdf", ["Posaune"])
    job = create_job(
        db_session, settings, group.id, user.id, "set.pdf", io.BytesIO(path.read_bytes())
    )

    run_one(factory, settings)

    db_session.refresh(job)
    assert job.suggested_title is None and job.suggestion_confidence is None
    assert job.suggested_piece_id is None
