# SPDX-License-Identifier: AGPL-3.0-or-later
"""The calendar subscription in the API (#604): read, make, choose and delete under ``/api/v1/me``.

The apps subscribe with one tap: ``POST /api/v1/me/calendar`` makes the link and answers with its
``https`` and ``webcal`` address, which the app hands to the calendar of the phone. Like on the
page the link is only in that answer; later reads tell whether a link exists, never the link.
The calendar itself is fetched without token from the link (``routes.calendar_feed``). With
``CALENDAR_FEEDS_ENABLED=false`` every route answers 404.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiUser
from tutti.api.errors import refused_field
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.calendar_feed.kinds import CalendarKind
from tutti.calendar_feed.routes import require_enabled
from tutti.calendar_feed.service import (
    CalendarKindError,
    all_kinds,
    choose_kinds,
    delete_feed,
    feed_of,
    feed_url,
    make_feed,
    offered_kinds,
    webcal_url,
)
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.i18n import _
from tutti.input_limits import MAX_ENTRIES
from tutti.models import CalendarFeed, User

router = APIRouter(prefix="/api/v1/me/calendar", tags=["calendar"])


class CalendarKindInfo(ResponseModel):
    """One kind of entries the user can choose."""

    key: str = Field(description="Key of the kind, e.g. organisation.tasks")
    label: str = Field(description="Name in the language of the request")
    selected: bool = Field(description="Whether the feed shows it")


class CalendarInfo(ResponseModel):
    """State of the user's calendar subscription; never the link itself."""

    exists: bool = Field(description="Whether the user has a link")
    created_at: datetime | None = Field(description="When the current link was made")
    last_fetched_at: datetime | None = Field(
        description="Last fetch by a calendar, written at most every 15 minutes"
    )
    kinds: list[CalendarKindInfo] = Field(description="Kinds the user can choose")


class CalendarLink(CalendarInfo):
    """The state together with the new link, only in the answer that made it."""

    url: str = Field(description="Address of the feed (https), for Google Calendar")
    webcal_url: str = Field(description="The same address as webcal://, opens the calendar app")


KindKeys = Annotated[
    list[Annotated[str, Shown(one_of=lambda: [kind.key for kind in all_kinds()])]],
    Shown(max_items=MAX_ENTRIES),
]


class CalendarKindsInput(RequestModel):
    """A choice of kinds."""

    kinds: KindKeys = Field(description="Keys of the chosen kinds, empty for none")


class CalendarLinkInput(RequestModel):
    """Optional choice when making the link."""

    kinds: KindKeys | None = Field(
        default=None,
        description="Keys of the kinds; left out: keep the choice, or the default "
        "kinds for a new link (own tasks, general meetings)",
    )


def _info(feed: CalendarFeed | None, offered: list[CalendarKind]) -> CalendarInfo:
    """Describes the state of a feed.

    :param feed: The feed, ``None`` without one.
    :param offered: Kinds offered to the user.
    :return: The state.
    """
    chosen = set(feed.kinds) if feed is not None else set()
    return CalendarInfo(
        exists=feed is not None,
        created_at=feed.created_at if feed is not None else None,
        last_fetched_at=feed.last_fetched_at if feed is not None else None,
        kinds=[
            CalendarKindInfo(key=kind.key, label=shown(kind.label), selected=kind.key in chosen)
            for kind in offered
        ],
    )


def _offered(request: Request, user: User, db: DbSession) -> list[CalendarKind]:
    """Checks the switch of the instance and lists the kinds of the user.

    :param request: Current request.
    :param user: User of the token.
    :param db: Database session.
    :return: The kinds offered to the user.
    :raises HTTPException: 404 while the feature is off.
    """
    require_enabled(request.app.state.settings)
    return offered_kinds(db, user, request.app.state.shared)


@router.get("")
def read_calendar(request: Request, user: ApiUser, db: DbSession) -> CalendarInfo:
    """Tells whether the user has a calendar link and what it shows.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :return: The state, without the link.
    """
    offered = _offered(request, user, db)
    return _info(feed_of(db, user), offered)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_calendar_link(
    request: Request,
    user: ApiUser,
    db: DbSession,
    body: CalendarLinkInput | None = None,
) -> CalendarLink:
    """Makes the calendar link, or makes it anew; the old link stops working at once.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param body: Optional choice of kinds.
    :return: The state with the link, shown only in this answer.
    :raises HTTPException: 404 while the feature is off, 422 for a kind that is not offered.
    """
    offered = _offered(request, user, db)
    try:
        feed, token = make_feed(db, user, offered, body.kinds if body else None)
    except CalendarKindError as error:
        db.rollback()
        raise refused_field(error.field, _("Diese Auswahl gibt es nicht.")) from error
    db.commit()
    url = feed_url(request.app.state.settings, token)
    info = _info(feed, offered)
    return CalendarLink(**info.model_dump(), url=url, webcal_url=webcal_url(url))


@router.put("/kinds")
def set_calendar_kinds(
    request: Request, body: CalendarKindsInput, user: ApiUser, db: DbSession
) -> CalendarInfo:
    """Changes what the calendar shows; the link stays the same.

    :param request: Current request.
    :param body: The chosen kinds.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :return: The state after the change.
    :raises HTTPException: 404 while the feature is off or without a link, 422 for a kind that
        is not offered.
    """
    offered = _offered(request, user, db)
    feed = feed_of(db, user)
    if feed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        choose_kinds(db, feed, offered, body.kinds)
    except CalendarKindError as error:
        db.rollback()
        raise refused_field(error.field, _("Diese Auswahl gibt es nicht.")) from error
    db.commit()
    return _info(feed, offered)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_calendar_link(request: Request, user: ApiUser, db: DbSession) -> Response:
    """Deletes the link and the choice; also fine without a link.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 while the feature is off.
    """
    _offered(request, user, db)
    delete_feed(db, user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
