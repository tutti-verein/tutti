# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the comparison with forScore (#391) reads from an upload and carries from step to step.

A backup (``.4sb``) holds the fields of every PDF of the musician's forScore and all setlists, a
setlist export (``.4ss``) one setlist with or without the PDFs. ``read_source`` keeps only what
the comparison needs: the fields of each PDF in the shape of ``fields.metadata_json`` and the
lines of each setlist; PDFs are dropped at once. The upload itself is never stored.

The web pages carry the ``Source`` in a hidden field (``encode``, ``decode``: compressed JSON), and
in another one the state a report saw (``encode_seen``, ``decode_seen``);
the API sends and receives it as JSON (``to_json``, ``from_json``). Both ways read it back through
``from_json``, which checks every value and the limits again, because a form or a client may send
anything.
"""

import base64
import binascii
import json
import uuid
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from tutti.forscore import ForscoreFileError, read_backup, read_setlist_export
from tutti.forscore.fields import (
    MAX_NAME_LENGTH,
    clean_metadata,
    is_backup,
    is_setlist_export,
    metadata_json,
    setlist_name,
    text,
)
from tutti.forscore.reader import BACKUP_MAGIC
from tutti.i18n import N_, _

# Most PDFs, setlists and lines of one setlist taken from a file; a forScore library of a
# musician in several ensembles has a few thousand PDFs and some hundred setlists
MAX_FILES = 5000
MAX_SETLISTS = 500
MAX_ITEMS = 1000
# Lines of all setlists together; a real backup with 73 setlists has about 700
MAX_TOTAL_ITEMS = 20000

# The hidden field must stay below Starlette's limit of 1 MB per form field; the JSON inside may
# be larger, it compresses well
MAX_ENCODED_BYTES = 900 * 1024
# A real backup with 1350 PDFs is 460 KB of JSON; the limit leaves room for MAX_FILES
MAX_JSON_BYTES = 4 * 1024 * 1024
# Objects and lists a source may hold before it is parsed: one object and three lists per PDF,
# one object and one list per setlist, one object per line, with some room. Unpacked data with
# more is refused before ``json.loads`` builds millions of empty objects.
MAX_CONTAINERS = 4 * MAX_FILES + 2 * MAX_SETLISTS + MAX_TOTAL_ITEMS + 100

# An export with PDFs is unpacked up to this multiple of the upload limit, like in the import
UNPACKED_FACTOR = 2

SourceKind = Literal["backup", "setlist"]

NOT_FORSCORE = N_(
    "Das ist keine forScore-Datei. Lade ein Backup (.4sb) oder eine Setlist (.4ss) hoch."
)
SOURCE_BROKEN = N_(
    "Die Daten der forScore-Datei sind nicht mehr lesbar. Bitte lade die Datei neu hoch."
)
SOURCE_TOO_LARGE = N_(
    "Die forScore-Datei enthält zu viele Angaben für einen Abgleich. Exportiere einzelne Setlists."
)


class SyncFileError(ValueError):
    """The upload or the data sent along is no usable forScore file; the text is German.

    :param message: Translated text.
    :param field: Name of the field of the comparison, ``source`` for the content of the file.
    """

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class SourceItem:
    """One line of a forScore setlist.

    :param title: Title of the score as in forScore, or the text of a separator.
    :param file_path: Name of the PDF the line refers to; ``None`` for a separator.
    :param heading: ``True`` for a separator.
    """

    title: str
    file_path: str | None
    heading: bool = False


@dataclass(frozen=True)
class SourceSetlist:
    """A forScore setlist.

    :param name: Its name.
    :param library: Library it belongs to, ``None`` when forScore recorded none.
    :param items: Lines in their order.
    """

    name: str
    library: str | None
    items: tuple[SourceItem, ...]


@dataclass(frozen=True)
class Source:
    """The content of a forScore file that matters to the comparison.

    :param kind: ``backup`` or ``setlist``.
    :param files: Fields of each PDF in the shape of ``fields.metadata_json``, checked.
    :param setlists: Setlists in forScore's order.
    """

    kind: SourceKind
    files: tuple[dict[str, Any], ...]
    setlists: tuple[SourceSetlist, ...]

    @property
    def libraries(self) -> tuple[str, ...]:
        """All library names of PDFs and setlists, sorted.

        :return: The names, each once.
        """
        names = {name for item in self.files for name in item["libraries"]}
        names.update(setlist.library for setlist in self.setlists if setlist.library)
        return tuple(sorted(names, key=str.casefold))

    def library_size(self, library: str) -> int:
        """Counts the PDFs of a library.

        :param library: Name of the library.
        :return: Number of PDFs in it.
        """
        return sum(1 for item in self.files if library in item["libraries"])

    def to_json(self) -> dict[str, Any]:
        """Writes the source as JSON.

        :return: ``kind``, ``files`` and ``setlists`` as plain values.
        """
        return {
            "kind": self.kind,
            "files": list(self.files),
            "setlists": [
                {
                    "name": setlist.name,
                    "library": setlist.library,
                    "items": [
                        {"title": item.title, "file_path": item.file_path, "heading": item.heading}
                        for item in setlist.items
                    ],
                }
                for setlist in self.setlists
            ],
        }

    @classmethod
    def from_json(cls, raw: Any) -> "Source":
        """Reads a source sent back by a form or a client, checking every value and limit.

        :param raw: The JSON object.
        :return: The source.
        :raises SyncFileError: When the object is broken or too large.
        """
        if not isinstance(raw, dict) or raw.get("kind") not in ("backup", "setlist"):
            raise SyncFileError(_(SOURCE_BROKEN), "source")
        files, setlists = raw.get("files"), raw.get("setlists")
        if not isinstance(files, list) or not isinstance(setlists, list):
            raise SyncFileError(_(SOURCE_BROKEN), "source")
        if len(files) > MAX_FILES or len(setlists) > MAX_SETLISTS:
            raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
        lines = sum(
            len(s["items"])
            for s in setlists
            if isinstance(s, dict) and isinstance(s.get("items"), list)
        )
        if lines > MAX_TOTAL_ITEMS:
            raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
        try:
            clean_files = tuple(clean_metadata(item) for item in files)
        except ValueError as error:
            raise SyncFileError(_(SOURCE_BROKEN), "source") from error
        return cls(
            kind=raw["kind"],
            # A PDF without a name cannot be found again by any line; it is left out
            files=tuple(item for item in clean_files if item["title"] and item["file_path"]),
            setlists=tuple(_setlist_from_json(item) for item in setlists),
        )

    def encode(self) -> str:
        """Packs the source for the hidden field of the web pages.

        :return: Compressed JSON as URL-safe Base64.
        :raises SyncFileError: When the packed source is too large for a form field.
        """
        return _pack(self.to_json())

    @classmethod
    def decode(cls, packed: str) -> "Source":
        """Unpacks the hidden field of the web pages.

        :param packed: What ``encode`` wrote.
        :return: The source, checked like ``from_json``.
        :raises SyncFileError: When the field is missing, broken or unpacks too large.
        """
        return cls.from_json(_unpack(packed))


def _pack(raw: Any) -> str:
    """Packs JSON for a hidden field.

    :param raw: What to pack.
    :return: Compressed JSON as URL-safe Base64.
    :raises SyncFileError: When it is too large for a form field.
    """
    data = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    packed = base64.urlsafe_b64encode(zlib.compress(data.encode(), 9)).decode("ascii")
    if len(packed) > MAX_ENCODED_BYTES:
        raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
    return packed


def _unpack(packed: str) -> Any:
    """Unpacks what ``_pack`` wrote, within the limits.

    :param packed: Value of the hidden field.
    :return: The JSON, its content not checked yet.
    :raises SyncFileError: When the field is missing, broken or unpacks too large.
    """
    if not packed or len(packed) > MAX_ENCODED_BYTES:
        raise SyncFileError(_(SOURCE_BROKEN), "source")
    try:
        unpacker = zlib.decompressobj()
        data = unpacker.decompress(base64.urlsafe_b64decode(packed), MAX_JSON_BYTES)
    except (binascii.Error, ValueError, zlib.error) as error:
        raise SyncFileError(_(SOURCE_BROKEN), "source") from error
    if unpacker.unconsumed_tail or not unpacker.eof:
        raise SyncFileError(_(SOURCE_BROKEN), "source")
    if data.count(b"{") + data.count(b"[") > MAX_CONTAINERS:
        raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
    try:
        return json.loads(data)
    # Deeply nested lists exhaust the recursion of the parser
    except (ValueError, RecursionError) as error:
        raise SyncFileError(_(SOURCE_BROKEN), "source") from error


def encode_seen(seen: Mapping[uuid.UUID, Mapping[str, str]]) -> str:
    """Packs the state of the compared fields for the hidden field of the web pages.

    :param seen: ``Report.seen``.
    :return: The packed state.
    :raises SyncFileError: When it is too large for a form field.
    """
    return _pack({str(score_set_id): dict(values) for score_set_id, values in seen.items()})


def decode_seen(packed: str) -> dict[uuid.UUID, dict[str, str]]:
    """Unpacks the hidden field with the state of the compared fields.

    :param packed: What ``encode_seen`` wrote.
    :return: The state.
    :raises SyncFileError: When the field is broken; read as no state it would let through what it
        is there to stop.
    """
    raw = _unpack(packed)
    if not isinstance(raw, dict) or not all(isinstance(each, dict) for each in raw.values()):
        raise SyncFileError(_(SOURCE_BROKEN), "source")
    try:
        return {uuid.UUID(key): values for key, values in raw.items()}
    except ValueError as error:
        raise SyncFileError(_(SOURCE_BROKEN), "source") from error


def _setlist_from_json(raw: Any) -> SourceSetlist:
    """Reads one setlist of ``Source.from_json``.

    :param raw: The JSON object of the setlist.
    :return: The setlist.
    :raises SyncFileError: When it is broken or has too many lines.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        raise SyncFileError(_(SOURCE_BROKEN), "source")
    if len(raw["items"]) > MAX_ITEMS:
        raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
    items = []
    for item in raw["items"]:
        if not isinstance(item, dict):
            raise SyncFileError(_(SOURCE_BROKEN), "source")
        heading = item.get("heading") is True
        file_path = None if heading else text(item.get("file_path"))
        title = text(item.get("title")) or file_path
        # A line that names nothing cannot become anything in Tutti
        if title or heading:
            items.append(SourceItem(title=title or "", file_path=file_path, heading=heading))
    name = (text(raw.get("name")) or "forScore")[:MAX_NAME_LENGTH]
    return SourceSetlist(name=name, library=text(raw.get("library")), items=tuple(items))


def read_source(filename: str, data: bytes, max_upload_bytes: int) -> Source:
    """Reads an uploaded backup or setlist export.

    :param filename: Name of the upload; a setlist is named after it.
    :param data: The upload, already within the upload limit.
    :param max_upload_bytes: Upload limit, bounds how far an export with PDFs is unpacked.
    :return: The source, PDFs dropped.
    :raises SyncFileError: When the file is no forScore file, broken or too large.
    """
    try:
        if is_backup(filename) or data.startswith(BACKUP_MAGIC):
            backup = read_backup(data)
            files = backup.files
            setlists = tuple(
                SourceSetlist(
                    name=setlist.name,
                    library=setlist.library,
                    items=tuple(_item(item) for item in setlist.items),
                )
                for setlist in backup.setlists
            )
            kind: SourceKind = "backup"
        elif is_setlist_export(filename, data[:4]):
            export = read_setlist_export(
                data, setlist_name(filename), max_upload_bytes * UNPACKED_FACTOR
            )
            files = tuple(exported.metadata for exported in export.files)
            setlists = (
                SourceSetlist(
                    name=export.setlist.name,
                    library=export.setlist.library,
                    items=tuple(_item(item) for item in export.setlist.items),
                ),
            )
            kind = "setlist"
        else:
            raise SyncFileError(_(NOT_FORSCORE), "source")
    except ForscoreFileError as error:
        raise SyncFileError(str(error), "source") from error
    if len(files) > MAX_FILES or len(setlists) > MAX_SETLISTS:
        raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
    if any(len(setlist.items) > MAX_ITEMS for setlist in setlists):
        raise SyncFileError(_(SOURCE_TOO_LARGE), "source")
    # Through JSON and back, so the web pages and the API work on exactly the same values
    return Source.from_json(
        {
            "kind": kind,
            "files": [metadata_json(item) for item in files],
            "setlists": Source(kind, (), setlists).to_json()["setlists"],
        }
    )


def _item(item: Any) -> SourceItem:
    """Turns a line of ``tutti.forscore`` into a line of the source.

    :param item: A ``SetlistItem``.
    :return: The line.
    """
    return SourceItem(title=item.title, file_path=item.file_path, heading=item.heading)
