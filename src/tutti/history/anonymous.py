# SPDX-License-Identifier: AGPL-3.0-or-later
"""How an anonymised recipient of a loan is stored and shown (#586).

Retiring or deleting an item removes the names of its free-text recipients from loans and history,
erasing a person of the card index removes theirs from what came back (#1152). What replaces them
is a key, not a text in some language: ``shown_recipient`` names it in the language of the reader.
Loans and events anonymised before #586 hold the German text.
"""

from tutti.i18n import _
from tutti.stored_text import in_source_language

# What an anonymised recipient is stored as from now on
ANONYMOUS = "anonymised"
# The German text stored before #586
LEGACY_ANONYMOUS = "Anonymisiert"
# Stored instead of the name of a person whose data were erased from the card index
DELETED_PERSON = "deleted_person"
# All stored forms that are no name of a recipient
ANONYMOUS_NAMES = (ANONYMOUS, LEGACY_ANONYMOUS, DELETED_PERSON)


def shown_recipient(name: str | None) -> str | None:
    """Names a recipient of a loan or an event in the language of the request.

    :param name: Stored recipient name, ``None`` or empty when there is none.
    :return: "Anonymized"/"Anonymisiert" for an anonymised recipient, "Deleted person"/"Gelöschte
        Person" for an erased one, else the name unchanged.
    """
    if name == DELETED_PERSON:
        return _("Gelöschte Person")
    return _("Anonymisiert") if name in ANONYMOUS_NAMES else name


def api_recipient(name: str | None) -> str | None:
    """Names a recipient for the API, which keeps answering in German (#586).

    The API answered "Anonymisiert" before anonymised recipients were stored as a key, and apps
    show the field as it is, so it stays German whatever the language of the request.

    :param name: Stored recipient name, ``None`` or empty when there is none.
    :return: "Anonymisiert" for an anonymised recipient, "Gelöschte Person" for an erased one,
        else the name unchanged.
    """
    return in_source_language(lambda: shown_recipient(name))
