# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the module "Buchhaltung" below ``/api/v1/g/{slug}/accounting``.

For now only the module info (#691), so the router exists and the module switch and the read
permission are testable; bookings and the rest follow with the next issues of the milestone
"Modul: Buchhaltung". Reading needs the read permission of the module (checked by the registry), a
group with the module off answers 404.
"""

from fastapi import APIRouter
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import ResponseModel
from tutti.modules.buchhaltung.access import MODULE_KEY

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


class AccountingInfoOut(ResponseModel):
    """What a client learns about the bookkeeping of a group."""

    module: str = Field(description="Key of the module, always `buchhaltung`")
    scope: str = Field(
        description="Whose books these are: always `account`, the club keeps one set of books and "
        "one of its groups leads them"
    )


@router.get("", response_model=AccountingInfoOut)
def accounting_info(ctx: ApiGroupAccess) -> AccountingInfoOut:
    """Tells that the group leads the bookkeeping of the club.

    :param ctx: Group context from the token; the registry has checked switch and permission.
    :return: The module key and the scope of the books.
    """
    return AccountingInfoOut(module=MODULE_KEY, scope="account")
