# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared helpers for the history routes of the modules: the API models and the partial page.

A module adds two routes per kind, a page part below the page of its object and an API route
``.../events``; both load the object through the module's own group check and then hand over to
these helpers, so every history looks and answers the same. Who may read the history does not
always may see who has an object: without the permission of the loan kind, loan events keep only
their dates, recipient, contact, condition and note are left out.
"""

import logging
import traceback
import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Request, status
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.api.models import RequestModel, ResponseModel
from tutti.api.paging import PageOut, PageQuery
from tutti.history.kinds import LOAN_EVENTS, HistoryKind
from tutti.history.service import EventPage, events_page
from tutti.loans.terms import terms_scope_label
from tutti.models import ObjectEvent
from tutti.models.history import EventOrigin
from tutti.stored_text import in_source_language
from tutti.templating import templates

logger = logging.getLogger(__name__)

PACKAGE_DIR = str(Path(__file__).parents[1])

# What of a loan event stays visible without the permission to lend: the dates, which terms
# a confirmation covered (#421) and how many units of a stock (#483), never who
LOAN_DATES = ("issued_on", "due_on", "returned_on", "terms", "quantity", "remaining")

# The web part shows few entries at first; the API keeps ``service.PAGE_SIZE`` (#729)
WEB_PAGE_SIZE = 5
# Sizes the web part offers for its history
WEB_PAGE_SIZES = (5, 10, 25, 50, 100)


@dataclass(frozen=True)
class EventView:
    """An event as the current role may see it, with the same fields as ``ObjectEvent``.

    :param id: Id of the event.
    :param event: What happened.
    :param occurred_at: When.
    :param actor_id: Who entered it.
    :param actor_name: Name of the actor at the time.
    :param data: Details, without recipient data for roles that may not lend.
    :param note: Note, empty for loan events of roles that may not lend.
    :param origin: Where the change was made, ``None`` when that is not known (#1458).
    :param details: The details as part of the page, only set by ``page_event``.
    """

    id: uuid.UUID
    event: str
    occurred_at: datetime
    actor_id: uuid.UUID | None
    actor_name: str | None
    data: dict[str, Any]
    note: str | None
    origin: EventOrigin | None = None
    details: Markup = Markup("")


def may_see_recipients(ctx: GroupContext, kind: HistoryKind) -> bool:
    """Tells whether the user may see who has an object of this kind.

    :param ctx: Group context of the request.
    :param kind: Kind of the object.
    :return: ``True`` with the permission of the matching loan kind.
    """
    from tutti.loans.service import loan_kinds

    return any(loan_kind.key == kind.key for loan_kind in loan_kinds(ctx))


def visible_event(entry: ObjectEvent, show_recipients: bool) -> EventView:
    """Copies an event and leaves out what the role may not see.

    :param entry: The stored event.
    :param show_recipients: Whether recipient data of loan events stay.
    :return: The event to show.
    """
    data = entry.data or {}
    note = entry.note
    if entry.event in LOAN_EVENTS and not show_recipients:
        data = {key: data[key] for key in LOAN_DATES if key in data}
        note = None
    return EventView(
        id=entry.id,
        event=entry.event,
        occurred_at=entry.occurred_at,
        actor_id=entry.actor_id,
        actor_name=entry.actor_name,
        data=data,
        note=note,
        origin=entry.origin,
    )


def _log_unreadable(kind: HistoryKind, entry: EventView, error: Exception) -> None:
    """Reports an entry whose details could not be shown, without any of its content.

    The text of the error is left out as well: it may repeat a stored value, e.g. a name.

    :param kind: Kind of the object.
    :param entry: The event.
    :param error: What went wrong.
    """
    frames = traceback.extract_tb(error.__traceback__)
    # The last place in the app or its templates says more than a line within a library
    place = [each for each in frames if each.filename.startswith(PACKAGE_DIR)][-1]
    logger.error(
        "Details of history entry %s (%s, %s) left out: %s at %s:%s",
        entry.id,
        kind.key,
        # An archive may bring any text as the event
        entry.event if entry.event in kind.all_events() else "unknown event",
        type(error).__name__,
        place.filename,
        place.lineno,
    )


def _described(kind: HistoryKind, entry: EventView) -> EventView | None:
    """Describes the details of an event in the language of the request (#581).

    Stored are keys and raw values, older events German labels; the module of the kind names its
    own values (``HistoryKind.present``), the core the scope of confirmed loan terms.

    :param kind: Kind of the object.
    :param entry: The event as the role may see it.
    :return: The event with shown details; ``None`` if they have a form nobody can describe, e.g.
        from an edited account archive (#1266).
    """
    try:
        data = kind.shown_data(entry.event, entry.data)
        if entry.event == "confirmed" and data.get("terms") is not None:
            data["terms"] = terms_scope_label(data["terms"])
    except Exception as error:  # noqa: BLE001 - one odd entry must not hide the whole history
        _log_unreadable(kind, entry, error)
        return None
    return replace(entry, data=data)


def shown_event(kind: HistoryKind, entry: EventView) -> EventView:
    """Describes an event, one with details in an unexpected form without any details.

    The stored details are not handed out instead, a module may hide some of them.

    :param kind: Kind of the object.
    :param entry: The event as the role may see it.
    :return: The event with shown details.
    """
    return _described(kind, entry) or replace(entry, data={})


def page_event(kind: HistoryKind, entry: EventView) -> EventView:
    """Describes an event for the page and renders its details on their own.

    This is the one place that keeps an entry in an unexpected form from breaking the page, for
    every event of every module (#1266). Such an entry shows what happened, when, by whom and its
    note.

    :param kind: Kind of the object.
    :param entry: The event as the role may see it.
    :return: The event with shown and rendered details.
    """
    shown = _described(kind, entry)
    if shown is None:
        return replace(entry, data={})
    try:
        html = templates.get_template("_history_details.html").render(
            kind=kind, entry=shown, data=shown.data
        )
    except Exception as error:  # noqa: BLE001 - one odd entry must not hide the whole history
        _log_unreadable(kind, entry, error)
        return replace(entry, data={})
    # The template escapes every value itself
    return replace(shown, details=Markup(html))


class EventOut(ResponseModel):
    """One event in the history of an object."""

    id: uuid.UUID
    event: str = Field(description="What happened, e.g. created, updated, loaned, correction")
    label: str = Field(description="German name of the event")
    occurred_at: datetime
    actor_id: uuid.UUID | None = Field(description="Who entered it; empty once the user is gone")
    actor_name: str | None = Field(description="Name of the actor at the time, stays for good")
    data: dict[str, Any] = Field(
        description="Details; for updated {'changes': {field: [old, new]}}, for files "
        "{'files': [...]}, for loans recipient and dates. Keys may be added, ignore unknown ones"
    )
    note: str | None
    origin: EventOrigin | None = Field(
        default=None,
        description="Where the change was made: web, app (every client of the API) or assistant "
        "(MCP server); empty for older entries and automatic changes",
    )


class EventPageOut(PageOut[EventOut]):
    """One page of the history, newest first."""


class CorrectionInput(RequestModel):
    """A correction to the history; earlier events stay as they are."""

    note: str = Field(min_length=1, max_length=2000)


def event_out(kind: HistoryKind, entry: ObjectEvent, show_recipients: bool) -> EventOut:
    """Describes one event for the API.

    The details keep the fields the API had before #581: labels and amounts in German, as the
    events stored them then, whatever the language of the request; ``label`` follows it. Raw
    values that new events store come as additional fields, e.g. ``area``, ``location``,
    ``counted``, ``expected``, ``unit`` and ``single`` next to ``scope`` and ``result`` of a
    stocktaking (``counted``).

    :param kind: Kind of the object, names the event.
    :param entry: The event.
    :param show_recipients: Whether recipient data of loan events stay (``may_see_recipients``).
    :return: The model.
    """
    visible = visible_event(entry, show_recipients)
    shown_entry = in_source_language(lambda: shown_event(kind, visible))
    return EventOut(
        id=shown_entry.id,
        event=shown_entry.event,
        label=kind.event_label(entry.event),
        occurred_at=shown_entry.occurred_at,
        actor_id=shown_entry.actor_id,
        actor_name=shown_entry.actor_name,
        data=shown_entry.data,
        note=shown_entry.note,
        origin=shown_entry.origin,
    )


def event_page_out(
    page: EventPage, paging: PageQuery, kind: HistoryKind, show_recipients: bool
) -> EventPageOut:
    """Describes a page of the history for the API.

    :param page: The page.
    :param paging: What was asked for.
    :param kind: Kind of the object.
    :param show_recipients: Whether recipient data of loan events stay (``may_see_recipients``).
    :return: The model.
    """
    return EventPageOut(
        **paging.of(page.events, page.total, lambda entry: event_out(kind, entry, show_recipients))
    )


def render_history(
    request: Request,
    db: Session,
    ctx: GroupContext,
    kind: HistoryKind,
    object_id: uuid.UUID,
    *,
    url: str,
    page_url: str | None = None,
    event: str | None = None,
    page: int = 1,
    per_page: str = "",
    group_ids: Collection[uuid.UUID] | None = None,
) -> Response:
    """Renders the partial "Verlauf" of an object for htmx.

    A browser that opens the address itself, e.g. "Älter" in a new tab, would show the bare part
    without layout. It goes to the page of the object instead, down to its history (#1103).

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context; the caller checked the object and the read permission.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :param url: Path of the history route of the object, used for filter, pages and corrections.
    :param page_url: Page that shows the history; ``None`` when it is ``url`` without its last
        part ``/history``.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page as sent by the form, one of ``WEB_PAGE_SIZES``; anything else
        gives ``WEB_PAGE_SIZE``.
    :param group_ids: Groups whose events are shown, see ``events_page``; ``None`` for the group of
        the request.
    :return: The rendered part, a redirect to the page for a request that is not from htmx.
    """
    if request.headers.get("HX-Request") != "true":
        target = f"{page_url or url.removesuffix('/history')}#verlauf"
        return RedirectResponse(target, status.HTTP_303_SEE_OTHER)
    events = kind.all_events()
    chosen = event if event in events else None
    # Compared as text, so no odd digits or huge numbers ever reach int()
    size = int(per_page) if per_page in {str(size) for size in WEB_PAGE_SIZES} else WEB_PAGE_SIZE
    history = events_page(
        db,
        ctx.group.id,
        kind.key,
        object_id,
        event=chosen,
        page=page,
        page_size=size,
        group_ids=group_ids,
    )
    show_recipients = may_see_recipients(ctx, kind)
    history = replace(
        history,
        events=[
            page_event(kind, visible_event(entry, show_recipients)) for entry in history.events
        ],
    )
    return templates.TemplateResponse(
        request,
        "_history.html",
        {
            "ctx": ctx,
            "kind": kind,
            "history": history,
            "history_url": url,
            "history_event": chosen,
            "history_events": events,
            "history_per_page": size,
            "history_page_sizes": WEB_PAGE_SIZES,
            "history_default_size": WEB_PAGE_SIZE,
            "can_correct": ctx.can(kind.write_permission),
        },
    )
