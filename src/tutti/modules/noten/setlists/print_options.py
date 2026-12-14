# SPDX-License-Identifier: AGPL-3.0-or-later
"""Variants and column choice of the setlist print view.

A setlist goes to different readers: the musicians on stage need a plain list, the organizers want
duration and archive numbers, GEMA wants composer, arranger, publisher and work number. The print
view offers these as variants and lets a Notenwart tick single columns on top. Whoever prints the
list for the musicians can add the recording links of the pieces (#530), whatever the variant.
"""

from dataclasses import dataclass
from urllib.parse import urlencode

from tutti.i18n import _l

# Order is the order in the "Anpassen" form and in the table
COLUMN_LABELS = {
    "composer": _l("Komponist"),
    "arranger": _l("Arrangeur"),
    "publisher": _l("Verlag"),
    "gema_work_number": _l("GEMA-Werknummer"),
    "archive_number": _l("Archivnummer"),
    "duration": _l("Dauer"),
    "musical": _l("Tonart, Taktart und Tempo"),
}

VARIANT_LABELS = {
    "musiker": _l("Musiker"),
    "orga": _l("Organisation"),
    "gema": _l("GEMA"),
}

VARIANT_COLUMNS = {
    "musiker": frozenset(),
    "orga": frozenset({"composer", "arranger", "archive_number", "duration"}),
    "gema": frozenset({"composer", "arranger", "publisher", "gema_work_number", "duration"}),
}

DEFAULT_VARIANT = "orga"

# The public share link never shows archive numbers, publisher or work numbers, nor the recording
# links of the pieces: those are an option of whoever prints the list (#530). The own recordings
# of the setlist are the one exception, shown when the link was created with
# `share_show_recordings` (#778)
PUBLIC_COLUMNS = frozenset({"composer", "arranger", "duration"})

# Columns that get their own table column; composer and arranger share the line under the title
TABLE_COLUMNS = ("musical", "publisher", "gema_work_number", "archive_number", "duration")

# Table columns short enough that the table still reads well at half the page width (#852)
NARROW_COLUMNS = frozenset({"archive_number", "duration"})


@dataclass(frozen=True)
class PrintOptions:
    """What the print view shows.

    :param variant: Key of the chosen variant, ``custom`` when the columns were ticked by hand.
    :param columns: Keys from ``COLUMN_LABELS`` that are shown.
    :param recordings: Whether each piece shows the link to its recording (#530).
    """

    variant: str
    columns: frozenset[str]
    recordings: bool = False

    @property
    def table_columns(self) -> list[str]:
        """Columns that need a table cell, in table order."""
        return [column for column in TABLE_COLUMNS if column in self.columns]

    @property
    def two_columns_allowed(self) -> bool:
        """Whether a long list may be printed in two columns side by side (#852).

        Only a narrow table qualifies: title plus at most one short extra column (duration or
        archive number), and no recording links, whose long addresses need the full width. Wide
        variants (organizers, GEMA) always stay in one column. ``print.js`` decides at print time
        whether the list needs the second column at all.
        """
        extra = self.table_columns
        return not self.recordings and len(extra) <= 1 and set(extra) <= NARROW_COLUMNS

    @property
    def column_count(self) -> int:
        """Number of table columns including number and title, for heading rows."""
        return 2 + len(self.table_columns)


def resolve_print_options(
    variant: str | None, custom: bool, columns: list[str] | None, *, recordings: bool = False
) -> PrintOptions:
    """Turns the query of the print view into the options to render.

    Unknown variants fall back to the default and unknown column keys are ignored, so a changed
    or hand-edited address never breaks the page.

    :param variant: Variant key from the address, ``None`` for the default.
    :param custom: ``True`` when the column form was submitted; then only ``columns`` count.
    :param columns: Column keys ticked in the form.
    :param recordings: Whether the recording links are added, independent of the columns.
    :return: Options for the template.
    """
    if custom:
        known = {column for column in columns or [] if column in COLUMN_LABELS}
        return PrintOptions(variant="custom", columns=frozenset(known), recordings=recordings)
    key = variant if variant in VARIANT_COLUMNS else DEFAULT_VARIANT
    return PrintOptions(variant=key, columns=VARIANT_COLUMNS[key], recordings=recordings)


PUBLIC_OPTIONS = PrintOptions(variant="public", columns=PUBLIC_COLUMNS)


def recordings_toggle_query(options: PrintOptions) -> str:
    """Builds the query of the print view with the recording links switched the other way (#530).

    The query is built from the resolved options, not from the address, so variant and ticked
    columns stay as shown and a hand-edited address gives the same link as the default.

    :param options: Options of the page being shown.
    :return: Query string with a leading ``?``.
    """
    if options.variant == "custom":
        query = [("anpassen", "1")]
        query += [("spalten", key) for key in COLUMN_LABELS if key in options.columns]
    else:
        query = [("variante", options.variant)]
    if not options.recordings:
        query.append(("aufnahmen", "1"))
    return "?" + urlencode(query)
