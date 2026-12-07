# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prepares parts for delivery: the data of the score set as PDF metadata, cached per instance.

forScore and other PDF readers take title, composer, genre and tags from the info dictionary
of a PDF (https://forscore.co/developers-pdf-metadata/, #345), so a member who downloads a part
finds it sorted without typing anything. The stored file is never changed: the metadata goes into
a copy at delivery. ``Author`` names composer and arranger, ``Subject`` the genre,
``Keywords`` the part and the tags of the piece, plus ``duration:<seconds>``, which forScore
reads as the length. forScore splits the fields at commas, so a comma inside a value becomes a
space; between the names of composer or arranger it becomes " / " instead (``name_list``, as in
the forScore export), so several people stay readable in one entry (#402). ``Title`` stays the
title of the piece alone, so setlists in forScore find the piece by the name they know.

Copies live in a cache of the instance below ``DATA_DIR/<group_id>/cache/parts/``, named after
the checksum of the part and its metadata: a changed composer gives a new name, unused copies
expire after ``PART_CACHE_MAX_AGE``. The helpers ``purge_cache`` and ``cached_file`` are shared
with Meine Mappe (``folder/service.py``), ``part_response`` sends a part for the web and the API.
The cache is not counted against the storage quota.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal

import pymupdf
from fastapi import HTTPException, Request, status
from fastapi.responses import FileResponse, Response

from tutti.filestore import file_store
from tutti.forscore import name_list
from tutti.i18n import N_, _
from tutti.models import ScoreFile, ScoreSet
from tutti.modules.noten.scores.service import download_filename
from tutti.storage import score_file_key

logger = logging.getLogger(__name__)

# Bumped when the metadata written changes, so cached copies of the old form are not reused
METADATA_VERSION = 2
# A copy nobody downloaded for this long is deleted at the next build in its group
PART_CACHE_MAX_AGE = timedelta(days=3)
# A hit refreshes the time stamp at most this often; a stable time stamp keeps the ETag of a
# FileResponse stable, so a download can resume with If-Range
TOUCH_INTERVAL = timedelta(days=1)
# Longest value of one field; the catalog has no limit, a PDF reader shows only a line
MAX_VALUE_LENGTH = 300
# Commas separate entries in forScore, control characters have no place in the info dictionary
SEPARATORS = re.compile(r"[,\x00-\x1f\x7f]+")
FILE_MISSING = N_("Die Datei fehlt im Speicher.")


@dataclass(frozen=True)
class PdfMetadata:
    """What a delivered PDF names in its info dictionary.

    :param title: ``Title``, the piece or the setlist.
    :param authors: ``Author``, joined with commas (forScore: composers).
    :param subject: ``Subject`` (forScore: genre).
    :param keywords: ``Keywords``, joined with commas (forScore: tags and special keys).
    """

    title: str
    authors: tuple[str, ...] = ()
    subject: str = ""
    keywords: tuple[str, ...] = ()

    def fields(self) -> dict[str, str]:
        """Returns the fields in the form of ``pymupdf.Document.set_metadata``.

        :return: ``title``, ``author``, ``subject`` and ``keywords``.
        """
        return {
            "title": self.title,
            "author": ", ".join(self.authors),
            "subject": self.subject,
            "keywords": ", ".join(self.keywords),
        }


def clean_value(value: str | None) -> str:
    """Makes one value safe for a field that forScore splits at commas.

    :param value: Text from the catalog, or ``None``.
    :return: The text without commas and control characters, spaces collapsed, at most
        ``MAX_VALUE_LENGTH`` characters; empty for ``None``.
    """
    if not value:
        return ""
    return " ".join(SEPARATORS.sub(" ", value).split())[:MAX_VALUE_LENGTH].strip()


def unique(values: list[str | None]) -> tuple[str, ...]:
    """Cleans values and drops empty ones and repeats, keeping the order.

    :param values: Raw values.
    :return: Clean values, each once (compared without case).
    """
    seen: set[str] = set()
    result = []
    for value in values:
        cleaned = clean_value(value)
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            result.append(cleaned)
    return tuple(result)


def part_metadata(score_set: ScoreSet, score_file: ScoreFile) -> PdfMetadata:
    """Builds the metadata of one part from its score set.

    :param score_set: Score set with its piece loaded.
    :param score_file: The part; its instrument, tuning and part become the first keyword.
    :return: The metadata.
    """
    piece = score_set.piece
    keywords = list(unique([score_file.label, *piece.tags]))
    if piece.duration_seconds and piece.duration_seconds > 0:
        keywords.append(f"duration:{piece.duration_seconds}")
    return PdfMetadata(
        title=clean_value(piece.title),
        authors=unique([name_list(piece.composer), name_list(piece.arranger)]),
        subject=clean_value(piece.genre),
        keywords=tuple(keywords),
    )


def write_metadata(path: Path, metadata: PdfMetadata) -> None:
    """Writes the metadata into a PDF in place; meant for a copy, never the stored file.

    The update is appended (incremental save), so even a large part is not rewritten. A PDF
    that needs a password or cannot be updated keeps its content: the part is still delivered,
    only without metadata.

    :param path: The copy to change.
    :param metadata: What to write.
    :raises Exception: When PyMuPDF cannot read or save the file (``FileDataError``, its
        ``FzErrorBase`` and others); a leftover rewritten file is removed then.
    """
    rewritten = path.with_name(f"{path.name}.full")
    try:
        with pymupdf.open(path) as document:
            if document.needs_pass:
                logger.warning("Part %s is encrypted, delivered without metadata", path.name)
                return
            current = {
                key: value
                for key, value in document.metadata.items()
                if key not in ("format", "encryption")
            }
            document.set_metadata({**current, **metadata.fields(), "creator": "Tutti"})
            if document.can_save_incrementally():
                document.saveIncr()
                return
            # A repaired file cannot take an appended update, it is written anew once
            document.save(rewritten, garbage=1, deflate=True)
        rewritten.replace(path)
    finally:
        rewritten.unlink(missing_ok=True)


def copy_with_metadata(source: Path, target: Path, metadata: PdfMetadata) -> None:
    """Copies a PDF and writes metadata into the copy, falling back to the plain copy.

    :param source: Stored PDF (or its local copy), read only.
    :param target: File to write.
    :param metadata: What to write.
    """
    shutil.copyfile(source, target)
    try:
        write_metadata(target, metadata)
    except Exception as error:  # noqa: BLE001
        # PyMuPDF raises several unrelated types (FileDataError, FzErrorBase, ValueError);
        # whatever it is, the part is delivered as stored, the copy may be half written
        logger.warning("Metadata of part %s not written: %s", source.name, error)
        shutil.copyfile(source, target)


def part_cache_directory(data_dir: Path, group_id: uuid.UUID) -> Path:
    """Builds the directory of the delivered copies of a group.

    :param data_dir: Root directory for uploaded files.
    :param group_id: The group.
    :return: Path ``data_dir/<group_id>/cache/parts``.
    """
    return data_dir / str(group_id) / "cache" / "parts"


def metadata_fingerprint(metadata: PdfMetadata) -> list:
    """Returns what of the metadata decides the content of a file, for cache keys.

    :param metadata: The metadata.
    :return: JSON-ready list with the version of the format and the fields.
    """
    return [METADATA_VERSION, metadata.fields()]


def part_cache_key(score_file: ScoreFile, metadata: PdfMetadata) -> str:
    """Derives the name of a delivered copy from the stored file and its metadata.

    :param score_file: The part; its checksum stands for the content.
    :param metadata: Metadata written into the copy.
    :return: Hex digest used as file name in the cache.
    """
    content = [score_file.sha256, metadata_fingerprint(metadata)]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()


def purge_cache(cache_dir: Path, max_age: timedelta) -> int:
    """Deletes cached files that were not used for ``max_age``, and leftovers of broken builds.

    Leftovers are half-written files and the hidden work directories of a forScore export
    (``.<name>.…/``) whose process died before it cleaned up.

    :param cache_dir: Cache directory of one group.
    :param max_age: How long an unused file stays.
    :return: Number of files and directories deleted.
    """
    if not cache_dir.is_dir():
        return 0
    cutoff = time.time() - max_age.total_seconds()
    deleted = 0
    for path in cache_dir.iterdir():
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                deleted += 1
            elif path.is_dir() and path.name.startswith(".") and path.stat().st_mtime < cutoff:
                shutil.rmtree(path)
                deleted += 1
        except FileNotFoundError:
            # Another request or instance cleaned up at the same time
            continue
    return deleted


def cached_file(target: Path, write: Callable[[Path], None], max_age: timedelta) -> Path:
    """Returns a cached file, building it first when it is not there.

    The file is written next to its final name and renamed when complete, so a parallel request
    (or another instance on the same ``DATA_DIR``) never sees half a file; two builds at once
    both succeed and leave one file. A hit refreshes the time stamp once per ``TOUCH_INTERVAL``,
    so files in use stay while unused ones expire; a build first removes what expired in the
    same directory.

    :param target: Final path in the cache.
    :param write: Writes the content into the path it is given.
    :param max_age: How long unused files of the directory stay.
    :return: ``target``, complete.
    :raises Exception: Whatever ``write`` raises; nothing is left behind then.
    """
    try:
        if time.time() - target.stat().st_mtime > TOUCH_INTERVAL.total_seconds():
            os.utime(target)
        return target
    except FileNotFoundError:
        # Not built yet, or the expiry of a parallel build removed it just now
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    purge_cache(target.parent, max_age)
    partial = target.parent / f".{uuid.uuid4().hex}.part"
    try:
        write(partial)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def cached_part(
    data_dir: Path,
    score_set: ScoreSet,
    score_file: ScoreFile,
    source: Callable[[], AbstractContextManager[Path]],
) -> Path:
    """Returns the delivered copy of a part, with metadata, from the cache of the instance.

    :param data_dir: Root directory for uploaded files; the cache stays on the local disk with
        every storage backend.
    :param score_set: Score set of the part, with its piece.
    :param score_file: The part.
    :param source: Opens the stored file as a local path (``FileStore.local_path``); only
        called on a miss.
    :return: Path of the complete copy.
    :raises FileNotFoundError: When ``source`` does not find the stored file.
    """
    metadata = part_metadata(score_set, score_file)
    target = part_cache_directory(data_dir, score_set.group_id) / (
        f"{part_cache_key(score_file, metadata)}.pdf"
    )

    def write(path: Path) -> None:
        """Writes the copy of the stored file with its metadata.

        :param path: Where to write.
        """
        with source() as stored:
            copy_with_metadata(stored, path, metadata)

    return cached_file(target, write, PART_CACHE_MAX_AGE)


def part_response(
    request: Request,
    score_set: ScoreSet,
    score_file: ScoreFile,
    disposition: Literal["attachment", "inline"] = "attachment",
    *,
    metadata: bool = True,
) -> Response:
    """Sends a part, by default with the data of its score set as PDF metadata (#345).

    The copy comes from the cache of the instance (``delivery.cached_part``), the stored file
    stays as it was. Starlette answers ``Range`` from the copy, so PDF viewers can load pages
    on demand; the ETag is the cache key, so it only changes with the content. Without
    ``metadata`` the stored file is sent as it is (the API by default: its ``sha256`` and
    ``size_bytes`` describe exactly these bytes).

    :param request: Current request, its app holds the settings.
    :param score_set: Score set of the part, with its piece.
    :param score_file: The part.
    :param disposition: ``attachment`` to download, ``inline`` to view.
    :param metadata: ``False`` sends the stored bytes unchanged.
    :return: The PDF.
    :raises HTTPException: 404 when the file is missing in the storage.
    """
    settings = request.app.state.settings
    store = file_store(settings)
    key = score_file_key(score_set.group_id, score_set.id, score_file.stored_name)
    filename = download_filename(score_set, score_file)
    headers = {"Cache-Control": "private, no-cache"}
    try:
        if not metadata:
            return store.response(
                request, key, "application/pdf", headers, filename=filename, disposition=disposition
            )
        path = cached_part(settings.data_dir, score_set, score_file, lambda: store.local_path(key))
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(FILE_MISSING)) from error
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=filename,
        content_disposition_type=disposition,
        headers={**headers, "ETag": f'"{path.stem}"'},
    )
