# SPDX-License-Identifier: AGPL-3.0-or-later
"""How Tutti takes over the fields forScore keeps, shared by every module that reads forScore files.

The import assistant (#390) stores the fields of each PDF on its job, the comparison with the
stock (#391) carries those of a whole backup from page to page. Both keep them as plain JSON in
the shape of ``metadata_json`` and read them back through ``clean_metadata`` and ``piece_values``,
which check every value again, because JSON from a form or a client is not trusted. The names of
uploads (``.4ss``, ``.4sb``) are told apart here as well.

Rating, drawings and settings of the app are personal and never taken over.
"""

import contextlib
from pathlib import Path
from typing import Any

from tutti.forscore.metadata import MAX_TEXT_LENGTH, ScoreMetadata
from tutti.i18n import N_
from tutti.musical_keys import MusicalKey, clean_time_signature

# forScore rates difficulty from 1 to 3; Tutti keeps it as German text like the form, the
# history shows these words in the language of the reader (#581)
DIFFICULTY = {1: N_("leicht"), 2: N_("mittel"), 3: N_("schwer")}

SETLIST_SUFFIX = ".4ss"
BACKUP_SUFFIX = ".4sb"
GZIP_MAGIC = b"\x1f\x8b"

# The setlist name is limited like the edit form's
MAX_NAME_LENGTH = 200

# Most labels, libraries or keywords kept per PDF; forScore users have a handful
MAX_LIST_ENTRIES = 50
# Longest duration (10 hours) and fastest tempo read; anything beyond is a mistake in the file
MAX_DURATION_SECONDS = 36_000
MAX_TEMPO_BPM = 400

# Fields of the JSON that hold one text, and those that hold a list of texts
_TEXT_FIELDS = ("file_path", "title", "composer", "arranger", "genre")
_LIST_FIELDS = ("tags", "labels", "libraries")


def metadata_json(metadata: ScoreMetadata) -> dict[str, Any]:
    """Writes the fields of a forScore PDF as JSON.

    :param metadata: Fields as read by ``tutti.forscore``.
    :return: Plain values; the key as its code (``Eb``), the rating left out on purpose.
    """
    return {
        "file_path": metadata.file_path,
        "title": metadata.title,
        "composer": metadata.composer,
        "arranger": metadata.arranger,
        "genre": metadata.genre,
        "tags": list(metadata.tags),
        "labels": list(metadata.labels),
        "libraries": list(metadata.libraries),
        "difficulty": metadata.difficulty,
        "duration_seconds": metadata.duration_seconds,
        "tempo_bpm": metadata.tempo_bpm,
        "time_signature": metadata.time_signature,
        "musical_key": metadata.key.code if metadata.key else None,
    }


def text(value: Any) -> str | None:
    """Reads one text from stored JSON.

    :param value: The stored value.
    :return: The stripped text cut to ``MAX_TEXT_LENGTH``, ``None`` when empty or not a text.
    """
    if not isinstance(value, str):
        return None
    return value.strip()[:MAX_TEXT_LENGTH] or None


def texts(values: Any) -> list[str]:
    """Reads a list of texts from stored JSON, skipping anything else.

    :param values: The stored value.
    :return: The texts, stripped, each once, at most ``MAX_LIST_ENTRIES``.
    """
    if not isinstance(values, list):
        return []
    found = (text(value) for value in values[: MAX_LIST_ENTRIES * 2])
    return list(dict.fromkeys(value for value in found if value))[:MAX_LIST_ENTRIES]


def _whole(value: Any, low: int, high: int) -> int | None:
    """Reads a whole number in a range from stored JSON.

    :param value: The stored value.
    :param low: Smallest value accepted.
    :param high: Largest value accepted.
    :return: The number, ``None`` when missing, not a whole number or out of range.
    """
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return None


def clean_metadata(raw: Any) -> dict[str, Any]:
    """Checks fields in the shape of ``metadata_json`` that came back from a form or a client.

    :param raw: The JSON object of one PDF.
    :return: The same shape with every value checked; wrong values become ``None`` or empty.
    :raises ValueError: When ``raw`` is no object.
    """
    if not isinstance(raw, dict):
        raise ValueError("not an object")
    clean: dict[str, Any] = {key: text(raw.get(key)) for key in _TEXT_FIELDS}
    clean.update({key: texts(raw.get(key)) for key in _LIST_FIELDS})
    values = piece_values(raw)
    clean["difficulty"] = _whole(raw.get("difficulty"), 1, 3)
    for key in ("duration_seconds", "tempo_bpm", "time_signature", "musical_key"):
        clean[key] = values.get(key)
    return clean


def piece_values(metadata: dict[str, Any]) -> dict[str, Any]:
    """Collects the fields of the piece forScore knows, checked again after the JSON round trip.

    :param metadata: Fields in the shape of ``metadata_json``.
    :return: Field of ``Piece`` to value, only those with a value.
    """
    values: dict[str, Any] = {}
    genre = text(metadata.get("genre"))
    if genre:
        values["genre"] = genre[:200]
    tags = texts(metadata.get("tags"))
    if tags:
        values["tags"] = sorted({tag[:100] for tag in tags})
    duration = _whole(metadata.get("duration_seconds"), 1, MAX_DURATION_SECONDS)
    if duration is not None:
        values["duration_seconds"] = duration
    difficulty = metadata.get("difficulty")
    if difficulty in DIFFICULTY and not isinstance(difficulty, bool):
        values["difficulty"] = DIFFICULTY[difficulty]
    tempo = _whole(metadata.get("tempo_bpm"), 1, MAX_TEMPO_BPM)
    if tempo is not None:
        values["tempo_bpm"] = tempo
    signature = metadata.get("time_signature")
    if isinstance(signature, str):
        with contextlib.suppress(ValueError):
            values["time_signature"] = clean_time_signature(signature)
    key = metadata.get("musical_key")
    if isinstance(key, str):
        with contextlib.suppress(ValueError):
            values["musical_key"] = MusicalKey.from_code(key).code
    return values


def is_setlist_export(filename: str, head: bytes) -> bool:
    """Tells a forScore setlist export from a PDF.

    :param filename: Name of the upload.
    :param head: First bytes of the upload.
    :return: ``True`` for ``.4ss`` files or gzip data, which a PDF never is.
    """
    return filename.lower().endswith(SETLIST_SUFFIX) or head.startswith(GZIP_MAGIC)


def is_backup(filename: str) -> bool:
    """Tells a forScore backup by its name.

    :param filename: Name of the upload.
    :return: ``True`` for ``.4sb`` files.
    """
    return filename.lower().endswith(BACKUP_SUFFIX)


def setlist_name(filename: str) -> str:
    """Names the setlist after the file, as forScore does when it exports.

    :param filename: Name of the upload, possibly with a path.
    :return: The name without path and ``.4ss``.
    """
    name = Path(filename.replace("\\", "/")).name
    if name.lower().endswith(SETLIST_SUFFIX):
        name = name[: -len(SETLIST_SUFFIX)]
    return name.strip()[:MAX_NAME_LENGTH] or "forScore"
