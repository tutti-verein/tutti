# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shows values the core stores in the language of the viewer, also those stored in German (#581).

Stored data keeps keys and raw values: a status as ``done``, an amount as decimal text
(``180.00``), a scope of loan terms as its key. Older entries hold what the page showed when
they were written, German labels like ``Erledigt`` and amounts like ``180,00 €``; they are never
migrated. The helpers here read both: a key or a known German label becomes the label in the
language of the request, a German amount the amount in its notation, and anything unknown stays
as it was stored. Texts with a fixed German frame (``Rollen: …``) are found again through
``template_values`` and written anew with the translated frame.
"""

import re
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from functools import cache

from tutti.display_text import shown
from tutti.i18n import SOURCE_LANGUAGE, format_money, reset_language, set_language

# Amount as pages and history wrote it before #581: "1299,00 €"
_GERMAN_AMOUNT = re.compile(r"^(-?\d+),(\d{2}) €$")


def in_source_language[T](call: Callable[[], T]) -> T:
    """Runs a call with every translation in German, the source language.

    :param call: Builds a text or a value, e.g. the details of an event for the API.
    :return: What ``call`` returned.
    """
    token = set_language(SOURCE_LANGUAGE)
    try:
        return call()
    finally:
        reset_language(token)


def source_text(label: object) -> str:
    """Returns the German form of a marked label.

    :param label: A text marked with ``N_`` or a lazy text made with ``_l``.
    :return: The label as written in the source.
    """
    return in_source_language(lambda: shown(label))


def stored_label(value: object, labels: Mapping[str, object]) -> object:
    """Names a stored key, or a German label of older entries, in the language of the request.

    :param value: Stored value: a key of ``labels`` or the German label written before #581.
    :param labels: Label by key (string keys or ``StrEnum`` members), marked with ``N_``/``_l``.
    :return: The translated label; anything else, ``None`` included, unchanged.
    """
    if not isinstance(value, str):
        return value
    for key, label in labels.items():
        if value == str(key) or value == source_text(label):
            return shown(label)
    return value


def stored_amount(value: object) -> Decimal | None:
    """Reads an amount as stored: decimal text, a number or the German text of older entries.

    :param value: Stored value, e.g. ``"180.00"``, ``180`` or ``"180,00 €"``.
    :return: The finite amount, ``None`` when the value is no amount.
    """
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        return None
    text = str(value)
    if match := _GERMAN_AMOUNT.match(text):
        text = f"{match[1]}.{match[2]}"
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def amount_text(value: object) -> object:
    """Formats a stored amount in the notation of the request.

    :param value: Stored value, see ``stored_amount``.
    :return: e.g. ``180,00 €`` or ``€180.00``; a value that is no amount unchanged.
    """
    number = stored_amount(value)
    return value if number is None else format_money(number)


@cache
def _pattern(template: str) -> re.Pattern[str]:
    """Builds the expression that finds the values of a text written with a template.

    :param template: German text with ``{name}`` placeholders.
    :return: Anchored expression with one named group per placeholder.
    """
    parts = re.split(r"\{(\w+)\}", template)
    body = "".join(
        re.escape(part) if index % 2 == 0 else f"(?P<{part}>.*?)"
        for index, part in enumerate(parts)
    )
    return re.compile(f"^{body}$", re.DOTALL)


def template_values(template: str, text: str) -> dict[str, str] | None:
    """Reads the values of a text that was written with a German template.

    :param template: The German template, marked with ``N_`` (``Rollen: {names}``).
    :param text: Stored text.
    :return: Values by placeholder name, ``None`` when the text does not follow the template.
    """
    match = _pattern(template).match(text)
    return match.groupdict() if match else None


def translated_template(
    template: str, text: str, convert: Callable[[str, str], str] | None = None
) -> str | None:
    """Writes a stored German text again with the translated template.

    :param template: The German template, marked with ``N_``.
    :param text: Stored text.
    :param convert: Translates one value, called with placeholder name and value.
    :return: The text in the language of the request, ``None`` when it does not follow the
        template.
    """
    values = template_values(template, text)
    if values is None:
        return None
    if convert is not None:
        values = {name: convert(name, value) for name, value in values.items()}
    return shown(template).format(**values)
