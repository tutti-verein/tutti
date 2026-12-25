# SPDX-License-Identifier: AGPL-3.0-or-later
"""Words a change stored as ``[old, new]`` for the history page (#1258).

For kinds that store changes directly as ``{field: [old, new]}`` and word them themselves
(``HistoryKind.change_text``). Stored events never change and an import takes them over
unchecked, so nothing here trusts them: what is no pair of plain values only reads "geändert".
The texts are plain, the template escapes them.
"""

from collections.abc import Callable, Mapping
from datetime import date, time

from tutti.i18n import _, format_day
from tutti.stored_text import amount_text, stored_amount, stored_label

# Longest text of one value on the page; longer ones end with "…"
MAX_VALUE = 200
# Whole numbers beyond that are no value of any field, and very long ones cannot become text
_MAX_BITS = 64
# No amount of a club reaches this; one like 1e999999 would become a text of a million digits
_MAX_AMOUNT = 10**15


def change_words(values: object, word: Callable[[object], str]) -> str:
    """Words one change.

    :param values: Stored change, ``[old, new]``.
    :param word: Words one value that is neither empty nor yes or no.
    :return: ``alt → neu`` with ``–`` for an empty value; only "geändert" when the stored change is
        no pair of plain values or both sides read the same.
    """
    if not isinstance(values, list) or len(values) != 2 or not all(map(_is_plain, values)):
        return _("geändert")
    old, new = (_value(value, word) for value in values)
    return _("geändert") if old == new else f"{old} → {new}"


def day_words(value: object) -> str:
    """Words a day as the pages do.

    :param value: Stored ISO day.
    :return: The day in the language of the request; anything else as text.
    """
    try:
        return format_day(date.fromisoformat(str(value)))
    except ValueError:
        return str(value)


def time_words(value: object) -> str:
    """Words a time as the pages do.

    :param value: Stored ISO time.
    :return: Hours and minutes; anything else as text.
    """
    try:
        return time.fromisoformat(str(value)).strftime("%H:%M")
    except ValueError:
        return str(value)


def label_words(labels: Mapping[str, object]) -> Callable[[object], str]:
    """Makes the words of a choice like a status.

    :param labels: Label by stored key.
    :return: Names a key in the language of the request; an unknown one stays as stored.
    """
    return lambda value: str(stored_label(value, labels))


def amount_words(value: object) -> str:
    """Words an amount like the changed amounts of a history.

    :param value: Stored decimal text.
    :return: The amount in the notation of the request; anything else as text.
    """
    number = stored_amount(value)
    return str(value if number is None or abs(number) >= _MAX_AMOUNT else amount_text(value))


def event_lines(*details: tuple[str, object, Callable[[object], str]]) -> list[tuple[str, str]]:
    """Words details that are no change, e.g. the amount of a deleted entry (#1265).

    :param details: Label, stored value and its words of each line.
    :return: Label and text; what is empty or no plain value is left out.
    """
    return [
        (label, _value(value, word))
        for label, value, word in details
        if _is_plain(value) and value is not None and value != ""
    ]


def names_words(value: object, word: Callable[[object], str] = str) -> str | None:
    """Words a list of names.

    :param value: Stored list.
    :param word: Words one name.
    :return: The names separated by commas, ``–`` for none; ``None`` when it is no list of texts.
    """
    if not isinstance(value, list) or not all(isinstance(each, str) for each in value):
        return None
    return _shortened(", ".join(word(each) for each in value)) or "–"


def _is_plain(value: object) -> bool:
    """Tells whether a stored value can be shown.

    :param value: Stored value.
    :return: ``True`` for none, a text, yes or no and a number of usual size.
    """
    if isinstance(value, int):
        return value.bit_length() <= _MAX_BITS
    return value is None or isinstance(value, str | float)


def _value(value: object, word: Callable[[object], str]) -> str:
    """Words one plain value.

    :param value: Stored value.
    :param word: Words of the field.
    :return: Readable text of at most ``MAX_VALUE`` characters.
    """
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return _("Ja") if value else _("Nein")
    return _shortened(word(value))


def _shortened(text: str) -> str:
    """Cuts a long text.

    :param text: Text of a value.
    :return: At most ``MAX_VALUE`` characters.
    """
    return text if len(text) <= MAX_VALUE else f"{text[: MAX_VALUE - 1]}…"
