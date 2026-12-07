# SPDX-License-Identifier: AGPL-3.0-or-later
"""CSRF protection for every request that changes data.

Forms send the token as a hidden field, htmx and fetch send it as a header. The Origin
check additionally rejects requests coming from other sites.
"""

import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, status

from tutti.i18n import _

SESSION_CSRF_KEY = "csrf_token"
CSRF_HEADER = "x-csrf-token"
CSRF_FIELD = "csrf_token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
API_PREFIX = "/api/v1"


def csrf_token(request: Request) -> str:
    """Returns the CSRF token of the session, creating one when missing.

    :param request: Current request with session.
    :return: Token to embed in forms and requests.
    """
    token = request.session.get(SESSION_CSRF_KEY)
    if token is None:
        token = secrets.token_urlsafe(32)
        request.session[SESSION_CSRF_KEY] = token
    return token


def origin_of(url: str) -> str:
    """Reduces a URL to its origin.

    :param url: Absolute URL.
    :return: ``scheme://host[:port]`` without path.
    """
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


async def verify_csrf(request: Request) -> None:
    """Rejects changing requests without a valid token or from a foreign origin.

    :param request: Current request.
    :raises HTTPException: 403 when the origin is foreign or the token is missing or wrong.
    """
    if request.method in SAFE_METHODS:
        return
    # The API takes only Bearer tokens, which a foreign site cannot make the browser send
    if request.url.path.startswith(API_PREFIX + "/"):
        return

    origin = request.headers.get("origin")
    if origin is not None and origin != origin_of(request.app.state.settings.base_url):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _("Anfrage von fremder Herkunft abgelehnt."))

    # The header comes first so that large uploads are not parsed before their own size check
    submitted_token = request.headers.get(CSRF_HEADER)
    if submitted_token is None:
        form = await request.form()
        submitted_token = form.get(CSRF_FIELD)

    expected_token = request.session.get(SESSION_CSRF_KEY)
    if (
        expected_token is None
        or not isinstance(submitted_token, str)
        or not secrets.compare_digest(submitted_token, expected_token)
    ):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Sitzung abgelaufen. Bitte die Seite neu laden.")
        )
