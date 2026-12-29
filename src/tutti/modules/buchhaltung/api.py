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
from tutti.db import DbSession
from tutti.modules.buchhaltung.access import MODULE_KEY, books_scope
from tutti.modules.buchhaltung.books import entity_note, legal_name

router = APIRouter(prefix="/api/v1/g/{slug}/accounting", tags=["accounting"])


class AccountingInfoOut(ResponseModel):
    """What a client learns about the bookkeeping of a group."""

    module: str = Field(description="Key of the module, always `buchhaltung`")
    scope: str = Field(
        description="Always `account`: the books belong to a legal entity of the account and one "
        "of its groups leads them"
    )
    legal_entity: str = Field(
        description="Whose books these are, e.g. the club or its friends' association"
    )
    several_entities: bool = Field(
        description="The account keeps books for more than one legal entity; show `legal_entity` "
        "above the bookkeeping then"
    )


@router.get("", response_model=AccountingInfoOut)
def accounting_info(ctx: ApiGroupAccess, db: DbSession) -> AccountingInfoOut:
    """Tells that the group leads the books of a legal entity, and of which one (#1390).

    :param ctx: Group context from the token; the registry has checked switch and permission.
    :param db: Database session of the request.
    :return: The module key, the scope of the books and their legal entity.
    """
    note = entity_note(db, ctx.group)
    return AccountingInfoOut(
        module=MODULE_KEY,
        scope="account",
        legal_entity=note or legal_name(db, books_scope(ctx)),
        several_entities=note is not None,
    )
