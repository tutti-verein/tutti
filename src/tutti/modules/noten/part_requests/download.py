# SPDX-License-Identifier: AGPL-3.0-or-later
"""One PDF with the parts of several requests, for the Notenwart to print (#1467).

The parts follow each other by person and piece with a bookmark each, so one print job covers a
musician or the whole list. A part two people need is in it twice. Requests whose part the archive
has no PDF of are left out; the list shows them.
"""

import hashlib
import json
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path

import pymupdf
from fastapi import HTTPException, Request, status
from fastapi.responses import FileResponse, Response

from tutti.api.errors import ApiError
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import Group, PartRequest, ScoreFile, ScoreSet
from tutti.modules.noten.delivery import FILE_MISSING, cached_file
from tutti.modules.noten.folder.jobs import SYNC_MAX_BYTES, store_paths
from tutti.modules.noten.folder.service import FOLDER_CACHE_MAX_AGE, folder_cache_directory
from tutti.modules.noten.part_requests.service import matching_files

# A sheet of the PDF: the bookmark and the file
_Sheet = tuple[str, ScoreSet, ScoreFile]


def _sheets(requests: Sequence[PartRequest]) -> list[_Sheet]:
    """Collects what is printed, in the order of the requests.

    :param requests: The requests with their score sets and files.
    :return: Bookmark, score set and file of every part.
    """
    return [
        (f"{request.name} – {request.piece_title}, {file.label}", request.score_set, file)
        for request in requests
        if request.score_set is not None
        for file in matching_files(request)
    ]


def print_response(request: Request, group: Group, requests: Sequence[PartRequest]) -> Response:
    """Builds the PDF of the requested parts and wraps it as a download.

    :param request: Current request, its app holds the settings.
    :param group: Group of the requests.
    :param requests: The requests in the order of the pages.
    :return: The PDF, shown by the browser.
    :raises ApiError: 409 when no request has a PDF or all are too large together.
    :raises HTTPException: 404 when a file is gone from the storage.
    """
    sheets = _sheets(requests)
    if not sheets:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "nothing_to_download",
            _("Zu diesen Anfragen gibt es im Archiv keine PDF der Stimme."),
        )
    if sum(file.size_bytes for _title, _set, file in sheets) > SYNC_MAX_BYTES:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "limit_reached",
            _("Die Stimmen sind zusammen zu groß für eine PDF. Wähl weniger Anfragen aus."),
        )
    settings = request.app.state.settings
    content = ["part-requests", [[title, file.sha256] for title, _set, file in sheets]]
    key = hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()
    target = folder_cache_directory(settings.data_dir, group.id) / f"{key}.pdf"
    with ExitStack() as files:
        path_of = store_paths(file_store(settings), files)

        def write(out: Path) -> None:
            """Merges the parts.

            :param out: File to write to.
            :raises FileNotFoundError: When a part is gone from the storage.
            """
            bookmarks = []
            with pymupdf.open() as merged:
                for title, score_set, file in sheets:
                    path = path_of(score_set, file)
                    if not path.is_file():
                        raise FileNotFoundError(path)
                    bookmarks.append([1, title, merged.page_count + 1])
                    with pymupdf.open(path) as source:
                        merged.insert_pdf(source)
                merged.set_toc(bookmarks)
                merged.set_metadata({"title": _("Fehlende Noten"), "creator": "Tutti"})
                merged.save(out)

        try:
            built = cached_file(target, write, FOLDER_CACHE_MAX_AGE)
        except FileNotFoundError as error:
            raise HTTPException(status.HTTP_404_NOT_FOUND, _(FILE_MISSING)) from error
    return FileResponse(
        built,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="Fehlende-Noten.pdf"',
            "Cache-Control": "private, no-store",
            "ETag": f'"{built.stem}"',
        },
    )
