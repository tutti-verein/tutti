# SPDX-License-Identifier: AGPL-3.0-or-later
"""Meine Mappe: picks the parts of a member's instruments for a setlist and bundles them.

A member plays at a gig with exactly their own parts, in the order of the setlist. The plan walks
the entries of the setlist, takes the parts that match the instruments of the member's profile
(same rule as the filter on the score detail page) and lists pieces without such a part as missing.
Parts are merged into one PDF or packed as single files in a ZIP. The plan always uses the current
entries: a played setlist keeps them, only its printed rows come from the snapshot.

The bundle is written to a file, never built in memory, and kept in a cache below
``DATA_DIR/<group_id>/cache/folders/`` named after the checksums of its parts: members with the
same parts share one file, a replaced part gives a new name, unused files expire after
``FOLDER_CACHE_MAX_AGE``. The cache is not counted against the storage quota.

Nothing here checks rights. The caller has loaded the setlist through the group of the token or
the session, and the member from the membership of that group.
"""

import hashlib
import json
import uuid
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import object_session, selectinload

from tutti.clock import to_local
from tutti.models import (
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistEntryKind,
    User,
)
from tutti.modules.noten.delivery import (
    PdfMetadata,
    cached_file,
    clean_value,
    copy_with_metadata,
    metadata_fingerprint,
    part_metadata,
    purge_cache,
)
from tutti.modules.noten.scores.service import download_filename, select_visible_files
from tutti.modules.noten.setlists.toc import Toc, render_toc
from tutti.parts import OwnPart

FOLDER_FORMATS = ("pdf", "zip")
# A built folder nobody downloaded for this long is deleted at the next build in its group
FOLDER_CACHE_MAX_AGE = timedelta(days=3)


def folder_cache_directory(data_dir: Path, group_id: uuid.UUID) -> Path:
    """Builds the directory of the built folders of a group.

    :param data_dir: Root directory for uploaded files.
    :param group_id: The group.
    :return: Path ``data_dir/<group_id>/cache/folders``.
    """
    return data_dir / str(group_id) / "cache" / "folders"


class FolderFileMissingError(Exception):
    """A part is in the database but gone from the storage."""


# Called after each file of a download is written, with the number written so far; the worker
# shows it as "PDF 37 von 120" (#408)
Progress = Callable[[int], None]


def _ignore(done: int) -> None:
    """Swallows progress when nobody watches it.

    :param done: Files written so far.
    """


@dataclass(frozen=True)
class FolderItem:
    """One piece of the setlist with the member's parts of it.

    :param number: Position among the pieces of the setlist, starting at 1.
    :param score_set: Score set of the piece.
    :param files: The member's parts in score order, empty when the piece has none.
    """

    number: int
    score_set: ScoreSet
    files: tuple[ScoreFile, ...]

    @property
    def title(self) -> str:
        """Title of the piece.

        :return: Title from the catalog.
        """
        return self.score_set.piece.title


@dataclass(frozen=True)
class FolderPlan:
    """What goes into the folder of a member for a setlist.

    :param setlist: The setlist.
    :param has_instruments: Whether the member entered instruments in their profile.
    :param items: All pieces in setlist order, with or without parts.
    :param toc: Table of contents that comes first, for a repertoire folder (#408).
    :param since: Only pieces added to the setlist on or after this day, ``None`` for all (#408).
    """

    setlist: Setlist
    has_instruments: bool
    items: tuple[FolderItem, ...] = field(default_factory=tuple)
    toc: Toc | None = None
    since: date | None = None

    @property
    def name(self) -> str:
        """Name of the folder in file names and metadata.

        :return: The name of the setlist, with "neu seit <Datum>" for a partial folder.
        """
        if self.since is None:
            return self.setlist.name
        return f"{self.setlist.name} – {since_label(self.since)}"

    @property
    def available(self) -> tuple[FolderItem, ...]:
        """Pieces the member has at least one part of.

        :return: Items with files, in setlist order.
        """
        return tuple(item for item in self.items if item.files)

    @property
    def missing(self) -> tuple[FolderItem, ...]:
        """Pieces without a part for the member, listed so nobody finds out on stage.

        :return: Items without files; all pieces when the member has no instruments.
        """
        return tuple(item for item in self.items if not item.files)

    @property
    def file_count(self) -> int:
        """Files a download writes: the parts and the table of contents.

        :return: Number of files, the total of the progress.
        """
        return sum(len(item.files) for item in self.available) + (self.toc is not None)

    @property
    def size_bytes(self) -> int:
        """Adds up the stored parts, the size a download is about to have.

        :return: Bytes of all files of all available pieces.
        """
        return sum(f.size_bytes for item in self.available for f in item.files)

    @property
    def page_count(self) -> int:
        """Pages of the merged PDF.

        :return: Sum of the pages of all parts.
        """
        return sum(f.page_count for item in self.items for f in item.files)


def store_show_recordings(user: User, show: bool) -> bool:
    """Shows or hides the recording links in "Meine Mappe" for the user (#530, #922).

    The choice belongs to the user, not to a group or setlist, so it holds in every folder and on
    every device. The caller commits.

    :param user: The user.
    :param show: ``True`` shows the links.
    :return: The stored value.
    """
    user.show_recordings = show
    return show


def since_label(since: date) -> str:
    """Names a partial folder for people.

    :param since: First day of the pieces in it.
    :return: For example ``neu seit 01.11.2026``.
    """
    return f"neu seit {since:%d.%m.%Y}"


def _load_files(setlist: Setlist) -> None:
    """Loads the files of all pieces of a setlist at once instead of piece by piece (#1084).

    :param setlist: Setlist with its entries; one without a session is left as it is.
    """
    db = object_session(setlist)
    ids = {entry.score_set_id for entry in setlist.entries if entry.score_set_id is not None}
    if db is not None and ids:
        db.scalars(
            select(ScoreSet).where(ScoreSet.id.in_(ids)).options(selectinload(ScoreSet.files))
        ).all()


def plan_folder(
    setlist: Setlist,
    own_instruments: Sequence[OwnPart],
    toc: Toc | None = None,
    since: date | None = None,
) -> FolderPlan:
    """Builds the plan for a member and a setlist.

    :param setlist: Setlist with entries, score sets and pieces loaded.
    :param own_instruments: Instruments of the member's profile, or the part a Notenwart chose
        (``forscore.PartChoice``).
    :param toc: Table of contents that comes first in downloads and exports, ``None`` for none.
    :param since: Only pieces added on or after this day (local time), for a small update of a
        folder the member already has (#408); the numbers stay those of the whole setlist.
    :return: The plan; without instruments no piece has parts, so everything counts as missing.
    """
    if own_instruments:
        _load_files(setlist)
    items: list[FolderItem] = []
    number = 0
    for entry in setlist.entries:
        if entry.kind != SetlistEntryKind.PIECE or entry.score_set is None:
            continue
        number += 1
        if since is not None and to_local(entry.added_at).date() < since:
            continue
        files = (
            select_visible_files(entry.score_set.files, own_instruments, only_own=True).files
            if own_instruments
            else []
        )
        items.append(FolderItem(number, entry.score_set, tuple(files)))
    return FolderPlan(setlist, bool(own_instruments), tuple(items), toc, since)


def _read(path_of: Callable[[ScoreSet, ScoreFile], Path], item: FolderItem, f: ScoreFile) -> Path:
    """Resolves the stored file of a part and checks that it exists.

    :param path_of: Maps score set and file to its place in the storage.
    :param item: Item the file belongs to.
    :param f: The part.
    :return: Path of the stored PDF.
    :raises FolderFileMissingError: When the file is not in the storage (``path_of`` may raise
        ``FileNotFoundError`` or return a missing path).
    """
    try:
        path = path_of(item.score_set, f)
    except FileNotFoundError as error:
        raise FolderFileMissingError(f"{item.title}: {f.label}") from error
    if not path.is_file():
        raise FolderFileMissingError(f"{item.title}: {f.label}")
    return path


def folder_metadata(plan: FolderPlan) -> PdfMetadata:
    """Builds the metadata of the merged PDF: one file for the whole setlist.

    :param plan: Plan of the folder.
    :return: The name of the setlist as title, the setlist as keyword; composers stay with the
        single parts in the ZIP, one file has only one set of fields.
    """
    name = clean_value(plan.name)
    keyword = clean_value(plan.setlist.name)
    return PdfMetadata(title=name, keywords=(keyword,) if keyword else ())


def write_merged_pdf(
    plan: FolderPlan,
    path_of: Callable[[ScoreSet, ScoreFile], Path],
    out: Path,
    metadata: bool = True,
    progress: Progress = _ignore,
) -> None:
    """Merges the parts into one PDF in setlist order, one bookmark per piece.

    A repertoire folder starts with its table of contents.

    PyMuPDF holds the merged document about once, pypdf needed more than twice its size; the
    pages still pass through memory, which is why the result is cached. With ``metadata`` the
    info dictionary names the setlist (``folder_metadata``).

    :param plan: Plan of the folder.
    :param path_of: Maps score set and file to its place in the storage.
    :param out: File the PDF is written to.
    :param metadata: Whether the setlist goes into the info dictionary.
    :param progress: Told after each file, for the worker's progress page.
    :raises FolderFileMissingError: When a part is missing in the storage.
    """
    toc = []
    done = 0
    with pymupdf.open() as merged:
        if plan.toc is not None:
            toc.append([1, plan.toc.title, 1])
            with pymupdf.open(stream=render_toc(plan.toc), filetype="pdf") as source:
                merged.insert_pdf(source)
            done += 1
            progress(done)
        for item in plan.available:
            toc.append([1, f"{item.number}. {item.title}", merged.page_count + 1])
            for part in item.files:
                with pymupdf.open(_read(path_of, item, part)) as source:
                    merged.insert_pdf(source)
                done += 1
                progress(done)
        merged.set_toc(toc)
        if metadata:
            merged.set_metadata({**folder_metadata(plan).fields(), "creator": "Tutti"})
        merged.save(out)


def write_zip(
    plan: FolderPlan,
    path_of: Callable[[ScoreSet, ScoreFile], Path],
    out: Path,
    metadata: bool = True,
    progress: Progress = _ignore,
) -> None:
    """Packs the parts as single files, numbered in setlist order, each with its metadata.

    A repertoire folder starts with its table of contents as ``00_…``.

    With ``metadata`` every part is copied with its metadata (``delivery.copy_with_metadata``)
    next to ``out``, without it the stored file goes in as it is. Files are added to the archive
    in chunks, so neither the size of the archive nor of a part matters for the memory. The
    PDFs are stored as they are, they hardly compress.

    :param plan: Plan of the folder.
    :param path_of: Maps score set and file to its place in the storage.
    :param out: File the ZIP is written to.
    :param metadata: Whether each part gets its metadata.
    :param progress: Told after each file, for the worker's progress page.
    :raises FolderFileMissingError: When a part is missing in the storage.
    """
    used: set[str] = set()
    done = 0
    copy = out.with_name(f"{out.name}.pdf")
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
            if plan.toc is not None:
                name = f"00_{plan.toc.file_name}"
                used.add(name)
                archive.writestr(name, render_toc(plan.toc))
                done += 1
                progress(done)
            for item in plan.available:
                for part in item.files:
                    name = f"{item.number:02d}_{download_filename(item.score_set, part)}"
                    base, n = name.removesuffix(".pdf"), 1
                    while name in used:
                        n += 1
                        name = f"{base}-{n}.pdf"
                    used.add(name)
                    stored = _read(path_of, item, part)
                    if metadata:
                        copy_with_metadata(stored, copy, part_metadata(item.score_set, part))
                        archive.write(copy, name)
                    else:
                        archive.write(stored, name)
                    done += 1
                    progress(done)
    finally:
        copy.unlink(missing_ok=True)


def folder_filename(plan: FolderPlan, fmt: str) -> str:
    """Builds the download name from the setlist.

    :param plan: Plan of the folder.
    :param fmt: ``pdf`` or ``zip``.
    :return: Name like ``Mappe_Frühjahrskonzert.pdf``, a partial folder ends in
        ``_neu-seit-<YYYY-MM-DD>``.
    """
    safe = "".join(c if c.isalnum() or c in " -" else "-" for c in plan.setlist.name).strip(" -")
    suffix = f"_neu-seit-{plan.since.isoformat()}" if plan.since is not None else ""
    return f"Mappe_{safe or 'Setlist'}{suffix}.{fmt}"


def folder_cache_key(plan: FolderPlan, fmt: str, metadata: bool = True) -> str:
    """Derives the name of a built folder from everything that ends up in the file.

    The checksums of the parts, their download names, the numbered titles (bookmarks, ZIP
    names) and the metadata (of the setlist in a PDF, of each part in a ZIP) decide the
    content, so two members with the same parts share one file, and a replaced part gives a new
    key. The table of contents of a folder counts with its fingerprint (a new month, a renamed
    piece). A changed composer only gives a new ZIP, the merged PDF names just the setlist.

    :param plan: Plan of the folder.
    :param fmt: ``pdf`` or ``zip``.
    :param metadata: Whether the folder carries metadata.
    :return: Hex digest used as file name in the cache.
    """
    with_parts = metadata and fmt == "zip"
    content = [
        fmt,
        plan.since.isoformat() if plan.since is not None else None,
        plan.toc.fingerprint() if plan.toc is not None else None,
        metadata_fingerprint(folder_metadata(plan)) if metadata and fmt == "pdf" else None,
        [
            [
                item.number,
                item.title,
                [
                    [
                        f.sha256,
                        download_filename(item.score_set, f),
                        metadata_fingerprint(part_metadata(item.score_set, f))
                        if with_parts
                        else None,
                    ]
                    for f in item.files
                ],
            ]
            for item in plan.available
        ],
    ]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()


def purge_folder_cache(cache_dir: Path, max_age: timedelta = FOLDER_CACHE_MAX_AGE) -> int:
    """Deletes built folders that were not used for ``max_age``, and leftovers of broken builds.

    :param cache_dir: Cache directory of one group.
    :param max_age: How long an unused file stays.
    :return: Number of files deleted.
    """
    return purge_cache(cache_dir, max_age)


def cached_folder(
    plan: FolderPlan,
    fmt: str,
    cache_dir: Path,
    path_of: Callable[[ScoreSet, ScoreFile], Path],
    metadata: bool = True,
    progress: Progress = _ignore,
) -> Path:
    """Returns the built folder from the cache, building it into a file first when needed.

    Written and renamed by ``delivery.cached_file``: a parallel request (or another instance on
    the same ``DATA_DIR``) never sees half a file, a hit refreshes the time stamp, so folders in
    use stay while unused ones expire.

    :param plan: Plan of the folder, with at least one part.
    :param fmt: ``pdf`` or ``zip``.
    :param cache_dir: Cache directory of the group (``DATA_DIR/<group_id>/cache/folders``).
    :param path_of: Maps score set and file to its place in the storage.
    :param metadata: Whether the folder carries metadata (#345).
    :param progress: Told after each file of a build, for the worker's progress page.
    :return: Path of the complete file.
    :raises FolderFileMissingError: When a part is missing in the storage.
    """
    target = cache_dir / f"{folder_cache_key(plan, fmt, metadata)}.{fmt}"
    writer = write_merged_pdf if fmt == "pdf" else write_zip
    return cached_file(
        target, lambda out: writer(plan, path_of, out, metadata, progress), FOLDER_CACHE_MAX_AGE
    )
