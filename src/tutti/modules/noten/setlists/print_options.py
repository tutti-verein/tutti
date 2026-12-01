# SPDX-License-Identifier: AGPL-3.0-or-later
"""Variants and column choice of the setlist print view.

A setlist goes to different readers: the musicians on stage need a plain list, the organizers want
duration and archive numbers, GEMA wants composer, arranger, publisher and work number. The print
view offers these as variants and lets a Notenwart tick single columns on top.
"""

from dataclasses import dataclass

# Order is the order in the "Anpassen" form and in the table
COLUMN_LABELS = {
    "composer": "Komponist",
    "arranger": "Arrangeur",
    "publisher": "Verlag",
    "gema_work_number": "GEMA-Werknummer",
    "archive_number": "Archivnummer",
    "duration": "Dauer",
    "musical": "Tonart, Taktart und Tempo",
}

VARIANT_LABELS = {
    "musiker": "Musiker",
    "orga": "Organisation",
    "gema": "GEMA",
}

VARIANT_COLUMNS = {
    "musiker": frozenset(),
    "orga": frozenset({"composer", "arranger", "archive_number", "duration"}),
    "gema": frozenset({"composer", "arranger", "publisher", "gema_work_number", "duration"}),
}

DEFAULT_VARIANT = "orga"

# The public share link never shows archive numbers, publisher or work numbers
PUBLIC_COLUMNS = frozenset({"composer", "arranger", "duration"})

# Columns that get their own table column; composer and arranger share the line under the title
TABLE_COLUMNS = ("musical", "publisher", "gema_work_number", "archive_number", "duration")


@dataclass(frozen=True)
class PrintOptions:
    """What the print view shows.

    :param variant: Key of the chosen variant, ``custom`` when the columns were ticked by hand.
    :param columns: Keys from ``COLUMN_LABELS`` that are shown.
    """

    variant: str
    columns: frozenset[str]

    @property
    def table_columns(self) -> list[str]:
        """Columns that need a table cell, in table order."""
        return [column for column in TABLE_COLUMNS if column in self.columns]

    @property
    def column_count(self) -> int:
        """Number of table columns including number and title, for heading rows."""
        return 2 + len(self.table_columns)


def resolve_print_options(
    variant: str | None, custom: bool, columns: list[str] | None
) -> PrintOptions:
    """Turns the query of the print view into the options to render.

    Unknown variants fall back to the default and unknown column keys are ignored, so a changed
    or hand-edited address never breaks the page.

    :param variant: Variant key from the address, ``None`` for the default.
    :param custom: ``True`` when the column form was submitted; then only ``columns`` count.
    :param columns: Column keys ticked in the form.
    :return: Options for the template.
    """
    if custom:
        known = {column for column in columns or [] if column in COLUMN_LABELS}
        return PrintOptions(variant="custom", columns=frozenset(known))
    key = variant if variant in VARIANT_COLUMNS else DEFAULT_VARIANT
    return PrintOptions(variant=key, columns=VARIANT_COLUMNS[key])


PUBLIC_OPTIONS = PrintOptions(variant="public", columns=PUBLIC_COLUMNS)
