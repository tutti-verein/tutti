# SPDX-License-Identifier: AGPL-3.0-or-later
"""Meine Mappe as forScore setlist (``.4ss``), with the PDFs of the parts or without (#392).

Many musicians play from forScore on a tablet. The export takes the same parts as the folder
(``plan_folder``: the member's own instruments, or for a Notenwart one chosen part,
``PartChoice``) and writes them as a forScore setlist:

- Every part of a piece becomes one line titled "<piece> – <part>", because forScore's lists
  show neither instrument nor part; several files of the same part are merged into one PDF.
- A piece without a part for the member becomes a separator "<piece> – keine Stimme", so the
  gap shows on stage; headings of the setlist become separators too.
- The file names are derived from piece, part and score set only (``file_name``), never from the
  order in a setlist, so an export without PDFs finds the files a previous export with PDFs put
  on the device. A score set twice in the setlist (an encore) is one file with two lines.
- Composer, arranger, genre, keywords, difficulty, duration, tempo, time signature and key go
  with each PDF; the instrument is the label, the group the library.
- A repertoire folder starts with its table of contents (#408), always under the same name.
- A played setlist keeps its frozen titles and musical details (``setlist_rows``); its entries
  cannot change any more, so the snapshot rows line up with them.

The export with PDFs is written into a cache file like the folder (``cached_file`` below
``DATA_DIR/<group_id>/cache/forscore/``), named after everything that goes into it. The PDFs are
streamed from their files into the archive (#408); a part made of several files is merged into a
temporary file next to the export first. A process still builds one export at a time, so two
requests for the same export build it once.

Nothing here checks rights; the caller loaded the setlist through the group and decides whether
the user may choose a part.
"""

import hashlib
import json
import re
import shutil
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pymupdf

from tutti.forscore.fields import DIFFICULTY
from tutti.forscore.metadata import ExportedFile, ScoreMetadata, SetlistItem
from tutti.forscore.writer import (
    MAX_PDF_BYTES,
    write_setlist_export,
    write_setlist_export_file,
)
from tutti.models import ScoreFile, ScoreSet, Setlist, SetlistEntryKind
from tutti.modules.noten.delivery import cached_file
from tutti.modules.noten.folder.service import (
    FolderItem,
    FolderPlan,
    Progress,
    _ignore,
    _read,
    since_label,
)
from tutti.modules.noten.setlists.hints import heading_text
from tutti.modules.noten.setlists.service import SetlistRow, setlist_rows
from tutti.modules.noten.setlists.toc import render_toc
from tutti.musical_keys import MusicalKey

# A built export nobody downloaded for this long is deleted at the next build in its group
FORSCORE_CACHE_MAX_AGE = timedelta(days=3)
# Part of the cache key: raise it when the writer or the merging changes, so exports in use are
# rebuilt instead of kept alive by every hit
FORSCORE_FORMAT_VERSION = 5
# Separator for a piece without a part
NO_PART = "keine Stimme"
# Longest file name in forScore without the score set and the extension
MAX_FILE_NAME = 150
# Characters of the score set id that tell score sets without archive number apart
_ID_CHARS = 8
# One build per cache file and process, so parallel requests for the same export build it once;
# per file, so a large export of the worker does not hold up a small one in a request (#408)
_BUILD_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
# Characters forScore or file systems choke on: "|" separates the fields in the archive
_UNSAFE = re.compile(r'[\x00-\x1f|/\\:*?"<>]+')
# Text values of DIFFICULTY back to forScore's numbers
_DIFFICULTY_NUMBERS = {text: number for number, text in DIFFICULTY.items()}


def _build_lock(target: Path) -> threading.Lock:
    """Gives the lock of one cache file, created on first use.

    The dict only grows by the exports built since the start, a few per day.

    :param target: Path of the cache file.
    :return: Its lock.
    """
    with _LOCKS_GUARD:
        return _BUILD_LOCKS.setdefault(target, threading.Lock())


class ForscoreTooLargeError(Exception):
    """The PDFs of the parts together are larger than one export may be."""


@dataclass(frozen=True)
class PartChoice:
    """One part a Notenwart can export for, with the fields ``is_own_file`` compares.

    :param instrument_id: The instrument.
    :param tuning: Tuning, ``None`` for any.
    :param part: Part ("2"), ``None`` for any.
    :param label: Name as on the files ("Horn in F 2").
    """

    instrument_id: uuid.UUID
    tuning: str | None
    part: str | None
    label: str

    @property
    def key(self) -> str:
        """Builds the value of the query parameter ``part``.

        :return: ``<instrument id>:<tuning>:<part>``, empty parts for ``None``.
        """
        return f"{self.instrument_id}:{self.tuning or ''}:{self.part or ''}"


def part_choices(setlist: Setlist) -> list[PartChoice]:
    """Lists the parts the pieces of a setlist have, in the order of a score.

    :param setlist: Setlist with entries, score sets and files loaded.
    :return: Each instrument, tuning and part once; files without instrument are left out.
    """
    found: dict[tuple, tuple[tuple, PartChoice]] = {}
    for entry in setlist.entries:
        if entry.kind != SetlistEntryKind.PIECE or entry.score_set is None:
            continue
        for f in entry.score_set.files:
            if f.instrument_id is None:
                continue
            identity = (f.instrument_id, f.tuning, f.part)
            if identity not in found:
                found[identity] = (f.sort_key, PartChoice(*identity, f.label))
    return [choice for _, choice in sorted(found.values(), key=lambda pair: pair[0])]


def choice_for(setlist: Setlist, key: str) -> PartChoice | None:
    """Finds a part of the setlist by the value of the query parameter.

    :param setlist: Setlist with entries, score sets and files loaded.
    :param key: ``PartChoice.key``.
    :return: The part, ``None`` when the setlist has no such part.
    """
    return next((c for c in part_choices(setlist) if c.key == key), None)


def file_name(title: str, label: str, score_set: ScoreSet) -> str:
    """Derives the name of a part in forScore, the same in every export of every setlist.

    Two score sets of the same title (two arrangements) must never share a name, or an export
    without PDFs links a line to the other one's PDF on the device; the archive number (or the
    start of the id) tells them apart, independent of the order in a setlist.

    :param title: Title of the piece.
    :param label: Name of the part ("Horn in F 2").
    :param score_set: The score set the part belongs to.
    :return: ``"<title> – <label> (<archive number>).pdf"`` without characters forScore or file
        systems refuse.
    """
    stem = _UNSAFE.sub("-", f"{title} – {label}").strip(" .-") or "Stimme"
    marker = _UNSAFE.sub("-", score_set.archive_number or "").strip(" .-")
    marker = marker[:20] or score_set.id.hex[:_ID_CHARS]
    return f"{stem[:MAX_FILE_NAME].rstrip(' .-')} ({marker}).pdf"


@dataclass(frozen=True)
class ExportPart:
    """One line of the export with a PDF: the files of one part of one piece.

    :param item: The piece of the folder.
    :param label: Name of the part.
    :param files: Its files in score order, merged into one PDF.
    :param metadata: What goes with the PDF; ``file_path`` is its name in forScore.
    """

    item: FolderItem
    label: str
    files: tuple[ScoreFile, ...]
    metadata: ScoreMetadata


@dataclass(frozen=True)
class ForscorePlan:
    """What the export of a folder contains.

    :param plan: The folder it comes from.
    :param items: Lines of the forScore setlist in order.
    :param parts: The lines with a PDF.
    :param toc: What forScore shows about the table of contents, the first line of a
        repertoire folder (#408); ``None`` without one.
    """

    plan: FolderPlan
    items: tuple[SetlistItem, ...]
    parts: tuple[ExportPart, ...]
    toc: ScoreMetadata | None = None

    @property
    def size_bytes(self) -> int:
        """Adds up the stored PDFs, before merging.

        :return: Bytes of all files of all parts.
        """
        return sum(f.size_bytes for part in self.parts for f in part.files)

    @property
    def file_count(self) -> int:
        """PDFs the export with PDFs writes: one per part and the table of contents.

        :return: Number of PDFs, the total of the progress.
        """
        return len(self.parts) + (self.toc is not None)


def _rows_by_entry(setlist: Setlist) -> list[SetlistRow | None]:
    """Lines up the shown rows with the entries: the snapshot for a played setlist.

    :param setlist: Setlist with entries loaded.
    :return: One row per entry; ``None`` throughout when the rows do not fit the entries (a
        snapshot of an older version), then the live data of the pieces is used.
    """
    rows = setlist_rows(setlist)
    entries = setlist.entries
    fits = len(rows) == len(entries) and all(
        row.kind == entry.kind for row, entry in zip(rows, entries, strict=True)
    )
    return list(rows) if fits else [None] * len(entries)


def _key(code: str | None) -> MusicalKey | None:
    """Reads a stored key code.

    :param code: Code like ``Eb`` or ``F#m``.
    :return: The key, ``None`` for none or an unknown code.
    """
    try:
        return MusicalKey.from_code(code) if code else None
    except ValueError:
        return None


def _metadata(
    item: FolderItem,
    row: SetlistRow | None,
    label: str,
    files: list[ScoreFile],
    name: str,
    group_name: str,
) -> ScoreMetadata:
    """Collects what forScore shows about one part.

    :param item: The piece.
    :param row: Its row of a played setlist, ``None`` for the live piece.
    :param label: Name of the part.
    :param files: Files of the part, their instrument becomes the label in forScore.
    :param name: File name in forScore.
    :param group_name: Name of the group, the library in forScore.
    :return: The metadata.
    """
    piece = item.score_set.piece
    title = (row.title if row and row.title else piece.title) or "Ohne Titel"
    source = row if row is not None else piece
    instrument = next((f.instrument.name for f in files if f.instrument), None)
    return ScoreMetadata(
        file_path=name,
        title=f"{title} – {label}",
        composer=source.composer,
        arranger=source.arranger,
        genre=piece.genre,
        tags=tuple(piece.tags or ()),
        labels=(instrument,) if instrument else (),
        libraries=(group_name,),
        difficulty=_DIFFICULTY_NUMBERS.get(piece.difficulty or ""),
        duration_seconds=source.duration_seconds,
        tempo_bpm=source.tempo_bpm,
        time_signature=source.time_signature,
        key=_key(source.musical_key),
    )


def plan_forscore(plan: FolderPlan, group_name: str) -> ForscorePlan:
    """Builds the lines and parts of the export of a folder.

    :param plan: Plan of the folder (``plan_folder``).
    :param group_name: Name of the group, written as library.
    :return: The export plan.
    """
    by_number = {item.number: item for item in plan.items}
    items: list[SetlistItem] = []
    parts: list[ExportPart] = []
    # Name per score set and part, so a piece played twice is one file
    names: dict[tuple[uuid.UUID, str], str] = {}
    used: set[str] = set()
    toc: ScoreMetadata | None = None
    if plan.toc is not None:
        # The table goes first, under the same name in every export, so forScore links an
        # export without PDFs to the table it already has
        name = _unique(plan.toc.file_name, used)
        toc = ScoreMetadata(file_path=name, title=plan.toc.title, libraries=(group_name,))
        items.append(SetlistItem(toc.title, name))
    number = 0
    # In a partial folder (``plan.since``) a heading only comes with a piece below it
    pending: SetlistItem | None = None
    for entry, row in zip(plan.setlist.entries, _rows_by_entry(plan.setlist), strict=True):
        if entry.kind == SetlistEntryKind.HEADING:
            # The prefix of a hint line in the language of the export (#581)
            text = heading_text(row.text if row else entry.text)
            if text.strip():
                heading = SetlistItem(title=text.strip(), file_path=None, heading=True)
                if plan.since is None:
                    items.append(heading)
                else:
                    pending = heading
            continue
        if entry.score_set is None:
            continue
        number += 1
        item = by_number.get(number)
        if item is None:
            # Left out of a partial folder
            continue
        if pending is not None:
            items.append(pending)
            pending = None
        title = (row.title if row and row.title else item.title) or "Ohne Titel"
        if not item.files:
            items.append(SetlistItem(f"{title} – {NO_PART}", None, heading=True))
            continue
        groups: dict[str, list[ScoreFile]] = {}
        for f in item.files:
            groups.setdefault(f.label, []).append(f)
        for label, files in groups.items():
            known = names.get((item.score_set.id, label))
            if known is not None:
                items.append(SetlistItem(f"{title} – {label}", known))
                continue
            name = _unique(file_name(title, label, item.score_set), used)
            names[(item.score_set.id, label)] = name
            metadata = _metadata(item, row, label, files, name, group_name)
            items.append(SetlistItem(metadata.title, name))
            parts.append(ExportPart(item, label, tuple(files), metadata))
    return ForscorePlan(plan, tuple(items), tuple(parts), toc)


def _unique(name: str, used: set[str]) -> str:
    """Keeps names apart that differ only in case, as the file system of an iPad sees them.

    Only reached when two score sets share title, part and archive number up to case, which
    ``file_name`` otherwise rules out.

    :param name: Name from ``file_name``.
    :param used: Names given so far, case-folded, extended.
    :return: The name, with a counter when taken.
    """
    candidate, counter = name, 1
    while candidate.casefold() in used:
        counter += 1
        candidate = f"{name.removesuffix('.pdf')} {counter}.pdf"
    used.add(candidate.casefold())
    return candidate


def export_bytes(export: ForscorePlan) -> bytes:
    """Writes the export without PDFs, a few KB: forScore links the lines to its own PDFs.

    :param export: The export plan.
    :return: The ``.4ss``.
    """
    return write_setlist_export(export.items)


def write_export_file(
    export: ForscorePlan,
    path_of: Callable[[ScoreSet, ScoreFile], Path],
    out: Path,
    max_bytes: int | None = None,
    progress: Progress = _ignore,
) -> None:
    """Writes the export with the PDFs of the parts into a file.

    :param export: The export plan.
    :param path_of: Maps score set and file to its stored PDF.
    :param out: File to write.
    :param max_bytes: Most bytes of all PDFs, ``MAX_PDF_BYTES`` when not given; the worker
        allows more (#408).
    :param progress: Told after each PDF is ready; the archive itself is written at the end.
    :raises ForscoreTooLargeError: When the PDFs are too large for one export, checked on the
        stored sizes first and again after merging.
    :raises FolderFileMissingError: When a part is missing in the storage.
    """
    limit = MAX_PDF_BYTES if max_bytes is None else max_bytes
    if export.size_bytes > limit:
        raise ForscoreTooLargeError
    # Merged parts live here until the archive is written, next to the export on the same disk
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}.") as work:
        files: list[ExportedFile] = []
        if export.toc is not None and export.plan.toc is not None:
            files.append(ExportedFile(export.toc, render_toc(export.plan.toc)))
            progress(len(files))
        for index, part in enumerate(export.parts):
            pdf = _pdf(part, path_of, Path(work) / f"{index}.pdf")
            files.append(ExportedFile(part.metadata, pdf))
            progress(len(files))
        # Merged PDFs can grow a little beyond the stored sizes
        if sum(f.size for f in files) > limit:
            raise ForscoreTooLargeError
        write_setlist_export_file(out, export.items, files, limit)


def _pdf(part: ExportPart, path_of: Callable[[ScoreSet, ScoreFile], Path], merged: Path) -> Path:
    """Finds the PDF of a part, merging its files into ``merged`` when there are several.

    :param part: The part.
    :param path_of: Maps score set and file to its stored PDF.
    :param merged: Where a merged PDF is written; unused for a part of one file.
    :return: The stored file itself, or ``merged``.
    :raises FolderFileMissingError: When a file is missing in the storage.
    """
    paths = [_read(path_of, part.item, f) for f in part.files]
    if len(paths) == 1:
        return paths[0]
    with pymupdf.open() as document:
        for path in paths:
            with pymupdf.open(path) as source:
                document.insert_pdf(source)
        document.save(merged, garbage=1, deflate=True)
    return merged


def forscore_cache_directory(data_dir: Path, group_id: uuid.UUID) -> Path:
    """Builds the directory of the built exports of a group.

    :param data_dir: Root directory for uploaded files.
    :param group_id: The group.
    :return: Path ``data_dir/<group_id>/cache/forscore``.
    """
    return data_dir / str(group_id) / "cache" / "forscore"


def forscore_cache_key(export: ForscorePlan) -> str:
    """Derives the name of a built export from everything that ends up in it.

    :param export: The export plan.
    :return: Hex digest used as file name in the cache.
    """
    content = [
        FORSCORE_FORMAT_VERSION,
        [[i.title, i.file_path, i.heading] for i in export.items],
        [[repr(part.metadata), [f.sha256 for f in part.files]] for part in export.parts],
        export.plan.toc.fingerprint() if export.plan.toc is not None else None,
    ]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()


def cached_forscore(
    export: ForscorePlan,
    cache_dir: Path,
    path_of: Callable[[ScoreSet, ScoreFile], Path],
    max_bytes: int | None = None,
    progress: Progress = _ignore,
) -> Path:
    """Returns the export with PDFs from the cache, building it first when needed.

    :param export: The export plan, with at least one part.
    :param cache_dir: Cache directory of the group (``forscore_cache_directory``).
    :param path_of: Maps score set and file to its stored PDF.
    :param max_bytes: Most bytes of all PDFs, ``MAX_PDF_BYTES`` when not given.
    :param progress: Told after each PDF of a build, for the worker's progress page.
    :return: Path of the complete file.
    :raises ForscoreTooLargeError: When the PDFs are too large for one export.
    :raises FolderFileMissingError: When a part is missing in the storage.
    """
    target = cache_dir / f"{forscore_cache_key(export)}.4ss"

    def build(out: Path) -> None:
        """Writes the export, or copies it when a parallel request finished it meanwhile.

        :param out: Temporary file ``cached_file`` renames into place.
        """
        with _build_lock(target):
            if target.is_file():
                shutil.copyfile(target, out)
                return
            write_export_file(export, path_of, out, max_bytes, progress)

    return cached_file(target, build, FORSCORE_CACHE_MAX_AGE)


def forscore_filename(
    setlist: Setlist, choice: PartChoice | None, since: date | None = None
) -> str:
    """Builds the download name; forScore names the setlist after it.

    A partial folder gets a name of its own, so importing it does not touch the setlist of the
    whole folder in forScore.

    :param setlist: The setlist.
    :param choice: The part a Notenwart chose, ``None`` for the member's own.
    :param since: First day of a partial folder, ``None`` for the whole.
    :return: ``"<setlist>.4ss"`` or ``"<setlist> – <part>.4ss"``, with ``" – neu seit
        <TT.MM.JJJJ>"`` before the ending for a partial folder.
    """
    name = setlist.name if choice is None else f"{setlist.name} – {choice.label}"
    suffix = _UNSAFE.sub("-", f" – {since_label(since)}") if since is not None else ""
    # Shorten the base, not the suffix: a cut suffix would give the partial folder the name of
    # the whole one
    stem = _UNSAFE.sub("-", name).strip(" .-") or "Setlist"
    stem = stem[: MAX_FILE_NAME - len(suffix)].rstrip(" .-") or "Setlist"
    return f"{stem}{suffix}.4ss"
