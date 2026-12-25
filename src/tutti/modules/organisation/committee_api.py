# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for "Besprochen im Ausschuss" of a project (#772).

Below ``/api/v1/g/{slug}/organisation``.

``GET /projects/{project_id}/committee`` lists where the minutes of the committee dealt with the
project: day of the meeting, title of the agenda item, a link to it and the decisions linked to it
or to the project. The committee is reached only through its ``ModuleSpec``: while it is off for
the group, or the caller may not read it (``ausschuss.lesen``), the list is empty and no error is
raised. Confidential items and the decisions of confidential items are never listed, whatever the
caller may read elsewhere. Reading needs the read permission of the organisation (checked by the
registry); a project of another group answers 404.
"""

import uuid
from datetime import date

from fastapi import APIRouter
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.models import DecisionResult
from tutti.modules.organisation.api import ProjectByPath
from tutti.modules.organisation.committee_links import committee_of
from tutti.project_links.kinds import ProjectDiscussion

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class ProjectDecisionOut(ResponseModel):
    """A decision of the committee linked to the project."""

    id: uuid.UUID
    number: str | None = Field(description="`2026-007`, `null` while its minutes are open")
    text: str = Field(description="The beginning of the decision")
    result: DecisionResult = Field(description="`accepted` or `rejected`")


class ProjectDiscussionOut(ResponseModel):
    """One place in the minutes where the project was dealt with."""

    meeting_id: uuid.UUID
    day: date = Field(description="Day of the meeting")
    meeting_title: str
    item_id: uuid.UUID | None = Field(
        description="Agenda item linked to the project, `null` when only a decision is"
    )
    item_title: str | None
    path: str = Field(description="Page of the item below `/g/{slug}` of the web app")
    decisions: list[ProjectDecisionOut]


def discussion_out(entry: ProjectDiscussion) -> ProjectDiscussionOut:
    """Converts one place of the minutes.

    :param entry: The place as the committee announces it.
    :return: The answer.
    """
    return ProjectDiscussionOut(
        meeting_id=entry.meeting_id,
        day=entry.day,
        meeting_title=entry.meeting_title,
        item_id=entry.item_id,
        item_title=entry.item_title,
        path=entry.path,
        decisions=[
            ProjectDecisionOut(id=d.id, number=d.number, text=d.text, result=d.result)
            for d in entry.decisions
        ],
    )


@router.get("/projects/{project_id}/committee")
def project_committee_api(
    ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath
) -> list[ProjectDiscussionOut]:
    """Lists where the committee dealt with a project ("Besprochen im Ausschuss").

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path; 404 for one of another group.
    :return: The places, the newest meeting first; empty while the committee is off or the caller
        may not read it.
    """
    return [discussion_out(entry) for entry in committee_of(db, ctx, project)]
