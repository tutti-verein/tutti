# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tuning and part designation of a part file, a lineup line and a member's instrument (#282).

An instrument is only the instrument ("Klarinette"); in which tuning a part is written (B, Es,
F …) and which part it is ("1", "2", "Solo", "Obligat", "1+2") belong to the part itself.
Decision of 27.11.2026 in #282: tuning per part, free part designations, the member's tuning
optional. Every rule about both lives here, so files, lineups, folders, history and the API
name and sort them alike. Imports nothing of the models.
"""

import re
import uuid
from typing import Protocol

from tutti.i18n import _

# Tunings in the German spelling and the order they are listed in
TUNINGS = ("C", "Des", "D", "Es", "E", "F", "Ges", "G", "As", "A", "B", "H")
# Other spellings of a tuning, lower case, mapped to the German one
_TUNING_ALIASES = {
    **{tuning.lower(): tuning for tuning in TUNINGS},
    "bb": "B",
    "b♭": "B",
    "eb": "Es",
    "e♭": "Es",
    "ab": "As",
    "a♭": "As",
    "db": "Des",
    "d♭": "Des",
    "gb": "Ges",
    "g♭": "Ges",
}


class OwnPart(Protocol):
    """What the choice of a member's parts compares: a member's instrument or a chosen part.

    ``MemberInstrument`` fits, and so does the part a Notenwart picks for Meine Mappe (#392).
    """

    @property
    def instrument_id(self) -> uuid.UUID:
        """The instrument."""
        ...

    @property
    def tuning(self) -> str | None:
        """Tuning, ``None`` for any."""
        ...

    @property
    def part(self) -> str | None:
        """Part designation, ``None`` for any."""
        ...


# Longest tuning and part designation stored
MAX_TUNING_LENGTH = 20
MAX_PART_LENGTH = 20
# Instruments whose tuned name becomes another instrument, not a tuning of the same one
_RENAMED = {("horn", "Es"): "Althorn"}
# "Klarinette in B", "Horn in Es": the name of an instrument with its tuning
_TUNED_NAME = re.compile(r"^(?P<name>.+?)\s+in\s+(?P<tuning>\S+)$", re.IGNORECASE)
# A number at the start of a part designation, for sorting ("1+2" after "1")
_LEADING_NUMBER = re.compile(r"^(\d+)")
# Separators between the parts of a combined designation ("1+2", "1/2", "1-2", "1 & 2")
_COMBINED = re.compile(r"\s*(?:\+|/|&|-|und)\s*", re.IGNORECASE)


def is_number(text: str) -> bool:
    """Tells whether a text is a plain number of ASCII digits.

    ``str.isdigit`` also accepts "²" or "①", which ``int`` refuses; parts use this instead.

    :param text: Text to look at.
    :return: ``True`` for "1" or "02", ``False`` for "", "²" or "1a".
    """
    return text.isascii() and text.isdigit()


def short_number(text: str, digits: int = 6) -> int | None:
    """Reads a small number out of a form or an address, where anything else does not count.

    :param text: Text as sent.
    :param digits: Most digits; a longer one is no number anybody chose.
    :return: The number, ``None`` for everything ``is_number`` refuses and for longer ones.
    """
    return int(text) if is_number(text) and len(text) <= digits else None


class PartError(ValueError):
    """A tuning or part designation is too long; the message is German."""


def known_tuning(text: str | None) -> str | None:
    """Finds the German tuning for a known spelling.

    :param text: A tuning as typed or read, with or without a leading "in".
    :return: The German spelling (``"B"`` for "Bb"), ``None`` when it is no known tuning.
    """
    value = (text or "").strip()
    if value.lower().startswith("in "):
        value = value[3:].strip()
    return _TUNING_ALIASES.get(value.lower())


def clean_tuning(text: str | None) -> str | None:
    """Checks a tuning: known spellings become German, other short texts stay as they are.

    :param text: The tuning as entered.
    :return: The tuning, ``None`` when empty.
    :raises PartError: when it is longer than ``MAX_TUNING_LENGTH``.
    """
    value = (text or "").strip()
    if value.lower().startswith("in "):
        value = value[3:].strip()
    if not value:
        return None
    if len(value) > MAX_TUNING_LENGTH:
        raise PartError(
            _("Die Stimmung darf höchstens {max} Zeichen lang sein.").format(max=MAX_TUNING_LENGTH)
        )
    return _TUNING_ALIASES.get(value.lower(), value)


def clean_part(text: str | int | None) -> str | None:
    """Checks a part designation: numbers lose leading zeros and a trailing dot.

    :param text: The designation as entered, or a number.
    :return: The designation ("2" for "02" or "2."), ``None`` when empty.
    :raises PartError: when it is longer than ``MAX_PART_LENGTH``.
    """
    value = str(text).strip() if text is not None else ""
    if value.endswith(".") and is_number(value[:-1]):
        value = value[:-1]
    if is_number(value):
        value = str(int(value))
    if not value:
        return None
    if len(value) > MAX_PART_LENGTH:
        raise PartError(
            _("Die Stimme darf höchstens {max} Zeichen lang sein.").format(max=MAX_PART_LENGTH)
        )
    return value


def covered_parts(part: str | None) -> set[str]:
    """Lists the single parts a designation covers: "1+2" covers "1" and "2".

    :param part: Part designation.
    :return: The designation itself and, for a combination of numbers, each of them (lower case).
    """
    if part is None:
        return set()
    found = {part.lower()}
    pieces = [piece for piece in _COMBINED.split(part) if piece]
    if len(pieces) > 1 and all(is_number(piece) for piece in pieces):
        found.update(str(int(piece)) for piece in pieces)
    return found


def part_sort_key(part: str | None) -> tuple:
    """Sort key of parts: no part first, then by leading number, then words.

    :param part: Part designation.
    :return: Key for ``sorted``.
    """
    if part is None:
        return (0, 0, "")
    match = _LEADING_NUMBER.match(part)
    if match:
        return (1, int(match.group(1)), part.lower())
    return (2, 0, part.lower())


def tuning_sort_key(tuning: str | None) -> tuple:
    """Sort key of tunings: no tuning first, then in the order of ``TUNINGS``, others after.

    :param tuning: The tuning.
    :return: Key for ``sorted``.
    """
    if tuning is None:
        return (0, 0, "")
    if tuning in TUNINGS:
        return (1, TUNINGS.index(tuning), "")
    return (2, 0, tuning.lower())


def same_tuning(first: str | None, second: str | None) -> bool:
    """Tells whether two tunings agree; a missing tuning agrees with every one.

    :param first: One tuning.
    :param second: The other.
    :return: ``True`` when one is missing or both are equal whatever the case.
    """
    return first is None or second is None or first.lower() == second.lower()


def split_tuned_name(name: str) -> tuple[str, str] | None:
    """Splits an instrument name with a known tuning, "Klarinette in B" into ("Klarinette", "B").

    "Horn in Es" is the Althorn, not a tuning of the (French) horn.

    :param name: Name of an instrument.
    :return: Instrument name and German tuning, ``None`` when the name holds no known tuning.
    """
    match = _TUNED_NAME.match(name.strip())
    if match is None:
        return None
    tuning = known_tuning(match.group("tuning"))
    if tuning is None:
        return None
    base = match.group("name").strip()
    return _RENAMED.get((base.lower(), tuning), base), tuning


def describe(name: str, tuning: str | None = None, part: str | None = None) -> str:
    """Names a part for lists, history and download names: "Klarinette in B 2", "Trompete Solo".

    :param name: Name of the instrument.
    :param tuning: Its tuning, if any.
    :param part: Its designation, if any.
    :return: The label.
    """
    label = f"{name} in {tuning}" if tuning else name
    return f"{label} {part}" if part else label


def parts_text(parts: list[str]) -> str:
    """Lists the parts of a lineup line: "1, 2, 3, Solo".

    :param parts: Designations of the line.
    :return: The text, empty for a line with one unnamed part.
    """
    return ", ".join(sorted(parts, key=part_sort_key))
