# SPDX-License-Identifier: AGPL-3.0-or-later
"""Musical keys of a piece (Es-Dur, g-Moll), in one normalized form, and the checks of the other
musical fields of a piece: time signature and tempo (#388).

A key is stored as a short code in the English lead-sheet spelling ("Eb", "F#m", "Bb", "Gm"):
letter, then ``b`` or ``#``, then ``m`` for minor. The code is unambiguous across languages,
unlike the German "B", and can be turned back into the number forScore uses (#389) or shown in
German ("Es-Dur", "fis-Moll"). It is always the sounding key of the piece, not the written key
of a transposing part. Text typed by people (the stock import) is read with ``parse_key``,
German first, so "B" is B flat; the select of the form, the API and the account import take only
codes (``MusicalKey.from_code``), where "B" is the German H. Time signatures go through
``clean_time_signature`` and tempi through ``check_tempo`` everywhere. Imports nothing of the
models.
"""

import re
from dataclasses import dataclass

# Letter names in the order of the scale, English spelling ("B" is the German "H")
LETTERS = "CDEFGAB"
# Accidentals: flat, none, sharp
FLAT, NATURAL, SHARP = -1, 0, 1
_ACCIDENTAL_SIGNS = {FLAT: "b", NATURAL: "", SHARP: "#"}
_CODE = re.compile(r"^(?P<letter>[A-G])(?P<accidental>[b#]?)(?P<minor>m?)$")
# Longest key code (F#m)
MAX_KEY_LENGTH = 3
# German names of the flat notes that do not simply add "es"
_GERMAN_FLATS = {"E": "Es", "A": "As", "B": "B"}


@dataclass(frozen=True)
class MusicalKey:
    """A key: tonic letter, accidental of the tonic and whether it is minor.

    :param letter: Tonic letter in English spelling, one of ``LETTERS``.
    :param accidental: ``FLAT``, ``NATURAL`` or ``SHARP``.
    :param minor: ``True`` for a minor key.
    :raises ValueError: when letter or accidental is not one of the known values.
    """

    letter: str
    accidental: int = NATURAL
    minor: bool = False

    def __post_init__(self) -> None:
        """Rejects letters and accidentals that do not exist.

        :raises ValueError: on an unknown letter or accidental.
        """
        if len(self.letter) != 1 or self.letter not in LETTERS:
            raise ValueError(f"unknown tonic letter {self.letter!r}")
        if self.accidental not in _ACCIDENTAL_SIGNS:
            raise ValueError(f"unknown accidental {self.accidental!r}")

    @property
    def code(self) -> str:
        """The stored form, e.g. ``"Eb"``, ``"F#m"``.

        :return: Letter, accidental sign and ``m`` for minor.
        """
        return f"{self.letter}{_ACCIDENTAL_SIGNS[self.accidental]}{'m' if self.minor else ''}"

    @property
    def german_tonic(self) -> str:
        """The tonic in German spelling, capitalized, e.g. ``"Es"``, ``"Fis"``, ``"H"``.

        :return: German name of the tonic note.
        """
        if self.accidental == FLAT:
            return _GERMAN_FLATS.get(self.letter, f"{self.letter}es")
        if self.accidental == SHARP:
            return f"{'H' if self.letter == 'B' else self.letter}is"
        return "H" if self.letter == "B" else self.letter

    @property
    def german(self) -> str:
        """The key as German musicians write it: major capitalized, minor in lower case.

        :return: e.g. ``"Es-Dur"``, ``"fis-Moll"``.
        """
        if self.minor:
            return f"{self.german_tonic.lower()}-Moll"
        return f"{self.german_tonic}-Dur"

    @classmethod
    def from_code(cls, code: str) -> "MusicalKey":
        """Reads the stored form back.

        :param code: A code as produced by ``code``, e.g. ``"Bb"`` or ``"Gm"``.
        :return: The key.
        :raises ValueError: when the text is not a valid code.
        """
        match = _CODE.match(code.strip())
        if not match:
            raise ValueError(f"not a key code: {code!r}")
        sign = match["accidental"]
        accidental = FLAT if sign == "b" else SHARP if sign == "#" else NATURAL
        return cls(match["letter"], accidental, bool(match["minor"]))


# Keys offered in forms, each along the circle of fifths (sharps, then flats); other spellings
# such as "G#" may still be stored by the API or an import and are kept by the form
MAJOR_KEY_CHOICES = tuple(
    MusicalKey.from_code(code)
    for code in ("C", "G", "D", "A", "E", "B", "F#", "C#", "F", "Bb", "Eb", "Ab", "Db", "Gb", "Cb")
)
MINOR_KEY_CHOICES = tuple(
    MusicalKey.from_code(code)
    for code in (
        "Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m", "Dm", "Gm", "Cm", "Fm", "Bbm",
        "Ebm", "Abm",
    )
)  # fmt: skip
KEY_CHOICES = MAJOR_KEY_CHOICES + MINOR_KEY_CHOICES
# "Es-Dur", "es-moll", "Fis Dur", "H": German tonic, optional mode
_GERMAN = re.compile(
    r"^(?P<tonic>[a-hA-H](?:is|es|s)?)(?:[\s-]*(?P<mode>dur|moll))?$", re.IGNORECASE
)
# German tonics that do not follow letter + "is"/"es"
_GERMAN_TONICS = {"h": ("B", NATURAL), "b": ("B", FLAT), "es": ("E", FLAT), "as": ("A", FLAT)}
# Range of tempi in beats per minute
MIN_TEMPO, MAX_TEMPO = 1, 400
_TIME_SIGNATURE = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,2})\s*$")


def parse_key(text: str | None) -> MusicalKey | None:
    """Reads a key as people type it: German ("Es-Dur", "fis-Moll") or the code ("Eb", "F#m").

    German comes first, so "B" is B flat major as a German musician means it; the code alone
    (``MusicalKey.from_code``, used by the API) reads "B" as B major. German names without
    "Dur" or "Moll" follow the usual spelling: capitalized is major, lower case minor ("Es" is
    E flat major, "es" E flat minor).

    :param text: The input; empty means no key.
    :return: The key, or ``None`` for empty input.
    :raises ValueError: when the text is no key.
    """
    value = (text or "").strip()
    if not value:
        return None
    match = _GERMAN.match(value)
    if not match:
        return MusicalKey.from_code(value)
    tonic = match["tonic"]
    lower = tonic.lower()
    if lower in _GERMAN_TONICS:
        letter, accidental = _GERMAN_TONICS[lower]
    elif lower.endswith("is") and len(lower) == 3:
        letter, accidental = ("B" if lower[0] == "h" else lower[0].upper()), SHARP
    elif lower.endswith("es") and len(lower) == 3:
        letter, accidental = lower[0].upper(), FLAT
    elif len(lower) == 1:
        letter, accidental = lower.upper(), NATURAL
    else:
        raise ValueError(f"not a key: {value!r}")
    mode = (match["mode"] or "").lower()
    minor = mode == "moll" if mode else tonic[0].islower()
    return MusicalKey(letter, accidental, minor)


def clean_time_signature(text: str | None) -> str | None:
    """Checks a time signature such as ``"6/8"`` and writes it without spaces.

    :param text: The input; empty means none.
    :return: The signature, or ``None`` for empty input.
    :raises ValueError: when it is not ``<beats>/<note value>`` with numbers from 1 to 99.
    """
    value = (text or "").strip()
    if not value:
        return None
    match = _TIME_SIGNATURE.match(value)
    if not match or int(match[1]) == 0 or int(match[2]) == 0:
        raise ValueError(f"not a time signature: {value!r}")
    return f"{int(match[1])}/{int(match[2])}"


def check_tempo(value: int | None) -> int | None:
    """Checks a tempo in beats per minute.

    :param value: The tempo, may be ``None``.
    :return: The tempo unchanged.
    :raises ValueError: when it lies outside ``MIN_TEMPO`` to ``MAX_TEMPO``.
    """
    if value is not None and not MIN_TEMPO <= value <= MAX_TEMPO:
        raise ValueError(f"tempo out of range: {value}")
    return value


def musical_summary(key: str | None, time_signature: str | None, tempo: int | None) -> str:
    """Writes key, time signature and tempo of a piece in one line for lists and print.

    :param key: Stored key code such as ``Eb``; an unknown code is shown as it is.
    :param time_signature: Time signature such as ``6/8``.
    :param tempo: Tempo in beats per minute.
    :return: E.g. ``Es-Dur · 6/8 · 120 BPM``, empty when none is known.
    """
    parts = []
    if key:
        try:
            parts.append(MusicalKey.from_code(key).german)
        except ValueError:
            parts.append(key)
    if time_signature:
        parts.append(time_signature)
    if tempo:
        parts.append(f"{tempo} BPM")
    return " · ".join(parts)


def unlisted_key(code: str | None) -> MusicalKey | None:
    """Returns a stored key that the select of the form does not offer, so it can be added.

    Without it the form would show no key for e.g. "G#" (Gis-Dur from an import) and clear it
    on the next save.

    :param code: Stored key code, may be empty or invalid.
    :return: The key, ``None`` when it is empty, invalid or offered anyway.
    """
    if not code:
        return None
    try:
        key = MusicalKey.from_code(code)
    except ValueError:
        return None
    return None if key in KEY_CHOICES else key
