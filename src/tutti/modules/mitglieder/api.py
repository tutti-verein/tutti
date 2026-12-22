# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the module "Mitgliederverwaltung" below ``/api/v1/g/{slug}/register``.

For now only the module info (#708), so the router exists and the module switch and the read
permission are testable; members and the rest follow with the next issues of the milestone
"Modul: Mitgliederverwaltung". Reading needs the read permission of the module (checked by the
registry), a group with the module off answers 404.
"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from tutti.access import ApiGroupAccess

router = APIRouter(prefix="/api/v1/g/{slug}/register", tags=["register"])


class RegisterInfoOut(BaseModel):
    """What a client learns about the member records of a group."""

    module: str = Field(description="Key of the module, always `mitglieder`")
    enabled: bool = Field(description="Always `true`: a group with the module off answers 404")
    scope: str = Field(
        description="Whose records these are: always `account`, every group of the club with "
        "the module on shows the same card index"
    )


@router.get("", response_model=RegisterInfoOut)
def register_info(ctx: ApiGroupAccess) -> RegisterInfoOut:
    """Tells that the group uses the member records.

    :param ctx: Group context from the token; the registry has checked switch and permission.
    :return: The module key and the scope of the card index.
    """
    return RegisterInfoOut(module="mitglieder", enabled=True, scope="account")
