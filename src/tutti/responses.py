# SPDX-License-Identifier: AGPL-3.0-or-later
"""Responses with an ETag: files the app serves itself, and lists an app asks for repeatedly."""

from hashlib import sha256
from typing import Any

from fastapi import Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from tutti.filestore import FileStore


def _client_has(request: Request, etag: str) -> bool:
    """Compares ``If-None-Match`` with an ETag.

    :param request: Current request.
    :param etag: The ETag of the current version, with its quotes.
    :return: Whether the client named this version; a weak tag of a proxy counts too.
    """
    return etag in {
        tag.strip().removeprefix("W/")
        for tag in request.headers.get("if-none-match", "").split(",")
    }


def json_with_etag(request: Request, answer: Any) -> Response:
    """Sends an answer as JSON, or 304 when the client already has exactly this one.

    For personal lists an app fetches at every start and which no offline sync covers (#1064). The
    answer is worked out either way, what it saves is the transfer and the work in the app.

    :param request: Current request, its ``If-None-Match`` is compared with the ETag.
    :param answer: What the route answers, models are converted as FastAPI does it.
    :return: The answer with its checksum as ETag, or an empty 304.
    """
    response = JSONResponse(jsonable_encoder(answer))
    headers = {
        "ETag": f'"{sha256(response.body).hexdigest()}"',
        "Cache-Control": "private, no-cache",
    }
    if _client_has(request, headers["ETag"]):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return response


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
    if _client_has(request, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return store.response(request, key, media_type, headers)
