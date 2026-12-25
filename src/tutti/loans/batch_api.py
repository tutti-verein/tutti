# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON route for issuing several objects of one kind at once (#435), like the page
"Mehrere ausgeben" (``batch_routes.py``).

Every object gets a loan of its own and all of them form one handover, one slip. As with
``POST /inventory/loans/batch`` (#219) it is all or nothing (#1111): when an object of the list
cannot go out, nothing is written and the 422 names each of them in ``problems``. The page lets the
others go instead and shows what stayed; an app sends the list again without those. Both routes
answer with ``LoanBatchOut`` and refuse with ``problems_error``. This one works for every kind.
Rights come from the kind (``loan_kind_for``: 404 without a module that lends it, 403 without its
permission).

The router is registered before the one of ``loans.api``, so ``/loans/batch`` is never read as a
loan id there.
"""

import uuid
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from fastapi import APIRouter, status
from pydantic import Field, model_validator
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.errors import ApiError, refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.conditions import ConditionInput
from tutti.db import DbSession
from tutti.i18n import N_, _
from tutti.loans.api import LoanOut, Units, loan_out
from tutti.loans.kinds import LoanKind
from tutti.loans.many import MAX_MANY, IssueLine, SkippedLine, issue_many
from tutti.loans.service import LoanError, loan_kind_for
from tutti.models import Loan

router = APIRouter(prefix="/api/v1/g/{slug}/loans", tags=["loans"])

# Refusal of a whole batch; ``problems`` names the objects
BATCH_REFUSED = N_("Nichts gespeichert, bei diesen Objekten geht es nicht.")


class LoanManyLineInput(RequestModel):
    """One object of an issue of several objects."""

    object_id: uuid.UUID
    condition: ConditionInput = Field(
        None,
        description="Condition at issue: key (good) or German label (Gut) of the list, case "
        "ignored; any other value is refused with 422",
    )
    quantity: Units = Field(
        1,
        ge=1,
        description="Units of a stock to issue, at most its free units; single objects take only 1",
    )


class LoanManyInput(RequestModel):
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
    issued_on: date | None = Field(None, description="Today when empty, not in the future")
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
        "project or the object in the group that reserved it, otherwise it is one of the problems",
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


class LoanBatchOut(ResponseModel):
    """What an issue or a return of several objects wrote."""

    loans: list[LoanOut] = Field(description="Loans of the objects sent, in their order")
    parts: list[LoanOut] = Field(
        description="Loans of parts that went out or came back with their main object (with_parts)"
    )
    skipped: list[str] = Field(
        description="Parts nobody sent that could not go along, each with the reason"
    )


def problem_list(problems: Iterable[SkippedLine]) -> list[dict[str, Any]]:
    """Describes the objects that stood in the way of a batch, for ``problems`` of a refusal.

    :param problems: Object, label, reason and whether the caller may set a reservation aside.
    :return: One entry per object with ``object_id``, ``label``, ``error`` and ``reserved``.
    """
    return [
        {
            "object_id": str(problem.object_id),
            "label": problem.label,
            "error": problem.reason,
            "reserved": problem.reserved,
        }
        for problem in problems
    ]


def problems_error(
    message: str, problems: Iterable[SkippedLine], fields: Iterable[tuple[str, str]] = ()
) -> ApiError:
    """Refuses a whole batch and names every object that stood in the way.

    :param message: German message for the whole batch.
    :param problems: The objects, see ``problem_list``.
    :param fields: Refused fields of the request as pairs of name and message.
    :return: 422 with ``problems``.
    """
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "invalid",
        message,
        fields=fields,
        more={"problems": problem_list(problems)},
    )


def refused_lines(
    places: Mapping[uuid.UUID, int], problems: Iterable[SkippedLine], line_fields: Mapping[str, str]
) -> list[tuple[str, str]]:
    """Names the fields of the lines that stood in the way (#1271).

    :param places: Place in ``items`` by object; of one sent twice the line that counts.
    :param problems: What was refused, each for an object among them.
    :param line_fields: Fields a line has in the request, by the name a loan has for them.
    :return: Path like ``items.2.quantity`` and reason per object; what concerns every line keeps
        the name of the shared field and is named once.
    """
    named = [
        (
            f"items.{places[problem.object_id]}.{line_fields[problem.field]}"
            if problem.field in line_fields
            else problem.field,
            problem.reason,
        )
        for problem in problems
    ]
    return list(dict.fromkeys(named))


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
def post_loans_many(ctx: ApiGroupAccess, db: DbSession, data: LoanManyInput) -> LoanBatchOut:
    """Issues several objects of one kind to one recipient, one loan each, all or nothing.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param data: Kind, objects with their state and the shared data of the loans.
    :return: The loans written.
    :raises HTTPException: 404 for a kind no module of the group lends, 403 without its
        permission, 422 for wrong shared data or when an object cannot go out; ``detail`` then
        names all of them in ``problems`` and their lines in ``errors``.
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
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    sent = {line.object_id for line in data.items}
    problems = [line for line in result.skipped if line.object_id in sent]
    if problems:
        db.rollback()
        places: dict[uuid.UUID, int] = {}
        for place, line in enumerate(data.items):
            places.setdefault(line.object_id, place)
        same_names = {name: name for name in LoanManyLineInput.model_fields}
        fields = refused_lines(places, problems, same_names)
        raise problems_error(_(BATCH_REFUSED), problems, fields)
    db.commit()
    return LoanBatchOut(
        loans=described(db, ctx, kind, result.loans),
        parts=described(db, ctx, kind, result.parts),
        skipped=[f"{line.label}: {line.reason}" for line in result.skipped],
    )
