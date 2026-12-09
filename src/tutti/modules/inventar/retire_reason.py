# SPDX-License-Identifier: AGPL-3.0-or-later
"""The reason a stocktaking gives for retiring a missing item, stored as key and day (#586).

Retiring items a stocktaking did not find writes a reason to the item and its history. It used to
be the German sentence with the day in German notation; now it is ``inventory-count:`` and the
day as ISO date, and the page writes the sentence in the language of the reader. Reasons from
before hold the German sentence, they are read back through its template and never migrated.
Reasons typed by a person are not touched.
"""

from datetime import date

from tutti.display_text import shown
from tutti.i18n import N_, format_day
from tutti.stored_text import template_values

# Start of the stored reason, followed by the day as ISO date
MISSING_PREFIX = "inventory-count:"
# The sentence the page shows, and the German text stored before #586
MISSING_TEXT = N_("Bei der Inventur am {day} nicht gefunden")
# Notation of the day in the old German text
_GERMAN_DAY = "%d.%m.%Y"


def missing_reason(day: date) -> str:
    """Builds the reason stored for an item a stocktaking did not find.

    :param day: Day the stocktaking was finished.
    :return: ``inventory-count:`` and the day as ISO date.
    """
    return f"{MISSING_PREFIX}{day.isoformat()}"


def _stored_day(value: str) -> date | None:
    """Reads the day of a stored reason, new or old.

    :param value: Stored reason.
    :return: The day, ``None`` when the reason is neither form.
    """
    try:
        if value.startswith(MISSING_PREFIX):
            return date.fromisoformat(value.removeprefix(MISSING_PREFIX))
        values = template_values(str(MISSING_TEXT), value)
        if values is not None:
            return date.fromisoformat("-".join(reversed(values["day"].split("."))))
    except ValueError:
        pass
    return None


def shown_reason(value: str | None) -> str | None:
    """Writes a stored retirement reason in the language of the request.

    :param value: Stored reason, ``None`` for none.
    :return: The sentence about the stocktaking with the day in the notation of the language;
        any other reason unchanged.
    """
    if not value:
        return value
    day = _stored_day(value)
    return value if day is None else shown(MISSING_TEXT).format(day=format_day(day))


def missing_reason_text(day: date) -> str:
    """Writes the reason of a stocktaking finished on a day, for the page that announces it.

    :param day: Day the stocktaking was finished.
    :return: The sentence in the language of the request.
    """
    return str(shown_reason(missing_reason(day)))
