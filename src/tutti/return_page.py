# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds the page a small form in the frame of every page leads back to (#1318).

Color mode, language, accent and the hint for new members are saved by a form that returns to the
page it stood on. The address of the request is that page only when it was opened with GET. A
refused form is answered with a page as well, under an address that often takes nothing but the
submission: a link back to it would end on an error page. There the page before counts, which the
browser names in the header ``Referer``, else the closest page above the address.
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit
from weakref import WeakKeyDictionary

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.routing import iter_route_contexts

from tutti.auth.csrf import API_PREFIX, SAFE_METHODS, origin_of
from tutti.auth.session import safe_next_path


@dataclass(frozen=True)
class _Address:
    """An address pattern of the app.

    :param pattern: Matches the paths of the address.
    :param parts: Parts between the slashes, variable ones as ``{name}``.
    :param is_page: Whether it answers with HTML; ``False`` for downloads and redirects.
    """

    pattern: re.Pattern[str]
    parts: tuple[str, ...]
    is_page: bool = False


@dataclass(frozen=True)
class _Addresses:
    """The addresses of the app outside the API, in the order the router tries them.

    :param opened: Addresses that can be opened (GET).
    :param sent: Addresses that take a form (POST).
    """

    opened: list[_Address]
    sent: list[_Address]


# Collected once per app: the routes are fixed after the start
_addresses: "WeakKeyDictionary[FastAPI, _Addresses]" = WeakKeyDictionary()


def _addresses_of(app: FastAPI) -> _Addresses:
    """Collects the addresses of the app on the first call.

    :param app: The app.
    :return: Its addresses.
    """
    known = _addresses.get(app)
    if known is None:
        known = _Addresses([], [])
        for route in iter_route_contexts(app.routes):
            methods = getattr(route, "methods", None)
            # Without methods it is a folder of files or an app of its own
            if not methods or route.path.startswith(API_PREFIX + "/"):
                continue
            returns = getattr(route.endpoint, "__annotations__", {}).get("return")
            kind = getattr(route, "response_class", None)
            is_page = kind is HTMLResponse or "HTMLResponse" in str(returns)
            address = _Address(route.path_regex, tuple(route.path.split("/")), is_page)
            if "GET" in methods:
                known.opened.append(address)
            if "POST" in methods:
                known.sent.append(address)
        _addresses[app] = known
    return known


def _first(addresses: list[_Address], path: str) -> _Address | None:
    """Finds the address the router would take.

    :param addresses: Addresses in the order of the router.
    :param path: Decoded path.
    :return: The first match, ``None`` without one.
    """
    return next((each for each in addresses if each.pattern.match(path)), None)


def _reads_a_word_as_id(opened: _Address, sent: _Address) -> bool:
    """Tells whether a page only matches because a fixed word stands where it expects an id.

    ``topics/take`` takes a form and matches the page ``topics/{topic_id}`` as well, which would
    not find a topic "take".

    :param opened: Address of the page.
    :param sent: Address of the form, may be longer.
    :return: ``True`` when the page is not the one that was meant.
    """
    pairs = zip(opened.parts, sent.parts, strict=False)
    return any(page.startswith("{") and not form.startswith("{") for page, form in pairs)


def _closest_page(app: FastAPI, path: str) -> str:
    """Finds the page at a path or, step by step, above it.

    :param app: The app.
    :param path: Path as in a URL, percent-encoded.
    :return: Path that can be opened: the given one if possible, ``/`` at the latest.
    """
    known = _addresses_of(app)
    sent = _first(known.sent, unquote(path))
    if sent is None and _first(known.opened, unquote(path)) is not None:
        return path
    while path not in ("", "/"):
        page = _first(known.opened, unquote(path))
        if page and page.is_page and not (sent and _reads_a_word_as_id(page, sent)):
            return path
        path = path.rpartition("/")[0]
    return "/"


def _page_before(request: Request) -> tuple[str, str] | None:
    """Reads the page before from the header ``Referer``.

    :param request: Current request.
    :return: Path and query, ``None`` when the header is missing, broken or names another site.
    """
    referer = request.headers.get("referer", "")
    try:
        parts = urlsplit(referer)
        if origin_of(referer) != origin_of(request.app.state.settings.base_url):
            return None
    except ValueError:
        return None
    return parts.path or "/", parts.query


def return_page(request: Request) -> str:
    """Tells where the forms of the current page lead back to.

    The routes that take the forms check the path once more with ``safe_next_path``.

    :param request: Current request.
    :return: Local path that can be opened, with its query.
    """
    # Several forms of one page ask for it
    if not hasattr(request.state, "return_page"):
        request.state.return_page = _find(request)
    return request.state.return_page


def _find(request: Request) -> str:
    """Finds the page for ``return_page``.

    :param request: Current request.
    :return: Local path with its query.
    """
    path, query = request.url.path, request.url.query
    if request.method not in SAFE_METHODS:
        # The query of a submission belongs to the submission
        path, query = _page_before(request) or (path, "")
        closest = _closest_page(request.app, path)
        path, query = closest, query if closest == path else ""
    return safe_next_path(path + (f"?{query}" if query else ""))
