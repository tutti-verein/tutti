# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of the rules of procedure, the quorum and the majorities (#754).

They live below ``/g/{slug}/committee``.

``POST /templates/{id}/rules`` saves the section "Regeln" of a template (``ausschuss.vorlagen``).
``POST /meetings/{id}/rules`` saves the ones of a planned meeting, ``POST
/meetings/{id}/rules/template`` takes them over from its template (#1449, same right).
``GET /meetings/{id}/quorum`` is the fragment the header "beschlussfähig, 7 von 12" reloads when the
attendance changes (read permission of the module). ``POST /meetings/{id}/chair`` takes the chair
suggested from the offices over (``ausschuss.schreiben``). ``GET /meetings/{id}/decisions/proposal``
is the fragment of the dialog "Beschluss" that proposes the result of the entered votes
(``ausschuss.schreiben``). Nothing here blocks a decision: a missing quorum is only shown.
"""

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.models import CommitteeMeeting, Majority, QuorumMode
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess, CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.common import CommitteeError, Person, writable_meeting
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    template_rules,
    update_meeting,
    update_rules,
)
from tutti.modules.ausschuss.quorum import Rules, rules_of
from tutti.modules.ausschuss.quorum_views import (
    CUSTOM_SHARE,
    proposal_of,
    quorum_view,
)
from tutti.modules.ausschuss.setup_forms import refuse
from tutti.modules.ausschuss.template_routes import (
    TemplateByPath,
    current_values,
    template_page,
)
from tutti.modules.ausschuss.templates import update_template
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class RulesForm(BaseModel):
    """Fields of the dialog "Regeln" of a template or a meeting, as text.

    The boxes are ``1`` when ticked.
    """

    quorum_mode: str = QuorumMode.SHARE.value
    quorum_share: str = "1/2"
    quorum_numerator: str = ""
    quorum_denominator: str = ""
    online_counts: str = ""
    default_majority: str = Majority.SIMPLE.value
    casting_vote: str = ""
    chair_from_offices: str = ""
    signature_lines: list[str] = []


class ChairForm(BaseModel):
    """Where the button "übernehmen" returns to."""

    return_to: str = ""


def _whole(value: str, field: str) -> int:
    """Reads a numerator or denominator.

    :param value: Text of the field.
    :param field: Form field for the message.
    :return: The number.
    :raises CommitteeError: for a text that is no whole number.
    """
    try:
        return int(value.strip())
    except ValueError:
        raise CommitteeError(
            _("Zähler und Nenner des Anteils müssen ganze Zahlen sein."), field
        ) from None


def rules_from(form: RulesForm, current: Rules | None = None) -> Rules:
    """Reads the rules from the sent dialog; ``checked_rules`` checks them when they are saved.

    :param form: The sent form.
    :param current: Rules the template or the meeting has now; in the mode ``any`` its share
        stays, because the form does not send one.
    :return: The rules.
    :raises CommitteeError: for a value that cannot be read.
    """
    try:
        mode = QuorumMode(form.quorum_mode)
    except ValueError:
        raise CommitteeError(
            _("Bitte die Art der Beschlussfähigkeit wählen."), "quorum_mode"
        ) from None
    try:
        majority = Majority(form.default_majority)
    except ValueError:
        raise CommitteeError(_("Bitte eine Mehrheit wählen."), "default_majority") from None
    kept = current or Rules()
    numerator, denominator = kept.quorum_numerator, kept.quorum_denominator
    # Without a share to reach (any number is enough) the share fields are not read
    if mode == QuorumMode.SHARE and form.quorum_share == CUSTOM_SHARE:
        numerator = _whole(form.quorum_numerator, "quorum_numerator")
        denominator = _whole(form.quorum_denominator, "quorum_denominator")
    elif mode == QuorumMode.SHARE:
        top, _slash, bottom = form.quorum_share.partition("/")
        numerator, denominator = _whole(top, "quorum_share"), _whole(bottom, "quorum_share")
    return Rules(
        quorum_mode=mode,
        quorum_numerator=numerator,
        quorum_denominator=denominator,
        online_counts=form.online_counts == "1",
        default_majority=majority,
        casting_vote=form.casting_vote == "1",
        chair_from_offices=form.chair_from_offices == "1",
        # An unknown role is refused by ``checked_rules`` when saving
        signature_lines=tuple(line for line in form.signature_lines if line),
    )


@router.post("/templates/{committee_template_id}/rules", response_model=None)
def save_rules_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    form: Annotated[RulesForm, Form()],
) -> RedirectResponse:
    """Saves the rules of procedure of a template; the rubrics and the head stay.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: The sent dialog.
    :return: Redirect to the template, with a toast; meetings made earlier keep their rules.
    """
    try:
        values = replace(
            current_values(db, template, []),
            sections=None,
            rules=rules_from(form, rules_of(template)),
        )
        update_template(db, ctx.group, template, values)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, template_page(ctx, template))
    db.commit()
    flash(request, _("Regeln gespeichert. Bereits angelegte Sitzungen behalten ihre Regeln."))
    return redirect_to(template_page(ctx, template))


@router.post("/meetings/{meeting_id}/rules", response_model=None)
def save_meeting_rules_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[RulesForm, Form()],
) -> RedirectResponse:
    """Saves the rules of procedure of a planned meeting (#1449); agenda and attendance stay.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The sent dialog.
    :return: Redirect to the meeting, with a toast.
    """
    target = meeting_path(ctx, meeting)
    try:
        update_rules(db, ctx.group, meeting, rules_from(form, rules_of(meeting)))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Regeln der Sitzung gespeichert."))
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/rules/template", response_model=None)
def adopt_template_rules_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, meeting: MeetingByPath
) -> RedirectResponse:
    """Takes the rules the template of a planned meeting has now over into the meeting (#1449).

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Redirect to the meeting, with a toast.
    """
    target = meeting_path(ctx, meeting)
    try:
        update_rules(db, ctx.group, meeting, template_rules(db, ctx.group, meeting))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Regeln aus der Vorlage übernommen."))
    return redirect_to(target)


@router.get("/meetings/{meeting_id}/quorum", response_class=HTMLResponse)
def show_quorum(
    request: Request, ctx: GroupAccess, db: DbSession, meeting: MeetingByPath
) -> HTMLResponse:
    """Returns the header "beschlussfähig, 7 von 12" of a meeting as a fragment.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The fragment the page reloads when the attendance changes; empty for a cancelled
        meeting and taken-over minutes.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/_quorum_fragment.html",
        {
            "quorum_view": quorum_view(
                db, ctx, meeting, meeting_path(ctx, meeting), meeting_path(ctx, meeting)
            )
        },
    )


@router.post("/meetings/{meeting_id}/chair", response_model=None)
def adopt_chair_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[ChairForm, Form()],
) -> RedirectResponse:
    """Takes the chair suggested from the offices over as the chair of the meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: Where to return to.
    :return: Redirect back to the page, with a toast; a toast says when nobody is suggested or
        the minutes are closed.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting))
    try:
        # Lock first: the suggestion and the values written back come from the locked row
        meeting = writable_meeting(db, meeting.id)
        view = quorum_view(db, ctx, meeting, meeting_path(ctx, meeting), target)
        if view is None or view.chair is None or view.chair.person is None:
            raise CommitteeError(_("Es ist kein Vorsitz zum Übernehmen anwesend."))
        update_meeting(
            db,
            ctx.group,
            meeting,
            MeetingValues(
                day=meeting.day,
                title=meeting.title,
                starts_at=meeting.starts_at,
                ends_at=meeting.ends_at,
                location=meeting.location,
                online_url=meeting.online_url,
                chair=view.chair.person,
                minutes_by=_keeper(meeting),
            ),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Die Leitung ist übernommen."))
    return redirect_to(target)


def _keeper(meeting: CommitteeMeeting) -> Person:
    """Takes who keeps the minutes as a ``Person``, so changing the chair leaves them as they are.

    :param meeting: The meeting.
    :return: The keeper of the minutes.
    """
    return Person(meeting.minutes_by_membership_id, meeting.minutes_by_name)


@router.get("/meetings/{meeting_id}/decisions/proposal", response_class=HTMLResponse)
def decision_proposal(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    majority: Annotated[str, Query(max_length=20)] = "",
    votes_yes: Annotated[str, Query(max_length=12)] = "",
    votes_no: Annotated[str, Query(max_length=12)] = "",
    votes_abstain: Annotated[str, Query(max_length=12)] = "",
    casting_vote: Annotated[str, Query(max_length=20)] = "",
) -> HTMLResponse:
    """Proposes the result of the votes entered in the dialog "Beschluss".

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path; its rules give the default majority and the vote.
    :param majority: Majority chosen in the dialog.
    :param votes_yes: Votes in favour as typed.
    :param votes_no: Votes against as typed.
    :param votes_abstain: Abstentions as typed.
    :param casting_vote: What the chair decided on a tie.
    :return: The fragment below the votes: the proposal, the hint on a tie, and the warning that the
        committee is not quorate (the decision stays possible).
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/_decision_proposal.html",
        {
            "proposal": proposal_of(
                db, meeting, majority, votes_yes, votes_no, votes_abstain, casting_vote
            ),
            "ctx": ctx,
        },
    )
