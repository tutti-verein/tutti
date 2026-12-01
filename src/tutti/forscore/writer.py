# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writing forScore setlist exports (``.4ss``) for the download of a setlist (#392).

The layout is the one ``reader.py`` reads, as forScore writes it: a gzip-compressed
``NSKeyedArchiver`` archive with the lines under ``$top.setlist`` and, for an export with PDFs,
one dictionary per line under ``$top.files``. Each dictionary holds the fields as
``<file>|<field>`` and the PDF under ``pdfData``, preceded by as many zero bytes as the PDF is
long, like forScore does. forScore matches the lines to its PDFs by ``FilePath``, so an export
without PDFs only works for files the device already has under the same name.

Two details forScore relies on, found by importing exports on an iPad (#392): file names are
written decomposed (NFD), as Apple's file system and forScore keep them, otherwise a name with
an umlaut never matches the PDF on the device. A separator carries a ``FilePath`` of its own, an
upper-case UUID like forScore writes; with an empty one forScore dropped every separator of an
export without PDFs. forScore also pairs ``files`` with the lines by position, as its own
exports have one entry per line: it reads only as many lines as there are entries and drops the
PDF that sits at the position of a separator. So ``files`` holds one entry per line: the PDF
at the first line of a piece, an empty dictionary at a separator and at every further line of a
piece that comes twice; forScore links such a line to the PDF it imported before and keeps one
copy (tried on an iPad).

``write_setlist_export`` builds the archive in memory, for small exports without PDFs.
``write_setlist_export_file`` streams it gzip-compressed into a file; PDFs given as files go
from disk into the archive in chunks with their zero padding (``archive.PaddedData``, #408), so
the memory does not grow with the export. ``MAX_PDF_BYTES`` still limits one export, because
building it takes time and forScore has to import it on the device.
"""

import unicodedata
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tutti.forscore.archive import PaddedData, archive, gzip_bytes, write_gzip_archive
from tutti.forscore.metadata import (
    ExportedFile,
    ScoreMetadata,
    SetlistItem,
    encode_key,
    join_composer,
)

# Most bytes of all PDFs of one export. PDFs given as files are streamed, so the limit is about
# build time and the import on the device, not memory; a setlist of 30 pieces with a few MB per
# part stays well below it
MAX_PDF_BYTES = 100 * 1024 * 1024
# Namespace of the line identifiers, so the same line gets the same id in every export
_IDENTIFIER_NAMESPACE = uuid.UUID("6f0c1d8e-4d0a-4b7e-9b51-7a0d2f7c4e39")


def export_fields(metadata: ScoreMetadata) -> dict[str, Any]:
    """Turns metadata into forScore's field names and value types, the reverse of ``from_fields``.

    Empty values are left out; rating and the date added are forScore's own and never written.

    :param metadata: What Tutti knows about the PDF.
    :return: Field name (without the ``<file>|`` prefix) to value.
    """
    fields: dict[str, Any] = {"title": metadata.title}
    composer = join_composer(metadata.composer, metadata.arranger)
    texts = {
        "composer": composer,
        "genre": metadata.genre,
        # Lists are comma-separated text in forScore; a comma inside an entry would split it
        "keywords": ", ".join(tag.replace(",", " ") for tag in metadata.tags),
        "labels": ", ".join(label.replace(",", " ") for label in metadata.labels),
        "libraries": ", ".join(name.replace(",", " ") for name in metadata.libraries),
        "signature": metadata.time_signature,
    }
    fields.update({name: value for name, value in texts.items() if value})
    if metadata.difficulty is not None:
        fields["difficulty"] = metadata.difficulty
    if metadata.duration_seconds:
        minutes, seconds = divmod(metadata.duration_seconds, 60)
        fields["minutes"] = minutes
        fields["seconds"] = seconds
    if metadata.tempo_bpm is not None:
        fields["bpm"] = metadata.tempo_bpm
    if metadata.key is not None:
        fields["key"] = encode_key(metadata.key)
    return fields


def line_identifier(index: int, item: SetlistItem) -> str:
    """Gives a line a stable identifier when it has none.

    :param index: Position of the line in the setlist.
    :param item: The line.
    :return: The line's own identifier, else a UUID from its position, title and file.
    """
    if item.identifier:
        return item.identifier
    name = f"{index}|{item.title}|{item.file_path or ''}"
    return str(uuid.uuid5(_IDENTIFIER_NAMESPACE, name)).upper()


def placeholder_path(index: int, item: SetlistItem) -> str:
    """Gives a separator the file path forScore expects of it, a stable upper-case UUID.

    :param index: Position of the line in the setlist.
    :param item: The separator.
    :return: A UUID from position and title, different from the line's identifier.
    """
    name = f"placeholder|{index}|{item.title}"
    return str(uuid.uuid5(_IDENTIFIER_NAMESPACE, name)).upper()


def device_name(name: str) -> str:
    """Writes a file name the way forScore keeps it on the device, decomposed (NFD).

    :param name: File name in any normal form.
    :return: The same name in NFD.
    """
    return unicodedata.normalize("NFD", name)


def write_setlist_export(items: Sequence[SetlistItem], files: Sequence[ExportedFile] = ()) -> bytes:
    """Writes a setlist export in memory, with the PDFs or without.

    :param items: Lines in their order; separators have ``heading`` and no file.
    :param files: PDFs with their metadata; ``metadata.file_path`` is the name the lines use.
        Empty for an export without PDFs.
    :return: The gzip-compressed ``.4ss``.
    :raises ValueError: When two files share a name, a name contains ``|`` or the PDFs together
        exceed ``MAX_PDF_BYTES``.
    """
    return gzip_bytes(archive(_top(items, files)))


def write_setlist_export_file(
    path: Path,
    items: Sequence[SetlistItem],
    files: Sequence[ExportedFile] = (),
    max_bytes: int | None = None,
) -> None:
    """Writes a setlist export straight into a file, for exports with PDFs.

    :param path: File to write.
    :param items: Lines in their order (see ``write_setlist_export``).
    :param files: PDFs with their metadata.
    :param max_bytes: Most bytes of all PDFs, ``MAX_PDF_BYTES`` when not given; a build in the
        background may allow more (#408).
    :raises ValueError: When two files share a name, a name contains ``|`` or the PDFs together
        exceed the limit.
    """
    write_gzip_archive(_top(items, files, max_bytes), path)


def _top(
    items: Sequence[SetlistItem], files: Sequence[ExportedFile], max_bytes: int | None = None
) -> dict[str, Any]:
    """Builds the entries of ``$top``: the lines and, when given, one dictionary per PDF.

    :param items: Lines in their order.
    :param files: PDFs with their metadata, may be empty.
    :param max_bytes: Most bytes of all PDFs, ``MAX_PDF_BYTES`` when not given.
    :return: ``setlist`` and, with files, ``files``.
    :raises ValueError: When two files share a name, a name contains ``|`` or the PDFs together
        exceed ``MAX_PDF_BYTES``.
    """
    names = [device_name(f.metadata.file_path) for f in files]
    if len(set(names)) != len(names):
        raise ValueError("file names of a forScore export must be unique")
    if any("|" in name for name in names):
        raise ValueError("forScore file names cannot contain '|'")
    by_name = dict(zip(names, files, strict=True))
    if sum(f.size for f in files) > (MAX_PDF_BYTES if max_bytes is None else max_bytes):
        raise ValueError("the PDFs are too large for one forScore export")
    lines = []
    for index, item in enumerate(items):
        line: dict[str, Any] = {
            "Title": item.title,
            "FilePath": (
                placeholder_path(index, item) if item.heading else device_name(item.file_path or "")
            ),
            "Identifier": line_identifier(index, item),
        }
        if item.heading:
            line["Placeholder"] = 1
        lines.append(line)
    top: dict[str, Any] = {"setlist": lines}
    if files:
        entries: dict[str, dict[str, Any]] = {}
        for name, exported in by_name.items():
            entry: dict[str, Any] = {
                f"{name}|{field}": value
                for field, value in export_fields(exported.metadata).items()
            }
            # forScore puts as many zero bytes in front of the PDF as it is long; a file is
            # streamed from disk when the archive is written
            pdf = exported.pdf
            entry["pdfData"] = (
                PaddedData.of(pdf) if isinstance(pdf, Path) else bytes(len(pdf)) + pdf
            )
            entries[name] = entry
        # forScore pairs the entries with the lines by position: each PDF goes with the first
        # line that names it, separators and further lines of the same piece get an empty one
        paired: list[dict[str, Any]] = []
        for item in items:
            name = device_name(item.file_path or "")
            paired.append(entries.pop(name) if _has_file(item, by_name) and name in entries else {})
        top["files"] = paired
    return top


def _has_file(item: SetlistItem, by_name: dict[str, ExportedFile]) -> bool:
    """Tells whether a line is a piece whose PDF is in the export.

    :param item: The line.
    :param by_name: PDFs of the export by their name in NFD.
    :return: ``True`` for a line that is no separator and names one of the PDFs.
    """
    return not item.heading and device_name(item.file_path or "") in by_name
