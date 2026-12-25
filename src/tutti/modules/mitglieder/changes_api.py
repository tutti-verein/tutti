# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the notices "Geänderte Daten" below ``/api/v1/g/{slug}/register/changes`` (#715).

What members changed on their own sheet: ``GET`` lists the open notices, ``POST …/{id}/done``
ticks one off. Both need ``mitglieder.bearbeiten``. A notice names the person and the part, never
the values. A notice of another club answers 404 like an unknown one.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import Field

from tutti.api.models import OptionalText, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.models import ChangeGroup, RegisterChangeNotice, RegisterPerson, User
from tutti.modules.mitglieder import changes as service
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.people import display_name

router = APIRouter(prefix="/api/v1/g/{slug}/register/changes", tags=["register"])


class ChangeNoticeOut(ResponseModel):
    """A note that a member changed a part of their own sheet."""

    id: uuid.UUID
    person_id: uuid.UUID
    person_name: str
    member_number: str
    part: ChangeGroup = Field(
        description="What changed: `address`, `contact`, `sharing` (of a contact), `consent` or "
        "`photo`. Never the values"
    )
    changed_at: datetime = Field(description="Time of the latest change of this part")
    changed_by_id: uuid.UUID | None
    changed_by_name: OptionalText = Field(
        description="Name of the user who changed it, `null` when unknown"
    )
    done_at: datetime | None = Field(description="`null` while the notice is open")


class ChangeNoticePage(PageOut[ChangeNoticeOut]):
    """One page of the open notices."""


def notice_out(
    notice: RegisterChangeNotice, person_name: str, number: str, by_name: str
) -> ChangeNoticeOut:
    """Builds the answer for a notice.

    :param notice: The notice.
    :param person_name: Name of the person.
    :param number: Member number of the person.
    :param by_name: Name of the user who made the change.
    :return: The API model.
    """
    return ChangeNoticeOut(
        id=notice.id,
        person_id=notice.person_id,
        person_name=person_name,
        member_number=number,
        part=notice.part,
        changed_at=notice.changed_at,
        changed_by_id=notice.changed_by_id,
        changed_by_name=by_name,
        done_at=notice.done_at,
    )


@router.get("")
def get_changes(ctx: ApiRegisterWriteAccess, db: DbSession, paging: Paging) -> ChangeNoticePage:
    """Lists the open notices of the club, the oldest first.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param paging: The page.
    :return: The open notices.
    """
    return ChangeNoticePage(
        **paging.cut(
            service.open_notices(db, account_scope(ctx)),
            lambda row: notice_out(
                row.notice, display_name(row.person), row.person.member_number, row.by_name
            ),
        )
    )


@router.post("/{notice_id}/done", response_model=ChangeNoticeOut)
def post_done(ctx: ApiRegisterWriteAccess, db: DbSession, notice_id: uuid.UUID) -> ChangeNoticeOut:
    """Ticks a notice off; one that is done already stays as it is.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param notice_id: Id of the notice.
    :return: The notice with its time of completion.
    :raises HTTPException: 404 for an unknown notice or one of another club.
    """
    try:
        notice = service.mark_done(db, account_scope(ctx), notice_id, ctx.user.id)
    except service.ChangeNoticeError as error:
        raise HTTPException(404) from error
    db.commit()
    owner = db.get(RegisterPerson, notice.person_id)
    by = db.get(User, notice.changed_by_id) if notice.changed_by_id else None
    return notice_out(
        notice,
        display_name(owner) if owner else "",
        owner.member_number if owner else "",
        by.display_name if by else "",
    )
