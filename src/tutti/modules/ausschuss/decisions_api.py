# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the decisions of the committee, the decision book (#597).

Below ``/api/v1/g/{slug}/committee``: ``GET /decisions`` and ``GET /decisions.csv`` (the decision
book with search, year, rubric and amount), ``POST /items/{committee_item_id}/decisions`` and
``PATCH|DELETE /decisions/{decision_id}``. Reading needs the read permission of the module
(checked by the registry), writing ``ausschuss.schreiben`` (403 without). An object of another
group, and a decision of a confidential item without ``ausschuss.vertraulich``, answers 404 and
is missing from every list and from the CSV; a value that breaks a rule answers 422, closed minutes
409. A decision gets its number (`2026-007`) when the minutes are closed, before that `number` is
``null``. A decision may replace or revoke earlier ones (``replaces``); both sides point at each
other (``replaces`` and ``replaced_by``), which also works after the minutes are closed.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    CommitteeDecision,
    CommitteeSection,
    DecisionKind,
    DecisionResult,
    Majority,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, TEMPLATES, ApiCommitteeWriteAccess
from tutti.modules.ausschuss.api import not_found, refused
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError
from tutti.modules.ausschuss.decisions import (
    CastingVote,
    DecisionAssembly,
    DecisionRow,
    DecisionValues,
    create_decision,
    decision_number,
    decisions_csv,
    delete_decision,
    list_decisions,
    replaces_of,
    set_replaced,
    update_decision,
    visible_decision,
)
from tutti.modules.ausschuss.loading import decision_in_group, meeting_in_group
from tutti.modules.ausschuss.meetings_api import ItemByPath

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Answers ---------------------------------------------------------------------------------


class CommitteeCastingVoteOut(BaseModel):
    """The deciding vote of the chair on a tie (#754)."""

    used: bool = Field(description="The chair decided a tie")
    result: DecisionResult | None = Field(
        description="`accepted` or `rejected`, what the chair decided; `null` when not used"
    )


class CommitteeCastingVoteInput(BaseModel):
    """The deciding vote of the chair; `used` without a `result` answers 422."""

    used: bool = Field(False)
    result: DecisionResult | None = Field(None, description="Needed when `used`; cleared if not")


class CommitteeDecisionRefOut(BaseModel):
    """A decision another one replaces or is replaced by."""

    id: uuid.UUID
    number: str | None = Field(description="`2026-007`, `null` while its minutes are open")


class CommitteeDecisionOut(BaseModel):
    """A decision of a meeting."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    meeting_day: date = Field(description="Day of the meeting")
    item_id: uuid.UUID | None = Field(description="Agenda item it belongs to")
    item_title: str | None
    rubric_id: uuid.UUID | None = Field(description="Rubric of the section of its item")
    rubric_name: str | None = Field(description="Name of that section as the minutes show it")
    year: int = Field(description="Year of the meeting")
    number: str | None = Field(
        description="`year-nnn`, e.g. `2026-007`, given when the minutes are closed; `null` before"
    )
    text: str
    result: DecisionResult = Field(description="`accepted` or `rejected`")
    votes_yes: int | None
    votes_no: int | None
    votes_abstain: int | None
    majority: Majority = Field(
        description="`simple`, `two_thirds` or `three_quarters`: the majority of the valid votes "
        "(abstentions do not count) the decision needed (#754)"
    )
    casting_vote: CommitteeCastingVoteOut = Field(
        description="Whether the chair broke a tie with the deciding vote, and for which result"
    )
    quorate: bool | None = Field(
        description="Whether the committee was quorate when the decision was noted, a mark and "
        "never a block; `null` when unknown (taken-over minutes, decisions before #754)"
    )
    kind: DecisionKind = Field(
        description="`general`, `discharge` (discharge of a body, #755) or `bylaw_change` (a "
        "change of the statute, adopted with `POST /decisions/{decision_id}/adopt-bylaw`)"
    )
    discharge_body: str | None = Field(
        description='Body that is discharged, e.g. "Vorstand"; only for `discharge`'
    )
    bylaw_version_id: uuid.UUID | None = Field(
        description="Draft of the new version of the regulations a `bylaw_change` adopts; `null` "
        "for readers without `ausschuss.vorlagen` (drafts are not for them)"
    )
    announced: bool = Field(
        description="Whether the invitation of the general meeting named the change of the "
        "statute; the day of publication of the meeting sets it"
    )
    amount: str | None = Field(description="Euros, e.g. `349.90`")
    condition: str | None = Field(description='Condition, e.g. "only after a second quote"')
    replaced_by: CommitteeDecisionRefOut | None = Field(
        description="The later decision that replaces or revokes this one"
    )
    replaces: list[CommitteeDecisionRefOut] = Field(
        description="The earlier decisions this one replaces or revokes"
    )
    created_at: datetime
    updated_at: datetime


def _ref(decision: CommitteeDecision) -> CommitteeDecisionRefOut:
    """Converts a decision into a reference to it.

    :param decision: The decision.
    :return: Its id and number.
    """
    return CommitteeDecisionRefOut(id=decision.id, number=decision_number(decision))


def decisions_out(
    db: Session, rows: list[DecisionRow], can_confidential: bool, can_drafts: bool = False
) -> list[CommitteeDecisionOut]:
    """Converts decisions with the links to the ones they replace or are replaced by.

    A link to a decision of a confidential item is left out for a reader without the right.

    :param db: Database session.
    :param rows: The decisions, in the order to answer.
    :param can_confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :param can_drafts: Whether the reader holds ``ausschuss.vorlagen`` and may see drafts of the
        regulations; others get no ``bylaw_version_id``.
    :return: The answers.
    """
    earlier = replaces_of(db, [row.decision for row in rows])
    answers = []
    for row in rows:
        decision = row.decision
        later = visible_decision(db, decision.replaced_by_id, can_confidential)
        answers.append(
            CommitteeDecisionOut(
                id=decision.id,
                meeting_id=decision.meeting_id,
                meeting_day=row.meeting_day,
                item_id=decision.item_id,
                item_title=row.item_title,
                rubric_id=row.rubric_id,
                rubric_name=row.rubric_name,
                year=decision.year,
                number=decision_number(decision),
                text=decision.text,
                result=decision.result,
                votes_yes=decision.votes_yes,
                votes_no=decision.votes_no,
                votes_abstain=decision.votes_abstain,
                majority=decision.majority,
                casting_vote=CommitteeCastingVoteOut(
                    used=decision.casting_vote_used, result=decision.casting_vote_for
                ),
                quorate=decision.quorate_at_decision,
                kind=decision.kind,
                discharge_body=decision.discharge_body,
                bylaw_version_id=decision.bylaw_version_id if can_drafts else None,
                announced=decision.announced,
                amount=None if decision.amount is None else f"{decision.amount:.2f}",
                condition=decision.condition,
                replaced_by=_ref(later) if later is not None else None,
                replaces=[
                    _ref(each)
                    for each in earlier.get(decision.id, [])
                    if visible_decision(db, each.id, can_confidential) is not None
                ],
                created_at=decision.created_at,
                updated_at=decision.updated_at,
            )
        )
    return answers


def _one(db: Session, ctx: ApiGroupAccess, decision: CommitteeDecision) -> CommitteeDecisionOut:
    """Converts one decision, looking up the day of its meeting and its rubric.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param decision: The decision.
    :return: The answer.
    """
    rows = list_decisions(db, ctx.group, ctx.can(CONFIDENTIAL), meeting_id=decision.meeting_id)
    row = next(each for each in rows if each.decision.id == decision.id)
    return decisions_out(db, [row], ctx.can(CONFIDENTIAL), ctx.can(TEMPLATES))[0]


# --- Inputs ----------------------------------------------------------------------------------


class CommitteeDecisionInput(BaseModel):
    """A new decision at an agenda item."""

    text: str = Field(min_length=1, max_length=MAX_TEXT, description="The decision, short")
    result: DecisionResult = Field(DecisionResult.ACCEPTED, description="`accepted` or `rejected`")
    votes_yes: int | None = Field(None, ge=0)
    votes_no: int | None = Field(None, ge=0)
    votes_abstain: int | None = Field(None, ge=0)
    majority: Majority | None = Field(
        None, description="Left out, the default majority of the rules of the meeting"
    )
    casting_vote: CommitteeCastingVoteInput | None = Field(
        None, description="Deciding vote of the chair; left out, none"
    )
    kind: DecisionKind = Field(
        DecisionKind.GENERAL,
        description="`general`, `discharge` or `bylaw_change` (#755); a `bylaw_change` needs "
        "`bylaw_version_id` and `ausschuss.vorlagen`",
    )
    discharge_body: str | None = Field(
        None, max_length=MAX_NAME, description="Body that is discharged; only for `discharge`"
    )
    bylaw_version_id: uuid.UUID | None = Field(
        None, description="Draft of the new version of the regulations; only for `bylaw_change`"
    )
    announced: bool = Field(False, description="Named in the invitation of the general meeting")
    amount: Decimal | None = Field(None, description="Euros, if the decision is about money")
    condition: str | None = Field(None, max_length=MAX_TEXT)
    replaces: list[uuid.UUID] = Field(
        default_factory=list, description="Earlier decisions this one replaces or revokes"
    )


class CommitteeDecisionPatch(BaseModel):
    """Changes to a decision; only the fields sent change."""

    text: str | None = Field(None, min_length=1, max_length=MAX_TEXT)
    result: DecisionResult | None = None
    votes_yes: int | None = Field(None, ge=0)
    votes_no: int | None = Field(None, ge=0)
    votes_abstain: int | None = Field(None, ge=0)
    majority: Majority | None = None
    casting_vote: CommitteeCastingVoteInput | None = None
    kind: DecisionKind | None = None
    discharge_body: str | None = Field(None, max_length=MAX_NAME)
    bylaw_version_id: uuid.UUID | None = None
    announced: bool | None = None
    amount: Decimal | None = None
    condition: str | None = Field(None, max_length=MAX_TEXT)
    replaces: list[uuid.UUID] | None = Field(
        None,
        description="Replaces the list of earlier decisions this one replaces or revokes; "
        "works after the minutes are closed",
    )


# --- Loading ---------------------------------------------------------------------------------


def _casting_vote(entered: CommitteeCastingVoteInput | None) -> CastingVote | None:
    """Converts the deciding vote of a request.

    :param entered: What was sent, ``None`` when nothing was.
    :return: The value for the service, ``None`` to leave the vote as it is.
    """
    return None if entered is None else CastingVote(entered.used, entered.result)


def _assembly(
    ctx: ApiCommitteeWriteAccess,
    kind: DecisionKind,
    discharge_body: str | None,
    bylaw_version_id: uuid.UUID | None,
    announced: bool,
    current: CommitteeDecision | None = None,
) -> DecisionAssembly:
    """Builds the kind of a decision from a request, checking who may name a draft.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param kind: Kind of the decision.
    :param discharge_body: Body that is discharged.
    :param bylaw_version_id: Draft of the regulations.
    :param announced: Whether the invitation named it.
    :param current: The decision that is changed, ``None`` for a new one; the draft it already
        has may stay for a caller who may not see drafts.
    :return: The value for the service.
    :raises CommitteeError: when a draft is newly named by a caller who may not see drafts: the
        answer is the one for a draft that does not exist.
    """
    kept = current.bylaw_version_id if current is not None else None
    if bylaw_version_id is not None and bylaw_version_id != kept and not ctx.can(TEMPLATES):
        raise CommitteeError(_("Dieser Entwurf wurde nicht gefunden."), "bylaw_version_id")
    return DecisionAssembly(kind, discharge_body, bylaw_version_id, announced)


def get_decision(decision_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeDecision:
    """Loads the decision of the path from the group.

    :param decision_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The decision.
    :raises HTTPException: 404 for a decision of another group or of a confidential item the
        caller may not see.
    """
    try:
        return decision_in_group(db, ctx.group, decision_id, can_confidential=ctx.can(CONFIDENTIAL))
    except LookupError:
        raise not_found() from None


DecisionByPath = Annotated[CommitteeDecision, Depends(get_decision)]


def _earlier(
    db: Session, ctx: ApiCommitteeWriteAccess, ids: list[uuid.UUID]
) -> list[CommitteeDecision]:
    """Loads the decisions a request says another one replaces.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param ids: Ids as sent.
    :return: The decisions, each once.
    :raises LookupError: when one is of another group or of a confidential item the caller may
        not see.
    """
    return [
        decision_in_group(db, ctx.group, each, can_confidential=ctx.can(CONFIDENTIAL))
        for each in dict.fromkeys(ids)
    ]


# --- Routes ----------------------------------------------------------------------------------


def _found(
    db: Session,
    ctx: ApiGroupAccess,
    query: str | None,
    year: int | None,
    rubric: uuid.UUID | None,
    amount_min: Decimal | None,
    amount_max: Decimal | None,
    meeting: uuid.UUID | None,
    numbered: bool,
) -> list[DecisionRow]:
    """Searches the decision book for the caller; the one place the list and the CSV share.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param query: Text to find in the decision or its condition.
    :param year: Only this year.
    :param rubric: Only this rubric.
    :param amount_min: Smallest amount.
    :param amount_max: Largest amount.
    :param meeting: Only this meeting.
    :param numbered: Only decisions of closed minutes.
    :return: The decisions the caller may see.
    """
    return list_decisions(
        db,
        ctx.group,
        ctx.can(CONFIDENTIAL),
        query=query,
        year=year,
        rubric_id=rubric,
        amount_min=amount_min,
        amount_max=amount_max,
        meeting_id=meeting,
        numbered_only=numbered,
    )


@router.get("/decisions")
def list_decisions_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[str | None, Query(description="Text in the decision or its condition")] = None,
    year: Annotated[int | None, Query(ge=1900, le=9999, description="Year of the meeting")] = None,
    rubric: Annotated[uuid.UUID | None, Query(description="Rubric of the item")] = None,
    amount_min: Annotated[Decimal | None, Query(description="Smallest amount in euros")] = None,
    amount_max: Annotated[Decimal | None, Query(description="Largest amount in euros")] = None,
    meeting: Annotated[uuid.UUID | None, Query(description="Only this meeting")] = None,
    numbered: Annotated[
        bool, Query(description="Only decisions of closed minutes, which have a number")
    ] = False,
) -> list[CommitteeDecisionOut]:
    """Searches the decision book, the newest first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param q: Text to find in the decision or its condition, upper and lower case alike.
    :param year: Only decisions of this year.
    :param rubric: Only decisions whose item is in a section of this rubric.
    :param amount_min: Only decisions of at least this amount.
    :param amount_max: Only decisions of at most this amount.
    :param meeting: Only decisions of this meeting.
    :param numbered: Only decisions with a number.
    :return: Decisions of open minutes first (without a number), then by year and number
        descending; those of confidential items are missing without ``ausschuss.vertraulich``.
    """
    rows = _found(db, ctx, q, year, rubric, amount_min, amount_max, meeting, numbered)
    return decisions_out(db, rows, ctx.can(CONFIDENTIAL), ctx.can(TEMPLATES))


@router.get("/decisions.csv", response_class=Response)
def decisions_csv_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    q: Annotated[str | None, Query(description="Text in the decision or its condition")] = None,
    year: Annotated[int | None, Query(ge=1900, le=9999, description="Year of the meeting")] = None,
    rubric: Annotated[uuid.UUID | None, Query(description="Rubric of the item")] = None,
    amount_min: Annotated[Decimal | None, Query(description="Smallest amount in euros")] = None,
    amount_max: Annotated[Decimal | None, Query(description="Largest amount in euros")] = None,
    meeting: Annotated[uuid.UUID | None, Query(description="Only this meeting")] = None,
    numbered: Annotated[
        bool, Query(description="Only decisions of closed minutes; the book default")
    ] = True,
) -> Response:
    """Sends the decision book as CSV (semicolon, UTF-8 with BOM), with the filters of the list.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param q: Text to find in the decision or its condition.
    :param year: Only decisions of this year.
    :param rubric: Only decisions whose item is in a section of this rubric.
    :param amount_min: Only decisions of at least this amount.
    :param amount_max: Only decisions of at most this amount.
    :param meeting: Only decisions of this meeting.
    :param numbered: Only decisions with a number; on by default, unlike the list.
    :return: The file as download; decisions of confidential items are missing without
        ``ausschuss.vertraulich``.
    """
    rows = _found(db, ctx, q, year, rubric, amount_min, amount_max, meeting, numbered)
    name = f"Beschlussbuch_{ctx.group.slug}.csv"
    return Response(
        decisions_csv(rows, db, ctx.can(CONFIDENTIAL)),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/items/{committee_item_id}/decisions", status_code=status.HTTP_201_CREATED)
def create_decision_api(
    item: ItemByPath,
    body: CommitteeDecisionInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
) -> CommitteeDecisionOut:
    """Notes a decision at an agenda item; it is numbered when the minutes are closed.

    :param item: Agenda item from the path.
    :param body: The decision.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new decision, `number` still `null`.
    :raises HTTPException: 404 for an item or an earlier decision of another group or a
        confidential one the caller may not see, 409 when the minutes are closed, 422 for a value
        that breaks a rule.
    """
    try:
        section = db.get(CommitteeSection, item.section_id)
        meeting = meeting_in_group(db, ctx.group, section.meeting_id)  # type: ignore[union-attr]
        earlier = _earlier(db, ctx, body.replaces)
        decision = create_decision(
            db,
            ctx.group,
            meeting,
            DecisionValues(
                text=body.text,
                result=body.result,
                item_id=item.id,
                votes_yes=body.votes_yes,
                votes_no=body.votes_no,
                votes_abstain=body.votes_abstain,
                amount=body.amount,
                condition=body.condition,
                majority=body.majority,
                casting_vote=_casting_vote(body.casting_vote),
                assembly=_assembly(
                    ctx, body.kind, body.discharge_body, body.bylaw_version_id, body.announced
                ),
            ),
        )
        set_replaced(db, decision, earlier, can_confidential=ctx.can(CONFIDENTIAL))
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return _one(db, ctx, decision)


@router.patch("/decisions/{decision_id}")
def update_decision_api(
    body: CommitteeDecisionPatch,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
) -> CommitteeDecisionOut:
    """Changes a decision; only the fields sent change. The number stays.

    Sending `replaces` alone also works after the minutes are closed; any other field needs open
    minutes.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :return: The changed decision.
    :raises HTTPException: 404 for an earlier decision of another group or a confidential one
        the caller may not see, 409 when the minutes are closed, 422 for a value that breaks a
        rule, e.g. `null` for `text` or a decision that would replace itself.
    """
    sent = body.model_dump(exclude_unset=True)
    empty = sorted(
        key
        for key in ("text", "result", "replaces", "majority", "casting_vote", "kind", "announced")
        if key in sent and sent[key] is None
    )
    if empty:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            _("Diese Felder dürfen nicht leer sein: {fields}.").format(fields=", ".join(empty)),
        )
    values_sent = sent.keys() - {"replaces"}
    assembly_sent = {"kind", "discharge_body", "bylaw_version_id", "announced"} & sent.keys()
    try:
        if values_sent:
            update_decision(
                db,
                decision,
                DecisionValues(
                    text=sent.get("text", decision.text),
                    result=sent.get("result", decision.result),
                    item_id=decision.item_id,
                    votes_yes=sent.get("votes_yes", decision.votes_yes),
                    votes_no=sent.get("votes_no", decision.votes_no),
                    votes_abstain=sent.get("votes_abstain", decision.votes_abstain),
                    amount=sent.get("amount", decision.amount),
                    condition=sent.get("condition", decision.condition),
                    majority=body.majority,
                    casting_vote=_casting_vote(body.casting_vote),
                    assembly=(
                        _assembly(
                            ctx,
                            sent.get("kind", decision.kind),
                            sent.get("discharge_body", decision.discharge_body),
                            sent.get("bylaw_version_id", decision.bylaw_version_id),
                            sent.get("announced", decision.announced),
                            decision,
                        )
                        if assembly_sent
                        else None
                    ),
                ),
            )
        if "replaces" in sent:
            set_replaced(
                db,
                decision,
                _earlier(db, ctx, body.replaces or []),
                can_confidential=ctx.can(CONFIDENTIAL),
            )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return _one(db, ctx, decision)


@router.delete("/decisions/{decision_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_decision_api(
    ctx: ApiCommitteeWriteAccess, db: DbSession, decision: DecisionByPath
) -> Response:
    """Deletes a decision; closed minutes keep it in their snapshot.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :return: Empty answer.
    :raises HTTPException: 409 when the minutes of its meeting are closed or the decision has a
        number.
    """
    try:
        delete_decision(db, decision)
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
