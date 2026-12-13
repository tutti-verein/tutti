# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the export of the organisation leaves out for a reader without the matching rights (#728).

The export of the module from the administration (``/admin/export/organisation``) opens for whoever
maintains the templates (``organisation.vorlagen``) and reads the module (``organisation.lesen``).
That does not include the rights the pages ask for beyond reading, so the archive misses what the
pages and the API do not show that person either:

- the tables and columns that declare a right (``requires`` in ``table_export``): the card index of
  helpers and their requests, phone, email and note of contacts (``organisation.helfer``), the info
  sheets with their prints and the default texts (``organisation.schichten``) and the feedback
  entries (``organisation.feedback``);
- here the rows and files ``requires`` cannot name: documents and photos that belong to a feedback
  entry (they follow ``organisation.feedback``), and reservations and links to objects of another
  module whose read right the reader lacks (the pages show them only while the module is readable,
  ``module_readable``).

The account export holds everything.
"""

from collections.abc import Callable

from tutti.groups.table_export import ExportTable, ModuleTables
from tutti.modules.organisation.access import FEEDBACK

# Tables whose rows name an object of another module by its kind ``<module>.<object>``
KIND_TABLES = ("org_reservations", "org_references")


def _readable_kind(kind: str, may: Callable[[str | None], bool]) -> bool:
    """Tells whether the reader may read the module an object kind belongs to.

    :param kind: Kind of the object, ``<module>.<object>``.
    :param may: Tells whether the reader holds a permission.
    :return: ``True`` when the module has no read right or the reader holds it; an unknown module
        counts as not readable (fail closed).
    """
    # Imported here: the module registry imports this file when it builds the spec
    from tutti.modules import module_of

    spec = module_of(kind.split(".", 1)[0])
    return spec is not None and (spec.read_permission is None or may(spec.read_permission))


def restrict_organisation(tables: ModuleTables, may: Callable[[str | None], bool]) -> ModuleTables:
    """Drops the rows of feedback documents and of unreadable linked objects.

    :param tables: The module's tables, already filtered by ``table_export.restrict``; not changed.
    :param may: Tells whether the reader holds a permission.
    :return: The tables, without documents of feedback entries (without ``organisation.feedback``)
        and without reservations and links of modules the reader may not read.
    """
    result = ModuleTables(files=list(tables.files))
    for table in tables.tables:
        rows = table.rows
        if table.name == "org_attachments" and not may(FEEDBACK):
            rows = [row for row in rows if not row.get("feedback_id")]
        elif table.name in KIND_TABLES:
            rows = [row for row in rows if _readable_kind(str(row.get("kind", "")), may)]
        result.tables.append(
            ExportTable(table.name, table.title, table.columns, rows, table.requires)
        )
    return result
