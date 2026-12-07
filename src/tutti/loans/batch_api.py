# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for issuing several objects of one kind at once (#435), like the page
"Mehrere ausgeben" (``batch_routes.py``).

Every object gets a loan of its own and all of them form one handover, one slip. An object that
cannot go out is skipped and named in ``skipped``, the others still go; only wrong shared data
(recipient, dates, a membership of another group) or a list where nothing could go out answer
422, and then nothing is written. Unlike ``POST /inventory/loans/batch`` (#219, all or nothing)
this works for every kind. Rights come from the kind (``loan_kind_for``: 404 without a module
that lends it, 403 without its permission).

The router is registered before the one of ``loans.api``, so ``/loans/batch`` is never read as a
loan id there.
"""

import uuid
from datetime import date

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.conditions import ConditionInput
from tutti.db import DbSession
from tutti.i18n import _
from tutti.loans.api import LoanOut, loan_out
from tutti.loans.kinds import LoanKind
from tutti.loans.many import MAX_MANY, NOTHING_ISSUED, IssueLine, SkippedLine, issue_many
from tutti.loans.service import LoanError, loan_kind_for
from tutti.models import Loan

router = APIRouter(prefix="/api/v1/g/{slug}/loans", tags=["loans"])


class LoanManyLineInput(BaseModel):
    """One object of an issue of several objects."""

    object_id: uuid.UUID
    condition: ConditionInput = Field(
        None,
        description="Condition at issue: key (good) or German label (Gut) of the list, case "
        "ignored; any other value is refused with 422",
    )
    quantity: int = Field(
        1,
        ge=1,
        description="Units of a stock to issue, at most its free units; single objects take only 1",
    )


class LoanManyInput(BaseModel):
    """Issuing several objects of one kind to one recipient."""

    kind: str = Field(max_length=64, description="Kind of the objects, e.g. inventar.item")
    recipient: str | None = Field(
        None,
        max_length=200,
        description="Name; matches exactly one member by display name, otherwise free text. "
        "Required without membership_id, ignored with it",
    )
    membership_id: uuid.UUID | None = Field(
        None,
        description="A member of the group who gets everything, also when two members share a "
        "name; the loans keep the current display name",
    )
    contact: str | None = Field(None, max_length=200, description="Only for free-text recipients")
    issued_on: date | None = Field(None, description="Today when empty")
    due_on: date | None = Field(None, description="Planned return, empty for open-ended")
    note: str | None = Field(None, max_length=2000, description="For every loan")
    with_parts: bool = Field(
        False,
        description="Issue the parts of sets with their main objects (#211); a part in the list "
        "as well goes with it once, with its own condition",
    )
    items: list[LoanManyLineInput] = Field(min_length=1, max_length=MAX_MANY)
    override_reservation: bool = Field(
        False,
        description="Issue reserved objects too (#453); only for those who may change the "
        "project or the object in the group that reserved it, others stay skipped",
    )

    @model_validator(mode="after")
    def _someone(self) -> "LoanManyInput":
        """Requires a recipient: a name or a membership.

        :return: The input.
        :raises ValueError: Without both.
        """
        if self.membership_id is None and not (self.recipient or "").strip():
            raise ValueError("recipient or membership_id is required")
        return self


class LoanSkippedOut(BaseModel):
    """An object that did not go out."""

    object_id: uuid.UUID
    label: str = Field(
        description="Name of the object; 'Unbekanntes Objekt' for one the group does not see"
    )
    reason: str = Field(description="German reason, e.g. lent already, retired, not found")
    reserved: bool = Field(
        False,
        description="A project reserved it for the period (#453) and the user may override that "
        "with override_reservation; the reason names project and period",
    )


class LoanManyOut(BaseModel):
    """What an issue of several objects wrote."""

    loans: list[LoanOut] = Field(
        description="Loans of the objects sent, in their order; a part sent as well stands "
        "right after its main object"
    )
    parts: list[LoanOut] = Field(
        description="Loans of parts that were not sent and went along with their main object"
    )
    skipped: list[LoanSkippedOut] = Field(
        description="Objects that did not go out, sent ones and parts, each with the reason"
    )


def skipped_out(lines: list[SkippedLine]) -> list[LoanSkippedOut]:
    """Describes the skipped objects for the API.

    :param lines: Skipped objects.
    :return: The models.
    """
    return [
        LoanSkippedOut(
            object_id=line.object_id, label=line.label, reason=line.reason, reserved=line.reserved
        )
        for line in lines
    ]


def described(db: Session, ctx: GroupContext, kind: LoanKind, loans: list[Loan]) -> list[LoanOut]:
    """Describes new loans with the names of their objects.

    :param db: Database session.
    :param ctx: Group context of the API request.
    :param kind: Kind of the objects.
    :param loans: Loans written.
    :return: The models, in the order given.
    """
    labels = kind.describe(db, ctx.group.id, [loan.object_id for loan in loans])
    return [
        loan_out(loan, labels[loan.object_id].label if loan.object_id in labels else None)
        for loan in loans
    ]


@router.post("/batch", status_code=status.HTTP_201_CREATED)
def post_loans_many(ctx: ApiGroupAccess, db: DbSession, data: LoanManyInput) -> LoanManyOut:
    """Issues several objects of one kind to one recipient, one loan each, as far as possible.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param data: Kind, objects with their state and the shared data of the loans.
    :return: The loans written and the objects skipped.
    :raises HTTPException: 404 for a kind no module of the group lends, 403 without its
        permission, 422 for wrong shared data (``detail`` a German text) or when no object could
        go out (``detail`` with ``message`` and ``skipped``).
    """
    kind = loan_kind_for(ctx, data.kind)
    try:
        result = issue_many(
            db,
            ctx,
            kind,
            [IssueLine(line.object_id, line.condition, line.quantity) for line in data.items],
            recipient=data.recipient,
            membership_id=data.membership_id,
            contact=data.contact,
            issued_on=data.issued_on,
            due_on=data.due_on,
            note=data.note,
            with_parts=data.with_parts,
            override_reservation=data.override_reservation,
        )
    except LoanError as error:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    if not result.loans:
        db.rollback()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "message": _(NOTHING_ISSUED).format(done=kind.done),
                "skipped": [line.model_dump(mode="json") for line in skipped_out(result.skipped)],
            },
        )
    db.commit()
    return LoanManyOut(
        loans=described(db, ctx, kind, result.loans),
        parts=described(db, ctx, kind, result.parts),
        skipped=skipped_out(result.skipped),
    )
