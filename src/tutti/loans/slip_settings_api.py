# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the lines to sign on the slip (#420): ``/api/v1/g/{slug}/slip-settings``.

Every member reads the two switches (``loans.slip_settings``), so an app can tell before printing
whether the slip asks for signatures. Changing them is a setting of the whole group and needs
``gruppe.verwalten`` or the write right of a lending module
(``slip_settings.may_change_slip_settings``, #666): a member without either gets 403, a
non-member 404, a read-only account 403 from ``load_group_context``. ``guardian_line`` is
stored as sent; the slip prints that line only while ``signatures`` is on, which
``guardian_line_printed`` says.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext, RequireApiRight
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.loans.slip_settings import (
    SlipSettings,
    may_change_slip_settings,
    slip_settings,
    store_slip_settings,
)
from tutti.permissions import GROUP_ADMIN

router = APIRouter(prefix="/api/v1/g/{slug}/slip-settings", tags=["loans"])
# Known to the route sweep of the tests by ``gruppe.verwalten``, the rule decides
SlipSettingsAccess = Annotated[
    GroupContext, Depends(RequireApiRight(GROUP_ADMIN, may_change_slip_settings))
]


class SlipSettingsOut(ResponseModel):
    """The lines to sign on the slip of a group."""

    signatures: bool = Field(
        description="Whether the slip ends with a confirmation of receipt and lines to sign"
    )
    guardian_line: bool = Field(
        description="Whether the line for a parent or guardian is switched on"
    )
    guardian_line_printed: bool = Field(
        description="Whether the slip prints that line, only together with signatures"
    )
    editable: bool = Field(description="Whether the caller may change the settings")


class SlipSettingsIn(RequestModel):
    """New switches of the lines to sign; both are sent."""

    signatures: bool = Field(
        description="Print a confirmation of receipt with lines for place and date, recipient "
        "and issuer"
    )
    guardian_line: bool = Field(
        description="Add a line for a parent or guardian; printed only with signatures"
    )


def settings_out(settings: SlipSettings, editable: bool) -> SlipSettingsOut:
    """Turns the switches into the API model.

    :param settings: The stored switches.
    :param editable: Whether the caller may change them.
    :return: The model.
    """
    return SlipSettingsOut(
        signatures=settings.signatures,
        guardian_line=settings.guardian_line,
        guardian_line_printed=settings.effective_guardian_line,
        editable=editable,
    )


@router.get("", response_model=SlipSettingsOut)
def read_slip_settings(ctx: ApiGroupAccess) -> SlipSettingsOut:
    """Reads whether the slip of the group has lines to sign.

    :param ctx: Group context of the API request; every member may read.
    :return: The switches and whether the caller may change them.
    """
    return settings_out(slip_settings(ctx.group), may_change_slip_settings(ctx))


@router.put("", response_model=SlipSettingsOut)
def put_slip_settings(
    ctx: SlipSettingsAccess, db: DbSession, body: SlipSettingsIn
) -> SlipSettingsOut:
    """Sets both switches of the lines to sign.

    :param ctx: Group context of the API request; the caller runs the group or may write in a
        lending module.
    :param db: Database session of the request.
    :param body: The new switches.
    :return: The stored switches.
    """
    stored = store_slip_settings(
        ctx.group, signatures=body.signatures, guardian_line=body.guardian_line
    )
    db.commit()
    return settings_out(stored, editable=True)
