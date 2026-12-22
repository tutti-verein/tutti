# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mounting one set of routes below several paths ("Meine Daten" of a guardian, #716).

The routes of "Meine Daten" work on one record: the own one at ``/register/me`` and, for a minor
child of a guardian, the same routes at ``/register/me/people/{person_id}``. FastAPI keeps a router
that is included into another as one nested entry whose routes do not carry the prefix, so the
schema export (``api/schema.py``) would miss them. ``mount`` copies the routes with their full path
instead, so every route is an ordinary route of the target router.
"""

from collections.abc import Sequence

from fastapi import APIRouter
from fastapi.params import Depends
from fastapi.routing import APIRoute


def mount(
    target: APIRouter, source: APIRouter, prefix: str, dependencies: Sequence[Depends] = ()
) -> None:
    """Adds every route of ``source`` to ``target`` below a path prefix.

    :param target: Router that receives the routes.
    :param source: Router whose routes are copied, with their handler and settings.
    :param prefix: Path put in front of each route path.
    :param dependencies: Dependencies added to every copied route (for example one that declares a
        path parameter of the prefix for the schema).
    """
    for route in source.routes:
        if not isinstance(route, APIRoute):
            continue
        target.add_api_route(
            prefix + route.path,
            route.endpoint,
            response_model=route.response_model,
            status_code=route.status_code,
            tags=route.tags,
            dependencies=[*route.dependencies, *dependencies],
            summary=route.summary,
            description=route.description,
            response_description=route.response_description,
            responses=route.responses,
            deprecated=route.deprecated,
            methods=route.methods,
            name=route.name,
            response_class=route.response_class,
            include_in_schema=route.include_in_schema,
        )
