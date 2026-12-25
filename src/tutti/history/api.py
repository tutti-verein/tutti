# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes for the history of an object and its corrections, the same in every module (#923).

``GET <object>/{id}/events`` returns the history page by page, ``POST <object>/{id}/events`` adds a
correction (the web page of the history does the same with ``POST …/history``). The module names
the router it belongs to, the path, the kind of the history and the dependency that loads the
object of the path (and checks it against the group of the token); the permission to read and to
add comes from the kind (``history_kind_for``), so there is one rule for the web and the API.
"""

import uuid
from collections.abc import Callable, Collection
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.errors import refused_field
from tutti.api.paging import Paging
from tutti.db import DbSession
from tutti.history.service import add_correction, events_page, history_kind_for
from tutti.history.views import (
    CorrectionInput,
    EventOut,
    EventPageOut,
    event_out,
    event_page_out,
    may_see_recipients,
)
from tutti.i18n import _


def add_event_routes(
    router: APIRouter,
    *,
    path: str,
    kind_key: str,
    loader: Any,
    name: str,
    label: str,
    group_ids: Callable[[Session, GroupContext], Collection[uuid.UUID]] | None = None,
) -> None:
    """Adds the two routes of the history to a router.

    :param router: Router of the module, its prefix leads to the group.
    :param path: Path of the object with its id, without ``/events`` (``/offices/{office_id}``).
    :param kind_key: Kind of the history (``ausschuss.office``).
    :param loader: ``Annotated`` type that loads the object of the path through the group of the
        token (404 for an object of another group).
    :param name: Short name for the route names, unique in the app (``office``).
    :param label: Name of the object for the descriptions (``an office``).
    :param group_ids: Finds the groups whose events are read, for objects that belong to the
        account (see ``events_page``); the group of the request without it.
    """

    def list_events(
        ctx: ApiGroupAccess,
        db: DbSession,
        paging: Paging,
        item: loader,  # type: ignore[valid-type]
        event: Annotated[str | None, Query(max_length=32, description="Only this event")] = None,
    ) -> EventPageOut:
        """Returns the history, newest first.

        :param ctx: Group context of the Bearer token's user.
        :param db: Database session of the request.
        :param paging: Wanted page.
        :param item: The object of the path, already checked against the group.
        :param event: Only this event.
        :return: The page.
        """
        kind = history_kind_for(ctx, kind_key)
        page_data = events_page(
            db,
            ctx.group.id,
            kind.key,
            item.id,
            event=event,
            page=paging.page,
            page_size=paging.per_page,
            group_ids=group_ids(db, ctx) if group_ids else None,
        )
        return event_page_out(page_data, paging, kind, may_see_recipients(ctx, kind))

    def add_correction_event(
        ctx: ApiGroupAccess,
        db: DbSession,
        item: loader,  # type: ignore[valid-type]
        data: CorrectionInput,
    ) -> EventOut:
        """Adds a correction to the history; earlier events stay unchanged.

        :param ctx: Group context of the Bearer token's user.
        :param db: Database session of the request.
        :param item: The object of the path, already checked against the group.
        :param data: Text of the correction.
        :return: The new event.
        :raises HTTPException: 422 for a blank note.
        """
        kind = history_kind_for(ctx, kind_key, write=True)
        note = data.note.strip()
        if not note:
            raise refused_field("note", _("Bitte eine Notiz angeben."))
        entry = add_correction(db, ctx, kind, item.id, note)
        db.commit()
        return event_out(kind, entry, may_see_recipients(ctx, kind))

    list_events.__name__ = f"list_{name}_events"
    add_correction_event.__name__ = f"add_{name}_correction"
    router.add_api_route(
        f"{path}/events",
        list_events,
        methods=["GET"],
        name=list_events.__name__,
        summary=f"History of {label}",
    )
    router.add_api_route(
        f"{path}/events",
        add_correction_event,
        methods=["POST"],
        status_code=status.HTTP_201_CREATED,
        name=add_correction_event.__name__,
        summary=f"Add a correction to the history of {label}",
    )
