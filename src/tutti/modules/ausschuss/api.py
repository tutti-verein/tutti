# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the committee module below ``/api/v1/g/{slug}/committee``.

For now only the module info (#590), so the router exists and the module switch and the read
permission are testable; meetings, minutes, decisions and tasks follow with the next issues of
the milestone "Ausschuss". Reading needs the read permission of the module (checked by the
registry), a group with the module off answers 404.
"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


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
