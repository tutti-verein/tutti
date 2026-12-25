# SPDX-License-Identifier: AGPL-3.0-or-later
"""How a module takes part in the export and import of an account, as the core sees it (#293).

A module names its part in ``ModuleSpec.account_transfer``. ``account_export`` stores what
``export_group`` returns under ``modules.<module key>`` of each group in ``export.json`` and adds
the module's CSV table; ``account_import`` hands it back to ``import_group`` and, once every group
of the account exists, to ``import_account`` (for links between groups, such as grants). Loans,
history and short links stay with the core: the module only fills ``objects`` with the new ids of
its objects and may look at the history once it is written (``after_history``). Files of a module
(photos and documents of items, #203) travel through ``export_files`` and ``import_files``, the
core writes and checks the archive entries. The score archive is older than the modules: the core
writes it into the group itself, the module only reads it back. This file imports nothing of the
modules, so the module registry can use it.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.models import Group

# New ids by kind and id in the export, for the whole account: a group may lend or record the
# history of an object another group owns
Objects = dict[tuple[str, str], uuid.UUID]


@dataclass(frozen=True)
class ImportedGroup:
    """A group the import has created, with what the module made of its part.

    :param group: The new group.
    :param slug: Its slug in the export, by which other groups of the export name it.
    :param data: The module's part of the group as written by ``export_group``; the whole group for
        a module without that function.
    :param state: What ``import_group`` returned, e.g. the new ids of categories.
    """

    group: Group
    slug: str
    data: dict[str, Any]
    state: Any


class ArchiveWriter(Protocol):
    """Puts stored files of a module into the export archive (#203)."""

    def add(self, key: str, name: str, path: str = "") -> str:
        """Copies a file of the store into the archive, below the folder of group and module.

        :param key: Key of the file in the store.
        :param name: Readable file name in the archive; the writer keeps names unique.
        :param path: Optional path below the folder of the group instead (as the module's tables
            name the file, ``stored_file_path``), so the archive holds the file once.
        :return: Path of the entry for ``export.json``, empty when the file is missing.
        """

    def write(self, name: str, content: bytes) -> str:
        """Puts data of the module that is too large for ``export.json`` into the archive (#706).

        :param name: File name, used once per module and group.
        :param content: The content.
        :return: Path of the entry for ``export.json``.
        """


class ArchiveReader(Protocol):
    """Reads files a module named in ``export.json`` back from an untrusted archive (#203)."""

    def read(self, path: str, sha256: str | None = None) -> bytes | None:
        """Reads one entry below ``files/`` within the size limits of the import.

        :param path: Path as the module wrote it.
        :param sha256: Expected checksum, ``None`` to skip that check.
        :return: The bytes, ``None`` with a note when the entry is missing, too large, outside
            ``files/`` or does not match the checksum.
        """

    def read_receipt(self, path: str) -> bytes | None:
        """Reads a receipt of a purchase, at most ``purchase.MAX_RECEIPT_BYTES``.

        :param path: Path as the module wrote it.
        :return: The bytes, ``None`` with a note that names the receipt when the entry is missing,
            too large or outside ``files/``.
        """


@dataclass(frozen=True)
class CsvTable:
    """A table for people below ``metadata/`` of the archive.

    :param name: File name, e.g. ``inventar.csv``.
    :param columns: German column names.
    :param rows: Rows of one group from its name and the module's part of it.
    """

    name: str
    columns: tuple[str, ...]
    rows: Callable[[str, dict[str, Any]], list[list[Any]]]


@dataclass(frozen=True)
class AccountTransfer:
    """The part of a module in the account export and import.

    The archive is untrusted: ``import_group`` checks every value like a form and leaves out,
    with a German note, what does not fit; it never raises for a single broken entry.

    :param export_group: JSON-compatible data of one group; ``None`` when the core writes them into
        the group itself (the score archive), the import then hands over the whole group;
        ``csv``, ``extra_csv`` and ``export_files`` work with this data and need it.
    :param import_group: Creates the data in a new group, fills ``objects`` and returns a state
        for ``import_account``; arguments are session, group, data, objects and notes. ``None``
        for a module that creates everything in ``import_files``, together with the files.
    :param import_account: Runs once after all groups exist, with every imported group, the
        objects and the notes; ``None`` when the module needs no such step.
    :param after_history: Runs once after the history of every group is written, with the new
        account, for a module that has to clear something in it; ``None`` when none has to.
    :param csv: Table of the module for people, ``None`` for none.
    :param extra_csv: Further tables of the module for people, each below ``metadata/``.
    :param export_files: Adds files to the archive after ``export_group``: gets session, group,
        the module's part (to note the paths in) and an ``ArchiveWriter``; ``None`` for none.
    :param import_files: Stores the files after ``import_group``: gets session, settings, the
        imported group, the objects, an ``ArchiveReader`` and the notes; ``None`` for none.
    :param list_scope: Maps the scope of a maker or model list of an export (#490) to today's
        scope, e.g. a former area key to its current key; returns ``None`` for a scope that does
        not belong to the module. ``None`` for a module without such lists.
    """

    export_group: Callable[[Session, Group], dict[str, Any]] | None = None
    import_group: Callable[[Session, Group, dict[str, Any], Objects, list[str]], Any] | None = None
    import_account: Callable[[Session, list[ImportedGroup], Objects, list[str]], None] | None = None
    after_history: Callable[[Session, uuid.UUID], None] | None = None
    csv: CsvTable | None = None
    extra_csv: tuple[CsvTable, ...] = ()
    export_files: Callable[[Session, Group, dict[str, Any], ArchiveWriter], None] | None = None
    import_files: (
        Callable[[Session, Settings, ImportedGroup, Objects, ArchiveReader, list[str]], None] | None
    ) = None
    list_scope: Callable[[str, str], str | None] | None = None
