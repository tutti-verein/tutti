# SPDX-License-Identifier: AGPL-3.0-or-later
"""Responses for files the app serves itself, with an ETag so the browser can revalidate."""

from fastapi import Request, status
from fastapi.responses import Response

from tutti.filestore import FileStore


def file_with_etag(
    request: Request,
    store: FileStore,
    key: str,
    media_type: str,
    etag_value: str,
    headers: dict[str, str],
) -> Response:
    """Sends a stored file, or 304 when the browser already has the version named by the ETag.

    Starlette's ``FileResponse`` does not answer ``If-None-Match`` itself.

    :param request: Current request, its ``If-None-Match`` is compared with the ETag.
    :param store: The file store.
    :param key: Key of the file.
    :param media_type: Media type of the file.
    :param etag_value: Value that identifies this content, for example a checksum or a random
        file name that changes with every upload. It is put in quotes.
    :param headers: Cache headers of the caller, the ETag is added.
    :return: The file, or an empty 304.
    :raises FileNotFoundError: When the file is missing.
    """
    etag = f'"{etag_value}"'
    headers = {**headers, "ETag": etag}
    sent_tags = {
        tag.strip().removeprefix("W/")
        for tag in request.headers.get("if-none-match", "").split(",")
    }
    if etag in sent_tags:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return store.response(request, key, media_type, headers)
