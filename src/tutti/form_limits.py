# SPDX-License-Identifier: AGPL-3.0-or-later
"""Forms with more fields than Starlette accepts by default (#1083).

Starlette refuses a form with more than 1000 fields. Pages that send some fields per line or per
page of a PDF get there with real data: a repertoire folder of 500 pieces, the review of a long
score. Their routers use ``ManyFieldsRoute``; every other form keeps the low limit.
"""

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

# Two fields for each of ten thousand lines; far above any setlist, still quick to read
MAX_FORM_FIELDS = 20_000
FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")


class ManyFieldsRoute(APIRoute):
    """Route whose form may have up to ``MAX_FORM_FIELDS`` fields."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Reads the form with the higher limit before FastAPI does.

        The request keeps a form it has read, so FastAPI, the CSRF check and the route all get
        this one.

        :return: The handler of the route.
        """
        handle = super().get_route_handler()

        async def with_many_fields(request: Request) -> Response:
            """Handles the request.

            :param request: Current request.
            :return: Answer of the route.
            """
            if request.headers.get("content-type", "").startswith(FORM_TYPES):
                await request.form(max_fields=MAX_FORM_FIELDS)
            return await handle(request)

        return with_many_fields
