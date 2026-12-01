# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for ``tutti.musical_keys``: stored code, German name and the way back (#389)."""

import itertools

import pytest

from tutti.musical_keys import (
    FLAT,
    LETTERS,
    MAJOR_KEY_CHOICES,
    MINOR_KEY_CHOICES,
    NATURAL,
    SHARP,
    MusicalKey,
    check_tempo,
    clean_time_signature,
    musical_summary,
    parse_key,
    unlisted_key,
)


@pytest.mark.parametrize(
    ("key", "code", "german"),
    [
        (MusicalKey("E", FLAT), "Eb", "Es-Dur"),
        (MusicalKey("A", FLAT), "Ab", "As-Dur"),
        (MusicalKey("B", FLAT), "Bb", "B-Dur"),
        (MusicalKey("B"), "B", "H-Dur"),
        (MusicalKey("F", SHARP, minor=True), "F#m", "fis-Moll"),
        (MusicalKey("G", minor=True), "Gm", "g-Moll"),
        (MusicalKey("B", FLAT, minor=True), "Bbm", "b-Moll"),
        (MusicalKey("B", SHARP), "B#", "His-Dur"),
        (MusicalKey("B", SHARP, minor=True), "B#m", "his-Moll"),
        (MusicalKey("C", FLAT), "Cb", "Ces-Dur"),
        (MusicalKey("D", FLAT), "Db", "Des-Dur"),
    ],
)
def test_code_and_german_name(key, code, german):
    """Each key has the expected stored code and German spelling."""
    assert key.code == code
    assert key.german == german


@pytest.mark.parametrize(
    ("letter", "accidental", "minor"),
    list(itertools.product(LETTERS, (FLAT, NATURAL, SHARP), (False, True))),
)
def test_from_code_round_trip(letter, accidental, minor):
    """All 7x3x2 keys survive code -> from_code unchanged."""
    key = MusicalKey(letter, accidental, minor)
    assert MusicalKey.from_code(key.code) == key


def test_from_code_strips_whitespace():
    """Surrounding whitespace around a code is ignored."""
    assert MusicalKey.from_code(" Eb ") == MusicalKey("E", FLAT)


@pytest.mark.parametrize("code", ["", "H", "Es", "eb", "Ebb", "C##", "Cm#", "X", "Fis", "Gmm"])
def test_from_code_rejects_invalid_codes(code):
    """Text that is no code raises ValueError."""
    with pytest.raises(ValueError):
        MusicalKey.from_code(code)


@pytest.mark.parametrize(
    ("letter", "accidental"),
    [("H", NATURAL), ("", NATURAL), ("CD", NATURAL), ("c", NATURAL), ("C", 2)],
)
def test_constructor_rejects_unknown_letter_or_accidental(letter, accidental):
    """An unknown letter or accidental raises ValueError."""
    with pytest.raises(ValueError):
        MusicalKey(letter, accidental)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("H", "B"),
        ("h", "Bm"),
        ("Es", "Eb"),
        ("es", "Ebm"),
        ("fis-Moll", "F#m"),
        ("Fis-Dur", "F#"),
        ("Ces", "Cb"),
        ("B", "Bb"),
        ("b", "Bbm"),
        ("As", "Ab"),
        ("Eb", "Eb"),
        ("F#m", "F#m"),
        ("g-Moll", "Gm"),
        ("  ", None),
        (None, None),
    ],
)
def test_parse_key_reads_german_first(text, code):
    """German names win over codes: "H" is B major, "B" is B flat, case decides Dur/Moll."""
    key = parse_key(text)

    assert (key.code if key else None) == code


@pytest.mark.parametrize("text", ["Hes", "Bs", "X", "Hb", "Es-Dorisch"])
def test_parse_key_rejects_what_is_no_key(text):
    """Text that is neither a German name nor a code raises ValueError."""
    with pytest.raises(ValueError):
        parse_key(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("06/8", "6/8"),
        (" 3 / 4 ", "3/4"),
        ("4/4", "4/4"),
        ("", None),
        (None, None),
        ("   ", None),
    ],
)
def test_clean_time_signature_normalizes(text, expected):
    """Leading zeros and spaces go, empty input gives None."""
    assert clean_time_signature(text) == expected


@pytest.mark.parametrize("text", ["0/4", "4/0", "x", "4", "100/4", "3/4/4"])
def test_clean_time_signature_rejects_invalid(text):
    """A zero, a missing part or a number over two digits raises ValueError."""
    with pytest.raises(ValueError):
        clean_time_signature(text)


@pytest.mark.parametrize("value", [1, 120, 400, None])
def test_check_tempo_accepts_the_range_and_none(value):
    """Both ends of the range and None pass unchanged."""
    assert check_tempo(value) == value


@pytest.mark.parametrize("value", [0, 401, -5])
def test_check_tempo_rejects_values_outside_the_range(value):
    """A tempo below 1 or above 400 raises ValueError."""
    with pytest.raises(ValueError):
        check_tempo(value)


@pytest.mark.parametrize("code", [None, "", "xyz", "Eb", "Am", "C"])
def test_unlisted_key_is_none_for_empty_invalid_or_offered_codes(code):
    """Only a valid code outside the select gives a key."""
    assert unlisted_key(code) is None


@pytest.mark.parametrize(("code", "german"), [("G#", "Gis-Dur"), ("B#m", "his-Moll")])
def test_unlisted_key_returns_a_valid_code_the_select_lacks(code, german):
    """A valid but unoffered code is returned so the form can add it."""
    key = unlisted_key(code)

    assert key is not None
    assert key.german == german


@pytest.mark.parametrize(
    ("key", "time_signature", "tempo", "expected"),
    [
        ("Eb", "6/8", 120, "Es-Dur · 6/8 · 120 BPM"),
        ("F#m", None, None, "fis-Moll"),
        (None, "2/4", 90, "2/4 · 90 BPM"),
        ("weird", None, 60, "weird · 60 BPM"),
        (None, None, None, ""),
    ],
)
def test_musical_summary_joins_the_known_parts(key, time_signature, tempo, expected):
    """Known parts are joined with " · ", an unknown key code is shown as it is."""
    assert musical_summary(key, time_signature, tempo) == expected


def test_key_choices_split_into_fifteen_major_and_fifteen_minor_keys():
    """The Dur list holds only major keys, the Moll list only minor ones."""
    assert len(MAJOR_KEY_CHOICES) == 15
    assert len(MINOR_KEY_CHOICES) == 15
    assert not any(key.minor for key in MAJOR_KEY_CHOICES)
    assert all(key.minor for key in MINOR_KEY_CHOICES)
