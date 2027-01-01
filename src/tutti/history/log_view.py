# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the change log of a group is worded: the entries of its page and the CSV file (#1458).

``history.log`` finds the entries and decides what the reader may see. Page and file word them
here with the same functions as the history of each object, so none of them tells more than it.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

from fastapi import Request, Response
from markupsafe import Markup
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import to_local
from tutti.display_text import shown
from tutti.history.log import LogEntry, LogFilter, log_page, nobody_label, origin_label
from tutti.history.views import EventView, may_see_recipients, page_event, visible_event
from tutti.i18n import _
from tutti.ratelimit import enforce
from tutti.table_file import FORMATS, to_csv

# Entries of one file, the newest; the page and the documentation name the number
MAX_ROWS = 10_000
# Ends of the lines of rendered details
LINE_END = re.compile(r"</(?:p|li)>")


@dataclass(frozen=True)
class ShownEntry:
    """An entry as the page shows it.

    :param entry: The entry.
    :param view: Its event with rendered details.
    :param actor: Who made the change, empty without a person.
    :param nobody: Describes a change without a person, else empty.
    :param origin: Where it was made, empty when that is not known.
    :param module_label: Name of the module.
    :param kind_label: Name of the kind of object.
    """

    entry: LogEntry
    view: EventView
    actor: str
    nobody: str
    origin: str
    module_label: str
    kind_label: str


def shown_entries(ctx: GroupContext, entries: Sequence[LogEntry]) -> list[ShownEntry]:
    """Words the entries of the log.

    :param ctx: Group context.
    :param entries: The entries.
    :return: The entries with rendered details, without recipients the reader may not see.
    """
    kinds = {entry.kind.key: entry.kind for entry in entries}
    recipients = {key: may_see_recipients(ctx, kind) for key, kind in kinds.items()}
    return [
        ShownEntry(
            entry=entry,
            view=page_event(entry.kind, visible_event(entry.event, recipients[entry.kind.key])),
            actor=entry.event.actor_name or "",
            nobody="" if entry.event.actor_name else nobody_label(entry.event),
            origin=origin_label(entry.event.origin),
            module_label=shown(entry.module.label),
            kind_label=shown(entry.kind.label),
        )
        for entry in entries
    ]


def plain_details(details: Markup) -> str:
    """Turns the rendered details of an entry into one line of text.

    :param details: The part of the page with the details.
    :return: Its lines, separated by a semicolon.
    """
    lines = (" ".join(Markup(line).striptags().split()) for line in LINE_END.split(details))
    return "; ".join(line for line in lines if line)


def log_csv(db: Session, ctx: GroupContext, wanted: LogFilter) -> bytes:
    """Writes the filtered log as CSV file, the newest entry first.

    :param db: Database session.
    :param ctx: Group context of the request; the caller checked ``permissions.LOG_READ``.
    :param wanted: The filters.
    :return: The file, at most ``MAX_ROWS`` entries.
    """
    entries = log_page(db, ctx, wanted, offset=0, limit=MAX_ROWS).entries
    rows = []
    for row in shown_entries(ctx, entries):
        at = to_local(row.view.occurred_at)
        rows.append(
            [
                at.date(),
                at.strftime("%H:%M"),
                row.actor or row.nobody,
                row.origin,
                row.module_label,
                row.kind_label,
                row.entry.target.name,
                "" if row.entry.exists else _("nicht mehr vorhanden"),
                row.entry.kind.event_label(row.view.event),
                plain_details(row.view.details),
                row.view.note or "",
            ]
        )
    header = [
        _("Datum"),
        _("Uhrzeit"),
        _("Person"),
        _("Herkunft"),
        _("Modul"),
        _("Art des Objekts"),
        _("Objekt"),
        _("Zustand"),
        _("Ereignis"),
        _("Einzelheiten"),
        _("Notiz"),
    ]
    return to_csv(header, rows)


def log_csv_answer(request: Request, db: Session, ctx: GroupContext, wanted: LogFilter) -> Response:
    """Sends the filtered log as download, for the page and the API.

    :param request: Current request, exports are limited (``RATE_LIMIT_EXPORT``).
    :param db: Database session.
    :param ctx: Group context.
    :param wanted: The filters.
    :return: The file; no cache may keep it.
    :raises HTTPException: 429 after too many exports.
    """
    enforce(request, "export", str(ctx.user.id))
    name = f"Aenderungsprotokoll_{ctx.group.slug}.csv"
    return Response(
        log_csv(db, ctx, wanted),
        media_type=FORMATS["csv"],
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )
