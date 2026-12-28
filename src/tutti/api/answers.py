# SPDX-License-Identifier: AGPL-3.0-or-later
"""How API routes describe answers FastAPI cannot see in the OpenAPI schema (#1063).

A route that returns a ``Response`` says nothing about it: FastAPI writes ``application/json`` with
an empty schema or no content at all, and a generated client then has no way to the bytes. Routes
that send a file name its media types with ``file_answer``; ``api/schema.py`` adds what is the same
everywhere (the binary format, the request headers ``Range`` and ``If-None-Match``). A route that
answers a repeated request with ``200`` instead of ``201`` says so with ``repeated_answer``.
"""

from typing import Any

from pydantic import BaseModel

PDF = "application/pdf"
ZIP = "application/zip"
XML = "application/xml"
CSV = "text/csv"
PNG = "image/png"
JPEG = "image/jpeg"
WEBP = "image/webp"
SVG = "image/svg+xml"
# Whatever was uploaded: the type stands in ``Content-Type`` and in the ``content_type`` of the row
UPLOADED = "*/*"


# For ``responses=`` of a route that answers with ``json_with_etag``
UNCHANGED: dict[int | str, dict[str, Any]] = {
    304: {"description": "The client has this answer already (`If-None-Match`)"}
}


def file_answer(
    *media_types: str, ranges: bool = False, etag: bool = False
) -> dict[int | str, dict[str, Any]]:
    """Describes the answers of a route that sends a file, for ``responses=`` of the route.

    Use it together with ``response_class=Response``; otherwise FastAPI adds JSON as another type.

    :param media_types: Media types the file can have.
    :param ranges: Whether the route honours ``Range`` (files from the store or a cache).
    :param etag: Whether the route answers ``If-None-Match`` with ``304``.
    :return: The responses by status code.
    """
    content: dict[str, Any] = {media_type: {} for media_type in media_types}
    answers: dict[int | str, dict[str, Any]] = {
        200: {"description": "The file", "content": content}
    }
    if ranges:
        answers[206] = {"description": "The part named by `Range`", "content": dict(content)}
        answers[416] = {"description": "`Range` lies outside the file"}
    if etag:
        answers[304] = {"description": "The client has this version already (`If-None-Match`)"}
    return answers


def repeated_answer(
    model: type[BaseModel], description: str = "Sent again: what the first request created"
) -> dict[int | str, dict[str, Any]]:
    """Describes the ``200`` of a route that creates something once, e.g. per ``client_id``.

    :param model: The model the route answers with, the same as for ``201``.
    :param description: When the route answers ``200``, for a route without ``client_id``.
    :return: The response by status code, for ``responses=`` of the route.
    """
    return {200: {"model": model, "description": description}}
