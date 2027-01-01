# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the lists a club makes for itself (#1439).

``/api/v1/g/{slug}/register/own-lists`` lists and creates them, ``/{id}`` reads, changes and
deletes one, ``/{id}/copy`` copies it and ``/{id}/table`` fills it with the people of today, as the
page, the CSV and the PDF show it. Reading needs ``mitglieder.lesen`` (the registry checks it),
everything else ``mitglieder.bearbeiten``. A list of another club answers 404. A custom field the
member may not see is left out of the choice as well.
"""

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.errors import refusal
from tutti.api.models import (
    BlankText,
    Omittable,
    OptionalText,
    RequestModel,
    ResponseModel,
    Shown,
)
from tutti.db import DbSession
from tutti.models import ListColumnKind, ListGrouping, RegisterOwnList
from tutti.modules.mitglieder import own_lists as service
from tutti.modules.mitglieder.access import ApiRegisterWriteAccess, account_scope
from tutti.modules.mitglieder.fields import MAX_VALUE
from tutti.modules.mitglieder.own_list_table import build_table
from tutti.modules.mitglieder.own_lists import ColumnSpec, OwnListError
from tutti.modules.mitglieder.people import Incomplete

router = APIRouter(prefix="/api/v1/g/{slug}/register/own-lists", tags=["register"])

OwnListSort = Literal[
    "name",
    "-name",
    "number",
    "-number",
    "city",
    "-city",
    "status",
    "-status",
    "age",
    "-age",
    "birthday",
    "-birthday",
]
Age = Annotated[int, Shown(minimum=0, maximum=service.MAX_AGE)]
Month = Annotated[int, Shown(minimum=1, maximum=12)]


class OwnListColumnOut(ResponseModel):
    """A column of a list."""

    kind: ListColumnKind
    field_id: uuid.UUID | None = Field(description="The custom field, only for `field`")
    title: str = Field(description="Heading of the column in the language of the member")


class OwnListOut(ResponseModel):
    """A list the club made: which people, in which order, with which columns; never the people."""

    id: uuid.UUID
    name: str
    description: OptionalText
    columns: list[OwnListColumnOut] = Field(
        description="From left to right, without those the member does not get (see `missing`)"
    )
    search_text: OptionalText = Field(description="Words of the search")
    status_id: uuid.UUID | None
    area_id: uuid.UUID | None
    function_id: uuid.UUID | None
    instrument_id: uuid.UUID | None
    field_id: uuid.UUID | None = Field(
        description="Custom field to filter by; `null` also when the member may not see it"
    )
    field_value: OptionalText = Field(description="The value it must have, in stored notation")
    unguarded: bool = Field(description="Only minors without a guardian")
    incomplete: Incomplete | None = Field(description="Only people who lack something")
    former: bool = Field(description="Also people who left or died")
    age_from: int | None
    age_to: int | None
    birth_month: int | None = Field(
        description='Only people born in this month with the consent "Geburtstag in Listen"'
    )
    sort_mode: str = Field(description="Sort key, a leading `-` reverses")
    group_by: ListGrouping | None
    landscape: bool = Field(description="The PDF across instead of upright")
    missing: list[str] = Field(
        description="What the list names and the member does not get, because it was deleted or is "
        "not theirs to see; one sentence each"
    )
    shows_nobody: bool = Field(
        description="A filter is among `missing`, so the list has no people until it is changed"
    )


class OwnListColumnIn(RequestModel):
    """A column to show."""

    kind: ListColumnKind
    field_id: uuid.UUID | None = Field(None, description="Needed for `field`")
    label: BlankText = Field(
        None, max_length=service.MAX_LABEL, description="Heading, needed for `blank`"
    )


class OwnListPatch(RequestModel):
    """Changes of a list; what is left out stays, `null` takes a filter away."""

    name: Omittable[str] = Field(None, max_length=service.MAX_NAME)
    description: BlankText = Field(None, max_length=service.MAX_DESCRIPTION)
    columns: Omittable[list[OwnListColumnIn]] = Field(
        None, max_length=service.MAX_COLUMNS, description="All columns from left to right"
    )
    search_text: BlankText = Field(None, max_length=service.MAX_QUERY)
    status_id: uuid.UUID | None = None
    area_id: uuid.UUID | None = None
    function_id: uuid.UUID | None = None
    instrument_id: uuid.UUID | None = None
    field_id: uuid.UUID | None = Field(None, description="Together with `field_value`")
    field_value: BlankText = Field(None, max_length=MAX_VALUE)
    unguarded: Omittable[bool] = None
    incomplete: Incomplete | None = Field(
        None, description="`any` and `mandate` need `mitglieder.beitraege`"
    )
    former: Omittable[bool] = None
    age_from: Age | None = None
    age_to: Age | None = None
    birth_month: Month | None = None
    sort_mode: Omittable[OwnListSort] = None
    group_by: ListGrouping | None = None
    landscape: Omittable[bool] = None


class OwnListIn(OwnListPatch):
    """A new list; name and columns are needed, everything else is off when left out."""

    name: str = Field(max_length=service.MAX_NAME)
    columns: list[OwnListColumnIn] = Field(
        max_length=service.MAX_COLUMNS, description="From left to right"
    )


class OwnListGroupOut(ResponseModel):
    """A group of the rows."""

    title: str
    count: int = Field(description="Number of rows; the groups follow each other in `rows`")


class OwnListTableOut(ResponseModel):
    """A list with the people of today, as the page, the CSV and the PDF show it."""

    title: str
    columns: list[str] = Field(description="Column headings")
    rows: list[list[str]] = Field(description="One list of text per row, as long as `columns`")
    groups: list[OwnListGroupOut] = Field(description="Empty without a grouping")
    group_label: OptionalText = Field(description="What the rows are grouped by")
    note: OptionalText = Field(description="What the list leaves out; `null` for nothing")
    missing: list[str] = Field(description="As in the list itself")
    on: date | None = Field(description="The day, today")


def _refuse(error: OwnListError) -> HTTPException:
    """Turns a refused change into the HTTP answer.

    :param error: The error of the service.
    :return: The exception to raise; a 404 carries no text.
    """
    return refusal(error.status, error)


def _found(db: DbSession, ctx: ApiGroupAccess, own_list_id: uuid.UUID) -> RegisterOwnList:
    """Loads a list of the club.

    :param db: Database session.
    :param ctx: Group context.
    :param own_list_id: Id from the path.
    :return: The list.
    :raises HTTPException: 404 for a list of another club.
    """
    try:
        return service.find_list(db, account_scope(ctx), own_list_id)
    except OwnListError as error:
        raise _refuse(error) from error


def _out(db: DbSession, own: RegisterOwnList, viewer: service.ListViewer) -> OwnListOut:
    """Builds the answer for a list.

    :param db: Database session.
    :param own: The list.
    :param viewer: Who reads it.
    :return: The API model without the custom fields the member may not see.
    """
    found = service.findings(db, own, viewer)
    field = service.filter_field(db, own, viewer)
    return OwnListOut(
        id=own.id,
        name=own.name,
        description=own.description,
        columns=[
            OwnListColumnOut(
                kind=column.kind,
                field_id=column.field_id,
                title=service.column_title(column, found),
            )
            for column in found.columns
        ],
        search_text=own.query,
        status_id=own.status_id,
        area_id=own.area_id,
        function_id=own.function_id,
        instrument_id=own.instrument_id,
        field_id=field.id if field else None,
        field_value=own.field_value if field else "",
        unguarded=own.unguarded,
        incomplete=Incomplete(own.incomplete) if own.incomplete else None,
        former=own.former,
        age_from=own.age_from,
        age_to=own.age_to,
        birth_month=own.birth_month,
        sort_mode=own.sort,
        group_by=own.group_by,
        landscape=own.landscape,
        missing=list(found.texts),
        shows_nobody=found.blocked,
    )


def _changes(body: OwnListPatch) -> Mapping[str, Any]:
    """Reads what a request sets.

    :param body: The body.
    :return: The changes for the service.
    """
    changes = body.model_dump(exclude_unset=True, exclude={"columns"})
    # The API has one word for a search text and for an order everywhere
    for name, stored in (("search_text", "query"), ("sort_mode", "sort")):
        if name in changes:
            changes[stored] = changes.pop(name)
    if body.columns is not None:
        changes["columns"] = [
            ColumnSpec(column.kind, column.field_id, column.label or "") for column in body.columns
        ]
    return changes


@router.get("", response_model=list[OwnListOut])
def get_own_lists(ctx: ApiGroupAccess, db: DbSession) -> list[OwnListOut]:
    """Lists what the club made, by name.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :return: The lists.
    """
    viewer = service.viewer_of(ctx)
    return [_out(db, own, viewer) for own in service.all_lists(db, account_scope(ctx))]


@router.post("", response_model=OwnListOut, status_code=status.HTTP_201_CREATED)
def post_own_list(ctx: ApiRegisterWriteAccess, db: DbSession, body: OwnListIn) -> OwnListOut:
    """Makes a list.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param body: Name, columns and filters.
    :return: The list.
    :raises HTTPException: 403 for a filter by missing mandates without the fees right, 409 for a
        name already used or too many lists, 422 for bad input.
    """
    viewer = service.viewer_of(ctx)
    try:
        own = service.create_list(db, account_scope(ctx), _changes(body), viewer)
    except OwnListError as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return _out(db, own, viewer)


@router.get("/{own_list_id}", response_model=OwnListOut)
def get_own_list(ctx: ApiGroupAccess, db: DbSession, own_list_id: uuid.UUID) -> OwnListOut:
    """Reads one list, without its people.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :param own_list_id: Id of the list.
    :return: The list.
    :raises HTTPException: 404 for a list of another club.
    """
    return _out(db, _found(db, ctx, own_list_id), service.viewer_of(ctx))


@router.get("/{own_list_id}/table", response_model=OwnListTableOut)
def get_own_list_table(
    ctx: ApiGroupAccess, db: DbSession, own_list_id: uuid.UUID
) -> OwnListTableOut:
    """Fills a list with the people of today.

    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session.
    :param own_list_id: Id of the list.
    :return: The table; without rows when a filter is missing.
    :raises HTTPException: 404 for a list of another club.
    """
    table = build_table(db, _found(db, ctx, own_list_id), service.viewer_of(ctx))
    return OwnListTableOut(
        title=table.title,
        columns=list(table.columns),
        rows=[list(row) for row in table.rows],
        groups=[OwnListGroupOut(title=title, count=count) for title, count in table.groups],
        group_label=table.group_label,
        note=table.note,
        missing=list(table.missing),
        on=table.on,
    )


@router.patch("/{own_list_id}", response_model=OwnListOut)
def patch_own_list(
    ctx: ApiRegisterWriteAccess, db: DbSession, own_list_id: uuid.UUID, body: OwnListPatch
) -> OwnListOut:
    """Changes a list.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param own_list_id: Id of the list.
    :param body: What to change.
    :return: The list.
    :raises HTTPException: 403 for a filter by missing mandates without the fees right, 404 for a
        list of another club, 409 for a name already used, 422 for bad input.
    """
    own = _found(db, ctx, own_list_id)
    viewer = service.viewer_of(ctx)
    try:
        service.update_list(db, own, _changes(body), viewer)
    except OwnListError as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return _out(db, own, viewer)


@router.post("/{own_list_id}/copy", response_model=OwnListOut, status_code=status.HTTP_201_CREATED)
def post_own_list_copy(
    ctx: ApiRegisterWriteAccess, db: DbSession, own_list_id: uuid.UUID
) -> OwnListOut:
    """Copies a list under a new name ("Kopie von …").

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param own_list_id: Id of the list.
    :return: The copy.
    :raises HTTPException: 404 for a list of another club, 409 for too many lists, 422 when none
        of its columns is left.
    """
    own = _found(db, ctx, own_list_id)
    viewer = service.viewer_of(ctx)
    try:
        copy = service.copy_list(db, own, viewer)
    except OwnListError as error:
        db.rollback()
        raise _refuse(error) from error
    db.commit()
    return _out(db, copy, viewer)


@router.delete("/{own_list_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_own_list(ctx: ApiRegisterWriteAccess, db: DbSession, own_list_id: uuid.UUID) -> Response:
    """Deletes a list; its people stay.

    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session.
    :param own_list_id: Id of the list.
    :return: Empty answer.
    :raises HTTPException: 404 for a list of another club.
    """
    service.delete_list(db, _found(db, ctx, own_list_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
