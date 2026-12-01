# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data classes for what forScore stores about a score, and the rules to translate its fields.

forScore keeps one set of fields per PDF (``<file>.pdf|<field>``). ``ScoreMetadata.from_fields``
turns them into typed values and drops what only matters to the app (zoom, crop, drawings, the
pitch pipe). The rating stays in the data, whether it is used is up to the caller. The helpers
translate the fields that need more than a type:

- ``composer`` holds composer and arranger in one text ("X arr. Y"): ``split_composer``,
  ``join_composer``. forScore splits that text at commas into several people and sorts them by
  surname, so ``join_composer`` writes lists of names with " / " like forScore's own libraries
  (#401).
- ``key`` is a three-digit number: hundreds the tonic letter (C=1 … B=7), tens the accidental
  (0 flat, 1 none, 2 sharp), ones the mode (0 major, 1 minor). 300 is E flat major, 210 D major,
  511 G minor. Checked against real files with E flat, A flat and D major (#384); sharps were not
  in them and follow the same pattern. ``decode_key``, ``encode_key``.
- The part is often part of the title, because forScore cannot show instrument or part in its
  lists ("Beispielmarsch Horn 2 F"): ``split_part`` separates it as a suggestion.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from tutti.musical_keys import FLAT, LETTERS, NATURAL, SHARP, MusicalKey

# Longest text taken from a field; longer values are cut off to this length
MAX_TEXT_LENGTH = 500
# Range of tempi taken over, outside it the value is a typo
MAX_BPM = 400
# "2/4", "6/8", "12/8"
_TIME_SIGNATURE = re.compile(r"^\s*(\d{1,2})\s*/\s*(\d{1,2})\s*$")
# "arr.", "arr", "arranged by", "Bearb.", "bearbeitet von" between composer and arranger
_ARRANGER_MARK = re.compile(
    r"(?:^|[\s,;/]+)(?:arr(?:\.|anged)?|bearb(?:\.|eitet|eitung)?)(?:\s+(?:by|von))?\s*:?\s+",
    re.IGNORECASE,
)
# Commas and semicolons between names, where forScore would split the field into people (#401)
_NAME_LIST = re.compile(r"\s*[,;]\s*")
# Separator between names that forScore leaves alone
NAME_SEPARATOR = " / "
# Characters forScore and file names use around the part in a title
_SEPARATORS = " -_–—.,"
_PDF_SUFFIX = re.compile(r"\.pdf$", re.IGNORECASE)
# Abbreviations of instruments musicians write after the title ("Abel Tasman Flgh 1"), offered to
# ``split_part`` besides the instrument names and synonyms. Only cutting the part off the title
# uses them, they recognise no instrument. Words that also occur in titles ("Bass", "Bar",
# "Horn") stay out; those come as names anyway.
PART_ABBREVIATIONS = (
    "Trp",
    "Tpt",
    "Flgh",
    "Flh",
    "Hrn",
    "Pos",
    "Tbn",
    "Euph",
    "Tenh",
    "Thn",
    "Bariton",
    "Klar",
    "Kl",
    "Sax",
    "ASax",
    "TSax",
    "BSax",
    "Picc",
    "Fag",
    "Perc",
    "Schlzg",
    "Pk",
)
_ACCIDENTAL_DIGITS = {0: FLAT, 1: NATURAL, 2: SHARP}


@dataclass(frozen=True)
class ScoreMetadata:
    """What forScore knows about one PDF.

    :param file_path: Name of the PDF in forScore, the key that setlists refer to.
    :param title: Title as shown in forScore, often with the part in it (see ``split_part``).
    :param composer: Composer without the arranger.
    :param arranger: Arranger, taken out of ``composer``.
    :param genre: Genre ("Weihnachten").
    :param tags: Keywords, in their order, without duplicates.
    :param labels: Labels; used for the instrument of the part.
    :param libraries: Libraries the PDF belongs to (usually one per ensemble).
    :param rating: Personal rating 1 to 5.
    :param difficulty: Difficulty 1 (easy) to 3 (hard).
    :param duration_seconds: Duration from minutes and seconds.
    :param tempo_bpm: Tempo in beats per minute.
    :param time_signature: Time signature such as ``"2/4"``.
    :param key: Key of the piece.
    :param added: When the PDF was added to forScore (backups only).
    """

    file_path: str
    title: str
    composer: str | None = None
    arranger: str | None = None
    genre: str | None = None
    tags: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    libraries: tuple[str, ...] = ()
    rating: int | None = None
    difficulty: int | None = None
    duration_seconds: int | None = None
    tempo_bpm: int | None = None
    time_signature: str | None = None
    key: MusicalKey | None = None
    added: datetime | None = None

    @property
    def instrument(self) -> str | None:
        """The instrument of the part, the first label.

        :return: The label, or ``None`` without labels.
        """
        return self.labels[0] if self.labels else None

    @classmethod
    def from_fields(cls, file_path: str, fields: Mapping[str, Any]) -> "ScoreMetadata":
        """Builds the metadata from the raw fields of one PDF.

        Values of the wrong type or out of range are dropped, never guessed.

        :param file_path: Name of the PDF.
        :param fields: Field name (without the ``<file>|`` prefix) to raw value.
        :return: The metadata.
        """
        composer, arranger = split_composer(_text(fields.get("composer")))
        minutes = _number(fields.get("minutes"), 0, 600)
        seconds = _number(fields.get("seconds"), 0, 59)
        duration = (minutes or 0) * 60 + (seconds or 0)
        key_number = _number(fields.get("key"), 0, 999)
        added = fields.get("added")
        return cls(
            file_path=_clip(file_path),
            title=_text(fields.get("title")) or _PDF_SUFFIX.sub("", _clip(file_path)),
            composer=composer,
            arranger=arranger,
            genre=_text(fields.get("genre")),
            tags=_list(fields.get("keywords")),
            labels=_list(fields.get("labels")),
            libraries=_list(fields.get("libraries")),
            rating=_number(fields.get("rating"), 1, 5),
            difficulty=_number(fields.get("difficulty"), 1, 3),
            duration_seconds=duration or None,
            tempo_bpm=_number(fields.get("bpm"), 1, MAX_BPM),
            time_signature=_time_signature(fields.get("signature")),
            key=decode_key(key_number) if key_number is not None else None,
            added=added if isinstance(added, datetime) else None,
        )


@dataclass(frozen=True)
class SetlistItem:
    """One line of a forScore setlist: a score or a separator.

    :param title: Title of the score, or the text of the separator.
    :param file_path: Name of the PDF; ``None`` for separators.
    :param identifier: forScore's id of the entry.
    :param heading: ``True`` for a separator (``Placeholder``), which Tutti shows as heading.
    """

    title: str
    file_path: str | None
    identifier: str | None = None
    heading: bool = False


@dataclass(frozen=True)
class Setlist:
    """A forScore setlist.

    :param name: Name of the setlist (in a ``.4ss`` export the name of the file).
    :param items: Lines in their order.
    :param library: Library the setlist belongs to, if forScore recorded one.
    """

    name: str
    items: tuple[SetlistItem, ...]
    library: str | None = None


@dataclass(frozen=True)
class ExportedFile:
    """A PDF inside a setlist export, with its metadata.

    :param metadata: What forScore knows about it.
    :param pdf: The PDF itself; for an export Tutti writes also a file, which the writer streams
        from disk instead of holding it in memory (#408). The reader always gives bytes, so code
        that only handles read files (``reader.py``, the import) may treat it as bytes.
    """

    metadata: ScoreMetadata
    pdf: bytes | Path

    @property
    def size(self) -> int:
        """Length of the PDF.

        :return: Bytes of the PDF, read from the file system for a path.
        """
        return self.pdf.stat().st_size if isinstance(self.pdf, Path) else len(self.pdf)


@dataclass(frozen=True)
class SetlistExport:
    """Content of a ``.4ss`` file.

    :param setlist: The setlist.
    :param files: The PDFs with metadata; empty for an export without files.
    """

    setlist: Setlist
    files: tuple[ExportedFile, ...] = ()


@dataclass(frozen=True)
class Backup:
    """Content of a ``.4sb`` backup that matters to Tutti (no PDFs are in a backup).

    :param files: Metadata of every PDF in the library.
    :param setlists: Setlists in forScore's order.
    """

    files: tuple[ScoreMetadata, ...]
    setlists: tuple[Setlist, ...]

    @property
    def libraries(self) -> tuple[str, ...]:
        """All library names of files and setlists, sorted.

        :return: The names, each once.
        """
        names = {name for item in self.files for name in item.libraries}
        names.update(setlist.library for setlist in self.setlists if setlist.library)
        return tuple(sorted(names, key=str.casefold))


def decode_key(number: int) -> MusicalKey | None:
    """Reads forScore's key number.

    :param number: The value of the field ``key``, e.g. ``300``.
    :return: The key, or ``None`` when the number does not follow the pattern.
    """
    letter, accidental, mode = number // 100, (number // 10) % 10, number % 10
    if not 1 <= letter <= len(LETTERS) or accidental not in _ACCIDENTAL_DIGITS or mode > 1:
        return None
    return MusicalKey(LETTERS[letter - 1], _ACCIDENTAL_DIGITS[accidental], mode == 1)


def encode_key(key: MusicalKey) -> int:
    """Writes a key as forScore's key number.

    :param key: The key.
    :return: The number, e.g. ``300`` for E flat major.
    """
    accidental = {value: digit for digit, value in _ACCIDENTAL_DIGITS.items()}[key.accidental]
    return (LETTERS.index(key.letter) + 1) * 100 + accidental * 10 + int(key.minor)


def split_composer(text: str | None) -> tuple[str | None, str | None]:
    """Separates composer and arranger, which forScore keeps in one field.

    :param text: The field, e.g. ``"Anna Muster arr. Ben Beispiel"``.
    :return: Composer and arranger; either may be ``None``.
    """
    if not text:
        return None, None
    match = _ARRANGER_MARK.search(text)
    if not match:
        return text, None
    composer = text[: match.start()].strip(" ,;/") or None
    arranger = text[match.end() :].strip(" ,;/") or None
    return composer, arranger


def join_composer(composer: str | None, arranger: str | None) -> str | None:
    """Writes composer and arranger as forScore's one field.

    Commas and semicolons between names become " / ": forScore reads a comma as the border between
    two people and sorts each by surname, so "Anna Muster, Ben Beispiel" came out as two people
    sorted under "Beispiel" and "Muster" (#401). Whether a comma separates two people or surname
    and first name cannot be told apart; "Muster, Anna" is only no longer split by forScore.

    :param composer: Composer, may be empty.
    :param arranger: Arranger, may be empty.
    :return: ``"X arr. Y"``, one of both alone, or ``None``.
    """
    composer = name_list(composer)
    arranger = name_list(arranger)
    if composer and arranger:
        return f"{composer} arr. {arranger}"
    if arranger:
        return f"arr. {arranger}"
    return composer or None


def name_list(names: str | None) -> str | None:
    """Joins the names of a person field with " / " instead of commas or semicolons.

    :param names: Composer or arranger as stored in Tutti, may be empty.
    :return: The text with forScore's separator, ``None`` for an empty one.
    """
    parts = [part for part in _NAME_LIST.split((names or "").strip(" ,;")) if part]
    return NAME_SEPARATOR.join(parts) or None


def split_part(title: str, instruments: Iterable[str]) -> tuple[str, str | None]:
    """Separates the part from a title like ``"Beispielmarsch Horn 2 F"``.

    The title is cut at the first instrument name that stands as a word of its own after the
    piece's name; separators around it become spaces. A title that starts with the instrument
    is left alone, there is no piece name before it.

    :param title: Title or file name from forScore.
    :param instruments: Instrument names and synonyms to look for, e.g. the label of the PDF.
    :return: Name of the piece and the part (``"Horn 2 F"``), or the title and ``None``.
    """
    clean = _PDF_SUFFIX.sub("", title).strip()
    names = sorted({name.strip() for name in instruments if name and name.strip()}, key=len)
    best = _part_pattern(tuple(reversed(names))).search(clean) if names else None
    if best is None:
        return clean, None
    piece = clean[: best.start()].strip(_SEPARATORS)
    if not piece:
        return clean, None
    part = " ".join(re.split(rf"[{re.escape(_SEPARATORS)}]+", best["part"])).strip()
    return piece, part or None


@lru_cache(maxsize=64)
def _part_pattern(names: tuple[str, ...]) -> re.Pattern[str]:
    """Builds the pattern that finds the first of several instrument names in a title.

    :param names: Instrument names, longest first, so "Horn in F" wins over "Horn" at the
        same place.
    :return: Pattern with the group ``part`` from the name to the end of the title.
    """
    separators = re.escape(_SEPARATORS)
    alternatives = "|".join(re.escape(name) for name in names)
    return re.compile(
        rf"[{separators}]+(?P<part>(?:{alternatives})(?=$|[\d{separators}]).*)$", re.IGNORECASE
    )


def _clip(text: str) -> str:
    """Composes a text and cuts it to ``MAX_TEXT_LENGTH`` characters.

    forScore runs on Apple devices, which often write "ü" as "u" plus a combining mark (NFD);
    names, search and the cutting of the part expect the composed form (NFC).

    :param text: Any text.
    :return: The text in NFC, at most ``MAX_TEXT_LENGTH`` long.
    """
    return unicodedata.normalize("NFC", text)[:MAX_TEXT_LENGTH]


def _text(value: Any) -> str | None:
    """Takes a text field.

    :param value: Raw value.
    :return: The stripped text, ``None`` when empty or not a text.
    """
    if not isinstance(value, str):
        return None
    return _clip(value.strip()) or None


def _list(value: Any) -> tuple[str, ...]:
    """Splits a comma-separated field such as ``keywords``.

    :param value: Raw value.
    :return: The entries in order, each once, empty ones dropped.
    """
    text = _text(value)
    if not text:
        return ()
    entries = [entry.strip() for entry in text.split(",")]
    return tuple(dict.fromkeys(entry for entry in entries if entry))


def _number(value: Any, low: int, high: int) -> int | None:
    """Takes a whole number in a range.

    :param value: Raw value (number or text of digits).
    :param low: Smallest value accepted.
    :param high: Largest value accepted.
    :return: The number, ``None`` when missing, not a number or out of range.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str):
        text = value.strip()
        # Six digits cover every field; longer texts would also hit Python's limit for int()
        if not (text.isascii() and text.isdigit() and len(text) <= 6):
            return None
        value = int(text)
    if not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def _time_signature(value: Any) -> str | None:
    """Takes a time signature such as ``"6/8"``.

    :param value: Raw value.
    :return: The signature without spaces, ``None`` when it is none.
    """
    match = _TIME_SIGNATURE.match(value) if isinstance(value, str) else None
    if not match or int(match[1]) == 0 or int(match[2]) == 0:
        return None
    return f"{int(match[1])}/{int(match[2])}"
