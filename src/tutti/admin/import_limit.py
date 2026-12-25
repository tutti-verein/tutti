# SPDX-License-Identifier: AGPL-3.0-or-later
"""Upload limit of the account import: a whole account does not fit into ``MAX_UPLOAD_MB`` (#1045).

The body of a request is received before its route checks who asks. If everybody could send
gigabytes to these two addresses, a stranger could fill the disk. So the larger limit only holds for
an app admin, who is looked up before the first byte of a large body is taken.
"""

import logging

from fastapi import HTTPException, Request, status
from sqlalchemy.exc import DBAPIError
from starlette.concurrency import run_in_threadpool
from starlette.types import Scope

from tutti.access import get_api_user
from tutti.auth.session import load_session_user
from tutti.db_outage import MESSAGE, RETRY_AFTER_SECONDS
from tutti.groups.account_import import MAX_TOTAL_BYTES
from tutti.i18n import _

logger = logging.getLogger(__name__)

WEB_PATH = "/admin/accounts/import"
API_PATH = "/api/v1/admin/accounts/import"


def _asked_by_admin(request: Request) -> bool:
    """Tells whether the request comes from an app admin, known by session or token.

    :param request: Request whose body was not read yet.
    :return: ``False`` for everybody else, also without a login on the web.
    :raises HTTPException: what the API answers to the token (e.g. 401 when it has expired), 503
        while the database is away. Any other error would end as 400 "cannot parse the body".
    """
    try:
        with request.app.state.session_factory() as db:
            if request.url.path == WEB_PATH:
                user = load_session_user(request, db)
            else:
                user = get_api_user(request, db)
            return user is not None and user.is_admin
    except DBAPIError as error:
        logger.warning("Upload limit of an import not checked", exc_info=True)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            _(MESSAGE),
            {"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from error


async def import_limit(scope: Scope) -> int | None:
    """Gives the limit for a body that is larger than ``MAX_UPLOAD_MB``.

    :param scope: ASGI scope of the request, with the session.
    :return: Bytes for an account import by an app admin, ``None`` for any other request. The demo
        keeps its small limit.
    """
    if scope["method"] != "POST" or scope["path"] not in (WEB_PATH, API_PATH):
        return None
    request = Request(scope)
    if request.app.state.settings.demo_mode:
        return None
    return MAX_TOTAL_BYTES if await run_in_threadpool(_asked_by_admin, request) else None
