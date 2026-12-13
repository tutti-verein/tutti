# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the assignment of pages to parts: synonyms, numbering, follow-up pages, confidence."""

import io
import logging
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_user
from tests.test_import_recognition import text_pdf
from tutti.config import Settings
from tutti.models import (
    ImportJobStatus,
    ImportPart,
    Instrument,
    InstrumentSynonym,
    PageTextSource,
    Role,
)
from tutti.modules.importer import assignment as assignment_module
from tutti.modules.importer.assignment import (
    CONFIDENCE_THRESHOLD,
    Candidate,
    assign_pages,
    group_parts,
    load_candidates,
    marks_continuation,
    match_text,
    normalize,
    split_numbering,
    tuning_near,
)
from tutti.modules.importer.recognition import PageText
from tutti.modules.importer.service import create_job, run_one


@pytest.fixture
def candidates(db_session: Session) -> list[Candidate]:
    """Loads the instrument list of the base data, with a synonym of this group's habit.

    :param db_session: Database session of the test.
    :return: The candidates.
    """
    horn = db_session.scalar(select(Instrument).where(Instrument.name == "Horn"))
    db_session.add(InstrumentSynonym(instrument_id=horn.id, synonym="1. Waldhorn in F"))
    db_session.commit()
    return load_candidates(db_session)


def name_of(candidates: list[Candidate], instrument_id) -> str | None:
    """Looks up an instrument name.

    :param candidates: Candidates.
    :param instrument_id: Id or ``None``.
    :return: The name or ``None``.
    """
    return next((c.name for c in candidates if c.instrument_id == instrument_id), None)


def pages(*headers: str) -> list[PageText]:
    """Builds recognized pages from header texts.

    :param headers: One header text per page, lines separated by newlines.
    :return: Pages with source text.
    """
    return [PageText(i + 1, text, PageTextSource.TEXT) for i, text in enumerate(headers)]


def assign(candidates: list[Candidate], *headers: str, filename: str = ""):
    """Assigns pages and names the instruments for readable asserts.

    :param candidates: Instruments.
    :param headers: Header text per page.
    :param filename: Name of the PDF.
    :return: List of (instrument name, part number, origin) per page, and the raw assignments.
    """
    result = assign_pages(pages(*headers), candidates, filename)
    return [(name_of(candidates, a.instrument_id), a.part_number, a.origin) for a in result], result


# --- names and synonyms ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "instrument"),
    [
        ("Trompete in B", "Trompete"),
        ("Trompete", "Trompete"),  # synonym
        ("TROMPETE", "Trompete"),
        ("Trumpet in Bb", "Trompete"),
        ("Flügelhorn in B", "Flügelhorn"),
        ("Fluegelhorn", "Flügelhorn"),  # umlaut written out
        ("Flugelhorn", "Flügelhorn"),
        ("Posaune", "Posaune"),
        ("Posaune in C", "Posaune"),
        ("Posuane", "Posaune"),  # typo
        ("Waldhorn", "Horn"),
        ("Es-Horn", "Althorn"),
        ("Schlagzeug", "Schlagwerk"),
    ],
)
def test_names_and_synonyms_are_found(
    candidates: list[Candidate], header: str, instrument: str
) -> None:
    match = match_text([header], candidates)

    assert match is not None and match.candidate.name == instrument


def test_name_inside_a_longer_line_is_found(candidates: list[Candidate]) -> None:
    match = match_text(["Egerländer Musikantenmarsch - Trompete 1 in B - Seite 1"], candidates)

    assert match is not None and match.candidate.name == "Trompete" and match.part_number == 1


def test_horn_is_not_taken_from_fluegelhorn(candidates: list[Candidate]) -> None:
    match = match_text(["Flügelhorn 1"], candidates)

    assert match.candidate.name == "Flügelhorn"


def test_unknown_instrument_has_no_match(candidates: list[Candidate]) -> None:
    # A name that is merely similar to a known one may match, but never as a sure one
    alphorn = match_text(["Alphorn"], candidates)
    assert alphorn is None or alphorn.score / 100 < CONFIDENCE_THRESHOLD
    assert match_text(["Egerländer Musikantenmarsch", "Ernst Mosch"], candidates) is None


def test_only_the_first_lines_count(candidates: list[Candidate]) -> None:
    lines = ["Titel", "Komponist", "Arrangeur", "Verlag", "Datum", "Ort", "Trompete"]

    assert match_text(lines, candidates) is None


# --- numbering -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "number"),
    [
        ("Trompete in B 2", 2),
        ("Trompete 2 in B", 2),
        ("2. Trompete in B", 2),
        ("Trompete II", 2),
        ("Trompete III in B", 3),
        ("Trompete in B", None),
        ("Trompete in B - Seite 2", None),  # a page number is no part number
        ("Trompete in B S. 3", None),
        ("Trompete 12", None),  # not a plausible part
    ],
)
def test_part_numbers(candidates: list[Candidate], header: str, number: int | None) -> None:
    assert match_text([header], candidates).part_number == number


def test_number_nearest_to_the_name_wins(candidates: list[Candidate]) -> None:
    match = match_text(["Marsch Nr 5 Trompete 2"], candidates)

    assert match.part_number == 2


def test_numbers_are_split_off_in_slash_form() -> None:
    line, numbers = split_numbering("1./2. Trompete")

    assert line == "trompete" and [n for n, _ in numbers] == [1, 2]


@pytest.mark.parametrize("dotted", ["\u0131", "\u0130", "\u0131\u0131"])
def test_dotless_and_dotted_capital_i_are_no_roman_numeral(dotted: str) -> None:
    # #834: Unicode case folding let "i" match these, and ROMAN has no entry for them
    line, numbers = split_numbering(f"Horn {dotted}")

    assert numbers == []
    assert line == normalize(f"Horn {dotted}")


def test_ascii_roman_numerals_still_count() -> None:
    line, numbers = split_numbering("Horn II")

    assert line == "horn" and [n for n, _ in numbers] == [2]


def test_a_failing_page_is_left_unassigned_and_the_others_survive(
    candidates: list[Candidate], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    original = assignment_module.match_text

    def flaky(lines, cands):
        if any("Posaune" in line for line in lines):
            raise KeyError("boom")
        return original(lines, cands)

    monkeypatch.setattr(assignment_module, "match_text", flaky)

    with caplog.at_level(logging.ERROR):
        result = assign_pages(pages("Trompete 1", "Posaune", "Horn"), candidates)

    assert [a.page_number for a in result] == [1, 2, 3]
    assert result[1].instrument_id is None and result[1].uncertain
    assert name_of(candidates, result[0].instrument_id) == "Trompete"
    assert name_of(candidates, result[2].instrument_id) == "Horn"
    assert "Page 2 could not be assigned" in caplog.text


def test_score_has_no_part_number(candidates: list[Candidate]) -> None:
    score = next(c for c in candidates if c.is_score)

    match = match_text([f"{score.name} 2"], candidates)

    assert match.candidate.is_score and match.part_number is None


# --- pages and parts -------------------------------------------------------------------------


def test_follow_up_pages_join_the_part_before(candidates: list[Candidate]) -> None:
    result, raw = assign(candidates, "Trompete in B 1", "", "Marsch\nSeite 3", "Posaune")

    assert [r[0] for r in result] == ["Trompete", "Trompete", "Trompete", "Posaune"]
    assert [r[2] for r in result] == ["header", "inherited", "inherited", "header"]
    groups = group_parts(raw)
    assert [(name_of(candidates, g.instrument_id), g.part_number, g.pages) for g in groups] == [
        ("Trompete", 1, [1, 2, 3]),
        ("Posaune", None, [4]),
    ]


def test_new_number_starts_a_new_part(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Trompete 1", "Trompete 2", "Trompete 2")

    assert [(g.part_number, g.pages) for g in group_parts(raw)] == [(1, [1]), (2, [2, 3])]


def test_header_of_the_same_part_on_every_page_stays_one_part(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Trompete 1", "Trompete 1 (Forts.)")

    assert [(g.part_number, g.pages) for g in group_parts(raw)] == [(1, [1, 2])]


def test_pages_before_the_first_header_are_unassigned(candidates: list[Candidate]) -> None:
    result, raw = assign(candidates, "Titelblatt", "Posaune")

    assert result[0] == (None, None, "none")
    groups = group_parts(raw)
    assert groups[0].instrument_id is None and groups[0].uncertain
    assert not groups[1].uncertain


def test_every_unassigned_page_ends_up_in_a_group_of_its_own(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Vorwort", "Noch ein Blatt")

    assert [g.pages for g in group_parts(raw)] == [[1], [2]]


# --- confidence ------------------------------------------------------------------------------


def test_exact_names_are_sure_typos_are_less_sure(candidates: list[Candidate]) -> None:
    _, exact = assign(candidates, "Posaune")
    _, typo = assign(candidates, "Posuane")

    assert exact[0].confidence == 1.0 and not exact[0].uncertain
    assert 0.72 <= typo[0].confidence < CONFIDENCE_THRESHOLD


def test_unclear_names_are_marked_uncertain(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Posuane in C")

    assert raw[0].instrument_id is not None
    assert raw[0].confidence < CONFIDENCE_THRESHOLD and raw[0].uncertain


def test_ambiguous_names_are_flagged_instead_of_guessed() -> None:
    import uuid

    in_b = Candidate(uuid.uuid4(), "Klarinette in B", False, ("klarinette in b",))
    in_c = Candidate(uuid.uuid4(), "Klarinette in C", False, ("klarinette in c",))

    match = match_text(["Klarinette in"], [in_b, in_c])
    assignment = assign_pages(pages("Klarinette in"), [in_b, in_c])[0]

    assert match is not None and match.ambiguous
    assert assignment.uncertain and assignment.confidence < CONFIDENCE_THRESHOLD


def test_follow_up_page_is_a_little_less_sure(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Posaune", "")

    assert raw[1].confidence == pytest.approx(raw[0].confidence * 0.9, abs=0.001)


def test_group_confidence_is_the_lowest_of_its_pages(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Posaune", "", "")

    assert group_parts(raw)[0].confidence == min(a.confidence for a in raw)


# --- the file name ---------------------------------------------------------------------------


def test_file_name_names_pages_nothing_else_explains(candidates: list[Candidate]) -> None:
    result, raw = assign(candidates, "Ein leeres Blatt", filename="Marsch_Trompete_2.pdf")

    assert result[0] == ("Trompete", 2, "filename")
    assert raw[0].confidence < 0.85  # only a weak hint


def test_header_wins_over_the_file_name(candidates: list[Candidate]) -> None:
    result, _ = assign(candidates, "Posaune", filename="Trompete_1.pdf")

    assert result[0][0] == "Posaune"


def test_agreeing_file_name_adds_confidence(candidates: list[Candidate]) -> None:
    _, plain = assign(candidates, "Posuane")
    _, helped = assign(candidates, "Posuane", filename="Posaune.pdf")

    assert helped[0].confidence > plain[0].confidence


# --- stored by the job -----------------------------------------------------------------------


def test_job_stores_the_parts(
    db_session: Session, db_connection, settings: Settings, tmp_path: Path
) -> None:
    group = make_group(db_session, "beispiel")
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    path = text_pdf(
        tmp_path / "set.pdf", ["Trompete in B 1", "Seite 2 Notiz", "Posaune", "Notiz zum Satz"]
    )
    job = create_job(
        db_session, settings, group.id, user.id, "set.pdf", io.BytesIO(path.read_bytes())
    )

    run_one(factory, settings)

    db_session.refresh(job)
    parts = db_session.scalars(
        select(ImportPart).where(ImportPart.job_id == job.id).order_by(ImportPart.position)
    ).all()
    instruments = {i.id: i.name for i in db_session.scalars(select(Instrument))}
    assert job.status is ImportJobStatus.DONE
    assert [(instruments.get(p.instrument_id), p.tuning, p.part, p.pages) for p in parts] == [
        ("Trompete", "B", "1", [1, 2]),
        ("Posaune", None, None, [3, 4]),
    ]
    assert [p.uncertain for p in parts] == [False, False]


# --- parts over several pages (#166) -----------------------------------------------------------


def test_repeated_name_without_number_keeps_the_part_whole(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Trompete in B 2", "Trompete in B", "Trompete in B")

    assert [(g.part_number, g.pages) for g in group_parts(raw)] == [(2, [1, 2, 3])]


def test_a_number_on_a_later_page_still_starts_a_new_part(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Trompete in B", "Trompete in B 2")

    assert [(g.part_number, g.pages) for g in group_parts(raw)] == [(None, [1]), (2, [2])]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Seite 2/3", True),
        ("S. 2/3", True),
        ("Page 2 of 3", True),
        ("2 von 3", True),
        ("Seite 1/3", False),  # the first page is no continuation
        ("Seite 14", False),  # page of the whole PDF
        ("Trompete 2/3", False),  # a combined part
        ("Seite 5/3", False),
        ("", False),
    ],
)
def test_continuation_marks(text: str, expected: bool) -> None:
    assert marks_continuation(text) is expected


def test_page_with_continuation_mark_does_not_start_a_part_from_a_similar_title(
    candidates: list[Candidate],
) -> None:
    # "Hornissen-Polka" resembles "Horn" but the page says it is page 2 of 3
    result, raw = assign(candidates, "Posaune", "Hornisse\nSeite 2/3")

    assert [r[0] for r in result] == ["Posaune", "Posaune"]
    assert [r[2] for r in result] == ["header", "inherited"]
    assert [g.pages for g in group_parts(raw)] == [[1, 2]]


def test_clear_other_instrument_wins_over_a_continuation_mark(
    candidates: list[Candidate],
) -> None:
    result, _ = assign(candidates, "Posaune", "Trompete in B\nSeite 2/3")

    assert [r[0] for r in result] == ["Posaune", "Trompete"]


# --- tuning (#282) ---------------------------------------------------------------------------


def make_candidate(
    name: str, *, is_score: bool = False, tunings: tuple[tuple[str, str], ...] = ()
) -> Candidate:
    """Builds a candidate without the database.

    :param name: Instrument name, also its first alias (lower case).
    :param is_score: Whether it is the score.
    :param tunings: Tuning per alias; the aliases are added to the candidate.
    :return: The candidate.
    """
    aliases = tuple(dict.fromkeys([name.lower(), *(alias for alias, _ in tunings)]))
    return Candidate(uuid.uuid4(), name, is_score, aliases, tunings)


@pytest.mark.parametrize(
    ("words", "start", "width", "expected"),
    [
        (["trompete", "in", "b"], 0, 1, "B"),
        (["posaune", "in", "c"], 0, 1, "C"),
        (["klarinette", "in", "a"], 0, 1, "A"),
        (["bb", "klarinette"], 1, 1, "B"),
        (["es", "klarinette"], 1, 1, "Es"),
        (["b", "klarinette"], 1, 1, None),  # one letter before is an initial, not a tuning
        (["trompete", "in", "unsinn"], 0, 1, None),
        (["trompete", "in"], 0, 1, None),  # "in" without a tuning behind it
        (["trompete"], 0, 1, None),
    ],
)
def test_tuning_near_reads_in_after_or_a_spelling_before(
    words: list[str], start: int, width: int, expected: str | None
) -> None:
    assert tuning_near(words, start, width) == expected


def test_tuning_of_names_the_tuning_of_an_alias_only() -> None:
    candidate = make_candidate("Klarinette", tunings=(("klarinette in es", "Es"),))

    assert candidate.tuning_of("klarinette in es") == "Es"
    assert candidate.tuning_of("klarinette") is None


def test_load_candidates_carries_the_tuning_of_synonyms(candidates: list[Candidate]) -> None:
    trumpet = next(c for c in candidates if c.name == "Trompete")

    assert trumpet.tuning_of("trompete in b") == "B"
    assert trumpet.tuning_of("trompete") is None


def test_load_candidates_gives_scores_no_tunings(db_session: Session) -> None:
    score = db_session.scalar(select(Instrument).where(Instrument.is_score.is_(True)))
    db_session.add(InstrumentSynonym(instrument_id=score.id, synonym="Partitur in B", tuning="B"))
    db_session.commit()

    loaded = load_candidates(db_session)

    assert any(c.is_score for c in loaded)
    assert all(c.tunings == () for c in loaded if c.is_score)


@pytest.mark.parametrize(
    ("header", "instrument", "tuning"),
    [
        ("Trompete 1 in B", "Trompete", "B"),
        ("Posaune in C", "Posaune", "C"),
        ("Klarinette 2 in A", "Klarinette", "A"),
        ("Bb Klarinette", "Klarinette", "B"),
        ("Es-Klarinette", "Klarinette", "Es"),
        ("B. Klarinette", "Klarinette", None),
        ("Trompete", "Trompete", None),
    ],
)
def test_match_text_recognizes_the_tuning(
    candidates: list[Candidate], header: str, instrument: str, tuning: str | None
) -> None:
    match = match_text([header], candidates)

    assert match is not None and match.candidate.name == instrument
    assert match.tuning == tuning


def test_synonym_tuning_fills_in_when_the_line_names_none() -> None:
    """A synonym that implies a tuning gives it when the line itself names none."""
    clarinet = make_candidate("Klarinette", tunings=(("klar es", "Es"),))

    match = match_text(["Klar Es"], [clarinet])

    assert match.tuning == "Es"


@pytest.mark.parametrize(
    ("learned", "learned_tuning", "header", "tuning"),
    [
        ("bb klar", "B", "Eb Klar.", "Es"),
        ("trp in b", "B", "Trp. in C", "C"),
    ],
)
def test_tuning_in_the_line_wins_over_a_learned_synonym(
    learned: str, learned_tuning: str, header: str, tuning: str
) -> None:
    """A learned header with a tuning does not overrule the tuning a similar line names."""
    candidate = make_candidate("Instrument", tunings=((learned, learned_tuning),))

    match = match_text([header], [candidate])

    assert match is not None and match.tuning == tuning


@pytest.mark.parametrize(
    "header", ["Lied des Trompeters", "Trompete as written", "Trompete ab Takt 5"]
)
def test_ordinary_words_are_no_tuning(header: str) -> None:
    """German or English words that spell a tuning do not count before or after a name."""
    trumpet = make_candidate("Trompete")

    match = match_text([header], [trumpet])

    assert match is not None and match.tuning is None


@pytest.mark.parametrize(("header", "tuning"), [("B♭ Klarinette", "B"), ("E♭ Klarinette", "Es")])
def test_flat_sign_spellings_are_read(header: str, tuning: str) -> None:
    """ "B♭" and "E♭" before the name are tunings although normalizing drops the flat sign."""
    clarinet = make_candidate("Klarinette")

    assert match_text([header], [clarinet]).tuning == tuning


def test_score_never_gets_a_tuning() -> None:
    score = make_candidate("Partitur", is_score=True)

    match = match_text(["Partitur in B"], [score])

    assert match.candidate.is_score and match.tuning is None


def test_header_page_carries_the_tuning(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Trompete 1 in B")

    assert raw[0].tuning == "B"


def test_repeated_header_without_tuning_keeps_the_previous_tuning(
    candidates: list[Candidate],
) -> None:
    _, raw = assign(candidates, "Trompete 1 in B", "Trompete 1")

    assert [a.tuning for a in raw] == ["B", "B"]
    assert [(g.tuning, g.pages) for g in group_parts(raw)] == [("B", [1, 2])]


def test_repeated_header_of_another_number_does_not_take_the_tuning(
    candidates: list[Candidate],
) -> None:
    _, raw = assign(candidates, "Trompete 1 in B", "Trompete 2")

    assert [a.tuning for a in raw] == ["B", None]


def test_continuation_pages_carry_the_tuning(candidates: list[Candidate]) -> None:
    result, raw = assign(candidates, "Klarinette 1 in A", "", "Notiz")

    assert [r[2] for r in result] == ["header", "inherited", "inherited"]
    assert [a.tuning for a in raw] == ["A", "A", "A"]


def test_file_name_hint_carries_the_tuning(candidates: list[Candidate]) -> None:
    result, raw = assign(candidates, "Unbekanntes Gekritzel", filename="Klarinette_in_A.pdf")

    assert result[0][2] == "filename"
    assert raw[0].tuning == "A"


def test_other_tuning_does_not_take_the_number_of_the_part_before(
    candidates: list[Candidate],
) -> None:
    """A page of another tuning without a number starts a part without number."""
    _, raw = assign(candidates, "Klarinette 1 in B", "Es-Klarinette")

    assert [(g.part_number, g.tuning) for g in group_parts(raw)] == [(1, "B"), (None, "Es")]


def test_other_tuning_splits_the_part(candidates: list[Candidate]) -> None:
    _, raw = assign(candidates, "Klarinette 1 in B", "", "Klarinette 1 in Es")

    assert [(g.part_number, g.tuning, g.pages) for g in group_parts(raw)] == [
        (1, "B", [1, 2]),
        (1, "Es", [3]),
    ]
