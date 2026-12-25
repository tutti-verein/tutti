# SPDX-License-Identifier: AGPL-3.0-or-later
"""How long a text and how large a number of an input may be, one rule for pages and API (#1233).

Most fields have a limit of their own next to the code that stores them. This module holds the
ones for everything that had none: far above what a club enters, but low enough that no input
fills the database or breaks an index. The services check them with ``check_text`` and
``check_count``, so pages, API and assistants give the same answer; ``Shown`` in
``api/models.py`` names the same constant in the API schema.

A value the object holds already is never refused, as a form sends every field again and an old
long text must not block the others. An import takes over what it finds (``date_limits.any_day``).
"""

from collections.abc import Callable, Mapping

from tutti.date_limits import import_runs
from tutti.i18n import _

# Largest number an integer column takes
MAX_INTEGER = 2**31 - 1
# Largest whole number every app reads exactly, for the counters behind ``version``
MAX_COUNTER = 2**53 - 1
# Name of something without a limit of its own: a group, an instrument, a quota profile
MAX_NAME_LENGTH = 200
# Entries of a list that people put together by hand, for example the roles of a member
MAX_ENTRIES = 100
# Ids of a list that may name everything there is, for example the members a mail goes to
MAX_IDS = 1000
# Longest search or opaque text (version, cursor) an app sends back
MAX_QUERY_LENGTH = 200
MAX_TOKEN_LENGTH = 500


class InputLimitError(ValueError):
    """An input is longer or larger than its field takes; ``str()`` is the text for the user.

    A route need not catch it: ``tutti.errors`` answers with 422 and the message at the field, for
    a page as for the API. A page that shows its form again catches it like its other errors.

    :param message: Translated text.
    :param field: Name of the field.
    """

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


def check_text(
    field: str,
    label: str,
    value: str | None,
    limit: int = MAX_NAME_LENGTH,
    *,
    stored: str | None = None,
    refuse: Callable[[str, str], Exception] = InputLimitError,
) -> None:
    """Refuses a new text that is too long, measured without the spaces around it.

    :param field: Name of the field.
    :param label: Translated name of the field for the message.
    :param value: Text as entered, ``None`` for an empty one.
    :param limit: Most characters.
    :param stored: Text the object holds already, which is never refused.
    :param refuse: Builds the error of a module from the text and the name of the field.
    :raises Exception: What ``refuse`` builds.
    """
    text = (value or "").strip()
    if len(text) <= limit or text == (stored or "").strip() or import_runs():
        return
    raise refuse(
        _("{label} ist zu lang (höchstens {max} Zeichen).").format(label=label, max=limit), field
    )


def check_texts(
    labels: Mapping[str, str], given: object, stored: object = None, limit: int = MAX_NAME_LENGTH
) -> None:
    """Refuses the first of several texts of an input that is too long.

    :param labels: Labels by the name of the field, marked with ``N_``.
    :param given: Form or body with the fields as attributes.
    :param stored: Object that holds the texts under the same names already.
    :param limit: Most characters of each.
    :raises InputLimitError: When a new text is longer.
    """
    for field, label in labels.items():
        value, old = getattr(given, field), getattr(stored, field, None)
        check_text(field, _(label), value, limit, stored=old)


def check_count(
    field: str,
    count: int,
    limit: int = MAX_ENTRIES,
    *,
    stored: int = 0,
    refuse: Callable[[str, str], Exception] = InputLimitError,
) -> None:
    """Refuses a list with too many entries.

    :param field: Name of the field.
    :param count: Number of entries sent.
    :param limit: Most entries.
    :param stored: Number of entries the object holds already; as many are never refused.
    :param refuse: Builds the error of a module from the text and the name of the field.
    :raises Exception: What ``refuse`` builds.
    """
    if count <= max(limit, stored) or import_runs():
        return
    raise refuse(_("Höchstens {max} Einträge.").format(max=limit), field)
