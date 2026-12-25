# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the export of the organisation leaves out for a reader without the matching rights (#728).

The export of the module from the administration (``/admin/export/organisation``) opens for whoever
maintains the templates (``organisation.vorlagen``) and reads the module (``organisation.lesen``).
That does not include the rights the pages ask for beyond reading, so the archive misses what the
pages and the API do not show that person either:

- the tables and columns that declare a right (``requires`` in ``table_export``): the card index of
  helpers and their requests, phone, email and note of contacts (``organisation.helfer``), the info
  sheets with their prints and the default texts (``organisation.schichten``) and the feedback
  entries (``organisation.feedback``) and the cash registers and drinks (``organisation.kasse``);
- here the rows and files ``requires`` cannot name: documents and photos that belong to a feedback
  entry (they follow ``organisation.feedback``) or to a cash register (``organisation.kasse``),
  and reservations and links to objects of another module whose read right the reader lacks (the
  pages show them only while the module is readable, ``module_readable``), and the drinks with
  their prices in the JSON column ``extras`` of the templates (#1005, ``organisation.kasse``).

The account export holds everything.
"""

import json
from collections.abc import Callable

from tutti.groups.table_export import ExportTable, ModuleTables
from tutti.groups.table_helpers import json_text
from tutti.modules.organisation.access import CASH, FEEDBACK
from tutti.modules.organisation.drink_copies import DRINKS_PART_KEY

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


def _without_drinks(extras: str | None) -> str | None:
    """Takes the drinks with their prices out of the extras of a template.

    :param extras: JSON text of the column.
    :return: The same text without the drinks.
    """
    data = json.loads(extras) if extras else None
    if not isinstance(data, dict) or DRINKS_PART_KEY not in data:
        return extras
    return json_text({key: value for key, value in data.items() if key != DRINKS_PART_KEY})


def restrict_organisation(tables: ModuleTables, may: Callable[[str | None], bool]) -> ModuleTables:
    """Drops the rows of private documents and of unreadable linked objects.

    :param tables: The module's tables, already filtered by ``table_export.restrict``; not changed.
    :param may: Tells whether the reader holds a permission.
    :return: The tables, without documents of feedback entries (without ``organisation.feedback``)
        and of cash registers (without ``organisation.kasse``) and without reservations and links
        of modules the reader may not read, templates without their drinks.
    """
    result = ModuleTables(files=list(tables.files))
    for table in tables.tables:
        rows = table.rows
        if table.name == "org_attachments":
            private = [
                key
                for key, right in (("feedback_id", FEEDBACK), ("cash_register_id", CASH))
                if not may(right)
            ]
            rows = [row for row in rows if not any(row.get(key) for key in private)]
        elif table.name == "org_templates" and not may(CASH):
            rows = [{**row, "extras": _without_drinks(row.get("extras"))} for row in rows]
        elif table.name in KIND_TABLES:
            rows = [row for row in rows if _readable_kind(str(row.get("kind", "")), may)]
        result.tables.append(
            ExportTable(table.name, table.title, table.columns, rows, table.requires)
        )
    return result
