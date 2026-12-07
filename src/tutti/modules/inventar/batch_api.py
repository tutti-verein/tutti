# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for issuing or taking back several items in one request (#219).

The app scans label after label and sends the list once, like the scan page does. All or
nothing: when one item cannot go out or come back, nothing is written and the answer names every
item that failed. The rules are those of a single loan (``loans_api.py``), written by
``batch.py``.
"""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, model_validator

from tutti.conditions import ConditionInput
from tutti.db import DbSession
from tutti.i18n import _
from tutti.loans.api import LoanOut
from tutti.modules.inventar.access import ApiInventoryIssueAccess
from tutti.modules.inventar.batch import (
    ISSUE_MODE,
    MAX_BATCH,
    BatchResult,
    ReturnLine,
    issue_batch,
    return_batch,
)
from tutti.modules.inventar.loans_api import item_kind, loans_out

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class BatchLineInput(BaseModel):
    """One item of a batch."""

    item_id: uuid.UUID
    condition: ConditionInput = Field(
        None,
        description="Only when taking back: state seen at the return, key (good) or German label "
        "(Gut) of the list, any other value 422; also becomes the state of the item for those "
        "who may change it",
    )
    note: str | None = Field(None, max_length=2000, description="Only when taking back")
    quantity: int | None = Field(
        None,
        ge=1,
        description="Units of a stock (#483): to issue, 1 when empty and at most the free units; "
        "to take back, all units of the loan when empty",
    )


class LoanBatchInput(BaseModel):
    """Issuing several items to one recipient, or taking several items back."""

    action: Literal["issue", "return"]
    items: list[BatchLineInput] = Field(min_length=1, max_length=MAX_BATCH)
    recipient: str | None = Field(
        None,
        min_length=1,
        max_length=200,
        description="Required to issue: name; matches exactly one member by display name, "
        "otherwise free text",
    )
    contact: str | None = Field(None, max_length=200, description="Only for free-text recipients")
    issued_on: date | None = Field(None, description="Today when empty")
    due_on: date | None = Field(None, description="Planned return, empty for open-ended")
    condition: ConditionInput = Field(
        None,
        description="Only when issuing: state at issue for every item, key (good) or German "
        "label (Gut) of the list, any other value 422",
    )
    note: str | None = Field(None, max_length=2000, description="Only when issuing")
    returned_on: date | None = Field(None, description="Only when taking back; today when empty")
    with_parts: bool = Field(
        False,
        description="Issue or take back the parts of sets with their main items (#211); a part "
        "in the list as well is not issued twice",
    )
    override_reservation: bool = Field(
        False,
        description="Only when issuing: issue items a project reserved for the period too (#453); "
        "only for those who may change the project or the item, otherwise such an item is one "
        "of the problems",
    )

    @model_validator(mode="after")
    def _recipient_to_issue(self) -> "LoanBatchInput":
        """Requires a recipient for issuing.

        :return: The input.
        :raises ValueError: When issuing without a recipient.
        """
        if self.action == ISSUE_MODE and not (self.recipient or "").strip():
            raise ValueError("recipient is required to issue")
        return self


class LoanBatchOut(BaseModel):
    """What a batch wrote."""

    loans: list[LoanOut] = Field(
        description="Loans of the items sent, in their order; a part that went out or came back "
        "with its main item (with_parts) is in parts instead"
    )
    parts: list[LoanOut] = Field(
        default_factory=list, description="Loans of parts that went out or came back with them"
    )
    skipped: list[str] = Field(
        default_factory=list, description="Parts that could not go out, each with the reason"
    )


def _refused(result: BatchResult) -> HTTPException:
    """Names every item of a batch that failed.

    :param result: The failed batch.
    :return: 422 with ``message`` and ``problems`` (``item_id``, ``label``, ``error``,
        ``reserved`` for an item a project reserved that the user may override, #453).
    """
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        {
            "message": _("Nichts gespeichert, bei diesen Gegenständen geht es nicht."),
            "problems": [
                {
                    "item_id": str(problem.item_id),
                    "label": problem.label,
                    "error": problem.error,
                    "reserved": problem.reserved,
                }
                for problem in result.problems
            ],
        },
    )


@router.post("/loans/batch", status_code=status.HTTP_201_CREATED)
def post_loan_batch(
    data: LoanBatchInput, ctx: ApiInventoryIssueAccess, db: DbSession
) -> LoanBatchOut:
    """Issues several items to one recipient or takes several items back, all or nothing.

    :param data: Action, items and the data of the loans.
    :param ctx: Group context with ``inventar.ausgeben``.
    :param db: Database session of the request.
    :return: The loans written.
    :raises HTTPException: 403 without ``inventar.ausgeben``, 422 with the failing items when one
        cannot go out (unknown, issued already, retired, a quantity above the free units of a
        stock or above 1 for a single item, without a grant, reserved by a project in the period
        without ``override_reservation``) or come back (not issued by this
        group, a stock out to several recipients), or for wrong dates.
    """
    kind = item_kind(ctx)
    if data.action == ISSUE_MODE:
        result = issue_batch(
            db,
            ctx,
            kind,
            [line.item_id for line in data.items],
            recipient=(data.recipient or "").strip(),
            contact=data.contact,
            issued_on=data.issued_on,
            due_on=data.due_on,
            condition=data.condition,
            note=data.note,
            with_parts=data.with_parts,
            quantities={line.item_id: line.quantity for line in data.items if line.quantity},
            override_reservation=data.override_reservation,
        )
    else:
        result = return_batch(
            db,
            ctx,
            kind,
            [
                ReturnLine(line.item_id, line.condition, line.note, line.quantity)
                for line in data.items
            ],
            returned_on=data.returned_on,
            with_parts=data.with_parts,
        )
    if result.problems:
        db.rollback()
        raise _refused(result)
    db.commit()
    return LoanBatchOut(
        loans=loans_out(db, ctx, result.loans),
        parts=loans_out(db, ctx, result.parts),
        skipped=result.skipped,
    )
