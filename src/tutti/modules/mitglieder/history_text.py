# SPDX-License-Identifier: AGPL-3.0-or-later
"""Words the changes in the history of a person for the page (#1245).

The events keep ``{field: [old, new]}`` and describe periods, fees, honours, qualifications and
teacher data as a text of their time: with ISO or German days and with words in the language of
whoever made the change. Stored events never change, so this file reads both languages and writes
the text anew in the language of the reader. The API keeps the stored texts. What a reader may not
see is already hidden in the values that come here (``history.present_person_event``).
"""

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any, get_args

from tutti.i18n import N_, Language, _, format_day, format_number, gettext, translations

_DAY = re.compile(r"\b(?:(\d{4})-(\d{2})-(\d{2})|(\d{2})\.(\d{2})\.(\d{4}))\b")
# As ``fees._describe_fee`` writes it
_FEE = re.compile(
    r"^(?P<name>.*) ab (?P<start>\d{4}-\d{2}-\d{2})(?: bis (?P<end>\d{4}-\d{2}-\d{2}))?"
    r"(?P<own> \(eigener Betrag\))?(?P<free> \(beitragsfrei\))?$",
    re.DOTALL,
)
# As ``honours._describe`` writes it: name, state and its year or day
_HONOUR = re.compile(r"^(?P<name>.*) \((?P<state>[^\d()]+?) ?(?P<day>[\d.]*)\)$", re.DOTALL)
_HONOUR_STATES = (N_("vorgesehen"), N_("verliehen"))
# As ``qualifications._teacher_summary`` writes it, parts behind the free text of the instruments
_TEACHER_NUMBERS = ((N_("%(n)d Schüler"), "%(n)d"), (N_("%(h)s Wochenstunden"), "%(h)s"))
_TEACHER_WORDS = (N_("angelegt"), N_("Stundensatz geändert"))
# Longer than any number of students or hours is free text of the instruments. It stays as it is, a
# number of more digits than ``Decimal`` keeps could not be formatted
_NUMBER = r"(\d{1,6}(?:\.\d{1,2})?)"


def _forms(message: str) -> set[str]:
    """Lists how a text reads in every language, to find it in a stored text.

    :param message: German text.
    :return: The text in all languages of the app.
    """
    return {translations(language).gettext(message) for language in get_args(Language)}


def _days(text: str) -> str:
    """Writes the days in a text as the language of the request does.

    :param text: Text with ISO or German days.
    :return: The same text; what is no day of the calendar stays.
    """

    def shown(match: re.Match[str]) -> str:
        """Formats one day.

        :param match: The found day.
        :return: The day in the language of the request.
        """
        year, month, day = match.group(1, 2, 3) if match[1] else match.group(6, 5, 4)
        try:
            return format_day(date(int(year), int(month), int(day)))
        except ValueError:
            return match[0]

    return _DAY.sub(shown, text)


def _fee(text: str) -> str:
    """Words a fee: its kind, its days and whether it is an own amount or none.

    :param text: Stored description.
    :return: The description in the language of the request.
    """
    match = _FEE.match(text)
    if match is None:
        return _days(text)
    values = {"name": match["name"], "start": _days(match["start"])}
    if match["end"]:
        words = _("%(name)s ab %(start)s bis %(end)s") % {**values, "end": _days(match["end"])}
    else:
        words = _("%(name)s ab %(start)s") % values
    marks = [_("eigener Betrag")] if match["own"] else []
    marks += [_("beitragsfrei")] if match["free"] else []
    return f"{words} ({', '.join(marks)})" if marks else words


def _honour(text: str) -> str:
    """Words an honour with its state.

    :param text: Stored description.
    :return: The description in the language of the request.
    """
    match = _HONOUR.match(text)
    state = next((s for s in _HONOUR_STATES if match and match["state"] in _forms(s)), None)
    if match is None or state is None:
        return _days(text)
    return f"{match['name']} ({f'{gettext(state)} {_days(match["day"])}'.strip()})"


def _teacher(text: str) -> str:
    """Words the teacher data.

    :param text: Stored summary.
    :return: The summary in the language of the request; the instruments stay as entered.
    """
    return ", ".join(_teacher_part(part) for part in text.split(", "))


def _teacher_part(part: str) -> str:
    """Words one part of the teacher data.

    :param part: Text between two commas.
    :return: The part in the language of the request, unchanged when it is an instrument.
    """
    for word in _TEACHER_WORDS:
        if part in _forms(word):
            return gettext(word)
    for message, place in _TEACHER_NUMBERS:
        for form in _forms(message):
            match = re.fullmatch(re.escape(form).replace(re.escape(place), _NUMBER), part)
            if match:
                return gettext(message).replace(place, format_number(Decimal(match[1])))
    return part


# Fields with a described value; all others hold plain text, numbers or yes and no
_WORDED: dict[str, Callable[[str], str]] = {
    "statuses": _days,
    "areas": _days,
    "functions": _days,
    "instruments": _days,
    "qualifications": _days,
    "fees": _fee,
    "honours": _honour,
    "teacher": _teacher,
}


def _value(field: str, value: str | int | float | None) -> str:
    """Words one value.

    :param field: Name of the field.
    :param value: Stored value, ``bool`` counts as ``int``.
    :return: Readable text, ``–`` for none.
    """
    if value is None or value == "":
        return "–"
    if isinstance(value, bool):
        return _("Ja") if value else _("Nein")
    word = _WORDED.get(field)
    return word(str(value)) if word else str(value)


def change_text(field: str, values: Any) -> str:
    """Words one change of a person.

    :param field: Name of the field.
    :param values: Old and new value as the reader may see them.
    :return: ``alt → neu``, or only that it changed for a hidden or erased value and for one that
        is no text, number or yes and no.
    """
    changed = _("geändert")
    if not isinstance(values, list) or len(values) != 2:
        return changed
    old, new = values
    if old in (None, "") and new in (None, "", changed):
        return changed
    if not all(value is None or isinstance(value, str | int | float) for value in values):
        return changed
    return f"{_value(field, old)} → {_value(field, new)}"
