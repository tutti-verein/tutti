# SPDX-License-Identifier: AGPL-3.0-or-later
"""The letters of the committee in the table export (#1433): letters, recipients and templates.

Part of ``table_export.py``, which puts these tables behind its own and follows the same rules. The
PDF of a sent letter goes into the archive as a file, the cell ``file`` names its path; a draft has
none. Letters are not confidential, so nothing is left out for a reader of the committee.
"""

from typing import Any

from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    TableSchema,
)
from tutti.groups.table_helpers import Names, stamps, stored_file_path
from tutti.models import (
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
)
from tutti.storage import committee_letter_file_key

_TEXT, _INT, _DATE, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)

_CREATED = (
    ExportColumn("created_at", "Angelegt am", _DATETIME),
    ExportColumn("updated_at", "Geändert am", _DATETIME),
)

_CONTACT = (
    ExportColumn("name", "Name", _TEXT),
    ExportColumn("contact_person", "Ansprechperson", _TEXT),
    ExportColumn("address", "Anschrift", _TEXT),
    ExportColumn("email", "E-Mail", _TEXT),
    ExportColumn("salutation", "Anrede", _TEXT),
)

COMMITTEE_LETTERS_SCHEMA = TableSchema(
    "committee_letters",
    "Schreiben",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("subject", "Betreff", _TEXT),
        ExportColumn("salutation", "Anrede", _TEXT),
        ExportColumn("body", "Text", _TEXT),
        ExportColumn("place", "Ort", _TEXT),
        ExportColumn("written_on", "Datum", _DATE),
        ExportColumn("closing", "Gruß", _TEXT),
        ExportColumn("signer", "Unterzeichnet von", _TEXT),
        ExportColumn("signer_role", "Funktion", _TEXT),
        ExportColumn("link_kind", "Verknüpft mit (Art)", _TEXT),
        ExportColumn("link_id", "Verknüpft mit (ID)", _ID),
        ExportColumn("sent_on", "Verschickt am", _DATE),
        ExportColumn("size_bytes", "Größe (Bytes)", _INT),
        ExportColumn("sha256", "Prüfsumme", _TEXT),
        ExportColumn("file", "Datei (im Archiv)", _TEXT),
        ExportColumn("created_by_id", "Benutzer-ID (Ersteller)", _ID),
        ExportColumn("created_by_name", "Ersteller", _TEXT),
        *_CREATED,
    ),
)

COMMITTEE_LETTER_RECIPIENTS_SCHEMA = TableSchema(
    "committee_letter_recipients",
    "Empfänger der Schreiben",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("letter_id", "ID des Schreibens", _ID),
        ExportColumn("letter_subject", "Schreiben", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("address_id", "ID im Adressbuch", _ID),
        *_CONTACT,
        ExportColumn("page_count", "Seiten im PDF", _INT),
        *_CREATED,
    ),
)

COMMITTEE_LETTER_TEMPLATES_SCHEMA = TableSchema(
    "committee_letter_templates",
    "Briefvorlagen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("subject", "Betreff", _TEXT),
        ExportColumn("salutation", "Anrede", _TEXT),
        ExportColumn("body", "Text", _TEXT),
        ExportColumn("closing", "Gruß", _TEXT),
        *_CREATED,
    ),
)

LETTER_SCHEMAS: tuple[TableSchema, ...] = (
    COMMITTEE_LETTERS_SCHEMA,
    COMMITTEE_LETTER_RECIPIENTS_SCHEMA,
    COMMITTEE_LETTER_TEMPLATES_SCHEMA,
)

# Models with the columns their rows are sorted by, as ``_ORDER`` of ``table_export.py``
LETTER_ORDER: tuple[tuple[Any, tuple[str, ...]], ...] = (
    (CommitteeLetter, ("written_on", "created_at")),
    (CommitteeLetterRecipient, ("letter_id", "position")),
    (CommitteeLetterTemplate, ("name",)),
)


def letter_file_path(letter: CommitteeLetter) -> str:
    """Names the PDF of a sent letter in the archive; table and account export share the path.

    :param letter: The letter.
    :return: Path below the folder of the group.
    """
    # Imported here: the module package imports this file when it builds its spec
    from tutti.modules.ausschuss.letters import letter_filename

    return stored_file_path("ausschuss", "letters", letter.id, letter_filename(letter, None))


def _same(row: Any, schema: TableSchema) -> dict[str, Any]:
    """Reads the columns of a schema that are plain columns of the row.

    :param row: The row.
    :param schema: The schema; its other keys are left to the caller.
    :return: Values by key.
    """
    return {each.key: getattr(row, each.key) for each in schema.columns if hasattr(row, each.key)}


def letter_tables(
    rows: dict[Any, list[Any]], names: Names, files: list[ExportFile]
) -> list[ExportTable]:
    """Builds the tables of the letters.

    :param rows: Rows of the group by model, with every model of ``LETTER_ORDER``.
    :param names: Name resolver.
    :param files: Receives the PDF of every sent letter.
    :return: The tables in schema order.
    """
    letters = []
    for letter in rows[CommitteeLetter]:
        path = ""
        if letter.stored_name:
            path = letter_file_path(letter)
            key = committee_letter_file_key(letter.group_id, letter.stored_name)
            files.append(ExportFile(key, path, "committee_letters", "file"))
        letters.append(
            {
                **_same(letter, COMMITTEE_LETTERS_SCHEMA),
                "file": path,
                "created_by_name": names.user(letter.created_by_id),
                **stamps(letter),
            }
        )
    subject = {letter.id: letter.subject for letter in rows[CommitteeLetter]}
    return [
        ExportTable.from_schema(COMMITTEE_LETTERS_SCHEMA, letters),
        ExportTable.from_schema(
            COMMITTEE_LETTER_RECIPIENTS_SCHEMA,
            [
                {
                    **_same(each, COMMITTEE_LETTER_RECIPIENTS_SCHEMA),
                    "letter_subject": subject.get(each.letter_id, ""),
                    **stamps(each),
                }
                for each in rows[CommitteeLetterRecipient]
            ],
        ),
        ExportTable.from_schema(
            COMMITTEE_LETTER_TEMPLATES_SCHEMA,
            [
                {**_same(each, COMMITTEE_LETTER_TEMPLATES_SCHEMA), **stamps(each)}
                for each in rows[CommitteeLetterTemplate]
            ],
        ),
    ]
