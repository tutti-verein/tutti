# SPDX-License-Identifier: AGPL-3.0-or-later
"""The feed behind the secret link and the page "Kalender-Abo" of the profile (#604, #1364).

``feed_router`` serves ``/calendar/<token>.ics`` without login: the token is the only key. It
answers 404 for every link that does not (or no longer) work, counts fetches per feed and misses
per address against the limit ``calendar``, and tells search engines and other sites nothing
(``noindex``, no referrer, not cached by proxies). The access log of the app shows the path with
the token masked (``observability.MaskCalendarToken``), the metrics only the route template.

``page_router`` holds the page below ``/g/{slug}/profile/calendar`` for members, linked from the
profile only; its former address ``/g/{slug}/calendar`` leads there. The link belongs to the
user, not to the group: the page shows the same feed in every group. A link made anew is shown
once, in the answer to the form (never in a redirect, a flash message or the session), with
``Cache-Control: no-store``. With ``CALENDAR_FEEDS_ENABLED=false`` every route answers 404.
"""

import hashlib
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupContext, MemberAccess
from tutti.calendar_feed.service import (
    FEED_PREFIX,
    CalendarKindError,
    choose_kinds,
    delete_feed,
    feed_of,
    feed_url,
    find_feed,
    make_feed,
    note_fetch,
    offered_kinds,
    render_feed,
    webcal_url,
)
from tutti.config import Settings
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.flash import flash
from tutti.i18n import _
from tutti.ratelimit import client_address, enforce
from tutti.templating import templates

feed_router = APIRouter()
page_router = APIRouter(prefix="/g/{slug}/profile/calendar")
# The address the page had below "Für mich" until #1364
former_page_router = APIRouter(prefix="/g/{slug}/calendar")

# Feed answers: no shared caches, no index, the token never leaves as referrer
FEED_HEADERS = {
    "Cache-Control": "private, no-cache",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
}
# The page right after a link was made holds the link: neither cached nor passed on
SECRET_PAGE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def require_enabled(settings: Settings) -> None:
    """Answers 404 while the instance has the calendar subscription off.

    :param settings: App settings.
    :raises HTTPException: 404 with ``CALENDAR_FEEDS_ENABLED=false``.
    """
    if not settings.calendar_feeds_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND)


@feed_router.get(FEED_PREFIX + "/{token}.ics", include_in_schema=False)
def calendar_feed(request: Request, token: str, db: DbSession) -> Response:
    """Serves the calendar of a secret link, with the rights of its user checked anew.

    :param request: Current request; ``If-None-Match`` lets an unchanged feed answer 304.
    :param token: Token from the path.
    :param db: Database session of the request.
    :return: The iCal text (``text/calendar``) with ``ETag``, or 304.
    :raises HTTPException: 404 for a link that does not work (unknown, made anew, deleted, user
        without membership, feature off), 429 when fetched too often.
    """
    settings: Settings = request.app.state.settings
    require_enabled(settings)
    found = find_feed(db, token)
    if found is None:
        # Misses count per address: someone trying links meets the limit
        enforce(request, "calendar", f"miss:{client_address(request)}")
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    feed, user = found
    enforce(request, "calendar", f"feed:{feed.id}")
    body = render_feed(db, feed, user, settings, request.app.state.shared)
    etag = '"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32] + '"'
    note_fetch(db, feed)
    headers = {**FEED_HEADERS, "ETag": etag}
    asked = {tag.strip() for tag in request.headers.get("if-none-match", "").split(",")}
    if etag in asked or f"W/{etag}" in asked or "*" in asked:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={**headers, "Content-Disposition": 'inline; filename="tutti.ics"'},
    )


def page_path(ctx: GroupContext) -> str:
    """Builds the address of the page.

    :param ctx: Group context of a member.
    :return: ``/g/<slug>/profile/calendar``.
    """
    return f"/g/{ctx.group.slug}/profile/calendar"


def _page(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    token: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """Renders the page, with the new link when one was just made.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param token: Token made in this request, ``None`` otherwise.
    :param error: Message about the form, ``None`` for none.
    :return: The page.
    """
    settings: Settings = request.app.state.settings
    shared = request.app.state.shared
    feed = feed_of(db, ctx.user)
    offered = offered_kinds(db, ctx.user, shared)
    chosen = set(feed.kinds) if feed is not None else set()
    url = feed_url(settings, token) if token else None
    return templates.TemplateResponse(
        request,
        "calendar/feed.html",
        {
            "ctx": ctx,
            "feed": feed,
            "kinds": [(kind.key, shown(kind.label), kind.key in chosen) for kind in offered],
            "feed_url": url,
            "webcal_url": webcal_url(url) if url else None,
            "error": error,
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
        headers=SECRET_PAGE_HEADERS if token else None,
    )


@former_page_router.get("", response_model=None)
def former_calendar_page(request: Request, ctx: MemberAccess) -> RedirectResponse:
    """Leads bookmarks of the former address to the page in the profile, for good.

    :param request: Current request.
    :param ctx: Group context of a member (an app admin without membership gets 404).
    :return: Permanent redirect; it carries no link and no token.
    :raises HTTPException: 404 while the feature is off.
    """
    require_enabled(request.app.state.settings)
    return RedirectResponse(page_path(ctx), status.HTTP_308_PERMANENT_REDIRECT)


@page_router.get("", response_class=HTMLResponse)
def calendar_page(request: Request, ctx: MemberAccess, db: DbSession) -> HTMLResponse:
    """Shows the calendar subscription of the member: state, choice, make anew, delete.

    :param request: Current request.
    :param ctx: Group context of a member (an app admin without membership gets 404).
    :param db: Database session of the request.
    :return: The page; the link itself is not shown, only its hash is stored.
    :raises HTTPException: 404 while the feature is off.
    """
    require_enabled(request.app.state.settings)
    return _page(request, ctx, db)


@page_router.post("/link", response_class=HTMLResponse)
def make_link(request: Request, ctx: MemberAccess, db: DbSession) -> HTMLResponse:
    """Makes the link, or makes it anew; the old link stops working at once.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :return: The page with the new link, shown this once.
    :raises HTTPException: 404 while the feature is off.
    """
    settings: Settings = request.app.state.settings
    require_enabled(settings)
    offered = offered_kinds(db, ctx.user, request.app.state.shared)
    _feed, token = make_feed(db, ctx.user, offered)
    db.commit()
    return _page(request, ctx, db, token=token)


@page_router.post("/kinds", response_model=None)
def save_kinds(
    request: Request,
    ctx: MemberAccess,
    db: DbSession,
    kinds: Annotated[list[str] | None, Form()] = None,
) -> Response:
    """Stores what the calendar shows; the link stays the same.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param kinds: Chosen kinds, none for an empty calendar.
    :return: Redirect to the page, or the page with the error.
    :raises HTTPException: 404 while the feature is off or without a link.
    """
    require_enabled(request.app.state.settings)
    feed = feed_of(db, ctx.user)
    if feed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    offered = offered_kinds(db, ctx.user, request.app.state.shared)
    try:
        choose_kinds(db, feed, offered, kinds or [])
    except CalendarKindError:
        db.rollback()
        return _page(request, ctx, db, error=_("Diese Auswahl gibt es nicht."))
    db.commit()
    flash(request, _("Auswahl gespeichert. Dein Kalender übernimmt sie beim nächsten Abruf."))
    return RedirectResponse(page_path(ctx), status.HTTP_303_SEE_OTHER)


@page_router.post("/delete", response_model=None)
def remove_link(request: Request, ctx: MemberAccess, db: DbSession) -> Response:
    """Deletes the link and the choice; calendars subscribed to it get no entries any more.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :return: Redirect to the page.
    :raises HTTPException: 404 while the feature is off.
    """
    require_enabled(request.app.state.settings)
    if delete_feed(db, ctx.user):
        db.commit()
        flash(request, _("Kalender-Link gelöscht. Entferne das Abo auch in deinem Kalender."))
    return RedirectResponse(page_path(ctx), status.HTTP_303_SEE_OTHER)
