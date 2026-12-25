# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the committee module below ``/api/v1/g/{slug}/committee``.

The module info (#590); the setup routes (rubrics, templates, line-up, #593) live in
``setup_api``; meetings and their agenda (#594) in ``meetings_api``; tasks and decisions (#597)
in ``tasks_api`` and ``decisions_api``; topics (#598) in ``topics_api``. Reading needs the read
permission of the module (checked by the registry), a group with the module off answers 404.
"""

import uuid
from collections.abc import Mapping

from fastapi import APIRouter, HTTPException, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import ResponseModel
from tutti.modules.ausschuss.common import (
    CommitteeError,
    DecisionNumbered,
    ItemConflict,
    MeetingLocked,
)
from tutti.modules.ausschuss.responsibles import Responsible

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


def unprocessable(error: CommitteeError, names: Mapping[str, str] | None = None) -> HTTPException:
    """Turns a rejected value into the answer of the API.

    :param error: Error of a service, with a German message.
    :param names: What the request calls a field, by its name in the service and the forms; only
        those that differ (#1285).
    :return: 422 with the message.
    """
    if names and error.field is not None:
        error.field = names.get(error.field, error.field)
    return refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)


def refused(error: CommitteeError, names: Mapping[str, str] | None = None) -> HTTPException:
    """Turns a refused change into the answer.

    :param error: Error of a service.
    :param names: What the request calls a field, see ``unprocessable``.
    :return: The exception to raise: 409 for ``MeetingLocked`` (closed minutes), ``ItemConflict``
        (a newer version) and ``DecisionNumbered`` (a numbered decision to delete), else 422.
    """
    if isinstance(error, MeetingLocked | ItemConflict | DecisionNumbered):
        return refusal(status.HTTP_409_CONFLICT, error)
    return unprocessable(error, names)


def not_found() -> HTTPException:
    """Builds the answer for an object of another group or one the caller may not see.

    :return: 404.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


class CommitteeInfoOut(ResponseModel):
    """What a client learns about the committee module of a group."""

    module: str = Field(description="Key of the module, always `ausschuss`")


@router.get("", response_model=CommitteeInfoOut)
def committee_info(ctx: ApiGroupAccess) -> CommitteeInfoOut:
    """Tells that the group uses the committee module.

    :param ctx: Group context from the token; the registry has checked switch and permission.
    :return: The module key.
    """
    return CommitteeInfoOut(module="ausschuss")


class CommitteeResponsibleOut(ResponseModel):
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
