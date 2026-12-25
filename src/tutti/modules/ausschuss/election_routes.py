# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages "Wahlen fällig" and "Ämterchronik" of the committee (#753), below ``/g/{slug}/committee``.

Both are everyday pages of the module menu and open with the read permission of the module (the
registry checks it, 403 without). "Wahlen fällig" lists what the next general meeting has to decide
by a cut-off day: seats whose term ends by then, by-elections and acting seats, and offices that
miss people. The cut-off is the setting "next general meeting", ``?cutoff=`` overrides it for a
look at another day. "Ämterchronik" tells who held which office when, ended seats included, and can
be filtered by office and person. Both show the hints on the offices; the one about missing roles
is left to the setup page, because it tells about roles. Nothing here changes data.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.clock import today
from tutti.db import DbSession
from tutti.forms import day_or_none
from tutti.modules.ausschuss.access import TEMPLATES
from tutti.modules.ausschuss.history_text import APPOINTMENT_LABELS, SEAT_KIND_LABELS
from tutti.modules.ausschuss.office_views import (
    INTERIM_KINDS,
    chronicle_groups,
    elections_view,
    members_in_chronicle,
)
from tutti.modules.ausschuss.offices import (
    CutoffSource,
    elections_due,
    office_hints,
    office_history,
    offices_of,
)
from tutti.modules.ausschuss.seats import holds_on
from tutti.modules.ausschuss.setup_forms import committee_path
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


@router.get("/elections", response_class=HTMLResponse)
def elections_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    cutoff: Annotated[str, Query(max_length=10)] = "",
) -> HTMLResponse:
    """Shows the seats and places that are up for election by a cut-off day.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param cutoff: Day of the general meeting, ``YYYY-MM-DD``; empty or unreadable takes the
        setting, else a year from today.
    :return: Rendered page.
    """
    due = elections_due(db, ctx.group, day_or_none(cutoff.strip()))
    shared = getattr(request.app.state, "shared", None)
    return templates.TemplateResponse(
        request,
        "ausschuss/elections.html",
        {
            "ctx": ctx,
            "base": committee_path(ctx),
            "view": elections_view(db, due),
            "from_setting": due.source is CutoffSource.SETTING,
            "from_default": due.source is CutoffSource.DEFAULT,
            "kind_labels": SEAT_KIND_LABELS,
            "interim_kinds": INTERIM_KINDS,
            "hints": office_hints(db, ctx.group, shared, with_roles=False),
            "can_setup": ctx.can(TEMPLATES),
        },
    )


@router.get("/office-history", response_class=HTMLResponse)
def office_history_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    office: Annotated[str, Query(max_length=40)] = "",
    person: Annotated[str, Query(max_length=40)] = "",
) -> HTMLResponse:
    """Shows who held which office when, by office, ended seats included.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :param office: Only this office (an id); an unreadable one shows all.
    :param person: Only this member (a membership id); an unreadable one shows all.
    :return: Rendered page.
    """
    offices = offices_of(db, ctx.group)
    everyone = office_history(db, ctx.group)
    entries = office_history(
        db, ctx.group, office_id=_known_id(office), membership_id=_known_id(person)
    )
    return templates.TemplateResponse(
        request,
        "ausschuss/office_history.html",
        {
            "ctx": ctx,
            "base": committee_path(ctx),
            "groups": chronicle_groups(entries, offices),
            "offices": offices,
            "people": members_in_chronicle(db, everyone),
            "office_filter": _known_id(office),
            "person_filter": _known_id(person),
            "total": len(everyone),
            "kind_labels": SEAT_KIND_LABELS,
            "appointment_labels": APPOINTMENT_LABELS,
            "interim_kinds": INTERIM_KINDS,
            "in_office": {entry.seat.id for entry in entries if holds_on(entry.seat, today())},
        },
    )


def _known_id(value: str) -> uuid.UUID | None:
    """Reads an id from a filter; a text that is no id means no filter.

    :param value: Text of the query.
    :return: The id, ``None`` for an empty or unreadable text.
    """
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        return None
