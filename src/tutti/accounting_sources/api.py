# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route that tells what became of purchases in the books (#697).

``GET /api/v1/g/{slug}/accounting-status`` answers for the group that made the purchase, which is
often not the one that keeps the books. Whoever may edit the purchase sees its state; number,
entry and reason of a rejection only come for members who may read the books.
"""

import uuid
from datetime import date
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.accounting_sources.kinds import SourceStatus
from tutti.accounting_sources.service import source_of, states_of, switched_on
from tutti.api.models import OptionalText, ResponseModel
from tutti.db import DbSession
from tutti.groups.routes import not_found

MAX_SOURCES = 200

router = APIRouter(prefix="/api/v1/g/{slug}/accounting-status", tags=["groups"])


class SourceKind(StrEnum):
    """Objects of the modules that cost or bring money."""

    SCORE_SET = "noten.score_set"
    ITEM = "inventar.item"
    MAINTENANCE = "inventar.maintenance"
    CASH_REGISTER = "organisation.cash_register"
    FEE_RUN = "mitglieder.fee_run"


class Missing(StrEnum):
    """What a purchase lacks for a proposal."""

    AMOUNT = "amount"
    DAY = "day"


class SourceStatusOut(ResponseModel):
    """What became of one purchase."""

    source_id: uuid.UUID
    status: SourceStatus = Field(
        description="`none`: no proposal, e.g. too old or without amount or day"
    )
    missing: Missing | None = Field(description="What the purchase lacks to be proposed")
    booked_on: date | None = Field(description="Day of the payment, only with `booked`")
    number: OptionalText = Field(description="Number of the entry, only with `buchhaltung.lesen`")
    entry_id: uuid.UUID | None = Field(description="Only with `buchhaltung.lesen`")
    proposal_id: uuid.UUID | None = Field(description="Only with `buchhaltung.lesen`")
    reason: OptionalText = Field(description="Why it was rejected, only with `buchhaltung.lesen`")
    path: OptionalText = Field(
        description="Page of entry or proposal on this server, only with `buchhaltung.lesen`"
    )


class AccountingStatusOut(ResponseModel):
    """The purchases asked for."""

    keeps_books: bool = Field(description="`false` when the club does not use the bookkeeping")
    sources: list[SourceStatusOut] = Field(
        description="In the order asked for; objects the group does not have are left out"
    )


@router.get("")
def accounting_status(
    ctx: ApiGroupAccess,
    db: DbSession,
    kind: SourceKind,
    source_ids: Annotated[list[uuid.UUID], Query(min_length=1, max_length=MAX_SOURCES)],
) -> AccountingStatusOut:
    """Tells what became of purchases, repairs and the like of the group in the books of the club.

    :param ctx: Group context of the Bearer token's user.
    :param db: Database session.
    :param kind: What the ids are of.
    :param source_ids: Up to 200 ids.
    :return: Their states.
    :raises HTTPException: 404 when the group has the module of the kind off, 403 for a member who
        may not edit such objects.
    """
    source = source_of(kind.value)
    if source is None or not switched_on(ctx.group, source):
        raise not_found()
    if not ctx.can(source.permission):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    found = states_of(db, ctx, kind.value, source_ids)
    if found is None:
        return AccountingStatusOut(keeps_books=False, sources=[])
    return AccountingStatusOut(
        keeps_books=True,
        sources=[
            SourceStatusOut(
                source_id=each,
                missing=Missing(found[each].missing) if found[each].missing else None,
                path=found[each].url,
                **vars(found[each].state),
            )
            for each in dict.fromkeys(source_ids)
            if each in found
        ],
    )
