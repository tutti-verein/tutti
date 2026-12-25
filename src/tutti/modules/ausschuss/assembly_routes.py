# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes that prepare a general meeting (#755, part 2), below ``/g/{slug}/committee``.

``POST /assembly-template`` makes the template "Mitgliederversammlung" at the press of a button
(``ausschuss.vorlagen``). ``POST /templates/{id}/assembly`` saves the rules of a general meeting of
a template: kind, period of notice, form of publication, period for motions, ordinary or
extraordinary (``ausschuss.vorlagen``). On the page of a general meeting ``…/assembly/publish``
sets the day the invitation was published (an htmx form that answers with the timeline card),
``…/assembly/heads`` the people entitled to vote who were there and the guests, and
``…/assembly/elections`` makes the result rows of the point "Wahlen" (all ``ausschuss.schreiben``).
Nothing here blocks: the warnings of the timeline only inform. A meeting that is no general meeting
answers 404 on these routes, a refused entry comes back as a toast. The service does the work
(``assembly.py``), the routes only read forms.
"""

from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import CommitteeMeeting, MeetingKind
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    CommitteeTemplatesAccess,
    CommitteeWriteAccess,
)
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.assembly import (
    AssemblyDetails,
    create_assembly_template,
    details_of,
    prepare_elections,
    update_assembly,
)
from tutti.modules.ausschuss.assembly_rules import AssemblyRules
from tutti.modules.ausschuss.assembly_views import assembly_page, is_assembly
from tutti.modules.ausschuss.common import CommitteeError, writable_meeting
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.setup_forms import committee_path, parse_date, refuse
from tutti.modules.ausschuss.template_routes import (
    TemplateByPath,
    current_values,
    template_page,
    templates_page,
)
from tutti.modules.ausschuss.templates import update_template
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class AssemblyRulesForm(BaseModel):
    """Fields of the dialog "Mitgliederversammlung" of a template, as text."""

    kind: str = MeetingKind.COMMITTEE.value
    notice_days: str = ""
    notice_form: str = ""
    motion_days: str = ""
    extraordinary: str = ""


class PublishForm(BaseModel):
    """The day the invitation was published, empty to take it back."""

    published_on: str = ""
    return_to: str = ""


class HeadsForm(BaseModel):
    """The head counts of a general meeting, as text."""

    voters_present: str = ""
    guests: str = ""
    return_to: str = ""


def whole_or_none(value: str, field: str) -> int | None:
    """Reads a number of days or heads from a form.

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
        raise CommitteeError(_("Bitte eine ganze Zahl eingeben."), field) from None


def get_assembly(meeting: MeetingByPath) -> CommitteeMeeting:
    """Takes the meeting of the path when it is a general meeting.

    :param meeting: Meeting from the path.
    :return: The meeting.
    :raises HTTPException: 404 for a sitting of the committee.
    """
    if not is_assembly(meeting):
        raise not_found()
    return meeting


AssemblyByPath = Annotated[CommitteeMeeting, Depends(get_assembly)]


def assembly_context(ctx: GroupContext, db: Session, meeting: CommitteeMeeting) -> dict:
    """Collects what the timeline card needs.

    :param ctx: Group context.
    :param db: Database session.
    :param meeting: The general meeting.
    :return: The template context of ``_assembly_timeline.html``.
    """
    return {
        "ctx": ctx,
        "meeting": meeting,
        "assembly": assembly_page(db, ctx, meeting),
        "base": meeting_path(ctx, meeting),
        "committee_base": committee_path(ctx),
        "can_confidential": ctx.can(CONFIDENTIAL),
    }


@router.post("/assembly-template", response_model=None)
def create_assembly_template_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession
) -> RedirectResponse:
    """Makes the template "Mitgliederversammlung" with the fixed points of the agenda.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: Redirect to the template; a toast says when the group had one already.
    """
    try:
        template, created = create_assembly_template(db, ctx.group)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, templates_page(ctx))
    db.commit()
    flash(
        request,
        _("Vorlage „{name}“ angelegt.").format(name=template.name)
        if created
        else _("Es gibt schon eine Vorlage für die Mitgliederversammlung."),
    )
    return redirect_to(template_page(ctx, template))


@router.post("/templates/{committee_template_id}/assembly", response_model=None)
def save_assembly_rules_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    form: Annotated[AssemblyRulesForm, Form()],
) -> RedirectResponse:
    """Saves the rules of a general meeting of a template; the rubrics stay.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: The sent dialog.
    :return: Redirect to the template, with a toast; meetings made earlier keep their rules.
    """
    try:
        try:
            kind = MeetingKind(form.kind)
        except ValueError:
            raise CommitteeError(_("Bitte die Art der Sitzung wählen."), "kind") from None
        rules = AssemblyRules(
            kind=kind,
            notice_days=whole_or_none(form.notice_days, "notice_days"),
            notice_form=form.notice_form,
            motion_days=whole_or_none(form.motion_days, "motion_days"),
            extraordinary=form.extraordinary == "1",
        )
        update_template(
            db,
            ctx.group,
            template,
            replace(current_values(db, template, []), sections=None, assembly=rules),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, template_page(ctx, template))
    db.commit()
    flash(
        request,
        _("Regeln gespeichert. Bereits angelegte Sitzungen behalten ihre."),
    )
    return redirect_to(template_page(ctx, template))


@router.post("/meetings/{meeting_id}/assembly/publish", response_model=None)
def publish_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: AssemblyByPath,
    form: Annotated[PublishForm, Form()],
):
    """Sets the day the invitation was published; the changes of the statute on the agenda follow.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :param form: The day, empty to take it back.
    :return: The timeline card for htmx, else a redirect to the meeting, with a toast.
    """
    target = meeting_path(ctx, meeting, "#zeitleiste")
    try:
        writable_meeting(db, meeting.id)
        held = details_of(meeting)
        update_assembly(
            db,
            ctx.group,
            meeting,
            AssemblyDetails(
                held.rules,
                parse_date(form.published_on, "published_on"),
                held.voters_present,
                held.guests,
            ),
        )
    except CommitteeError as error:
        db.rollback()
        if request.headers.get("HX-Request") == "true":
            return _fragment(request, ctx, db, meeting, error, form.published_on)
        return refuse(request, error, target)
    db.commit()
    if request.headers.get("HX-Request") == "true":
        return _fragment(request, ctx, db, meeting)
    flash(request, _("Veröffentlichung gespeichert."))
    return redirect_to(target)


def _fragment(
    request: Request,
    ctx: GroupContext,
    db: Session,
    meeting: CommitteeMeeting,
    error: CommitteeError | None = None,
    typed: str = "",
) -> HTMLResponse:
    """Renders the timeline card as the answer to an htmx request.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param meeting: The general meeting, loaded again.
    :param error: Why the entry was refused, ``None`` after success.
    :param typed: The refused day, it stays in the field with its message.
    :return: The card.
    """
    db.refresh(meeting)
    return templates.TemplateResponse(
        request,
        "ausschuss/_assembly_timeline.html",
        {**assembly_context(ctx, db, meeting), "errors": errors_at(error), "typed": typed},
    )


@router.post("/meetings/{meeting_id}/assembly/heads", response_model=None)
def heads_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: AssemblyByPath,
    form: Annotated[HeadsForm, Form()],
) -> RedirectResponse:
    """Notes how many people entitled to vote and how many guests were at the meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :param form: The two numbers, empty for none.
    :return: Redirect to the meeting, with a toast; a toast says when the minutes are closed.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting, "#teilnahme"))
    try:
        writable_meeting(db, meeting.id)
        held = details_of(meeting)
        update_assembly(
            db,
            ctx.group,
            meeting,
            AssemblyDetails(
                held.rules,
                held.published_on,
                whole_or_none(form.voters_present, "voters_present"),
                whole_or_none(form.guests, "guests"),
            ),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Teilnahme gespeichert."))
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/assembly/elections", response_model=None)
def prepare_elections_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, meeting: AssemblyByPath
) -> RedirectResponse:
    """Makes a result row for every seat and place the meeting has to elect.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: General meeting from the path.
    :return: Redirect to the meeting, with a toast that says how many rows were made.
    """
    target = meeting_path(ctx, meeting, "#wahlen")
    try:
        made = prepare_elections(db, ctx.group, meeting)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(
        request,
        ngettext("{num} Wahl vorbereitet.", "{num} Wahlen vorbereitet.", len(made)).format(
            num=len(made)
        )
        if made
        else _("Es ist keine weitere Wahl fällig."),
    )
    return redirect_to(target)
