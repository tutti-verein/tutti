# SPDX-License-Identifier: AGPL-3.0-or-later
"""The card index in the account export and import (#1042), what the module registry sees of it.

The card index belongs to the account, so it travels once, with the first group; that also holds
while the module is switched off everywhere. It gets a file of its own beside ``export.json``,
``transfer_export.py`` writes it and ``transfer_import.py`` reads it.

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
    """Leaves the part of a group empty, the card index follows with ``export_files``.

    :param db: Unused.
    :param group: Unused.
    :return: An empty part.
    """
    return {}


def export_files(db: Session, group: Group, data: dict[str, Any], writer: ArchiveWriter) -> None:
    """Writes the card index and its files, with the group that carries them.

    :param db: Database session.
    :param group: The group.
    :param data: Its part in ``export.json``, gets ``register`` with the path of the file.
    :param writer: Writes into the archive.
    """
    from tutti.modules.mitglieder.transfer_export import carries, write_register

    if carries(db, group):
        data["register"] = write_register(db, group, writer)


def import_group(
    db: Session, group: Group, data: dict[str, Any], objects: Objects, notes: list[str]
) -> Waiting:
    """Prepares the place for what ``import_account`` needs.

    :param db: Unused.
    :param group: Unused.
    :param data: Unused.
    :param objects: Unused.
    :param notes: Unused.
    :return: The place.
    """
    return Waiting()


def import_files(
    db: Session,
    settings: Settings,
    entry: ImportedGroup,
    objects: Objects,
    reader: ArchiveReader,
    notes: list[str],
) -> None:
    """Keeps settings and archive: the card index refers to groups that do not exist yet.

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
    """Restores the card index once every group exists.

    :param db: Database session.
    :param imported: The groups with their part of the export.
    :param objects: New ids of what the other modules created; gets the people.
    :param notes: Collects what could not be taken over.
    """
    from tutti.modules.mitglieder.transfer_import import import_register

    import_register(db, imported, objects, notes)


def after_history(db: Session, account_id: uuid.UUID) -> None:
    """Clears what an older export still tells about deleted and erased people.

    :param db: Database session.
    :param account_id: The new account.
    """
    from tutti.modules.mitglieder.history import clear_imported

    clear_imported(db, account_id)


ACCOUNT_TRANSFER = AccountTransfer(
    export_group=export_group,
    import_group=import_group,
    import_account=import_account,
    after_history=after_history,
    export_files=export_files,
    import_files=import_files,
)
