# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the tuning and part rules of ``tutti.parts`` (#282)."""

import pytest

from tutti.parts import (
    MAX_PART_LENGTH,
    MAX_TUNING_LENGTH,
    PartError,
    clean_part,
    clean_tuning,
    covered_parts,
    describe,
    is_number,
    known_tuning,
    part_as_number,
    part_sort_key,
    parts_text,
    same_tuning,
    split_tuned_name,
    tuning_sort_key,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("B", "B"),
        ("b", "B"),
        ("Bb", "B"),
        ("B♭", "B"),
        ("Eb", "Es"),
        ("in Es", "Es"),
        ("es", "Es"),
        ("Ab", "As"),
        ("F#", "F#"),  # unknown spellings stay as typed
        ("  ", None),
        ("", None),
        (None, None),
    ],
)
def test_clean_tuning_uses_german_spellings(text: str | None, expected: str | None) -> None:
    """Known spellings become the German tuning, other short texts stay, empty is none."""
    assert clean_tuning(text) == expected


def test_clean_tuning_refuses_long_text() -> None:
    """A tuning longer than the limit raises a German error."""
    assert clean_tuning("x" * MAX_TUNING_LENGTH) == "x" * MAX_TUNING_LENGTH
    with pytest.raises(PartError, match="Stimmung"):
        clean_tuning("x" * (MAX_TUNING_LENGTH + 1))


def test_known_tuning_only_knows_tunings() -> None:
    """``known_tuning`` answers ``None`` for what is no tuning."""
    assert known_tuning("in Bb") == "B"
    assert known_tuning("Solo") is None
    assert known_tuning(None) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2", "2"),
        ("02", "2"),
        ("2.", "2"),
        (" 3 ", "3"),
        (2, "2"),
        ("Solo", "Solo"),
        ("1+2", "1+2"),
        ("", None),
        (None, None),
        ("²", "²"),  # no digit for int(): stays text instead of crashing
    ],
)
def test_clean_part_normalises_numbers(text: str | int | None, expected: str | None) -> None:
    """Numbers lose zeros and dot, words and combinations stay, empty is none."""
    assert clean_part(text) == expected


def test_clean_part_refuses_long_text() -> None:
    """A part longer than the limit raises a German error."""
    with pytest.raises(PartError, match="Stimme"):
        clean_part("x" * (MAX_PART_LENGTH + 1))


def test_is_number_takes_ascii_digits_only() -> None:
    """Superscript digits are no numbers."""
    assert is_number("12") and is_number("007")
    assert not is_number("²") and not is_number("") and not is_number("1a")


def test_part_as_number() -> None:
    """Only plain one or two digit parts have a number for API v1."""
    assert part_as_number("2") == 2 and part_as_number("12") == 12
    assert part_as_number("Solo") is None
    assert part_as_number("1+2") is None
    assert part_as_number("123") is None
    assert part_as_number("²") is None
    assert part_as_number(None) is None


def test_covered_parts() -> None:
    """A combination covers its numbers, everything is lower case, no part covers nothing."""
    assert covered_parts("1+2") == {"1+2", "1", "2"}
    assert covered_parts("1/2/3") == {"1/2/3", "1", "2", "3"}
    assert covered_parts("1 & 2") == {"1 & 2", "1", "2"}
    assert covered_parts("Solo") == {"solo"}
    assert covered_parts("1+Solo") == {"1+solo"}
    assert covered_parts("3") == {"3"}
    assert covered_parts(None) == set()


def test_covered_parts_survives_exotic_digits() -> None:
    """A superscript digit in a combination is text and does not raise."""
    assert covered_parts("1+²") == {"1+²"}


def test_same_tuning_lets_a_missing_one_match() -> None:
    """No tuning agrees with every tuning, otherwise case is ignored."""
    assert same_tuning(None, "B") and same_tuning("B", None) and same_tuning(None, None)
    assert same_tuning("Es", "es")
    assert not same_tuning("Es", "B")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Klarinette in B", ("Klarinette", "B")),
        ("Klarinette in Es", ("Klarinette", "Es")),
        ("Trompete in Bb", ("Trompete", "B")),
        ("Horn in F", ("Horn", "F")),
        ("Horn in Es", ("Althorn", "Es")),
        ("horn in es", ("Althorn", "Es")),
        ("Posaune in C", ("Posaune", "C")),
        ("Flügelhorn in B", ("Flügelhorn", "B")),
        ("Klarinette", None),
        ("Klarinette in Wolke", None),
        ("Partitur/Direktion", None),
    ],
)
def test_split_tuned_name(name: str, expected: tuple[str, str] | None) -> None:
    """Names with a known tuning split, the Horn in Es becomes the Althorn."""
    assert split_tuned_name(name) == expected


def test_describe() -> None:
    """Labels join instrument, tuning and part."""
    assert describe("Klarinette", "B", "2") == "Klarinette in B 2"
    assert describe("Klarinette", "B") == "Klarinette in B"
    assert describe("Trompete", None, "Solo") == "Trompete Solo"
    assert describe("Tuba") == "Tuba"


def test_sort_keys_order_parts_and_tunings() -> None:
    """No part first, numbers by value, then words; tunings in the order of the list."""
    parts = ["Solo", "10", "2", None, "1+2", "Obligat"]

    assert sorted(parts, key=part_sort_key) == [None, "1+2", "2", "10", "Obligat", "Solo"]
    assert sorted(["Es", None, "B", "Zz", "C"], key=tuning_sort_key) == [None, "C", "Es", "B", "Zz"]
    assert parts_text(["3", "Solo", "1", "2"]) == "1, 2, 3, Solo"
