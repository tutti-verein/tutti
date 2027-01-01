# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the meetings of the committee (#594), below ``/g/{slug}/committee/meetings``.

The list, the page of one meeting with its agenda and the forms behind it: plan, move, cancel,
delete, save as template, answer the invitation, add and change items, sort them with up and down
buttons (no dragging), take over open items of the last meeting. Reading needs the read permission
of the module (the registry), changing ``ausschuss.schreiben``, deleting ``ausschuss.freigeben``,
saving a template ``ausschuss.vorlagen`` (403 without). Items flagged confidential do not exist
for a reader without ``ausschuss.vertraulich``: not in the page, not in the numbers, their ids
answer 404. A meeting or item of another group answers 404. Forms are modals (#760); a refused
entry comes back as a toast on the page, like on the setup pages (#593).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, ngettext
from tutti.models import (
    AttendanceStatus,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    WRITE,
    CommitteeReleaseAccess,
    CommitteeTemplatesAccess,
    CommitteeWriteAccess,
)
from tutti.modules.ausschuss.agenda import carry_over, order_meeting
from tutti.modules.ausschuss.assembly_views import assembly_context_of
from tutti.modules.ausschuss.bylaw_refs import BylawLinks
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.confidentiality import topic_stays_confidential
from tutti.modules.ausschuss.document_views import meeting_documents
from tutti.modules.ausschuss.history import MEETING_KIND, meeting_history_kind
from tutti.modules.ausschuss.history_text import ATTENDANCE_STATUS_LABELS
from tutti.modules.ausschuss.items import (
    ItemValues,
    create_item,
    delete_item,
    move_item,
    update_item,
)
from tutti.modules.ausschuss.loading import (
    item_in_group,
    meeting_in_group,
    section_in_group,
    template_in_group,
)
from tutti.modules.ausschuss.meeting_views import (
    OWN_CHOICES,
    meeting_list,
    meeting_page,
    new_meeting_choices,
    parse_status_filter,
)
from tutti.modules.ausschuss.meetings import (
    MEETING_STATUS_LABELS,
    MeetingValues,
    add_section,
    cancel_meeting,
    delete_meeting,
    delete_section,
    plan_meeting,
    reinstate_meeting,
    reschedule_meeting,
    set_own_attendance,
)
from tutti.modules.ausschuss.project_link_views import links_for_page
from tutti.modules.ausschuss.quorum_views import SHARE_CHOICES, quorum_view, rules_view
from tutti.modules.ausschuss.setup_forms import (
    committee_path,
    moved,
    parse_date,
    parse_time,
    parse_uuid,
    refuse,
)
from tutti.modules.ausschuss.signing import signing_progress
from tutti.modules.ausschuss.templates import template_from_meeting
from tutti.modules.ausschuss.topic_views import suggestion_rows
from tutti.modules.ausschuss.visibility import visible_items
from tutti.modules.ausschuss.work_views import meeting_work
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class MeetingForm(BaseModel):
    """Fields of the dialog "Neue Sitzung", as text."""

    template: str = ""
    title: str = ""
    day: str = ""
    starts_at: str = ""
    location: str = ""
    online_url: str = ""


class RescheduleForm(BaseModel):
    """Fields of the dialog "Verschieben"."""

    day: str = ""
    starts_at: str = ""


class NameForm(BaseModel):
    """A name, for the template made from a meeting or a section of its own."""

    name: str = ""


class AttendanceForm(BaseModel):
    """The own answer: ``present``, ``online`` or ``excused``."""

    status: str = ""


class SectionForm(BaseModel):
    """A rubric (id) or a name for a new section; ``section`` names the one to delete."""

    rubric: str = ""
    name: str = ""
    section: str = ""


class ItemForm(BaseModel):
    """Fields of an agenda item; ``confidential`` is ``1`` when the box is ticked."""

    section: str = ""
    title: str = ""
    preparation: str = ""
    confidential: str = ""
    version: str = ""
    back: str = ""


class VersionForm(BaseModel):
    """The version of an item the user saw."""

    version: str = ""


class MoveForm(BaseModel):
    """The direction to move an item: ``up`` or ``down``."""

    direction: str = ""


class CarryForm(BaseModel):
    """The ids of the items to take over."""

    item_ids: list[str] = []


def meetings_page(ctx: GroupContext) -> str:
    """Builds the path of the list of meetings.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/meetings``.
    """
    return committee_path(ctx, "/meetings")


def meeting_path(ctx: GroupContext, meeting: CommitteeMeeting, tail: str = "") -> str:
    """Builds the path of the page of one meeting.

    :param ctx: Group context.
    :param meeting: The meeting.
    :param tail: Anchor or sub path to add.
    :return: ``/g/<slug>/committee/meetings/<id>`` plus the tail.
    """
    return f"{meetings_page(ctx)}/{meeting.id}{tail}"


def get_meeting(meeting_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> CommitteeMeeting:
    """Loads the meeting of the path from the group.

    :param meeting_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session of the request.
    :return: The meeting.
    :raises HTTPException: 404 for a meeting of another group.
    """
    try:
        return meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise not_found() from None


MeetingByPath = Annotated[CommitteeMeeting, Depends(get_meeting)]


def get_item(
    committee_item_id: uuid.UUID, meeting: MeetingByPath, ctx: GroupAccess, db: DbSession
) -> CommitteeItem:
    """Loads the item of the path from the meeting of the path.

    :param committee_item_id: Id from the path.
    :param meeting: Meeting from the path.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The item.
    :raises HTTPException: 404 for an item of another group or meeting, or a confidential one
        the reader may not see.
    """
    try:
        item = item_in_group(
            db, ctx.group, committee_item_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise not_found() from None
    section = db.get(CommitteeSection, item.section_id)
    if section is None or section.meeting_id != meeting.id:
        raise not_found()
    return item


ItemByPath = Annotated[CommitteeItem, Depends(get_item)]


def parse_version(value: str) -> int | None:
    """Reads the version of an item from a form.

    :param value: The sent text.
    :return: The number, ``None`` when empty or not a number (no check then).
    """
    try:
        return int(value)
    except ValueError:
        return None


def require_confidential(ctx: GroupContext, form: ItemForm) -> bool:
    """Reads the box "vertraulich" and refuses it without the right.

    :param ctx: Group context.
    :param form: The sent form.
    :return: Whether the item is to be confidential.
    :raises HTTPException: 403 when the box is set without ``ausschuss.vertraulich``.
    """
    confidential = form.confidential == "1"
    if confidential and not ctx.can(CONFIDENTIAL):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Für vertrauliche Punkte fehlt das Recht.")
        )
    return confidential


# --- List and page ----------------------------------------------------------------------------


@router.get("/meetings", response_class=HTMLResponse)
def list_meetings(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    status_filter: Annotated[str, Query(alias="status", max_length=16)] = "",
) -> HTMLResponse:
    """Shows the meetings: upcoming ones first, then past ones by year, with a status filter.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param status_filter: Only meetings in this status; an unknown value shows all.
    :return: The page.
    """
    chosen = parse_status_filter(status_filter)
    choices, default_id = new_meeting_choices(db, ctx)
    return templates.TemplateResponse(
        request,
        "ausschuss/meetings.html",
        {
            "ctx": ctx,
            "listing": meeting_list(db, ctx, chosen),
            "chosen": chosen.value if chosen else "",
            "status_labels": MEETING_STATUS_LABELS,
            "base": meetings_page(ctx),
            "template_choices": choices,
            "default_template_id": default_id,
            "today_iso": today().isoformat(),
        },
    )


@router.post("/meetings", response_model=None)
def create_meeting_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    form: Annotated[MeetingForm, Form()],
) -> RedirectResponse:
    """Plans a meeting from a template and expects the committee of the day.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the new meeting, or back to the list with a toast.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        template_id = parse_uuid(form.template, "template", _("Bitte eine Vorlage wählen."))
        template = template_in_group(db, ctx.group, template_id) if template_id else None
        day = parse_date(form.day, "day")
        if day is None:
            raise CommitteeError(_("Bitte einen Tag eingeben."), "day")
        meeting = plan_meeting(
            db,
            ctx.group,
            MeetingValues(
                day=day,
                title=form.title.strip() or None,
                starts_at=parse_time(form.starts_at, "starts_at"),
                location=form.location.strip() or None,
                online_url=form.online_url.strip() or None,
            ),
            template,
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meetings_page(ctx))
    db.commit()
    flash(request, _("Sitzung „{title}“ angelegt.").format(title=meeting.title))
    return redirect_to(meeting_path(ctx, meeting))


@router.get("/meetings/{meeting_id}", response_class=HTMLResponse)
def show_meeting(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    history: Annotated[bool, Query()] = False,
) -> HTMLResponse:
    """Shows a meeting with its agenda, the attendance and the actions.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param history: Whether to load the history below the page.
    :return: The page.
    """
    page = meeting_page(db, ctx, meeting)
    work = meeting_work(db, ctx, meeting, with_earlier=True)
    return templates.TemplateResponse(
        request,
        "ausschuss/meeting.html",
        {
            "ctx": ctx,
            "bylaw_links": BylawLinks(db, ctx),
            "meeting": meeting,
            "page": page,
            "quorum": quorum_view(
                db,
                ctx,
                meeting,
                meeting_path(ctx, meeting),
                meeting_path(ctx, meeting, "#teilnahme"),
            ),
            # The dialog "Regeln" of a planned meeting, for whoever may change them (#1449)
            "rules": rules_view(db, ctx, meeting),
            "share_choices": SHARE_CHOICES,
            "base": meeting_path(ctx, meeting),
            "list_path": meetings_page(ctx),
            "status_labels": MEETING_STATUS_LABELS,
            "attendance_labels": ATTENDANCE_STATUS_LABELS,
            "own_choices": OWN_CHOICES,
            "can_confidential": ctx.can(CONFIDENTIAL),
            "work": work,
            # Projects of the organisation linked to items and decisions (#772)
            "plinks": links_for_page(db, ctx, meeting, page, work),
            "docs": meeting_documents(db, ctx, request.app.state.settings, meeting),
            "suggestions": suggestion_rows(db, ctx, meeting)
            if ctx.can(WRITE) and meeting.status == MeetingStatus.PLANNED
            else ([], 0),
            "history_url": meeting_path(ctx, meeting, "/history") if history else None,
            "signing_progress": (
                signing_progress(db, meeting) if meeting.status == MeetingStatus.SIGNING else None
            ),
            **assembly_context_of(db, ctx, meeting),
        },
    )


# --- Actions on the meeting -------------------------------------------------------------------


@router.post("/meetings/{meeting_id}/reschedule", response_model=None)
def reschedule_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[RescheduleForm, Form()],
) -> RedirectResponse:
    """Moves a planned meeting to another day.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The new day and start.
    :return: Redirect to the meeting, with a toast.
    """
    try:
        day = parse_date(form.day, "day")
        if day is None:
            raise CommitteeError(_("Bitte einen Tag eingeben."), "day")
        reschedule_meeting(
            db, ctx.group, meeting, day, starts_at=parse_time(form.starts_at, "starts_at")
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Sitzung verschoben."))
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/cancel", response_model=None)
def cancel_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> RedirectResponse:
    """Cancels a meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Redirect to the meeting, with a toast.
    """
    try:
        cancel_meeting(db, meeting)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Sitzung abgesagt."))
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/reinstate", response_model=None)
def reinstate_route(
    request: Request, ctx: CommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> RedirectResponse:
    """Plans a cancelled meeting again.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Redirect to the meeting, with a toast.
    """
    try:
        reinstate_meeting(db, meeting)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Sitzung wieder angesetzt."))
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/delete", response_model=None)
def delete_route(
    request: Request,
    ctx: CommitteeReleaseAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> RedirectResponse:
    """Deletes a meeting with everything in it.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.freigeben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Redirect to the list, or back to the meeting with a toast when it is closed or
        has to stay (``meetings.keeps_minutes``).
    """
    title = meeting.title
    try:
        delete_meeting(db, meeting, file_store(request.app.state.settings))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Sitzung „{title}“ gelöscht.").format(title=title))
    return redirect_to(meetings_page(ctx))


@router.post("/meetings/{meeting_id}/save-as-template", response_model=None)
def save_as_template_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[NameForm, Form()],
) -> RedirectResponse:
    """Saves the structure of a meeting as a template.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The name of the template.
    :return: Redirect to the meeting, with a toast.
    """
    try:
        template = template_from_meeting(db, ctx.group, meeting, form.name.strip())
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Vorlage „{name}“ gespeichert.").format(name=template.name))
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/attendance", response_model=None)
def attendance_route(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[AttendanceForm, Form()],
) -> RedirectResponse:
    """Lets the reader say whether they come, come online or are excused.

    :param request: Current request.
    :param ctx: Group context; the service accepts members of the committee and
        people on the list.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The answer.
    :return: Redirect to the meeting, with a toast.
    """
    try:
        if not ctx.is_member:
            raise CommitteeError(_("Nur Mitglieder können ihre Teilnahme melden."))
        try:
            answer = AttendanceStatus(form.status)
        except ValueError:
            raise CommitteeError(_("Bitte eine Antwort wählen."), "status") from None
        set_own_attendance(db, ctx.group, meeting, ctx.membership, answer)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Deine Antwort ist eingetragen."))
    return redirect_to(meeting_path(ctx, meeting, "#teilnahme"))


# --- Sections ---------------------------------------------------------------------------------


@router.post("/meetings/{meeting_id}/sections", response_model=None)
def add_section_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[SectionForm, Form()],
) -> RedirectResponse:
    """Adds a rubric to the end of the agenda, from the rubrics of the group or with a name.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The chosen rubric or a name.
    :return: Redirect to the meeting, with a toast.
    :raises HTTPException: 404 for a rubric of another group.
    """
    try:
        rubric_id = parse_uuid(form.rubric, "rubric", _("Bitte eine Rubrik wählen."))
        add_section(
            db,
            ctx.group,
            meeting,
            rubric_id=rubric_id,
            name=None if rubric_id else form.name.strip(),
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Rubrik hinzugefügt."))
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/sections/delete", response_model=None)
def delete_section_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[SectionForm, Form()],
) -> RedirectResponse:
    """Removes a rubric without items from the agenda.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: ``section`` is the id of the rubric.
    :return: Redirect to the meeting, with a toast.
    :raises HTTPException: 404 for a rubric that is not one of the meeting.
    """
    try:
        section_id = parse_uuid(form.section, "section", _("Bitte eine Rubrik wählen."))
        if section_id is None:
            raise CommitteeError(_("Bitte eine Rubrik wählen."), "section")
        section = section_in_group(db, ctx.group, section_id)
        if section.meeting_id != meeting.id:
            raise LookupError(section_id)
        delete_section(db, section)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Rubrik entfernt."))
    return redirect_to(meeting_path(ctx, meeting))


# --- Items ------------------------------------------------------------------------------------


@router.post("/meetings/{meeting_id}/items", response_model=None)
def create_item_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[ItemForm, Form()],
) -> RedirectResponse:
    """Adds an item to the end of a rubric of the meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: Rubric, title, preparation and the box "vertraulich".
    :return: Redirect to the meeting, with a toast.
    :raises HTTPException: 403 for "vertraulich" without the right, 404 for a rubric that is not
        one of the meeting.
    """
    confidential = require_confidential(ctx, form)
    try:
        section_id = parse_uuid(form.section, "section", _("Bitte eine Rubrik wählen."))
        if section_id is None:
            raise CommitteeError(_("Bitte eine Rubrik wählen."), "section")
        section = section_in_group(db, ctx.group, section_id)
        if section.meeting_id != meeting.id:
            raise LookupError(section_id)
        item = create_item(
            db,
            ctx.group,
            section,
            ItemValues(
                title=form.title,
                preparation=form.preparation,
                confidential=confidential,
            ),
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Punkt angelegt."))
    if form.back == "minutes":
        return redirect_to(meeting_path(ctx, meeting, f"/minutes#item-{item.id}"))
    return redirect_to(meeting_path(ctx, meeting, f"#item-{item.id}"))


@router.post("/meetings/{meeting_id}/items/{committee_item_id}", response_model=None)
def update_item_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[ItemForm, Form()],
) -> RedirectResponse:
    """Changes an item and moves it to another rubric when one is chosen.

    The result text of the item stays as it is; it belongs to the minutes (#595).

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: The values and the version the user saw.
    :return: Redirect to the meeting; a newer version of the item comes back as a toast.
    :raises HTTPException: 403 for "vertraulich" without the right.
    """
    confidential = require_confidential(ctx, form)
    was_confidential = item.confidential
    try:
        update_item(
            db,
            ctx.group,
            item,
            ItemValues(
                title=form.title,
                preparation=form.preparation,
                result=item.result,
                confidential=confidential,
            ),
            parse_version(form.version),
        )
        target_id = parse_uuid(form.section, "section", _("Bitte eine Rubrik wählen."))
        if target_id is not None and target_id != item.section_id:
            target = section_in_group(db, ctx.group, target_id)
            move_item(db, item, target, index=10**6)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        target = meeting_path(ctx, meeting, f"#item-{item.id}")
        return refuse(request, error, target, keep_text=True)
    db.commit()
    if was_confidential and not item.confidential and topic_stays_confidential(db, item):
        flash(request, _("Punkt gespeichert. Das Thema dazu bleibt vertraulich."))
    else:
        flash(request, _("Punkt gespeichert."))
    return redirect_to(meeting_path(ctx, meeting, f"#item-{item.id}"))


@router.post("/meetings/{meeting_id}/items/{committee_item_id}/move", response_model=None)
def move_item_route(
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[MoveForm, Form()],
) -> RedirectResponse:
    """Moves an item one place up or down among the items the reader sees.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: The direction.
    :return: Redirect to the meeting.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    siblings = [
        each.id
        for each in visible_items(db, meeting, can_confidential)
        if each.section_id == item.section_id
    ]
    try:
        order_meeting(
            db,
            ctx.group,
            meeting,
            items={item.section_id: moved(siblings, item.id, form.direction)},
            can_confidential=can_confidential,
        )
    except CommitteeError:
        db.rollback()
    else:
        db.commit()
    return redirect_to(meeting_path(ctx, meeting, f"#item-{item.id}"))


@router.post("/meetings/{meeting_id}/items/{committee_item_id}/delete", response_model=None)
def delete_item_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[VersionForm, Form()],
) -> RedirectResponse:
    """Deletes an item.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: The version the user saw.
    :return: Redirect to the meeting, with a toast.
    """
    try:
        delete_item(db, item, parse_version(form.version))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Punkt gelöscht."))
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/carry-over", response_model=None)
def carry_over_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[CarryForm, Form()],
) -> RedirectResponse:
    """Takes chosen open items of the meeting before into this meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: Ids of the chosen items.
    :return: Redirect to the meeting, with a toast; an item taken before is refused as a whole.
    """
    try:
        ids = [
            parse_uuid(text, "item_ids", _("Dieser Punkt lässt sich nicht übernehmen."))
            for text in form.item_ids
        ]
        wanted = [each for each in ids if each is not None]
        if not wanted:
            raise CommitteeError(_("Bitte mindestens einen Punkt wählen."), "item_ids")
        created = carry_over(db, ctx.group, meeting, wanted, can_confidential=ctx.can(CONFIDENTIAL))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(
        request,
        ngettext("{num} Punkt übernommen.", "{num} Punkte übernommen.", len(created)).format(
            num=len(created)
        ),
    )
    return redirect_to(meeting_path(ctx, meeting))


# --- History ----------------------------------------------------------------------------------


@router.get("/meetings/{meeting_id}/history", response_class=HTMLResponse)
def meeting_history(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a meeting, newest first.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        meeting_history_kind(db, ctx, meeting),
        meeting.id,
        url=meeting_path(ctx, meeting, "/history"),
        page_url=meeting_path(ctx, meeting, "?history=1"),
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/meetings/{meeting_id}/history", response_model=None)
def add_meeting_correction(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a meeting; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context; adding needs ``ausschuss.freigeben`` (403 without).
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param note: Text of the correction.
    :return: Redirect to the history on the page.
    """
    kind = history_kind_for(ctx, MEETING_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, meeting.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(meeting_path(ctx, meeting, "?history=1#verlauf"))
