# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the inventory below ``/api/v1/g/{slug}/inventory``.

The grants to other groups of the account (#227); items and categories live in
``items_api.py`` (#202). The rules are those of the web page, they live in
``tutti.modules.inventar.sharing``. A grant named in the path is loaded restricted to the
grants the group gave, so a foreign id answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import Field

from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import InventoryShare, ShareLevel
from tutti.modules.inventar.access import ApiInventoryShareAccess
from tutti.modules.inventar.service import InventoryConflict, InventoryError
from tutti.modules.inventar.sharing import (
    given_grants,
    grant_in_group,
    received_grants,
    revoke_grant,
    set_grant,
)

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class ShareOut(ResponseModel):
    """A grant between two groups of the same account."""

    id: uuid.UUID
    group_id: uuid.UUID = Field(description="Primary group, the owner of the items")
    recipient_group_id: uuid.UUID = Field(description="Group that receives access")
    category_id: uuid.UUID | None = Field(
        description="Only this category of the primary group; `null` for the whole inventory"
    )
    level: ShareLevel = Field(
        description="`read`, `issue` (also lend out) or `write` (also edit); limited further by "
        "the permissions of the member in the receiving group"
    )


class SharesOut(ResponseModel):
    """The grants of a group in both directions."""

    given: list[ShareOut] = Field(description="Grants this group gave to other groups")
    received: list[ShareOut] = Field(
        description="Grants in effect that other groups gave this group"
    )


class ShareInput(RequestModel):
    """A grant to create, or the new level of the grant with the same group and scope."""

    recipient_group_id: uuid.UUID = Field(description="Another group of the same account")
    level: ShareLevel
    category_id: uuid.UUID | None = Field(
        default=None, description="A category of this group, `null` for the whole inventory"
    )


def share_out(share: InventoryShare) -> ShareOut:
    """Turns a grant into its JSON form.

    :param share: The grant.
    :return: Response model.
    """
    return ShareOut(
        id=share.id,
        group_id=share.group_id,
        recipient_group_id=share.recipient_group_id,
        category_id=share.category_id,
        level=share.level,
    )


def get_share(share_id: uuid.UUID, ctx: ApiInventoryShareAccess, db: DbSession) -> InventoryShare:
    """Loads the grant of the path, restricted to the grants the group gave.

    :param share_id: Id from the path.
    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :return: The grant.
    :raises HTTPException: 404 for a grant of another group.
    """
    try:
        return grant_in_group(db, ctx.group, share_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


ShareByPath = Annotated[InventoryShare, Depends(get_share)]


@router.get("/shares")
def get_shares(ctx: ApiInventoryShareAccess, db: DbSession) -> SharesOut:
    """Lists the grants the group gave and those it received.

    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :return: Grants in both directions.
    """
    return SharesOut(
        given=[share_out(share) for share in given_grants(db, ctx.group)],
        received=[share_out(share) for share in received_grants(db, ctx.group)],
    )


@router.put("/shares")
def put_share(data: ShareInput, ctx: ApiInventoryShareAccess, db: DbSession) -> ShareOut:
    """Grants another group access, or changes the level of the grant with the same scope.

    :param data: Receiving group, level and scope.
    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :return: The new or changed grant.
    :raises HTTPException: 422 for a group outside the account or the group itself, 404 for a
        category of another group.
    """
    try:
        share = set_grant(db, ctx.group, data.recipient_group_id, data.level, data.category_id)
    except InventoryError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except LookupError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, _("Diese Kategorie gibt es nicht.")
        ) from None
    db.commit()
    return share_out(share)


@router.delete("/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_share(ctx: ApiInventoryShareAccess, share: ShareByPath, db: DbSession) -> Response:
    """Takes a grant back.

    :param ctx: Group context of a member who may share.
    :param share: Grant from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 409 while the receiving group has items of the grant issued.
    """
    try:
        revoke_grant(db, share)
    except InventoryConflict as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
