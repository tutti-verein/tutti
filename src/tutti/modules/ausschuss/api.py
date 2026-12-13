# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the committee module below ``/api/v1/g/{slug}/committee``.

The module info (#590); the setup routes (rubrics, templates, line-up, #593) live in
``setup_api``; meetings and their agenda (#594) in ``meetings_api``; tasks and decisions (#597)
in ``tasks_api`` and ``decisions_api``; topics (#598) in ``topics_api``. Reading needs the read
permission of the module (checked by the registry), a group with the module off answers 404.
"""

import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess
from tutti.modules.ausschuss.common import (
    CommitteeError,
    DecisionNumbered,
    ItemConflict,
    MeetingLocked,
)
from tutti.modules.ausschuss.responsibles import Responsible

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


def unprocessable(error: CommitteeError) -> HTTPException:
    """Turns a rejected value into the answer of the API.

    :param error: Error of a service, with a German message.
    :return: 422 with the message.
    """
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error))


def refused(error: CommitteeError) -> HTTPException:
    """Turns a refused change into the answer.

    :param error: Error of a service.
    :return: The exception to raise: 409 for ``MeetingLocked`` (closed minutes), ``ItemConflict``
        (a newer version) and ``DecisionNumbered`` (a numbered decision to delete), else 422.
    """
    if isinstance(error, MeetingLocked | ItemConflict | DecisionNumbered):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    return unprocessable(error)


def not_found() -> HTTPException:
    """Builds the answer for an object of another group or one the caller may not see.

    :return: 404.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


class CommitteeInfoOut(BaseModel):
    """What a client learns about the committee module of a group."""

    module: str = Field(description="Key of the module, always `ausschuss`")
    enabled: bool = Field(description="Always `true`: a group without the module answers 404")


@router.get("", response_model=CommitteeInfoOut)
def committee_info(ctx: ApiGroupAccess) -> CommitteeInfoOut:
    """Tells that the group uses the committee module.

    :param ctx: Group context from the token; the registry has checked switch and permission.
    :return: The module key.
    """
    return CommitteeInfoOut(module="ausschuss", enabled=True)


class CommitteeResponsibleOut(BaseModel):
    """A member responsible for a rubric or a topic (#842)."""

    membership_id: uuid.UUID = Field(description="Member of the group")
    name: str = Field(description="Display name of the member")


def responsibles_out(entries: list[Responsible]) -> list[CommitteeResponsibleOut]:
    """Converts responsibles for an answer.

    :param entries: From ``responsibles.py``.
    :return: The answers in the same order.
    """
    return [
        CommitteeResponsibleOut(membership_id=each.membership_id, name=each.name)
        for each in entries
    ]
