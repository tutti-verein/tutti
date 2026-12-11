# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading forScore setlist exports (``.4ss``) and backups (``.4sb``).

Layout as found in real files (#384):

- ``.4ss``: gzip of an ``NSKeyedArchiver`` archive. ``$top.setlist`` lists the lines in order,
  each a dictionary with ``Title``, ``FilePath`` and ``Identifier``; separators carry
  ``Placeholder = 1`` and an upper-case UUID as ``FilePath``. File names are often decomposed
  (NFD), as on Apple devices. An export with files adds ``$top.files``: one dictionary per PDF
  with the fields as ``<file>.pdf|<field>`` (per page ``<file>.pdf|<page>|<field>``, drawings as
  ``<file>.pdf|<n>.png``) and the PDF under ``pdfData``. ``pdfData`` holds as many zero bytes
  as the PDF is long, then the PDF. forScore pairs ``files`` with the lines by position (one
  entry per line); Tutti's exports put an empty dictionary at a separator and at a further line
  of a piece that comes twice, the reader skips them and keeps a repeated PDF only once.
- ``.4sb``: the 12 bytes ``<--4SBV02-->``, then entries. Each entry starts with the length of its
  name and the length of its data, both ASCII decimal right-aligned in 16 bytes, then name and
  data; the data is always gzip. The entry whose name has no ``|`` is the main property list, a
  flat dictionary: ``<file>|<field>`` per PDF, ``&SET;<name>`` the lines of a setlist (same
  dictionaries as above), ``&SYS;setlists`` their order, ``&SYS;setlistLibraries`` the library
  of each setlist, and settings of the app. All other entries are drawings (``<file>|<n>.png``).
  A backup contains no PDFs.

The setlist export keeps no name of its own; forScore uses the file name, the caller passes it.
"""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from tutti.forscore.archive import ForscoreFileError, gunzip, load_plist, unarchive
from tutti.forscore.metadata import (
    MAX_TEXT_LENGTH,
    Backup,
    ExportedFile,
    ScoreMetadata,
    Setlist,
    SetlistExport,
    SetlistItem,
)
from tutti.i18n import _

# Uncompressed size of a setlist export; the PDFs are stored twice as long (zero padding)
MAX_EXPORT_BYTES = 1024 * 1024 * 1024
# Most a file may grow when unpacked, with a floor for small files. Real exports grow about
# threefold; zero bytes pack a thousandfold, so a small upload must not fill the memory.
MAX_EXPANSION = 16
MIN_UNPACKED_LIMIT = 16 * 1024 * 1024
# Uncompressed size of the main property list of a backup (about 1 MB for 1350 PDFs)
MAX_BACKUP_PLIST_BYTES = 128 * 1024 * 1024
# Most entries in a backup container, most files and setlists, most lines of a setlist
MAX_BACKUP_ENTRIES = 200_000
MAX_FILES = 20_000
MAX_SETLISTS = 5_000
MAX_SETLIST_ITEMS = 2_000
# Most lines of all setlists in a backup together
MAX_BACKUP_ITEMS = 100_000
# Longest entry name in a backup container
MAX_ENTRY_NAME = 4096
BACKUP_MAGIC = b"<--4SBV02-->"
_LENGTH_FIELD = 16
_SET_PREFIX = "&SET;"
_PDF_SUFFIX = re.compile(r"\.pdf$", re.IGNORECASE)
_FIRST_DATA_BYTE = re.compile(rb"[^\0]")


def read_setlist_export(data: bytes, name: str, max_bytes: int = MAX_EXPORT_BYTES) -> SetlistExport:
    """Reads a ``.4ss`` setlist export, with or without PDFs.

    :param data: The file as uploaded (gzip).
    :param name: Name of the setlist, usually the file name without ``.4ss``.
    :param max_bytes: Largest uncompressed size accepted; also the most bytes of all PDFs together.
    :return: The setlist and the PDFs in it.
    :raises ForscoreFileError: when the file is no setlist export or breaks a limit.
    """
    top = unarchive(load_plist(gunzip(data, unpacked_limit(data, max_bytes))))
    lines = top.get("setlist")
    if not isinstance(lines, list):
        raise ForscoreFileError(_("Die Datei enthält keine forScore-Setlist."))
    name = unicodedata.normalize("NFC", name.strip())[:MAX_TEXT_LENGTH]
    setlist = Setlist(name=name or "forScore", items=_items(lines))
    raw_files = top.get("files") or []
    if not isinstance(raw_files, list) or len(raw_files) > MAX_FILES:
        raise ForscoreFileError(_("Die Dateien der forScore-Setlist sind beschädigt."))
    files = []
    seen: set[str] = set()
    budget = max_bytes
    for entry in raw_files:
        # Tutti's own exports pair the entries with the lines: empty for a separator. forScore
        # itself writes title and libraries of a placeholder with an empty ``pdfData`` (#769)
        if isinstance(entry, Mapping) and _is_placeholder(entry):
            continue
        exported = _exported_file(entry, budget)
        budget -= len(exported.pdf)
        # Another export may repeat the PDF of a piece that comes twice
        if exported.metadata.file_path in seen:
            continue
        seen.add(exported.metadata.file_path)
        files.append(exported)
    return SetlistExport(setlist=setlist, files=tuple(files))


def read_backup(data: bytes, max_plist_bytes: int = MAX_BACKUP_PLIST_BYTES) -> Backup:
    """Reads the metadata and setlists of a ``.4sb`` backup.

    Only the main property list is unpacked; drawings are skipped without reading them.

    :param data: The backup file.
    :param max_plist_bytes: Largest uncompressed size of the main property list.
    :return: Metadata of every PDF and all setlists.
    :raises ForscoreFileError: when the file is no backup or breaks a limit.
    """
    main = _backup_main_entry(data)
    table = load_plist(gunzip(main, unpacked_limit(main, max_plist_bytes)))
    if not isinstance(table, dict):
        raise ForscoreFileError(_("Das forScore-Backup ist beschädigt."))
    fields: dict[str, dict[str, Any]] = defaultdict(dict)
    for key, value in table.items():
        if not isinstance(key, str) or key.startswith("&") or "|" not in key:
            continue
        file_path, _sep, field = key.partition("|")
        if "|" in field or field.endswith(".png"):
            continue
        fields[file_path][field] = value
        if len(fields) > MAX_FILES:
            raise ForscoreFileError(_("Das forScore-Backup enthält zu viele Dateien."))
    files = tuple(ScoreMetadata.from_fields(path, values) for path, values in fields.items())
    return Backup(files=files, setlists=_backup_setlists(table))


def unpacked_limit(data: bytes, max_bytes: int) -> int:
    """Size a compressed file may unpack to, from its own size and the absolute limit.

    :param data: The compressed bytes.
    :param max_bytes: Absolute limit.
    :return: ``MAX_EXPANSION`` times the compressed size, at least ``MIN_UNPACKED_LIMIT``,
        never more than ``max_bytes``.
    """
    return min(max_bytes, max(MIN_UNPACKED_LIMIT, len(data) * MAX_EXPANSION))


def _backup_main_entry(data: bytes) -> bytes:
    """Finds the compressed main property list in a backup container.

    :param data: The backup file.
    :return: The data of the first entry whose name has no ``|``.
    :raises ForscoreFileError: on a wrong signature, broken lengths or no main entry.
    """
    if not data.startswith(BACKUP_MAGIC):
        raise ForscoreFileError(_("Die Datei ist kein forScore-Backup."))
    view = memoryview(data)
    position = len(BACKUP_MAGIC)
    for _entry in range(MAX_BACKUP_ENTRIES):
        if position >= len(data):
            break
        name_length = _length(view[position : position + _LENGTH_FIELD])
        data_length = _length(view[position + _LENGTH_FIELD : position + 2 * _LENGTH_FIELD])
        start = position + 2 * _LENGTH_FIELD
        if name_length > MAX_ENTRY_NAME or start + name_length + data_length > len(data):
            raise ForscoreFileError(_("Das forScore-Backup ist beschädigt."))
        name = bytes(view[start : start + name_length])
        if b"|" not in name:
            return bytes(view[start + name_length : start + name_length + data_length])
        position = start + name_length + data_length
    raise ForscoreFileError(_("Das forScore-Backup enthält keine Bibliothek."))


def _length(field: memoryview) -> int:
    """Reads one length field of the backup container.

    :param field: 16 bytes of right-aligned ASCII digits.
    :return: The length.
    :raises ForscoreFileError: when the field is short or holds anything but digits and spaces.
    """
    text = bytes(field).strip(b" ")
    if len(field) != _LENGTH_FIELD or not text.isdigit():
        raise ForscoreFileError(_("Das forScore-Backup ist beschädigt."))
    return int(text)


def _items(lines: list[Any]) -> tuple[SetlistItem, ...]:
    """Turns the raw lines of a setlist into items.

    :param lines: Dictionaries with ``Title``, ``FilePath``, ``Identifier``, ``Placeholder``.
    :return: The items; lines without title and file are dropped.
    :raises ForscoreFileError: when there are too many lines.
    """
    if len(lines) > MAX_SETLIST_ITEMS:
        raise ForscoreFileError(_("Die forScore-Setlist hat zu viele Einträge."))
    items = []
    for line in lines:
        if not isinstance(line, Mapping):
            continue
        title = _string(line.get("Title"))
        file_path = _string(line.get("FilePath"))
        heading = bool(line.get("Placeholder")) and not isinstance(line.get("Placeholder"), str)
        if heading:
            if title:
                items.append(SetlistItem(title=title, file_path=None, heading=True))
            continue
        if not title and not file_path:
            continue
        items.append(
            SetlistItem(
                title=title or _PDF_SUFFIX.sub("", file_path or ""),
                file_path=file_path,
                identifier=_string(line.get("Identifier")),
            )
        )
    return tuple(items)


def _is_placeholder(entry: Mapping[str, Any]) -> bool:
    """Tells whether an entry of ``files`` stands for a separator, which has no PDF.

    :param entry: One entry of the ``files`` of a setlist export.
    :return: ``True`` when the entry is empty or its ``pdfData`` holds no data byte.
    """
    if not entry:
        return True
    data = entry.get("pdfData")
    return isinstance(data, bytes) and _FIRST_DATA_BYTE.search(data) is None


def _exported_file(entry: Any, budget: int) -> ExportedFile:
    """Reads one PDF with its fields from the ``files`` of a setlist export.

    :param entry: Dictionary with ``<file>|<field>`` keys and ``pdfData``.
    :param budget: Most bytes the PDF may have, what is left of the limit for all PDFs.
    :return: Metadata and PDF.
    :raises ForscoreFileError: when the entry has no PDF, the PDF is broken or too large.
    """
    if not isinstance(entry, Mapping):
        raise ForscoreFileError(_("Die Dateien der forScore-Setlist sind beschädigt."))
    fields: dict[str, Any] = {}
    file_path = None
    for key, value in entry.items():
        if key == "pdfData" or "|" not in key:
            continue
        path, _sep, field = key.partition("|")
        if "|" in field or field.endswith(".png"):
            continue
        file_path = file_path or path
        if path == file_path:
            fields[field] = value
    pdf = _pdf(entry.get("pdfData"), budget)
    if file_path is None:
        raise ForscoreFileError(_("Eine Datei der forScore-Setlist hat keinen Namen."))
    return ExportedFile(metadata=ScoreMetadata.from_fields(file_path, fields), pdf=pdf)


def _pdf(data: Any, budget: int) -> bytes:
    """Takes the PDF out of ``pdfData``, which puts zero bytes in front of it.

    The start is found without copying; only a PDF within the budget is copied out, so many
    entries pointing to the same large data cannot multiply it in memory.

    :param data: The raw value.
    :param budget: Most bytes the PDF may have.
    :return: The PDF.
    :raises ForscoreFileError: when there is no PDF or it is larger than the budget.
    """
    if not isinstance(data, bytes):
        raise ForscoreFileError(_("Eine Datei der forScore-Setlist enthält kein PDF."))
    start = _FIRST_DATA_BYTE.search(data)
    if start is None or not data.startswith(b"%PDF-", start.start()):
        raise ForscoreFileError(_("Eine Datei der forScore-Setlist enthält kein PDF."))
    if len(data) - start.start() > budget:
        raise ForscoreFileError(_("Die PDFs der forScore-Setlist sind zu groß."))
    return data[start.start() :]


def _backup_setlists(table: Mapping[str, Any]) -> tuple[Setlist, ...]:
    """Collects the setlists of a backup in forScore's order.

    :param table: The main property list.
    :return: The setlists; ones missing from ``&SYS;setlists`` follow at the end.
    :raises ForscoreFileError: when there are too many setlists or lines.
    """
    keys = [key for key in table if isinstance(key, str) and key.startswith(_SET_PREFIX)]
    if len(keys) > MAX_SETLISTS:
        raise ForscoreFileError(_("Das forScore-Backup enthält zu viele Setlists."))
    known = set(keys)
    order = table.get("&SYS;setlists")
    named = order[:MAX_SETLISTS] if isinstance(order, list) else []
    ordered = dict.fromkeys(key for key in named if isinstance(key, str) and key in known)
    ordered.update(dict.fromkeys(keys))
    libraries = table.get("&SYS;setlistLibraries")
    libraries = libraries if isinstance(libraries, Mapping) else {}
    setlists = []
    total = 0
    for key in ordered:
        lines = table[key]
        if not isinstance(lines, list):
            continue
        total += len(lines)
        if total > MAX_BACKUP_ITEMS:
            raise ForscoreFileError(_("Die Setlists des forScore-Backups haben zu viele Einträge."))
        raw_name = key[len(_SET_PREFIX) :]
        # Looked up by the name as stored, which may be decomposed (NFD) like the key
        library = _string(libraries.get(raw_name))
        name = unicodedata.normalize("NFC", raw_name)[:MAX_TEXT_LENGTH]
        setlists.append(Setlist(name=name, items=_items(lines), library=library))
    return tuple(setlists)


def _string(value: Any) -> str | None:
    """Takes a text value of a setlist line.

    :param value: Raw value.
    :return: Stripped text in NFC (as the fields, see ``metadata._clip``), cut to
        ``MAX_TEXT_LENGTH``, or ``None``.
    """
    if not isinstance(value, str):
        return None
    return unicodedata.normalize("NFC", value.strip())[:MAX_TEXT_LENGTH] or None
