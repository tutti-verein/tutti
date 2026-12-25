# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the recurring entries below ``/api/v1/g/{slug}/accounting/setup`` (#1004).

Reading needs ``buchhaltung.lesen`` (checked by the registry), every change
``buchhaltung.buchen``: a recurring entry only makes drafts, nothing is ever booked by itself. One
of another club answers 404.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import (
    AccountingRecurringEntry,
    EntryDirection,
    RecurringRhythm,
    Sphere,
    TaxKey,
)
from tutti.modules.buchhaltung import entries, recurring
from tutti.modules.buchhaltung.access import ApiAccountingWriteAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.entries_api import Amount, EntryLineIn, lines_of
from tutti.modules.buchhaltung.errors import UnknownObjectError

router = APIRouter(
    prefix="/api/v1/g/{slug}/accounting/setup/recurring-entries", tags=["accounting"]
)


# ---- models --------------------------------------------------------------------------------


class RecurringLineOut(ResponseModel):
    """A line every draft of a recurring entry gets."""

    ledger_account_id: uuid.UUID
    ledger_account_number: str
    ledger_account_name: str
    cost_center_id: uuid.UUID | None
    cost_center_code: OptionalText = Field(description="`null` without a cost center")
    cost_center_name: OptionalText = Field(description="`null` without a cost center")
    sphere: Sphere | None = Field(description="`null` for the usual one of the account")
    tax_key: TaxKey | None = Field(
        description="`null` for the usual one of the account on the day of the draft"
    )
    amount: Decimal = Field(description="Gross, may be negative")
    text: OptionalText


class RecurringEntryOut(ResponseModel):
    """A template a draft is made of on every date."""

    id: uuid.UUID
    name: str
    rhythm: RecurringRhythm
    next_on: date = Field(description="Next date a draft is made for")
    ends_on: date | None = Field(description="Last day a draft is made for")
    paused: bool
    ended: bool = Field(description="`true` when no date is left before the end")
    obstacle: OptionalText = Field(
        description="Why no draft can be made although the date has come, `null` otherwise"
    )
    direction: EntryDirection
    amount: Decimal
    money_account_id: uuid.UUID
    money_account_name: str
    transfer_money_account_id: uuid.UUID | None = Field(description="Target of a transfer")
    transfer_money_account_name: OptionalText = Field(description="`null` unless it is a transfer")
    counterparty: OptionalText
    text: OptionalText
    no_document_reason: OptionalText
    lines: list[RecurringLineOut] = Field(description="Empty for a transfer")
    created_at: datetime
    updated_at: datetime


class RecurringEntrySavedOut(RecurringEntryOut):
    """A recurring entry after a change."""

    drafts_created: int = Field(description="Drafts made at once because their date had come")


class RecurringOptional(RequestModel):
    """Fields that may be empty."""

    ends_on: date | None = Field(None, description="Last day a draft is made for")
    transfer_money_account_id: uuid.UUID | None = Field(
        None, description="Required for a transfer, forbidden otherwise"
    )


class RecurringEntryIn(RecurringOptional):
    """A new recurring entry."""

    name: str = Field(min_length=1, max_length=recurring.NAME_LENGTH)
    rhythm: RecurringRhythm
    next_on: date = Field(
        description="First date, at most ten years ahead. On the 31st a shorter month takes its "
        "last day. Once it has come the draft is made at once"
    )
    paused: bool = False
    direction: EntryDirection
    amount: Amount = Field(gt=0)
    money_account_id: uuid.UUID
    counterparty: str = Field("", max_length=200)
    text: str = Field("", max_length=500)
    no_document_reason: str = Field(
        "", max_length=200, description="For a payment that never has a receipt"
    )
    lines: list[EntryLineIn] = Field(
        default_factory=list, max_length=entries.MAX_LINES, description="None for a transfer"
    )


class RecurringEntryPatch(RecurringOptional):
    """Changes of a recurring entry; fields left out stay, `lines` replaces all."""

    name: Omittable[str] = Field(None, min_length=1, max_length=recurring.NAME_LENGTH)
    rhythm: Omittable[RecurringRhythm] = None
    next_on: Omittable[date] = Field(None, description="Not on a locked day")
    paused: Omittable[bool] = Field(
        None, description="`false` goes on with the next date from today, missed ones are left out"
    )
    direction: Omittable[EntryDirection] = None
    amount: Omittable[Amount] = Field(None, gt=0)
    money_account_id: Omittable[uuid.UUID] = None
    counterparty: BlankText = Field(None, max_length=200)
    text: BlankText = Field(None, max_length=500)
    no_document_reason: BlankText = Field(None, max_length=200)
    lines: Omittable[list[EntryLineIn]] = Field(None, max_length=entries.MAX_LINES)


class SkipIn(RequestModel):
    """Leaving a date out."""

    next_on: date = Field(description="The date the client saw; another one by now answers 409")


# Fields of a body that belong to the template, the others to the entry it makes
OWN_FIELDS = ("name", "rhythm", "ends_on", "paused")

# The date is the one of the entry for the service
FIELD_NAMES = {"booked_on": "next_on"}


# ---- helpers -------------------------------------------------------------------------------


def get_recurring(
    recurring_entry_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> AccountingRecurringEntry:
    """Loads the recurring entry of the path from the books of the club.

    :param recurring_entry_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session.
    :return: The template with its lines.
    :raises HTTPException: 404 for one of another club.
    """
    try:
        return recurring.find_recurring(db, account_scope(ctx), recurring_entry_id)
    except UnknownObjectError as error:
        raise not_found() from error


RecurringByPath = Annotated[AccountingRecurringEntry, Depends(get_recurring)]


def recurring_out(row: AccountingRecurringEntry, obstacle: str) -> RecurringEntryOut:
    """Builds a recurring entry for an answer.

    :param row: The template with its lines.
    :param obstacle: Why its date waits.
    :return: The answer.
    """
    target = row.transfer_money_account
    names = ("id", "name", "rhythm", "next_on", "ends_on", "paused", "ended")
    return RecurringEntryOut(
        **{name: getattr(row, name) for name in (*names, *recurring.SHARED_FIELDS)},
        obstacle=obstacle,
        money_account_name=row.money_account.name,
        transfer_money_account_name=target.name if target else "",
        lines=[
            RecurringLineOut(
                ledger_account_id=line.ledger_account_id,
                ledger_account_number=line.ledger_account.number,
                ledger_account_name=line.ledger_account.name,
                cost_center_id=line.cost_center_id,
                cost_center_code=line.cost_center.code if line.cost_center else "",
                cost_center_name=line.cost_center.name if line.cost_center else "",
                sphere=line.sphere,
                tax_key=line.tax_key,
                amount=line.amount,
                text=line.text,
            )
            for line in row.lines
        ],
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _saved(db: DbSession, row: AccountingRecurringEntry, drafts: int) -> RecurringEntrySavedOut:
    """Builds the answer after a change.

    :param db: Database session, committed.
    :param row: The template.
    :param drafts: Drafts made at once.
    :return: The answer.
    """
    row = recurring.find_recurring(db, row.account_id, row.id)
    blocked = recurring.obstacles(db, row.account_id, [row])
    return RecurringEntrySavedOut(
        **recurring_out(row, blocked.get(row.id, "")).model_dump(), drafts_created=drafts
    )


# ---- routes --------------------------------------------------------------------------------


@router.get("")
def list_recurring_api(ctx: ApiGroupAccess, db: DbSession) -> list[RecurringEntryOut]:
    """Lists the recurring entries of the club.

    :param ctx: Group context.
    :param db: Database session.
    :return: Recurring entries by their next date, paused and ended ones last.
    """
    rows = recurring.list_recurring(db, account_scope(ctx))
    blocked = recurring.obstacles(db, account_scope(ctx), rows)
    return [recurring_out(row, blocked.get(row.id, "")) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def add_recurring_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, body: RecurringEntryIn
) -> RecurringEntrySavedOut:
    """Creates a recurring entry, and the drafts whose date has come already.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param body: The recurring entry.
    :return: The new recurring entry; its next date has moved on when drafts were made.
    """
    values = recurring.RecurringValues(
        **{name: getattr(body, name) for name in OWN_FIELDS},
        entry=entries.EntryValues(
            booked_on=body.next_on,
            **{name: getattr(body, name) for name in recurring.SHARED_FIELDS},
            lines=lines_of(body.lines),
        ),
    )
    with api_change(db, names=FIELD_NAMES):
        row, drafts = recurring.create_recurring(db, ctx.group, values, ctx.user)
    return _saved(db, row, drafts)


@router.get("/{recurring_entry_id}")
def get_recurring_api(db: DbSession, row: RecurringByPath) -> RecurringEntryOut:
    """Reads a recurring entry.

    :param db: Database session.
    :param row: Recurring entry of the path.
    :return: The recurring entry.
    """
    return recurring_out(row, recurring.obstacles(db, row.account_id, [row]).get(row.id, ""))


@router.patch("/{recurring_entry_id}")
def patch_recurring_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: RecurringByPath, body: RecurringEntryPatch
) -> RecurringEntrySavedOut:
    """Changes a recurring entry; drafts made before stay as they are.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Recurring entry of the path.
    :param body: The changes.
    :return: The changed recurring entry.
    """
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    if body.lines is not None:
        changes["lines"] = lines_of(body.lines)
    if "next_on" in changes:
        changes["booked_on"] = changes.pop("next_on")
    own = {name: changes.pop(name) for name in OWN_FIELDS if name in changes}
    with api_change(db, names=FIELD_NAMES):
        row, drafts = recurring.update_recurring(
            db,
            ctx.group,
            row.id,
            lambda now: replace(now, **own, entry=replace(now.entry, **changes)),
        )
    return _saved(db, row, drafts)


@router.post("/{recurring_entry_id}/skip")
def skip_recurring_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: RecurringByPath, body: SkipIn
) -> RecurringEntrySavedOut:
    """Leaves the next date of a recurring entry out.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Recurring entry of the path.
    :param body: The date to leave out.
    :return: The recurring entry with the date after it.
    """
    with api_change(db):
        row, drafts = recurring.skip_date(db, ctx.group, row.id, body.next_on)
    return _saved(db, row, drafts)


@router.delete("/{recurring_entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_recurring_api(
    ctx: ApiAccountingWriteAccess, db: DbSession, row: RecurringByPath
) -> Response:
    """Deletes a recurring entry; entries made from it stay.

    :param ctx: Group context with ``buchhaltung.buchen``.
    :param db: Database session.
    :param row: Recurring entry of the path.
    :return: Empty answer.
    """
    with api_change(db):
        recurring.delete_recurring(db, ctx.group, row.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
