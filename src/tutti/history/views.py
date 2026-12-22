# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared helpers for the history routes of the modules: the API models and the partial page.

A module adds two routes per kind, a page part below the page of its object and an API route
``.../events``; both load the object through the module's own group check and then hand over to
these helpers, so every history looks and answers the same. Who may read the history does not
always may see who has an object: without the permission of the loan kind, loan events keep only
their dates, recipient, contact, condition and note are left out.
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.kinds import HistoryKind
from tutti.history.service import EventPage, events_page
from tutti.loans.terms import terms_scope_label
from tutti.models import ObjectEvent
from tutti.stored_text import in_source_language
from tutti.templating import templates

# Events written by tutti.loans; their details name the recipient
LOAN_EVENTS = frozenset({"loaned", "extended", "returned", "written_off", "confirmed"})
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
    """

    id: uuid.UUID
    event: str
    occurred_at: datetime
    actor_id: uuid.UUID | None
    actor_name: str | None
    data: dict[str, Any]
    note: str | None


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
    )


def shown_event(kind: HistoryKind, entry: EventView) -> EventView:
    """Describes the details of an event in the language of the request (#581).

    Stored are keys and raw values, older events German labels; the module of the kind names its
    own values (``HistoryKind.present``), the core the scope of confirmed loan terms.

    :param kind: Kind of the object.
    :param entry: The event as the role may see it.
    :return: The event with shown details.
    """
    data = kind.shown_data(entry.event, entry.data)
    if entry.event == "confirmed" and data.get("terms") is not None:
        data["terms"] = terms_scope_label(data["terms"])
    return replace(entry, data=data)


class EventOut(BaseModel):
    """One event in the history of an object."""

    id: uuid.UUID
    event: str = Field(description="What happened, e.g. created, updated, loaned, correction")
    label: str = Field(description="German name of the event")
    occurred_at: datetime
    actor_id: uuid.UUID | None = Field(description="Who entered it; empty once the user is gone")
    actor_name: str | None = Field(description="Name of the actor at the time, stays for good")
    data: dict[str, Any] = Field(
        description="Details; for updated {'changes': {field: [old, new]}}, for files "
        "{'files': [...]}, for loans recipient and dates"
    )
    note: str | None


class EventPageOut(BaseModel):
    """One page of the history, newest first."""

    items: list[EventOut]
    total: int
    page: int
    pages: int


class CorrectionInput(BaseModel):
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
    )


def event_page_out(page: EventPage, kind: HistoryKind, show_recipients: bool) -> EventPageOut:
    """Describes a page of the history for the API.

    :param page: The page.
    :param kind: Kind of the object.
    :param show_recipients: Whether recipient data of loan events stay (``may_see_recipients``).
    :return: The model.
    """
    return EventPageOut(
        items=[event_out(kind, entry, show_recipients) for entry in page.events],
        total=page.total,
        page=page.page,
        pages=page.pages,
    )


def render_history(
    request: Request,
    db: Session,
    ctx: GroupContext,
    kind: HistoryKind,
    object_id: uuid.UUID,
    *,
    url: str,
    event: str | None = None,
    page: int = 1,
    per_page: str = "",
    group_ids: Collection[uuid.UUID] | None = None,
) -> HTMLResponse:
    """Renders the partial "Verlauf" of an object, for htmx and for a first load.

    :param request: Current request.
    :param db: Database session.
    :param ctx: Group context; the caller checked the object and the read permission.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :param url: Path of the history route of the object, used for filter, pages and corrections.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page as sent by the form, one of ``WEB_PAGE_SIZES``; anything else
        gives ``WEB_PAGE_SIZE``.
    :param group_ids: Groups whose events are shown, see ``events_page``; ``None`` for the group of
        the request.
    :return: The rendered part.
    """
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
            shown_event(kind, visible_event(entry, show_recipients)) for entry in history.events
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
