# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cache busting for ``/static`` and cache headers for HTML pages (#679).

After a deploy browsers must not keep an old stylesheet or script. Every URL of a static file
carries a short hash of the file content (``?v=<hash>``), computed on first use and again when the
file changes. A request whose ``v`` matches the content may be cached for a year (``immutable``),
every other request to ``/static`` is revalidated with ``ETag``/``Last-Modified`` (``no-cache``).
HTML pages are never served from a cache without revalidation, so a browser, Traefik or a CDN
in front always learns the new asset URLs.

Files referenced from inside a static file (the ``url(...)`` of ``fonts.css`` or Bootstrap Icons)
are not rewritten: they have no ``v`` and are therefore revalidated on every use, which costs a
304 and can never show a stale file. Bootstrap Icons also carries its own hash in the URL.
"""

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi.staticfiles import StaticFiles
from jinja2 import pass_context
from starlette.datastructures import URL, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: Query parameter that carries the content hash.
VERSION_PARAM = "v"
#: Length of the shortened SHA-256 hex digest in the URL.
HASH_LENGTH = 12
#: Header value for a static file requested with its current hash.
IMMUTABLE = "public, max-age=31536000, immutable"
#: Header value for everything that must be revalidated before use.
REVALIDATE = "no-cache"

#: CSP for SVG files under ``/static``. The favicons carry an inline ``<style>`` for the dark mode
#: (Safari applies the page-wide CSP to them and would block it), so ``style-src 'unsafe-inline'``
#: is allowed; ``sandbox`` and ``default-src 'none'`` keep scripts and external loads out when
#: somebody opens the file directly. Same policy as the group logos (``LOGO_HEADERS``).
SVG_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'"

#: Directory mounted at ``/static``.
STATIC_DIR = Path(__file__).parent / "static"

# Path -> ((mtime_ns, size), hash). The stat check keeps the hash right when a file changes.
_hash_cache: dict[Path, tuple[tuple[int, int], str]] = {}


def file_hash(path: Path) -> str | None:
    """Returns the short content hash of a file, computed once per version of the file.

    :param path: Absolute path of the file.
    :return: First :data:`HASH_LENGTH` hex digits of the SHA-256 of the content, ``None`` if the
        file does not exist.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    signature = (stat.st_mtime_ns, stat.st_size)
    cached = _hash_cache.get(path)
    if cached is not None and cached[0] == signature:
        return cached[1]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:HASH_LENGTH]
    _hash_cache[path] = (signature, digest)
    return digest


def asset_hash(static_dir: Path, path: str) -> str | None:
    """Returns the content hash of a file below the static directory.

    :param static_dir: Directory mounted at ``/static``.
    :param path: Path of the file relative to it, as in ``url_for('static', path=...)``.
    :return: Hash, or ``None`` for a missing file or a path that leaves the directory.
    """
    root = static_dir.resolve()
    full = (root / path).resolve()
    if not full.is_relative_to(root) or not full.is_file():
        return None
    return file_hash(full)


def versioned_static_url(url: URL | str, static_dir: Path, path: str) -> str:
    """Appends the content hash to the URL of a static file.

    :param url: URL or path the router built for the file.
    :param static_dir: Directory mounted at ``/static``.
    :param path: Path of the file relative to it.
    :return: The URL with ``?v=<hash>``, unchanged for a file that does not exist.
    """
    text = str(url)
    version = asset_hash(static_dir, path)
    if version is None:
        return text
    return str(URL(text).include_query_params(**{VERSION_PARAM: version}))


def install_versioned_url_for(env: Any, static_dir: Path) -> None:
    """Replaces ``url_for`` in a Jinja environment so ``url_for('static', path=...)`` is versioned.

    Every template, also those of the modules, gets the hash without changing a single call.
    Other route names behave as before.

    :param env: The Jinja environment of the app.
    :param static_dir: Directory mounted at ``/static``.
    """

    @pass_context
    def url_for(context: Mapping[str, Any], name: str, /, **path_params: Any) -> str:
        """Builds the URL of a route like Starlette does; static files get a content hash.

        :param context: Template context, holds the request.
        :param name: Route name.
        :param path_params: Path parameters of the route.
        :return: Absolute URL.
        """
        url = context["request"].url_for(name, **path_params)
        if name == "static" and "path" in path_params:
            return versioned_static_url(url, static_dir, str(path_params["path"]))
        return str(url)

    env.globals["url_for"] = url_for


class VersionedStaticFiles(StaticFiles):
    """``StaticFiles`` that sets ``Cache-Control`` by whether the URL carries the current hash.

    SVG files additionally get :data:`SVG_CSP` (#829).
    """

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        """Builds the response and sets ``Cache-Control`` (and the CSP of SVGs), also on a 304.

        :param full_path: File to serve.
        :param stat_result: Result of ``os.stat`` for the file.
        :param scope: ASGI scope, its query string holds ``v``.
        :param status_code: Status of the full response.
        :return: File response or 304 with the cache header set, SVGs with their own CSP.
        """
        response = super().file_response(full_path, stat_result, scope, status_code)
        # latin-1 never fails on raw bytes, same as Starlette's query parsing
        query = scope.get("query_string", b"").decode("latin-1")
        requested = parse_qs(query).get(VERSION_PARAM, [""])[0]
        current = file_hash(Path(full_path))
        immutable = bool(requested) and requested == current
        response.headers["Cache-Control"] = IMMUTABLE if immutable else REVALIDATE
        if str(full_path).lower().endswith(".svg"):
            # the security middleware only fills in a CSP when the response has none
            response.headers["Content-Security-Policy"] = SVG_CSP
        return response


class HtmlCacheMiddleware:
    """Adds ``Cache-Control: no-cache`` to HTML responses that set no cache header themselves."""

    def __init__(self, app: ASGIApp) -> None:
        """Wraps the given ASGI app.

        :param app: Next ASGI app in the chain.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Passes the request on and completes the headers of HTML responses.

        :param scope: ASGI connection scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_cache_header(message: Message) -> None:
            """Sets ``no-cache`` on HTML, keeping a stricter header a route already set.

            :param message: ASGI message on its way to the client.
            """
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if headers.get("content-type", "").startswith("text/html"):
                    headers.setdefault("Cache-Control", REVALIDATE)
            await send(message)

        await self.app(scope, receive, send_with_cache_header)
