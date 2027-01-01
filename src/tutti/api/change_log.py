# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the change log of a group: the changes of all modules in one list (#1458).

``GET …/change-log`` returns the entries page by page, ``GET …/change-log/filters`` what the
filters offer, ``GET …/change-log.csv`` the list as a file. All only read; what the caller may see
is decided in ``history.log``, the same way as for the page of the administration.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from tutti.access import ApiChangeLogAccess
from tutti.api.answers import file_answer
from tutti.api.models import ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.history.log import (
    LogEntry,
    LogFilter,
    log_choices,
    log_page,
)
from tutti.history.log_view import log_csv_answer
from tutti.history.views import EventOut, event_out, may_see_recipients

router = APIRouter(prefix="/api/v1/g/{slug}/change-log", tags=["groups"])


class LogEntryOut(EventOut):
    """One change of an object of a module, with the fields of the history of that object."""

    module: str = Field(description="Key of the module, e.g. `inventar`")
    kind: str = Field(description="Kind of the object, e.g. `inventar.item`")
    kind_label: str = Field(description="Name of the kind in the language of the request")
    object_id: uuid.UUID
    object_name: str | None = Field(
        description="Name of the object; of one that is gone the last name its history knows, "
        "`null` when it knows none"
    )
    object_exists: bool = Field(
        description="`false` when the object is gone or the group no longer sees it"
    )
    object_path: str | None = Field(
        description="Web path of the object below the group, no `/g/{slug}` in front; `null` "
        "when the caller cannot open one"
    )


class ChangeLogPage(PageOut[LogEntryOut]):
    """One page of the change log, newest first; `total` counts what the caller may see."""


class LogChoiceOut(ResponseModel):
    """A value a filter of the change log takes."""

    key: str = Field(description="Value for the filter")
    label: str = Field(description="Name in the language of the request")


class LogKindOut(LogChoiceOut):
    """A kind of object in the change log."""

    module: str = Field(description="Key of its module")


class ChangeLogFiltersOut(ResponseModel):
    """What the filters of the change log offer; only what the caller may see."""

    modules: list[LogChoiceOut]
    kinds: list[LogKindOut]
    events: list[LogChoiceOut]
    people: list[LogChoiceOut]
    origins: list[LogChoiceOut]


def wanted_entries(
    starts_on: Annotated[date | None, Query(description="First day")] = None,
    ends_on: Annotated[date | None, Query(description="Last day")] = None,
    person: Annotated[
        str,
        Query(
            max_length=300,
            description="Who made the change: the id of a user, `name:<name>` for somebody whose "
            "account is gone, `none` for entries without a person",
        ),
    ] = "",
    module: Annotated[str, Query(max_length=64, description="Key of a module")] = "",
    kind: Annotated[str, Query(max_length=64, description="Kind of the object")] = "",
    event: Annotated[str, Query(max_length=32, description="What happened")] = "",
    origin: Annotated[
        Literal["web", "app", "assistant", "none"] | None,
        Query(description="Where it was made, `none` for entries without an origin"),
    ] = None,
) -> LogFilter:
    """Reads the filters of a request; they can be combined.

    :param starts_on: First local day.
    :param ends_on: Last local day.
    :param person: Who made the change.
    :param module: Key of a module.
    :param kind: Kind of the object.
    :param event: Stored event.
    :param origin: Where the change was made.
    :return: The filters.
    """
    return LogFilter(starts_on, ends_on, person, module, kind, event, origin or "")


WantedEntries = Annotated[LogFilter, Depends(wanted_entries)]


@router.get("")
def list_change_log(
    ctx: ApiChangeLogAccess, db: DbSession, paging: Paging, wanted: WantedEntries
) -> ChangeLogPage:
    """Lists the changes of all modules of the group, newest first.

    Only changes of objects whose history the caller may read. A filter for a module, kind or
    person that is unknown or hidden from the caller gives an empty list. The value of `person`
    comes from the filters of this list.

    :param ctx: Group context with ``gruppe.protokoll``.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param wanted: The filters.
    :return: The page.
    """
    result = log_page(db, ctx, wanted, offset=paging.offset, limit=paging.per_page)
    recipients = {entry.kind.key: may_see_recipients(ctx, entry.kind) for entry in result.entries}

    def entry_out(entry: LogEntry) -> LogEntryOut:
        """Describes one entry.

        :param entry: The entry.
        :return: The model.
        """
        return LogEntryOut(
            **event_out(entry.kind, entry.event, recipients[entry.kind.key]).model_dump(),
            module=entry.module.key,
            kind=entry.kind.key,
            kind_label=shown(entry.kind.label),
            object_id=entry.event.object_id,
            object_name=entry.target.name or None,
            object_exists=entry.exists,
            object_path=entry.target.path or None,
        )

    return ChangeLogPage(**paging.of(result.entries, result.total, entry_out))


@router.get(".csv", response_class=Response, responses=file_answer("text/csv"))
def get_change_log_csv(
    request: Request, ctx: ApiChangeLogAccess, db: DbSession, wanted: WantedEntries
) -> Response:
    """Sends the change log as CSV (semicolon, UTF-8 with BOM), with the filters of the list.

    At most the 10,000 newest matching entries; `total` of the list tells how many there are.
    Texts are in the language of the request, days and times are local.

    :param request: Current request.
    :param ctx: Group context with ``gruppe.protokoll``.
    :param db: Database session of the request.
    :param wanted: The filters.
    :return: The file as download.
    """
    return log_csv_answer(request, db, ctx, wanted)


@router.get("/filters")
def list_change_log_filters(ctx: ApiChangeLogAccess, db: DbSession) -> ChangeLogFiltersOut:
    """Lists the values the filters of the change log take.

    :param ctx: Group context with ``gruppe.protokoll``.
    :param db: Database session of the request.
    :return: Modules, kinds, events and people of the changes the caller may see, and the origins.
    """
    choices = log_choices(db, ctx, LogFilter())

    def listed(values: dict[str, str]) -> list[LogChoiceOut]:
        """Lists the values of one filter.

        :param values: Value to name.
        :return: The models in the same order.
        """
        return [LogChoiceOut(key=key, label=label) for key, label in values.items()]

    return ChangeLogFiltersOut(
        modules=listed(choices.modules),
        kinds=[
            LogKindOut(key=key, label=label, module=module)
            for module, kinds in choices.kinds.items()
            for key, label in kinds.items()
        ],
        events=listed(choices.events),
        people=listed(choices.people),
        origins=listed(choices.origins),
    )
