# SPDX-License-Identifier: AGPL-3.0-or-later
"""No route works on the event loop (#1082).

An ``async`` route runs on the event loop. Whatever it does itself with the synchronous database
session, or with a PDF, stops every other request of the instance, the health check included.
"""

import inspect

from fastapi import FastAPI
from fastapi.routing import APIRoute

from tests.helpers import iter_routes

# Routes that talk to the login provider with ``await`` and hand the database to the thread pool
ON_PURPOSE = {"tutti.auth.routes.callback"}


def test_no_async_route_uses_the_database(app: FastAPI) -> None:
    """Forms with fields only known at runtime come through ``tutti.forms.SubmittedForm``."""
    found = {
        f"{route.endpoint.__module__}.{route.endpoint.__name__}"
        for route in iter_routes(app.router)
        if isinstance(route, APIRoute)
        and inspect.iscoroutinefunction(route.endpoint)
        and "db" in inspect.signature(route.endpoint).parameters
    }

    assert found == ON_PURPOSE
