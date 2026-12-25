# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page and the API "Alle meine Aufgaben" (#597): the own tasks of every module in one list.

``GET /g/{slug}/mine/tasks`` and ``GET /api/v1/g/{slug}/mine/tasks`` ask each module the group has
on (``ModuleSpec.personal_tasks``) for the open tasks of the member and sort them by due day. They
only list: ticking off and notes stay with the module the task belongs to, each row links to the
page there (``path``), for apps ``module`` and ``id`` name the task. A member sees the tasks of a
module only with the module's own permission (e.g. ``ausschuss.eigene``). A caller without
membership (app admin, service user) and a group where no module gives the member tasks get 404.
"""

import uuid
from datetime import date
from typing import Literal

from babel.lists import format_list
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import Field

from tutti.access import ApiMemberAccess, MemberAccess
from tutti.api.answers import UNCHANGED
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.i18n import babel_locale
from tutti.modules import task_source_modules
from tutti.personal_tasks.service import personal_tasks
from tutti.responses import json_with_etag
from tutti.templating import templates

page_router = APIRouter(prefix="/g/{slug}/mine", tags=["mine"])
api_router = APIRouter(prefix="/api/v1/g/{slug}/mine", tags=["mine"])


class PersonalTaskOut(ResponseModel):
    """One open task of the member, from any module."""

    module: str = Field(description="Key of the module: `organisation` or `ausschuss`")
    id: uuid.UUID = Field(description="Id of the task in its module")
    title: str
    due_on: date | None
    status: Literal["open", "in_progress", "signing"] = Field(
        description="`open`, `in_progress` or `signing` (closed minutes wait for the signature of "
        "the member)"
    )
    status_label: str = Field(description="Name of the status in the language of the request")
    context: str = Field(
        description="Where it comes from in the language of the request: the project or the "
        "day of the meeting; never the text of an agenda item"
    )
    path: str = Field(
        description="Page of the task below `/g/{slug}` of the web app, where it is worked on"
    )
    overdue: bool = Field(description="The due day lies before today")


class PersonalTasksOut(ResponseModel):
    """The open tasks of the member across all modules of the group."""

    tasks: list[PersonalTaskOut] = Field(description="The next due first, those without a day last")


@page_router.get("/tasks", response_class=HTMLResponse)
def all_my_tasks_page(request: Request, ctx: MemberAccess, db: DbSession) -> HTMLResponse:
    """Shows the open tasks of the member from all modules, grouped by module.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :return: The page.
    :raises HTTPException: 404 when no module gives the member tasks.
    """
    sources = task_source_modules(ctx)
    if not sources:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    tasks = personal_tasks(db, ctx)
    return templates.TemplateResponse(
        request,
        "personal_tasks/mine.html",
        {
            "ctx": ctx,
            "modules": [(module.key, shown(module.label)) for module in sources],
            "module_names": format_list(
                [shown(module.label) for module in sources], locale=babel_locale()
            ),
            "tasks": tasks,
        },
    )


@api_router.get("/tasks", response_model=PersonalTasksOut, responses=UNCHANGED)
def all_my_tasks_api(request: Request, ctx: ApiMemberAccess, db: DbSession) -> Response:
    """Lists the open tasks of the member across all modules of the group.

    :param request: Current request, with ``If-None-Match`` when the app has an answer.
    :param ctx: Group context of the Bearer token's user, who must be a member.
    :param db: Database session of the request.
    :return: The tasks.
    :raises HTTPException: 404 without membership or when no module gives the member tasks.
    """
    if not task_source_modules(ctx):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    answer = PersonalTasksOut(
        tasks=[
            PersonalTaskOut(
                module=task.module,
                id=task.id,
                title=task.title,
                due_on=task.due_on,
                status=task.status,
                status_label=task.status_label,
                context=task.context,
                path=task.path,
                overdue=task.overdue,
            )
            for task in personal_tasks(db, ctx)
        ]
    )
    return json_with_etag(request, answer)
