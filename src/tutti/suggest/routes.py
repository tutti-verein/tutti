# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes of the input help: options for the forms and JSON for the app.

Both need membership; which permission a field needs comes from the module that announces it.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupAccess
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.ratelimit import enforce
from tutti.suggest.service import suggest
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/suggest", tags=["suggest"])
api_router = APIRouter(prefix="/api/v1/g/{slug}/suggest", tags=["suggest"])

Text = Annotated[str, Query(max_length=200, description="Text typed so far, may be empty")]


class SuggestionOut(ResponseModel):
    """An existing value of a field."""

    value: str = Field(description="The value as stored; take over this spelling")
    count: int = Field(description="How many entries use it")


@router.get("/{field}", response_class=HTMLResponse)
def suggestion_options(
    request: Request, ctx: GroupAccess, db: DbSession, field: str, q: Text = ""
) -> HTMLResponse:
    """Returns the existing values of a field as options for a ``<datalist>``.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param field: Key of the field, ``<module>.<field>``.
    :param q: Text typed so far.
    :return: Rendered options.
    """
    enforce(request, "suggest", str(ctx.user.id))
    return templates.TemplateResponse(
        request, "_suggest_options.html", {"suggestions": suggest(db, ctx, field, q)}
    )


@api_router.get("/{field}")
def get_suggestions(
    request: Request, ctx: ApiGroupAccess, db: DbSession, field: str, q: Text = ""
) -> list[SuggestionOut]:
    """Returns the existing values of a field, for input help in the app.

    :param request: Current request.
    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param field: Key of the field, ``<module>.<field>``.
    :param q: Text typed so far.
    :return: At most 10 values, best match first.
    """
    enforce(request, "suggest", str(ctx.user.id))
    return [SuggestionOut(value=s.value, count=s.count) for s in suggest(db, ctx, field, q)]
