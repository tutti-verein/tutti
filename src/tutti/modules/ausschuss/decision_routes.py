# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages and forms for the decisions of the committee (#597), below ``/g/{slug}/committee``.

``GET /decisions`` is the decision book (search, year, rubric, amount) and ``GET /decisions.csv``
its export with the same filters. The forms note a decision of a meeting, change it and delete it;
a decision may replace or revoke earlier ones. Reading needs the read permission of the module
(the registry), every change ``ausschuss.schreiben`` (403 without). Decisions of confidential items
are missing from the book and the file, and 404 by id, without ``ausschuss.vertraulich``. After the
minutes are closed a decision is read-only; only the replacement can still be set through
``replaces``. A refused entry comes back as a toast on the page the form came from.
"""

import uuid
from decimal import Decimal, InvalidOperation
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.amounts import plain_amount
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import CommitteeDecision, CommitteeMeeting, DecisionKind, DecisionResult, Majority
from tutti.modules.ausschuss.access import CONFIDENTIAL, TEMPLATES, CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.bylaw_refs import BylawLinks
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.decisions import (
    CastingVote,
    DecisionAssembly,
    DecisionValues,
    create_decision,
    decisions_csv,
    delete_decision,
    list_decisions,
    set_replaced,
    update_decision,
)
from tutti.modules.ausschuss.loading import decision_in_group
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.project_link_views import decision_projects
from tutti.modules.ausschuss.quorum import decide
from tutti.modules.ausschuss.quorum_views import parse_result
from tutti.modules.ausschuss.rubrics import rubrics_of
from tutti.modules.ausschuss.setup_forms import committee_path, parse_uuid, refuse
from tutti.modules.ausschuss.task_routes import visible_item
from tutti.modules.ausschuss.work_views import decision_book, earlier_decisions
from tutti.parts import short_number
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Fields of the dialog that are named otherwise than in the service
FORM_FIELDS = {"bylaw_version_id": "bylaw_version", "replaced_by": "replaces"}


class DecisionForm(BaseModel):
    """Fields of the dialog "Beschluss"; the votes and the amount stay text until they are read."""

    text: str = ""
    result: str = "accepted"
    majority: str = ""
    casting_vote: str = ""
    votes_yes: str = ""
    votes_no: str = ""
    votes_abstain: str = ""
    amount: str = ""
    condition: str = ""
    item: str = ""
    replaces: list[str] = []
    kind: str = ""
    discharge_body: str = ""
    bylaw_version: str = ""
    announced_sent: str = ""
    announced: str = ""
    return_to: str = ""


class ReturnForm(BaseModel):
    """Where to return to after an action."""

    return_to: str = ""


def decisions_path(ctx: GroupContext, tail: str = "") -> str:
    """Builds the path of the decision book.

    :param ctx: Group context.
    :param tail: Query or anchor to add.
    :return: ``/g/<slug>/committee/decisions`` plus the tail.
    """
    return committee_path(ctx, f"/decisions{tail}")


def parse_votes(value: str, field: str) -> int | None:
    """Reads a number of votes.

    :param value: Text of the field, empty for none.
    :param field: Form field for the message.
    :return: The number, ``None`` when empty.
    :raises CommitteeError: for a text that is no whole number.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        raise CommitteeError(_("Die Stimmen müssen eine ganze Zahl sein."), field) from None


def parse_amount(value: str, field: str = "amount") -> Decimal | None:
    """Reads an amount in euros the way it is typed in Germany ("1.234,50", "1.000") or with a dot.

    :param value: Text of the field, empty for none.
    :param field: Form field for the message.
    :return: The amount, ``None`` when empty.
    :raises CommitteeError: for a text that is no number.
    """
    text = plain_amount(value)
    if not text:
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise CommitteeError(_("Der Betrag ist keine Zahl."), field) from None
    if not amount.is_finite():
        raise CommitteeError(_("Der Betrag ist keine Zahl."), field)
    return amount


def decision_assembly(
    form: DecisionForm, current: CommitteeDecision | None, *, can_drafts: bool = True
) -> DecisionAssembly | None:
    """Reads the kind of a decision of a general meeting (#755) from the dialog.

    :param form: The sent form.
    :param current: The decision that is changed, ``None`` for a new one.
    :param can_drafts: Whether the caller holds ``ausschuss.vorlagen`` and so sees drafts. Without
        it the draft a change of the statute already has stays as it is, and naming another one is
        answered like a draft that does not exist (as the API does).
    :return: Kind, body and draft; ``None`` when the dialog sent no kind (a sitting of the
        committee), which keeps what the decision has. Whether the invitation named a change of the
        statute is the tick of the dialog; a form without the tick keeps what the decision has.
    :raises CommitteeError: for an unknown kind or a draft that is no id or may not be named.
    """
    if not form.kind:
        return None
    try:
        kind = DecisionKind(form.kind)
    except ValueError:
        raise CommitteeError(_("Bitte die Art des Beschlusses wählen."), "kind") from None
    version_id = parse_uuid(
        form.bylaw_version, "bylaw_version", _("Dieser Entwurf wurde nicht gefunden.")
    )
    kept = current.bylaw_version_id if current is not None else None
    if not can_drafts:
        if version_id is None:
            version_id = kept
        elif version_id != kept:
            raise CommitteeError(_("Dieser Entwurf wurde nicht gefunden."), "bylaw_version")
    if form.announced_sent:
        announced = form.announced == "1"
    else:
        announced = current.announced if current is not None else False
    return DecisionAssembly(
        kind=kind,
        discharge_body=form.discharge_body.strip() or None,
        bylaw_version_id=version_id,
        announced=announced,
    )


def decision_values(
    db,
    ctx: GroupContext,
    form: DecisionForm,
    meeting: CommitteeMeeting,
    current: CommitteeDecision | None = None,
) -> DecisionValues:
    """Reads a decision from the sent dialog.

    The deciding vote of the chair counts only on a tie under a simple majority and when the rules
    of the meeting give it to the chair; then the result is the one the chair decided (#754).
    Otherwise the field is ignored, so a vote that changed since the chair decided cannot leave a
    deciding vote behind.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The sent form.
    :param meeting: The meeting of the decision; its rules give the default majority.
    :param current: The decision that is changed, ``None`` for a new one.
    :return: The values; the item of a new decision is checked for visibility, a changed one keeps
        its item.
    :raises CommitteeError: for a value that cannot be read.
    """
    try:
        result = DecisionResult(form.result)
    except ValueError:
        raise CommitteeError(_("Bitte angenommen oder abgelehnt wählen."), "result") from None
    try:
        majority = Majority(form.majority) if form.majority else meeting.default_majority
    except ValueError:
        raise CommitteeError(_("Bitte eine Mehrheit wählen."), "majority") from None
    yes = parse_votes(form.votes_yes, "votes_yes")
    no = parse_votes(form.votes_no, "votes_no")
    abstain = parse_votes(form.votes_abstain, "votes_abstain")
    chair_vote = parse_result(form.casting_vote)
    proposal = decide(yes, no, abstain, majority, meeting.casting_vote, chair_vote)
    if proposal.casting_vote_used and proposal.result is not None:
        result = proposal.result
    return DecisionValues(
        text=form.text.replace("\r\n", "\n"),
        result=result,
        # A decision never moves to another item, as in the API: away from a confidential one its
        # text would be public without anybody noticing (#1087)
        item_id=current.item_id if current is not None else visible_item(db, ctx, form.item),
        votes_yes=yes,
        votes_no=no,
        votes_abstain=abstain,
        amount=parse_amount(form.amount),
        condition=form.condition.replace("\r\n", "\n") or None,
        majority=majority,
        casting_vote=CastingVote(proposal.casting_vote_used, proposal.result)
        if proposal.casting_vote_used
        else CastingVote(),
        assembly=decision_assembly(form, current, can_drafts=ctx.can(TEMPLATES)),
    )


def earlier_from(db, ctx: GroupContext, form: DecisionForm) -> list[CommitteeDecision]:
    """Loads the earlier decisions a form names as replaced.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The sent form.
    :return: The decisions; each id is checked like a path id (own group, confidential ones only
        with the right).
    :raises HTTPException: 404 for one the caller may not see.
    :raises CommitteeError: for an id that is none.
    """
    found = []
    for value in form.replaces:
        decision_id = parse_uuid(value, "replaces", _("Diesen Beschluss gibt es nicht."))
        if decision_id is None:
            continue
        try:
            found.append(
                decision_in_group(
                    db, ctx.group, decision_id, can_confidential=ctx.can(CONFIDENTIAL)
                )
            )
        except LookupError:
            raise not_found() from None
    return found


def get_decision(
    decision_id: uuid.UUID, ctx: CommitteeWriteAccess, db: DbSession
) -> CommitteeDecision:
    """Loads the decision of the path from the group.

    :param decision_id: Id from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The decision.
    :raises HTTPException: 404 for a decision of another group or one of a confidential item.
    """
    try:
        return decision_in_group(db, ctx.group, decision_id, can_confidential=ctx.can(CONFIDENTIAL))
    except LookupError:
        raise not_found() from None


DecisionByPath = Annotated[CommitteeDecision, Depends(get_decision)]


def _found(db, ctx: GroupContext, q: str, year: str, rubric: str, low: str, high: str, open_: str):
    """Searches the book with the filters of the page, ignoring values that cannot be read.

    :param db: Database session.
    :param ctx: Group context.
    :param q: Search text.
    :param year: Year as text.
    :param rubric: Rubric id as text.
    :param low: Smallest amount as text.
    :param high: Largest amount as text.
    :param open_: ``1`` to include decisions of meetings that are not closed.
    :return: The rows found and the hint for a value that was not read, empty when all were.
    """
    problems = []
    year_value = short_number(year.strip())
    if year_value is not None and not 1900 <= year_value <= 9999:
        year_value = None
    rubric_value = None
    if rubric.strip():
        try:
            rubric_value = uuid.UUID(rubric.strip())
        except ValueError:
            problems.append(_("Die Rubrik gibt es nicht."))
    amounts = []
    for value in (low, high):
        try:
            amounts.append(parse_amount(value))
        except CommitteeError as error:
            amounts.append(None)
            problems.append(str(error))
    rows = list_decisions(
        db,
        ctx.group,
        ctx.can(CONFIDENTIAL),
        query=q,
        year=year_value,
        rubric_id=rubric_value,
        amount_min=amounts[0],
        amount_max=amounts[1],
        numbered_only=open_ != "1",
    )
    return rows, " ".join(problems)


@router.get("/decisions", response_class=HTMLResponse)
def show_decisions(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    year: Annotated[str, Query(max_length=8)] = "",
    rubric: Annotated[str, Query(max_length=40)] = "",
    amount_min: Annotated[str, Query(max_length=24)] = "",
    amount_max: Annotated[str, Query(max_length=24)] = "",
    open: Annotated[str, Query(max_length=1)] = "",  # noqa: A002 - the name is the query key
) -> HTMLResponse:
    """Shows the decision book with search, year, rubric and amount.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param q: Text in the decision or its condition.
    :param year: Year of the meeting.
    :param rubric: Rubric of the item.
    :param amount_min: Smallest amount.
    :param amount_max: Largest amount.
    :param open: ``1`` to show the decisions of meetings that are not closed too.
    :return: The page; decisions of confidential items are missing without the right.
    """
    rows, problem = _found(db, ctx, q, year, rubric, amount_min, amount_max, open)
    rubrics = [(rubric_.id, rubric_.name) for rubric_ in rubrics_of(db, ctx.group)]
    book = decision_book(db, ctx, rows, rubrics)
    return templates.TemplateResponse(
        request,
        "ausschuss/decisions.html",
        {
            "ctx": ctx,
            "bylaw_links": BylawLinks(db, ctx),
            "book": book,
            # Projects the decisions name (#772), shown below each decision
            "plinks": decision_projects(db, ctx, [view.decision for view in book.views]),
            "problem": problem,
            "filters": {
                "q": q,
                "year": year,
                "rubric": rubric,
                "amount_min": amount_min,
                "amount_max": amount_max,
                "open": open,
            },
            "base": committee_path(ctx),
            "page_url": decisions_path(ctx),
            "csv_url": decisions_path(
                ctx, f".csv?{request.url.query}" if request.url.query else ".csv"
            ),
            "filtered": bool(request.url.query),
        },
    )


@router.get("/decisions.csv", response_class=Response)
def decisions_csv_route(
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    year: Annotated[str, Query(max_length=8)] = "",
    rubric: Annotated[str, Query(max_length=40)] = "",
    amount_min: Annotated[str, Query(max_length=24)] = "",
    amount_max: Annotated[str, Query(max_length=24)] = "",
    open: Annotated[str, Query(max_length=1)] = "",  # noqa: A002 - the name is the query key
) -> Response:
    """Sends the decision book as CSV (semicolon, UTF-8 with BOM) with the filters of the page.

    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param q: Text in the decision or its condition.
    :param year: Year of the meeting.
    :param rubric: Rubric of the item.
    :param amount_min: Smallest amount.
    :param amount_max: Largest amount.
    :param open: ``1`` to include the decisions of meetings that are not closed.
    :return: The file as download; decisions of confidential items are missing without the right.
    """
    rows, _problem = _found(db, ctx, q, year, rubric, amount_min, amount_max, open)
    name = f"Beschlussbuch_{ctx.group.slug}.csv"
    return Response(
        decisions_csv(rows, db, ctx.can(CONFIDENTIAL)),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/meetings/{meeting_id}/decisions", response_model=None)
def create_decision_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[DecisionForm, Form()],
) -> RedirectResponse:
    """Notes a decision of a meeting, usually at an item.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The dialog.
    :return: Redirect back to the page with a toast.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting))
    try:
        earlier = earlier_from(db, ctx, form)
        decision = create_decision(db, ctx.group, meeting, decision_values(db, ctx, form, meeting))
        if earlier:
            set_replaced(db, decision, earlier, can_confidential=ctx.can(CONFIDENTIAL))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, FORM_FIELDS)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Beschluss notiert."))
    return redirect_to(target)


@router.post("/decisions/{decision_id}", response_model=None)
def update_decision_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
    form: Annotated[DecisionForm, Form()],
) -> RedirectResponse:
    """Changes a decision of open minutes and the earlier ones it replaces.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :param form: The dialog.
    :return: Redirect back to the page; a toast says when the minutes are closed.
    """
    target = back_to(ctx, form.return_to, decisions_path(ctx))
    try:
        earlier = earlier_from(db, ctx, form)
        meeting = db.get(CommitteeMeeting, decision.meeting_id)
        update_decision(db, decision, decision_values(db, ctx, form, meeting, decision))
        set_replaced(
            db,
            decision,
            earlier,
            can_confidential=ctx.can(CONFIDENTIAL),
            selectable={each.id for each in earlier_decisions(db, ctx)},
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, FORM_FIELDS)
    db.commit()
    flash(request, _("Beschluss gespeichert."))
    return redirect_to(target)


@router.post("/decisions/{decision_id}/delete", response_model=None)
def delete_decision_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    decision: DecisionByPath,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Deletes a decision of open minutes.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param decision: Decision from the path.
    :param form: Where to return to.
    :return: Redirect back to the page; a toast says when the minutes are closed.
    """
    target = back_to(ctx, form.return_to, decisions_path(ctx))
    try:
        delete_decision(db, decision)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Beschluss gelöscht."))
    return redirect_to(target)
