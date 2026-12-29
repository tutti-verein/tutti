# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of what members owe, below ``/api/v1/g/{slug}/register`` (#720).

``/fee-charges`` lists the charges of the closed runs with their sum; ``…/payments`` writes down
that some were paid by transfer or in cash, ``…/{fee_charge_id}/waiver`` that the club does without
one (#1225), ``…/bank-matches`` suggests transactions of the
statement for it when the club keeps its books in Tutti. ``/people/{person_id}/fee-account`` shows
the same for one person by year. Everything needs ``mitglieder.beitraege``.
"""

import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from pydantic import Field

from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.models import FeeChargeStatus, PaymentMethod, RegisterFeeCharge
from tutti.modules.mitglieder import fee_charges as service
from tutti.modules.mitglieder.access import ApiRegisterFeesAccess, account_scope
from tutti.modules.mitglieder.fee_entities import entity_names
from tutti.modules.mitglieder.fee_runs_api import fee_change
from tutti.modules.mitglieder.fees_api import get_person

router = APIRouter(prefix="/api/v1/g/{slug}/register/fee-charges", tags=["register"])
account_router = APIRouter(
    prefix="/api/v1/g/{slug}/register/people/{person_id}/fee-account", tags=["register"]
)
# Longest search text
MAX_SEARCH = 100


class FeeChargeOut(ResponseModel):
    """What somebody owes or paid."""

    id: uuid.UUID
    fee_run_id: uuid.UUID | None = Field(description="Run that charged it")
    books_id: uuid.UUID = Field(
        description="Books of the legal entity the money is owed to, for the club itself the id of "
        "the account"
    )
    legal_entity: str = Field(description="Name of that legal entity")
    payer_person_id: uuid.UUID | None = Field(description="`null` once the person was deleted")
    payer_name: str
    payer_number: str
    person_id: uuid.UUID | None = Field(description="Who the fee is for")
    person_name: str
    title: str = Field(description="Name of the fee kind when it was charged")
    fee_kind_id: uuid.UUID | None = Field(description="`null` for the fee of a returned debit")
    starts_on: date | None = Field(description="First day of the period it is for")
    ends_on: date | None = Field(description="Last day of that period")
    due_on: date
    amount: Decimal
    status: FeeChargeStatus
    to_collect: bool = Field(description="Whether the next run collects it by direct debit")
    paid_on: date | None
    paid_via: PaymentMethod | None
    waived_on: date | None = Field(description="Day the club did without it, only for `waived`")
    waive_reason: OptionalText = Field(
        description="Why, only for `waived`; empty once the person was deleted or their data erased"
    )


class FeeChargesOut(PageOut[FeeChargeOut]):
    """A page of charges, by payer and due day."""

    amount: Decimal = Field(description="Sum of all matching charges in euros")


class FeeChargePatch(RequestModel):
    """Changes of an open charge."""

    to_collect: bool = Field(description="Whether the next run collects it by direct debit")


class FeeWaiverIn(RequestModel):
    """Why the club does without an open charge."""

    reason: str = Field(min_length=1, max_length=service.MAX_REASON)


class FeePaymentIn(RequestModel):
    """Open charges that were paid by transfer or in cash."""

    fee_charge_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    paid_on: date | None = Field(
        None, description="Day the money came; needed without `bank_transaction_id`"
    )
    method: PaymentMethod = Field(PaymentMethod.TRANSFER, description="`transfer` or `cash`")
    bank_transaction_id: uuid.UUID | None = Field(
        None, description="Transaction of the statement of exactly the same amount"
    )


class FeeMatchOut(ResponseModel):
    """A transaction of the statement that seems to pay charges."""

    bank_transaction_id: uuid.UUID
    booked_on: date
    amount: Decimal
    counterparty: str
    purpose: str
    charges: list[FeeChargeOut]


class FeeAccountYearOut(ResponseModel):
    """What a person paid and owes in a calendar year."""

    year: int
    paid: Decimal
    open: Decimal
    waived: Decimal = Field(description="What the club did without")
    charges: list[FeeChargeOut] = Field(
        description="Also what others pay for the person, which the sums leave out"
    )


def charge_out(names: Mapping[uuid.UUID, str], charge: RegisterFeeCharge) -> FeeChargeOut:
    """Builds the answer for a charge.

    :param names: Names of the legal entities by their books, read once for the whole answer.
    :param charge: The charge.
    :return: The answer.
    """
    return FeeChargeOut(
        id=charge.id,
        fee_run_id=charge.run_id,
        books_id=charge.books_id,
        legal_entity=names[charge.books_id],
        payer_person_id=charge.payer_person_id,
        payer_name=charge.payer_name,
        payer_number=charge.payer_number,
        person_id=charge.person_id,
        person_name=charge.person_name,
        title=charge.title,
        fee_kind_id=charge.fee_kind_id,
        starts_on=charge.period_from,
        ends_on=charge.period_to,
        due_on=charge.due_on,
        amount=charge.amount,
        status=charge.status,
        to_collect=charge.to_collect,
        paid_on=charge.paid_on,
        paid_via=charge.paid_via,
        waived_on=charge.waived_on,
        waive_reason=charge.waive_reason,
    )


@router.get("", response_model=FeeChargesOut)
def list_fee_charges(
    ctx: ApiRegisterFeesAccess,
    db: DbSession,
    paging: Paging,
    status: FeeChargeStatus | None = None,  # noqa: A002 - the name of the parameter
    fee_run_id: Annotated[
        uuid.UUID | None, Query(description="Only what this run charged or collected")
    ] = None,
    books_id: Annotated[
        uuid.UUID | None, Query(description="Only what is owed to the legal entity of these books")
    ] = None,
    q: Annotated[
        str, Query(max_length=MAX_SEARCH, description="Part of a name or a member number")
    ] = "",
) -> FeeChargesOut:
    """Lists what members owe or paid.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param paging: The page.
    :param status: Only charges of this state.
    :param fee_run_id: Only those of a run.
    :param books_id: Only those of a legal entity.
    :param q: Part of a name or number.
    :return: The charges and their sum.
    """
    rows, total, amount = service.list_charges(
        db,
        account_scope(ctx),
        status=status,
        run_id=fee_run_id,
        books_id=books_id,
        search=q,
        limit=paging.per_page,
        offset=paging.offset,
    )
    names = entity_names(db, account_scope(ctx))
    return FeeChargesOut(
        **paging.of(rows, total, lambda row: charge_out(names, row)), amount=amount
    )


@router.get("/bank-matches", response_model=list[FeeMatchOut])
def list_fee_bank_matches(ctx: ApiRegisterFeesAccess, db: DbSession) -> list[FeeMatchOut]:
    """Suggests transactions of the statement that pay open charges; nothing is written down.

    :param ctx: Group context with ``mitglieder.beitraege``; the member also has to read the books.
    :param db: Database session.
    :return: The suggestions of the last year, none while the club keeps no books in Tutti.
    """
    names = entity_names(db, account_scope(ctx))
    return [
        FeeMatchOut(
            bank_transaction_id=each.payment.id,
            booked_on=each.payment.booked_on,
            amount=each.payment.amount,
            counterparty=each.payment.counterparty,
            purpose=each.payment.purpose,
            charges=[charge_out(names, charge) for charge in each.charges],
        )
        for each in service.matches(db, ctx)
    ]


@router.post("/payments", response_model=list[FeeChargeOut], status_code=status.HTTP_201_CREATED)
def record_fee_payment(
    ctx: ApiRegisterFeesAccess, db: DbSession, body: FeePaymentIn
) -> list[FeeChargeOut]:
    """Writes down that open charges were paid by transfer or in cash.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param body: The charges and how they were paid.
    :return: The charges.
    :raises HTTPException: 404, 409 when one is paid or waived already or the transaction paid
        something else, 422 for a wrong day, way or amount.
    """
    with fee_change(db):
        charges = service.record_payment(
            db,
            ctx,
            body.fee_charge_ids,
            paid_on=body.paid_on,
            method=body.method,
            transaction_id=body.bank_transaction_id,
        )
    names = entity_names(db, account_scope(ctx))
    return [charge_out(names, each) for each in charges]


@router.patch("/{fee_charge_id}", response_model=FeeChargeOut)
def update_fee_charge(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_charge_id: uuid.UUID, body: FeeChargePatch
) -> FeeChargeOut:
    """Decides whether the next run collects an open charge.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_charge_id: Id of the charge.
    :param body: Whether to collect it.
    :return: The charge.
    :raises HTTPException: 404, 409 when it is paid or waived or the payer does not pay by direct
        debit.
    """
    with fee_change(db):
        charge = service.set_to_collect(db, account_scope(ctx), fee_charge_id, body.to_collect)
    return charge_out(entity_names(db, charge.account_id), charge)


@router.delete("/{fee_charge_id}/payment", status_code=status.HTTP_204_NO_CONTENT)
def undo_fee_payment(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_charge_id: uuid.UUID
) -> Response:
    """Opens a charge again whose payment was written down by mistake.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_charge_id: Id of the charge.
    :return: Empty answer.
    :raises HTTPException: 404, 409 when it is not paid or was collected by a direct debit.
    """
    with fee_change(db):
        service.undo_payment(db, ctx, fee_charge_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{fee_charge_id}/waiver", response_model=FeeChargeOut, status_code=status.HTTP_201_CREATED
)
def waive_fee_charge(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_charge_id: uuid.UUID, body: FeeWaiverIn
) -> FeeChargeOut:
    """Does without an open charge; it is settled and no run collects it.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_charge_id: Id of the charge.
    :param body: The reason.
    :return: The charge.
    :raises HTTPException: 404, 409 when it is paid, collected or waived already, 422 without a
        reason.
    """
    with fee_change(db):
        charge = service.waive_charge(db, ctx, fee_charge_id, body.reason)
    return charge_out(entity_names(db, charge.account_id), charge)


@router.delete("/{fee_charge_id}/waiver", status_code=status.HTTP_204_NO_CONTENT)
def undo_fee_waiver(
    ctx: ApiRegisterFeesAccess, db: DbSession, fee_charge_id: uuid.UUID
) -> Response:
    """Opens a waived charge again; no run collects it before `to_collect` is set.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param fee_charge_id: Id of the charge.
    :return: Empty answer.
    :raises HTTPException: 404, 409 when it is not waived.
    """
    with fee_change(db):
        service.undo_waiver(db, ctx, fee_charge_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@account_router.get("", response_model=list[FeeAccountYearOut])
def get_person_fee_account(
    ctx: ApiRegisterFeesAccess, db: DbSession, person_id: uuid.UUID
) -> list[FeeAccountYearOut]:
    """Shows what a person owed and paid, the latest year first.

    :param ctx: Group context with ``mitglieder.beitraege``.
    :param db: Database session.
    :param person_id: Id of the person.
    :return: One entry per year with a charge.
    :raises HTTPException: 404 for an unknown person or one of another club.
    """
    person = get_person(ctx, db, person_id)
    names = entity_names(db, person.account_id)
    return [
        FeeAccountYearOut(
            year=each.year,
            paid=each.paid,
            open=each.open,
            waived=each.waived,
            charges=[charge_out(names, charge) for charge in each.charges],
        )
        for each in service.person_account(db, person)
    ]
