# SPDX-License-Identifier: AGPL-3.0-or-later
"""Low-level pieces of the forScore formats: gzip with limits and Apple keyed archives.

forScore writes its files as gzip-compressed binary property lists. A setlist export is an
``NSKeyedArchiver`` archive: every object lies in a flat list ``$objects`` and refers to others
by index (``UID``), dictionaries and arrays carry their class as such a reference. ``unarchive``
resolves these references into plain Python values; ``archive`` does the reverse for the export
(#392) and for the tests. Only the classes forScore uses are known (dictionaries, arrays, strings,
data, dates, numbers), anything else is refused, and nothing in a file can make Python create
objects of its own choosing.

Exports with PDFs are written by ``write_gzip_archive``: a PDF given as ``PaddedData`` goes from
its file into the compressor in chunks (``_StreamingPlistWriter``), so an export of hundreds of
MB never sits in memory (#408).

Files come from users, so every step has a limit: compressed and uncompressed size, depth and
cycles of references. Errors raise ``ForscoreFileError`` with a German message for the user.
"""

import gzip
import plistlib
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from tutti.i18n import _

# Binary property lists start with this; XML ones are refused (smaller attack surface)
BINARY_PLIST_MAGIC = b"bplist00"
# Deepest nesting of references unarchive follows; forScore files use about five levels
MAX_DEPTH = 32
# Most values unarchive visits; a setlist export with a dozen PDFs needs a few thousand
MAX_NODES = 1_000_000
# Chunk size for streaming zero bytes and files into an archive
_CHUNK = 1024 * 1024
# gzip level of exports with PDFs: scanned PDFs hardly shrink, the zero padding shrinks at any
# level, and level 1 is several times faster than the default 6 (#408)
STREAM_COMPRESS_LEVEL = 1
# Seconds between 1970-01-01 and 2001-01-01, the epoch of NSDate
_NSDATE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)
# Class chains of the containers forScore writes, used when archiving
_DICTIONARY_CLASSES = ["NSMutableDictionary", "NSDictionary", "NSObject"]
_ARRAY_CLASSES = ["NSMutableArray", "NSArray", "NSObject"]
_KNOWN_CLASSES = {
    "NSDictionary",
    "NSMutableDictionary",
    "NSArray",
    "NSMutableArray",
    "NSSet",
    "NSMutableSet",
    "NSString",
    "NSMutableString",
    "NSData",
    "NSMutableData",
    "NSDate",
    "NSNumber",
}


class ForscoreFileError(ValueError):
    """The file cannot be read as a forScore file; the message is German and meant for the user."""


def gunzip(data: bytes, max_bytes: int) -> bytes:
    """Decompresses one gzip stream, refusing more output than allowed (gzip bombs).

    :param data: The compressed bytes.
    :param max_bytes: Largest uncompressed size accepted.
    :return: The uncompressed bytes.
    :raises ForscoreFileError: when the data is no gzip, is cut off or unpacks to more
        than ``max_bytes``.
    """
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        output = decompressor.decompress(data, max_bytes + 1)
    except zlib.error as error:
        raise ForscoreFileError(_("Die Datei ist keine forScore-Datei oder beschädigt.")) from error
    if len(output) > max_bytes or decompressor.unconsumed_tail:
        raise ForscoreFileError(_("Die Datei ist entpackt zu groß."))
    if not decompressor.eof:
        raise ForscoreFileError(_("Die Datei ist unvollständig."))
    return output


def gzip_bytes(data: bytes) -> bytes:
    """Compresses bytes as one gzip stream, the way forScore expects its files.

    :param data: Uncompressed bytes.
    :return: The gzip stream.
    """
    compressor = zlib.compressobj(6, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def load_plist(data: bytes) -> Any:
    """Reads a binary property list.

    :param data: The uncompressed bytes.
    :return: The top-level value.
    :raises ForscoreFileError: when the bytes are not a binary property list or nest too deep
        for ``plistlib``.
    """
    if not data.startswith(BINARY_PLIST_MAGIC):
        raise ForscoreFileError(_("Die Datei ist keine forScore-Datei."))
    try:
        return plistlib.loads(data, fmt=plistlib.FMT_BINARY)
    except (
        plistlib.InvalidFileException,
        ValueError,
        TypeError,
        IndexError,
        OverflowError,
        RecursionError,
    ) as error:
        raise ForscoreFileError(_("Die forScore-Datei ist beschädigt.")) from error


def unarchive(archive: Any) -> dict[str, Any]:
    """Resolves an ``NSKeyedArchiver`` archive into plain values.

    Dictionaries become ``dict`` (keys as given), arrays and sets ``list``, strings ``str``,
    data ``bytes``, dates ``datetime`` in UTC, ``$null`` ``None``. An object referred to more
    than once is resolved once and shared, so callers must not change the result.

    :param archive: The property list of the archive (top-level dictionary).
    :return: The entries of ``$top``, resolved.
    :raises ForscoreFileError: on a structure that is not a keyed archive, an unknown class,
        a reference out of range, a cycle, nesting deeper than ``MAX_DEPTH`` or more than
        ``MAX_NODES`` values.
    """
    if not isinstance(archive, dict) or archive.get("$archiver") != "NSKeyedArchiver":
        raise ForscoreFileError(_("Die Datei ist keine forScore-Setlist."))
    objects = archive.get("$objects")
    top = archive.get("$top")
    if not isinstance(objects, list) or not isinstance(top, dict):
        raise ForscoreFileError(_("Die forScore-Setlist ist beschädigt."))
    resolver = _Resolver(objects)
    return {str(key): resolver.resolve(value, 0, frozenset()) for key, value in top.items()}


class _Resolver:
    """Resolves the values of one keyed archive, with a cache per object and a work budget.

    The cache keeps an object that many others refer to from being resolved again for each of
    them (a few hundred bytes could otherwise mean billions of steps); the budget also covers
    plain lists that ``plistlib`` itself shares or nests.

    :param objects: ``$objects`` of the archive.
    """

    def __init__(self, objects: list[Any]) -> None:
        """Starts with an empty cache and the full budget.

        :param objects: ``$objects`` of the archive.
        """
        self.objects = objects
        self.cache: dict[int, Any] = {}
        self.visits = 0

    def resolve(self, value: Any, depth: int, path: frozenset[int]) -> Any:
        """Turns one value of the archive into a plain value, following references.

        :param value: The value or reference to resolve.
        :param depth: How deep the current value is nested.
        :param path: Indexes of the objects currently being resolved, to find cycles.
        :return: The resolved value.
        :raises ForscoreFileError: on a broken or hostile structure.
        """
        self.visits += 1
        if self.visits > MAX_NODES:
            raise ForscoreFileError(_("Die forScore-Setlist ist zu groß."))
        if depth > MAX_DEPTH:
            raise ForscoreFileError(_("Die forScore-Setlist ist zu tief verschachtelt."))
        if isinstance(value, plistlib.UID):
            return self.resolve_reference(value.data, depth, path)
        if isinstance(value, dict):
            return self.resolve_object(value, depth, path)
        if isinstance(value, list):
            return [self.resolve(item, depth + 1, path) for item in value]
        if isinstance(value, (str, bytes, int, float, bool, datetime)):
            return value
        raise ForscoreFileError(_("Die forScore-Setlist enthält unbekannte Werte."))

    def resolve_reference(self, index: int, depth: int, path: frozenset[int]) -> Any:
        """Resolves the object at one index of ``$objects``, once.

        :param index: Index the reference points to.
        :param depth: How deep the reference is nested.
        :param path: Indexes of the objects currently being resolved.
        :return: The resolved object.
        :raises ForscoreFileError: on an index out of range or a cycle.
        """
        if index in self.cache:
            return self.cache[index]
        if not 0 <= index < len(self.objects):
            raise ForscoreFileError(_("Die forScore-Setlist ist beschädigt."))
        if index in path:
            raise ForscoreFileError(_("Die forScore-Setlist enthält einen Zirkelverweis."))
        target = self.objects[index]
        resolved = None if target == "$null" else self.resolve(target, depth + 1, path | {index})
        self.cache[index] = resolved
        return resolved

    def resolve_object(self, value: dict[str, Any], depth: int, path: frozenset[int]) -> Any:
        """Resolves an archived object by its class.

        :param value: The archived object (dictionary with ``$class``).
        :param depth: How deep the object is nested.
        :param path: Indexes of the objects currently being resolved.
        :return: The plain value for the object.
        :raises ForscoreFileError: on an unknown class or missing fields.
        """
        class_name = _class_name(self.objects, value.get("$class"))
        if class_name not in _KNOWN_CLASSES:
            raise ForscoreFileError(_("Die forScore-Setlist enthält unbekannte Objekte."))
        if "NS.keys" in value:
            keys = value["NS.keys"]
            items = value.get("NS.objects")
            if not isinstance(keys, list) or not isinstance(items, list) or len(keys) != len(items):
                raise ForscoreFileError(_("Die forScore-Setlist ist beschädigt."))
            resolved: dict[Any, Any] = {}
            for key, item in zip(keys, items, strict=True):
                name = self.resolve(key, depth + 1, path)
                if not isinstance(name, str):
                    raise ForscoreFileError(_("Die forScore-Setlist ist beschädigt."))
                resolved[name] = self.resolve(item, depth + 1, path)
            return resolved
        if "NS.objects" in value:
            items = value["NS.objects"]
            if not isinstance(items, list):
                raise ForscoreFileError(_("Die forScore-Setlist ist beschädigt."))
            return [self.resolve(item, depth + 1, path) for item in items]
        if "NS.string" in value:
            return self.resolve(value["NS.string"], depth + 1, path)
        if "NS.data" in value:
            return self.resolve(value["NS.data"], depth + 1, path)
        if "NS.time" in value:
            return _nsdate(value["NS.time"])
        raise ForscoreFileError(_("Die forScore-Setlist enthält unbekannte Objekte."))


def _nsdate(seconds: Any) -> datetime:
    """Turns the seconds of an ``NSDate`` into a date in UTC.

    :param seconds: Seconds since 2001-01-01.
    :return: The date.
    :raises ForscoreFileError: when the value is no number or out of the range of dates.
    """
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ForscoreFileError(_("Die forScore-Setlist enthält ein ungültiges Datum."))
    try:
        return _NSDATE_EPOCH + timedelta(seconds=seconds)
    except (OverflowError, ValueError) as error:
        raise ForscoreFileError(_("Die forScore-Setlist enthält ein ungültiges Datum.")) from error


def _class_name(objects: list[Any], reference: Any) -> str | None:
    """Looks up the class name an archived object refers to.

    :param objects: ``$objects`` of the archive.
    :param reference: The ``$class`` value of the object.
    :return: The class name, or ``None`` when the reference is broken.
    """
    if not isinstance(reference, plistlib.UID) or not 0 <= reference.data < len(objects):
        return None
    entry = objects[reference.data]
    if not isinstance(entry, dict):
        return None
    name = entry.get("$classname")
    return name if isinstance(name, str) else None


@dataclass(frozen=True, eq=False)
class PaddedData:
    """A data value of an archive: ``padding`` zero bytes followed by the content of a file.

    forScore stores each PDF of an export behind as many zero bytes as the PDF is long. Written
    by ``write_gzip_archive`` the value is streamed from the file; ``archive`` (in memory) reads
    it. Compared by identity, so two equal PDFs stay two objects like two ``bytes`` would not;
    forScore never shares them either. The length is fixed when the value is made, so the length
    written into the archive and the bytes copied always agree.

    :param path: File with the content.
    :param padding: Number of zero bytes in front of it.
    :param length: Bytes of the file that go in, the file size when the value was made.
    """

    path: Path
    padding: int
    length: int

    @classmethod
    def of(cls, path: Path) -> "PaddedData":
        """Wraps a file the way forScore stores a PDF: as many zero bytes as it is long, then it.

        :param path: The PDF.
        :return: The value, with the size the file has now.
        """
        length = path.stat().st_size
        return cls(path, length, length)

    @property
    def size(self) -> int:
        """Length of the value in the archive.

        :return: Padding plus content in bytes.
        """
        return self.padding + self.length

    def read(self) -> bytes:
        """Reads the whole value into memory, for small archives built with ``archive``.

        :return: Zero bytes and the content.
        :raises ValueError: When the file changed its size since the value was made.
        """
        content = self.path.read_bytes()
        if len(content) != self.length:
            raise ValueError(f"{self.path.name} changed while the export was written")
        return bytes(self.padding) + content


class _StreamingPlistWriter(plistlib._BinaryPlistWriter):  # type: ignore[name-defined]
    """Binary property list writer that streams ``PaddedData`` from its file.

    Builds on the writer of ``plistlib``: everything else is written by it unchanged, only data
    values given as files are copied in chunks. ``plistlib`` keeps objects of unknown types by
    identity, so each ``PaddedData`` becomes one object of its own.
    """

    def _write_object(self, value: Any) -> None:
        """Writes one object, streaming file-backed data.

        :param value: Object of the flattened list.
        """
        if not isinstance(value, PaddedData):
            super()._write_object(value)
            return
        self._object_offsets[self._getrefnum(value)] = self._fp.tell()
        self._write_size(0x40, value.size)
        _write_zeros(self._fp, value.padding)
        _copy_exactly(value, self._fp)


def _write_zeros(out: BinaryIO, count: int) -> None:
    """Writes zero bytes in chunks.

    :param out: Stream to write to.
    :param count: Number of zero bytes.
    """
    chunk = bytes(min(count, _CHUNK))
    while count > 0:
        out.write(chunk[: min(count, _CHUNK)])
        count -= _CHUNK


def _copy_exactly(value: PaddedData, out: BinaryIO) -> None:
    """Copies exactly ``value.length`` bytes of the file, as announced in the archive.

    :param value: The file-backed value.
    :param out: Stream to write to.
    :raises ValueError: When the file is shorter or longer than when the value was made; the
        archive would be broken, so the caller's half-written file is thrown away.
    """
    remaining = value.length
    with value.path.open("rb") as source:
        while remaining > 0:
            chunk = source.read(min(remaining, _CHUNK))
            if not chunk:
                break
            out.write(chunk)
            remaining -= len(chunk)
        if remaining or source.read(1):
            raise ValueError(f"{value.path.name} changed while the export was written")


def _materialised(document: Any) -> Any:
    """Replaces ``PaddedData`` in the object list by its bytes, for ``plistlib.dumps``.

    :param document: Archive from ``archive_document``.
    :return: The same archive with plain data values.
    """
    objects = document["$objects"]
    document["$objects"] = [o.read() if isinstance(o, PaddedData) else o for o in objects]
    return document


def archive(top: dict[str, Any]) -> bytes:
    """Writes plain values as a binary ``NSKeyedArchiver`` property list, like forScore does.

    :param top: Entries of ``$top`` (see ``archive_document``).
    :return: The uncompressed binary property list.
    :raises TypeError: on a value of another type.
    :raises OverflowError: on a whole number outside 64 bits (``plistlib``).
    """
    document = _materialised(archive_document(top))
    return plistlib.dumps(document, fmt=plistlib.FMT_BINARY, sort_keys=False)


def write_gzip_archive(
    top: dict[str, Any], path: Path, compresslevel: int = STREAM_COMPRESS_LEVEL
) -> None:
    """Writes the archive gzip-compressed straight into a file, as forScore expects it.

    The binary property list is streamed into the compressor, so neither the uncompressed nor
    the compressed file is held in memory, and ``PaddedData`` is copied from its file in chunks:
    memory stays small whatever the size of the PDFs.

    :param top: Entries of ``$top`` (see ``archive_document``), data may be ``PaddedData``.
    :param path: File to write.
    :param compresslevel: gzip level, 1 by default (see ``STREAM_COMPRESS_LEVEL``).
    :raises TypeError: on a value of another type.
    :raises OverflowError: on a whole number outside 64 bits (``plistlib``).
    """
    document = archive_document(top)
    # GzipFile counts the uncompressed offset in tell(), which is what the plist offsets need
    with gzip.open(path, "wb", compresslevel=compresslevel) as out:
        _StreamingPlistWriter(out, sort_keys=False, skipkeys=False).write(document)


def archive_document(top: dict[str, Any]) -> dict[str, Any]:
    """Turns plain values into the objects of an ``NSKeyedArchiver`` archive.

    Equal strings are stored once; numbers, strings and data become objects of their own.

    :param top: Entries of ``$top``; values may be dicts with string keys, lists, ``str``,
        ``bytes``, ``PaddedData``, ``int``, ``float`` and ``bool``.
    :return: The archive as property list values, ready for ``plistlib`` (``archive``) or the
        streaming writer (``write_gzip_archive``).
    :raises TypeError: on a value of another type.
    """
    objects: list[Any] = ["$null"]
    strings: dict[str, plistlib.UID] = {}
    classes: dict[str, plistlib.UID] = {}

    def class_reference(chain: list[str]) -> plistlib.UID:
        """Adds a class description once and returns its reference.

        :param chain: Class name and its superclasses, the first is the class itself.
        :return: Reference to the class description.
        """
        if chain[0] not in classes:
            objects.append({"$classname": chain[0], "$classes": chain})
            classes[chain[0]] = plistlib.UID(len(objects) - 1)
        return classes[chain[0]]

    def add(value: Any) -> plistlib.UID:
        """Adds one value with everything it contains and returns its reference.

        :param value: Value to archive (see ``top``).
        :return: Reference to the archived value.
        :raises TypeError: on a value of another type.
        """
        if isinstance(value, str) and value in strings:
            return strings[value]
        if isinstance(value, dict):
            index = len(objects)
            objects.append(None)
            keys = [add(str(key)) for key in value]
            items = [add(item) for item in value.values()]
            objects[index] = {
                "NS.keys": keys,
                "NS.objects": items,
                "$class": class_reference(_DICTIONARY_CLASSES),
            }
            return plistlib.UID(index)
        if isinstance(value, list):
            index = len(objects)
            objects.append(None)
            items = [add(item) for item in value]
            objects[index] = {"NS.objects": items, "$class": class_reference(_ARRAY_CLASSES)}
            return plistlib.UID(index)
        if not isinstance(value, (str, bytes, int, float, bool, PaddedData)):
            raise TypeError(f"cannot archive {type(value).__name__}")
        objects.append(value)
        reference = plistlib.UID(len(objects) - 1)
        if isinstance(value, str):
            strings[value] = reference
        return reference

    top_references = {key: add(value) for key, value in top.items()}
    return {
        "$version": 100000,
        "$archiver": "NSKeyedArchiver",
        "$top": top_references,
        "$objects": objects,
    }
