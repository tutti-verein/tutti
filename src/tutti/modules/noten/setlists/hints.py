# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hint lines the core writes into draft setlists, shown in the language of the reader (#581).

The forScore import (``importer.forscore_upload``) and the comparison with forScore
(``noten.forscore_sync``) mark pieces they could not place with a heading line: a German prefix
and the title from forScore. The line is an ordinary heading the Notenwart may edit, and the
import finds its line again by the whole text, so the prefix is stored in German, whatever language
the uploader uses. Pages and the forScore export of a folder show it translated through
``heading_text``; a heading without one of these prefixes, typed by a person, stays as it is.
"""

from tutti.display_text import shown
from tutti.i18n import N_

# A PDF of the forScore export that waits in the import assistant
PENDING_PREFIX = N_("Noch nicht importiert: ")
# A line of the forScore setlist whose PDF the export did not contain
NO_PDF_PREFIX = N_("Ohne PDF im Export: ")
# Comparison with forScore: a piece that is not in the stock
MISSING_PREFIX = N_("Nicht im Bestand: ")
# Comparison with forScore: a work with candidates that nobody chose, probably in the stock
UNMATCHED_PREFIX = N_("Nicht zugeordnet: ")
HINT_PREFIXES = (PENDING_PREFIX, NO_PDF_PREFIX, MISSING_PREFIX, UNMATCHED_PREFIX)


def heading_text(text: str | None) -> str:
    """Shows a heading of a setlist, with the prefix of a hint line translated.

    :param text: Stored text of the heading.
    :return: The text in the language of the request; ``""`` for ``None``.
    """
    if not text:
        return ""
    for prefix in HINT_PREFIXES:
        if text.startswith(prefix):
            return shown(prefix) + text.removeprefix(prefix)
    return text
