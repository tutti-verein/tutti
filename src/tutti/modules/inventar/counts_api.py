# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of stocktaking ("Inventur", #241) below ``/api/v1/g/{slug}/inventory/counts``.

The same services as the pages (``counts.py``): list and start counts, read one, its entries page
by page, check off entries by id or by a scanned inventory number, finish, retire missing items and
delete an open count. Everything needs ``inventar.schreiben``; a count of another group answers 404,
a change to a finished count 409.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field

from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.input_limits import check_count
from tutti.loans.service import MAX_QUANTITY
from tutti.models import InventoryCount, InventoryCountEntry, ItemCondition
from tutti.modules.inventar.access import ApiInventoryWriteAccess
from tutti.modules.inventar.counts import (
    MAX_ENTRY_IDS,
    CountSummary,
    EntryValues,
    check_entry,
    count_in_group,
    counts_of,
    delete_count,
    entry_in_count,
    entry_state,
    finish_count,
    list_entries,
    lock_count,
    retire_missing,
    scan,
    scope_label,
    start_count,
    summaries,
    summary,
    target,
)
from tutti.modules.inventar.items_api import unprocessable
from tutti.modules.inventar.service import InventoryError
from tutti.modules.inventar.types import AreaKey

router = APIRouter(prefix="/api/v1/g/{slug}/inventory/counts", tags=["inventar"])


class CountSummaryOut(ResponseModel):
    """How far a count is."""

    total: int = Field(description="Entries on the list")
    checked: int
    unchecked: int
    found: int = Field(description="Checked entries with something found")
    missing: int = Field(description="Checked entries with nothing found")
    deviations: int = Field(description="Checked entries whose quantity differs from the target")
    added: int = Field(description="Entries found that were not on the list at the start")


class CountOut(ResponseModel):
    """A count without its entries."""

    id: uuid.UUID
    area: str | None = Field(description="Key of the area, `null` for all")
    location: str | None = Field(description="Location, `null` for all")
    scope: str = Field(description="German description of area and location")
    note: str | None
    started_at: datetime
    started_by_id: uuid.UUID | None
    finished_at: datetime | None = Field(description="`null` while the count is open")
    finished_by_id: uuid.UUID | None
    summary: CountSummaryOut


class CountPage(PageOut[CountOut]):
    """One page of the counts."""


class CountEntryOut(ResponseModel):
    """One item of a count."""

    id: uuid.UUID
    item_id: uuid.UUID | None = Field(description="`null` once the item was deleted")
    number: str = Field(description="Inventory number at the start")
    name: str
    unit: str
    single: bool = Field(description="Single item: found (1) or missing (0); else a stock")
    listed: bool = Field(
        description="On the list from the start; `false` for an item found and added later"
    )
    expected_quantity: int = Field(
        description="Units that should be there: at the start, once checked at that moment. "
        "0 for an item not on the list at first and while every unit of a stock is out"
    )
    counted_quantity: int | None = Field(description="`null` until checked, 0 for missing")
    state: Literal["open", "found", "missing", "deviation"]
    condition: ItemCondition | None = Field(description="Condition seen, written when finished")
    note: str | None
    checked_at: datetime | None
    checked_by_id: uuid.UUID | None


class CountEntryPage(PageOut[CountEntryOut]):
    """One page of the entries of a count, by inventory number."""


@dataclass(frozen=True)
class EntryFilter:
    """Which entries of a count a request asks for.

    :param state: Only entries in this state.
    :param inventory_number: Only the entry with this number.
    """

    state: Annotated[
        Literal["open", "found", "missing", "deviation"] | None,
        Query(
            description="Only these entries: `open` not checked yet, `found` something was found, "
            "`missing` nothing was found, `deviation` the quantity differs from the target "
            "(missing ones too)"
        ),
    ] = None
    inventory_number: Annotated[
        str | None,
        Query(max_length=300, description="Only this inventory number, case does not matter"),
    ] = None


class CountInput(RequestModel):
    """A new count."""

    area: AreaKey | None = Field(None, description="Key of an area, `null` for all")
    location: str | None = Field(
        None, max_length=200, description="Location as on the items (case does not matter)"
    )
    note: str | None = Field(None, max_length=5000)


class CountEntryPatch(RequestModel):
    """Result of an entry; only the fields sent change."""

    counted_quantity: Annotated[int, Shown(maximum=MAX_QUANTITY)] | None = Field(
        None, ge=0, description="0 for missing, `null` undoes the check; single items 0 or 1"
    )
    condition: ItemCondition | None = None
    note: str | None = Field(None, max_length=5000)


class CountScanInput(RequestModel):
    """An inventory number, as scanned or typed, or a scanned QR code."""

    inventory_number: str = Field(
        min_length=1,
        max_length=300,
        description="Inventory number, or the address of a scanned QR code (short link) or its "
        "code alone, of an own item (#217)",
    )


class CountScanOut(ResponseModel):
    """What a scan did."""

    outcome: Literal["found", "added", "already", "quantity"] = Field(
        description="`found` checked off, `added` not on the list and added, `already` checked "
        "before (unchanged), `quantity` a stock whose quantity is still to be entered"
    )
    entry: CountEntryOut


class CountFinishInput(RequestModel):
    """Options of finishing."""

    adopt_quantities: bool = Field(
        False, description="Whether stocks change by what the count found too many or too few"
    )


class CountRetireInput(RequestModel):
    """Missing entries whose items are retired."""

    entry_ids: Annotated[list[uuid.UUID], Shown(max_items=MAX_ENTRY_IDS)] | None = Field(
        None, description="`null` for all missing entries"
    )


class CountRetireProblemOut(ResponseModel):
    """A missing item that could not be retired."""

    entry_id: uuid.UUID
    message: str


class CountRetireOut(ResponseModel):
    """Result of retiring missing items."""

    retired: list[uuid.UUID] = Field(description="Entries whose item was retired")
    problems: list[CountRetireProblemOut] = Field(
        description="Entries whose item could not be retired (issued, moved)"
    )


def count_out(count: InventoryCount, figures: CountSummary) -> CountOut:
    """Converts a count without its entries.

    :param count: The count.
    :param figures: How far it is, from ``summary`` or ``summaries``.
    :return: The answer.
    """
    return CountOut(
        id=count.id,
        area=count.area,
        location=count.location,
        scope=scope_label(count),
        note=count.note,
        started_at=count.started_at,
        started_by_id=count.started_by_id,
        finished_at=count.finished_at,
        finished_by_id=count.finished_by_id,
        summary=CountSummaryOut(
            total=figures.total,
            checked=figures.checked,
            unchecked=figures.unchecked,
            found=figures.found,
            missing=figures.missing,
            deviations=figures.deviations,
            added=figures.added,
        ),
    )


def entry_out(entry: InventoryCountEntry) -> CountEntryOut:
    """Converts an entry.

    :param entry: The entry.
    :return: The answer.
    """
    return CountEntryOut(
        id=entry.id,
        item_id=entry.item_id,
        number=entry.number,
        name=entry.name,
        unit=entry.unit,
        single=entry.single,
        listed=entry.listed,
        expected_quantity=target(entry),
        counted_quantity=entry.counted_quantity,
        state=entry_state(entry),  # type: ignore[arg-type]
        condition=entry.condition,
        note=entry.note,
        checked_at=entry.checked_at,
        checked_by_id=entry.checked_by_id,
    )


def get_count(count_id: uuid.UUID, ctx: ApiInventoryWriteAccess, db: DbSession) -> InventoryCount:
    """Loads the count of the path from the group.

    :param count_id: Id from the path.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :return: The count.
    :raises HTTPException: 404 for a count of another group.
    """
    try:
        return count_in_group(db, ctx.group, count_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


CountByPath = Annotated[InventoryCount, Depends(get_count)]


@router.get("")
def list_counts(ctx: ApiInventoryWriteAccess, db: DbSession, paging: Paging) -> CountPage:
    """Lists the counts of the group, open ones first, then the newest.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param paging: The page.
    :return: The counts without entries.
    """
    counts = counts_of(db, ctx.group)
    figures = summaries(db, paging.slice(counts))
    return CountPage(**paging.cut(counts, lambda count: count_out(count, figures[count.id])))


@router.post("", status_code=status.HTTP_201_CREATED)
def post_count(ctx: ApiInventoryWriteAccess, db: DbSession, data: CountInput) -> CountOut:
    """Starts a count with the own items in use of an area and/or location.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param data: Area, location and remark.
    :return: The count.
    :raises HTTPException: 422 for an unknown area or when nothing is to count.
    """
    try:
        count = start_count(db, ctx.group, ctx.user.id, data.area, data.location, data.note)
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return count_out(count, summary(db, count))


@router.get("/{count_id}")
def get_count_route(db: DbSession, count: CountByPath) -> CountOut:
    """Reads a count; its entries come from ``/entries``.

    :param db: Database session of the request.
    :param count: Count from the path.
    :return: The count.
    """
    return count_out(count, summary(db, count))


@router.get("/{count_id}/entries")
def get_entries(
    db: DbSession, count: CountByPath, wanted: Annotated[EntryFilter, Depends()], paging: Paging
) -> CountEntryPage:
    """Lists the entries of a count by inventory number.

    :param db: Database session of the request.
    :param count: Count from the path.
    :param wanted: State and inventory number to look for.
    :param paging: The page.
    :return: The entries.
    """
    rows, total = list_entries(
        db,
        count,
        wanted.state or "all",
        wanted.inventory_number,
        limit=paging.per_page,
        offset=paging.offset,
    )
    return CountEntryPage(**paging.of(rows, total, entry_out))


@router.get("/{count_id}/entries/{count_entry_id}")
def get_entry(db: DbSession, count: CountByPath, count_entry_id: uuid.UUID) -> CountEntryOut:
    """Reads one entry of a count.

    :param db: Database session of the request.
    :param count: Count from the path.
    :param count_entry_id: Entry from the path, of this count.
    :return: The entry.
    :raises HTTPException: 404 for an entry of another count.
    """
    try:
        return entry_out(entry_in_count(db, count, count_entry_id))
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


@router.delete("/{count_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_count(db: DbSession, count: CountByPath) -> Response:
    """Deletes an open count started by mistake.

    :param db: Database session of the request.
    :param count: Count from the path.
    :return: Empty answer.
    :raises HTTPException: 409 for a finished count.
    """
    try:
        delete_count(db, count)
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{count_id}/entries/{count_entry_id}")
def patch_entry(
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    count_entry_id: uuid.UUID,
    data: CountEntryPatch,
) -> CountEntryOut:
    """Writes the result of an entry; fields not sent keep their value.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param count_entry_id: Entry from the path, of this count.
    :param data: The fields to change.
    :return: The entry.
    :raises HTTPException: 404 for an entry of another count, 409 for a finished count, 422 for a
        quantity a single item cannot have.
    """
    lock_count(db, count)
    try:
        entry = entry_in_count(db, count, count_entry_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    sent = data.model_fields_set
    counted = data.counted_quantity if "counted_quantity" in sent else entry.counted_quantity
    values = EntryValues(
        counted,
        data.condition,
        data.note,
        keep_condition="condition" not in sent,
        keep_note="note" not in sent,
        recounted="counted_quantity" in sent,
    )
    try:
        check_entry(db, entry, values, ctx.user.id)
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return entry_out(entry)


@router.post("/{count_id}/scan")
def scan_route(
    ctx: ApiInventoryWriteAccess, db: DbSession, count: CountByPath, data: CountScanInput
) -> CountScanOut:
    """Checks off an entry by a scanned or typed inventory number.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param data: The inventory number.
    :return: What happened, and the entry.
    :raises HTTPException: 409 for a finished count, 422 for a number that is no own item in use.
    """
    try:
        entry, outcome = scan(db, count, data.inventory_number, ctx.user.id)
    except InventoryError as error:
        db.rollback()
        if error.field == "number":
            error.field = "inventory_number"
        raise unprocessable(error) from error
    db.commit()
    return CountScanOut(outcome=outcome, entry=entry_out(entry))  # type: ignore[arg-type]


@router.post("/{count_id}/finish")
def finish_route(
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    count: CountByPath,
    data: CountFinishInput | None = None,
) -> CountOut:
    """Finishes a count and writes the results to the items.

    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param count: Count from the path.
    :param data: Options, all off when empty.
    :return: The finished count.
    :raises HTTPException: 409 when it is finished already.
    """
    options = data or CountFinishInput()
    try:
        finish_count(db, count, ctx.user.id, options.adopt_quantities)
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return count_out(count, summary(db, count))


@router.post("/{count_id}/retire")
def retire_route(
    db: DbSession, count: CountByPath, data: CountRetireInput | None = None
) -> CountRetireOut:
    """Retires the items of missing entries of a finished count.

    :param db: Database session of the request.
    :param count: Count from the path.
    :param data: The entries, all missing ones when empty.
    :return: Retired entries and those that could not be retired.
    :raises HTTPException: 409 while the count is open, 422 for an id that is no missing entry.
    """
    wanted = set(data.entry_ids) if data and data.entry_ids is not None else None
    check_count("entry_ids", len(wanted or ()), MAX_ENTRY_IDS)
    try:
        retired, problems = retire_missing(db, count, wanted)
    except InventoryError as error:
        db.rollback()
        raise unprocessable(error) from error
    db.commit()
    return CountRetireOut(
        retired=[entry.id for entry in retired],
        problems=[
            CountRetireProblemOut(entry_id=problem.entry.id, message=problem.message)
            for problem in problems
        ],
    )
