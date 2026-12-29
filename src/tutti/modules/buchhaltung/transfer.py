# SPDX-License-Identifier: AGPL-3.0-or-later
"""The books in the account export and import (#706), what the module registry sees of them.

The books belong to the account, so they travel once, with the group that leads them; that also
holds while the module is switched off there. Those of a further legal entity (#1389) travel the
same way with the group that leads them. They are too large for ``export.json`` and get a file
of their own, ``transfer_export.py`` writes it and ``transfer_import.py`` reads it. A new account
has no books yet, the import never mixes two.

Those files load the services of the module, so they are only imported when an export or import
runs: the module registry loads this file.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.groups.transfer_kinds import (
    AccountTransfer,
    ArchiveReader,
    ArchiveWriter,
    ImportedGroup,
    Objects,
)
from tutti.models import Group


@dataclass
class Waiting:
    """What the import of a group keeps for the end, when every group exists.

    :param settings: Settings of the app, for the file store and the key of the bank data.
    :param reader: Reads the files of the archive.
    """

    settings: Settings | None = None
    reader: ArchiveReader | None = None


def export_group(db: Session, group: Group) -> dict[str, Any]:
    """Tells whether a group leads the books; the books follow with ``export_files``.

    :param db: Database session.
    :param group: The group.
    :return: ``leads``, the part of the group in ``export.json``.
    """
    from tutti.modules.buchhaltung.transfer_export import leads

    return {"leads": leads(db, group)}


def export_files(db: Session, group: Group, data: dict[str, Any], writer: ArchiveWriter) -> None:
    """Writes the books and their files, with the group that carries them.

    :param db: Database session.
    :param group: The group.
    :param data: Its part in ``export.json``, gets ``books`` with the path of the file.
    :param writer: Writes into the archive.
    """
    from tutti.modules.buchhaltung.transfer_export import carries, write_books

    if carries(db, group, data["leads"]):
        data["books"] = write_books(db, group, writer)


def import_group(
    db: Session, group: Group, data: dict[str, Any], objects: Objects, notes: list[str]
) -> Waiting:
    """Makes the group lead the books again, also when the module is switched off in it.

    :param db: Database session.
    :param group: The new group.
    :param data: Its part of the export.
    :param objects: Unused.
    :param notes: Unused.
    :return: Place for what ``import_account`` needs.
    """
    from tutti.modules.buchhaltung.transfer_import import lead

    if data.get("leads") is True:
        lead(db, group)
    return Waiting()


def import_files(
    db: Session,
    settings: Settings,
    entry: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes: list[str],
) -> None:
    """Keeps settings and archive: the books refer to groups that do not exist yet.

    :param db: Unused.
    :param settings: Settings of the app.
    :param entry: The imported group.
    :param objects: Unused.
    :param reader: Reads the archive.
    :param notes: Unused.
    """
    entry.state.settings, entry.state.reader = settings, reader


def import_account(
    db: Session, imported: list[ImportedGroup], objects: Objects, notes: list[str]
) -> None:
    """Restores the books once every group exists.

    :param db: Database session.
    :param imported: The groups with their part of the export.
    :param objects: New ids of what the other modules created; gets the objects of the books.
    :param notes: Collects what could not be taken over.
    """
    from tutti.modules.buchhaltung.books import legal_name
    from tutti.modules.buchhaltung.transfer_import import import_books

    # Main books first, the further legal entities in the order of their groups
    by_books: dict[uuid.UUID, list[ImportedGroup]] = {}
    for each in sorted(imported, key=lambda each: each.group.accounting_books_id is not None):
        by_books.setdefault(each.group.books_id, []).append(each)
    for books_id, sharing in by_books.items():
        entry = next((each for each in sharing if each.data.get("books")), None)
        found: list[str] = []
        import_books(db, entry, imported, objects, found)
        further = sharing[0].group.accounting_books_id is not None
        notes.extend(f"{legal_name(db, books_id)}: {note}" if further else note for note in found)


ACCOUNT_TRANSFER = AccountTransfer(
    export_group=export_group,
    import_group=import_group,
    import_account=import_account,
    export_files=export_files,
    import_files=import_files,
)
