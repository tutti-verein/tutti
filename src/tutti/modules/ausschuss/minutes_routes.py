# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page "Protokoll führen" of a meeting and its forms (#595), below ``/g/{slug}/committee``.

``GET /meetings/{id}/minutes`` shows the page: header, attendance, the items with their
preparation and a field for the result, and the closing at the end. Everything works with plain
forms; ``committee-minutes.js`` adds saving while typing and the attendance buttons without
reloading. For that the routes answer JSON when the request asks for it (``Accept:
application/json``) and redirect with a toast otherwise. Reading needs the read permission of
the module, writing ``ausschuss.schreiben`` (403 without), closing and reopening
``ausschuss.freigeben`` as well. Items flagged confidential are 404 for a reader without
``ausschuss.vertraulich``. A result saved on an older version is never written over silently:
the answer is 409 with both versions (JSON) or a page that shows both (form).
"""

from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import AttendanceStatus, ItemOutcome, MeetingStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, RELEASE, CommitteeWriteAccess
from tutti.modules.ausschuss.assembly_views import assembly_context_of
from tutti.modules.ausschuss.bylaw_refs import BylawLinks
from tutti.modules.ausschuss.common import (
    LOCKED_STATUSES,
    CommitteeError,
    ItemConflict,
    MeetingLocked,
    Person,
)
from tutti.modules.ausschuss.document_views import meeting_documents
from tutti.modules.ausschuss.history_text import ATTENDANCE_STATUS_LABELS, ITEM_OUTCOME_LABELS
from tutti.modules.ausschuss.items import save_result
from tutti.modules.ausschuss.loading import template_in_group
from tutti.modules.ausschuss.meeting_routes import (
    ItemByPath,
    MeetingByPath,
    meeting_path,
    parse_version,
)
from tutti.modules.ausschuss.meetings import (
    MEETING_STATUS_LABELS,
    MeetingValues,
    find_attendance,
    remove_attendance,
    set_attendance,
    update_meeting,
)
from tutti.modules.ausschuss.minutes import NextMeeting, ReleaseRequired, change_status
from tutti.modules.ausschuss.minutes_views import (
    ATTENDANCE_CHOICES,
    OUTCOME_CHOICES,
    WRITING_STATUSES,
    minutes_view,
)
from tutti.modules.ausschuss.project_link_views import links_for_page
from tutti.modules.ausschuss.quorum_views import quorum_view
from tutti.modules.ausschuss.setup_forms import parse_date, parse_time, parse_uuid, refuse
from tutti.modules.ausschuss.templates import default_template
from tutti.modules.ausschuss.visibility import next_open_item
from tutti.modules.ausschuss.work_views import meeting_work
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Marker of the people the buttons of the attendance cannot be used for: a removal
REMOVE = "remove"


class ResultForm(BaseModel):
    """The result of an item: its text, what became of it and the version the writer saw."""

    result: str = ""
    outcome: str = ""
    version: str = ""
    next: str = ""


class AttendanceForm(BaseModel):
    """One person of the attendance list: a member or a free name, and the new status."""

    membership: str = ""
    name: str = ""
    status: str = ""


class HeaderForm(BaseModel):
    """Times, chair and keeper of the minutes; a chosen member wins over the free name."""

    starts_at: str = ""
    ends_at: str = ""
    chair_member: str = ""
    chair_name: str = ""
    minutes_by_member: str = ""
    minutes_by_name: str = ""


# What the dialog of the times and people calls the members
HEADER_FIELDS = {
    "chair_membership_id": "chair_member",
    "minutes_by_membership_id": "minutes_by_member",
}


class StatusForm(BaseModel):
    """The wanted status, the reason for reopening and the next meeting to plan."""

    status: str = ""
    reason: str = ""
    next_meeting: str = ""
    next_day: str = ""
    next_template: str = ""


def minutes_path(ctx: GroupAccess, meeting, tail: str = "") -> str:
    """Builds the path of the page of the minutes.

    :param ctx: Group context.
    :param meeting: The meeting.
    :param tail: Anchor to add.
    :return: ``/g/<slug>/committee/meetings/<id>/minutes`` plus the tail.
    """
    return meeting_path(ctx, meeting, f"/minutes{tail}")


def wants_json(request: Request) -> bool:
    """Tells whether the caller is the script of the page and wants JSON back.

    :param request: Current request.
    :return: ``True`` when ``Accept`` names JSON.
    """
    return "application/json" in request.headers.get("accept", "")


def require_writing(meeting) -> None:
    """Refuses writing the minutes unless the meeting runs or is in review.

    :param meeting: The meeting.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: in any other status.
    """
    if meeting.status in LOCKED_STATUSES:
        raise MeetingLocked(meeting)
    if meeting.status not in WRITING_STATUSES:
        raise CommitteeError(
            _("Das Protokoll wird nur während der Sitzung und in der Durchsicht geschrieben.")
        )


def parse_outcome(value: str) -> ItemOutcome | None:
    """Reads what became of an item from a form.

    :param value: ``open``, ``done``, ``deferred`` or empty for no change.
    :return: The outcome, ``None`` when empty.
    :raises CommitteeError: for another text.
    """
    if not value.strip():
        return None
    try:
        return ItemOutcome(value.strip())
    except ValueError:
        raise CommitteeError(_("Unbekannter Stand des Punkts."), "outcome") from None


def fail(
    request: Request,
    error: CommitteeError,
    target: str,
    code: int = 422,
    names: Mapping[str, str] | None = None,
):
    """Answers a refused entry: JSON with the message, or a toast and back to the page.

    :param request: Current request.
    :param error: What the service refused.
    :param target: Path to return to without JSON.
    :param code: Status of the JSON answer.
    :param names: Name in the form by the name the service gives a field, where they differ.
    :return: The response.
    """
    if wants_json(request):
        return JSONResponse({"ok": False, "message": str(error)}, status_code=code)
    return refuse(request, error, target, names)


@router.get("/meetings/{meeting_id}/minutes", response_class=HTMLResponse)
def show_minutes(
    request: Request, ctx: GroupAccess, db: DbSession, meeting: MeetingByPath
) -> HTMLResponse:
    """Shows the minutes: to write while the meeting runs, read-only once it is closed.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The page; a planned or cancelled meeting shows a hint instead of the items.
    """
    view = minutes_view(db, ctx, meeting)
    work = (
        meeting_work(db, ctx, meeting, with_earlier=True)
        if meeting.status in WRITING_STATUSES
        else None
    )
    return templates.TemplateResponse(
        request,
        "ausschuss/minutes.html",
        {
            "ctx": ctx,
            "bylaw_links": BylawLinks(db, ctx),
            "meeting": meeting,
            "view": view,
            "quorum": quorum_view(
                db, ctx, meeting, meeting_path(ctx, meeting), minutes_path(ctx, meeting)
            ),
            "base": meeting_path(ctx, meeting),
            "minutes_url": minutes_path(ctx, meeting),
            "status_labels": MEETING_STATUS_LABELS,
            "attendance_labels": ATTENDANCE_STATUS_LABELS,
            "attendance_choices": ATTENDANCE_CHOICES,
            "outcome_choices": OUTCOME_CHOICES,
            "outcome_labels": ITEM_OUTCOME_LABELS,
            "can_confidential": ctx.can(CONFIDENTIAL),
            "docs": meeting_documents(db, ctx, request.app.state.settings, meeting),
            "work": work,
            # Projects of the organisation linked to items and decisions (#772)
            "plinks": links_for_page(db, ctx, meeting, view.page, work),
            **assembly_context_of(db, ctx, meeting),
        },
    )


@router.post("/meetings/{meeting_id}/minutes/items/{committee_item_id}", response_model=None)
def save_result_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    item: ItemByPath,
    form: Annotated[ResultForm, Form()],
):
    """Saves the result of an item and what became of it, under the version the writer saw.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param item: Item from the path.
    :param form: Text, outcome and version (required, 422 without).
    :return: JSON with the new version, or a redirect to the item; 409 with both versions when
        somebody else saved first, and 409 when the minutes are closed.
    :raises HTTPException: 404 when the item became confidential and the caller lacks the right.
    """
    target = minutes_path(ctx, meeting, f"#item-{item.id}")
    try:
        require_writing(meeting)
        version = parse_version(form.version)
        if version is None:
            raise CommitteeError(_("Die Version des Punkts fehlt."), "version")
        save_result(
            db,
            ctx.group,
            item,
            form.result.replace("\r\n", "\n"),
            version,
            parse_outcome(form.outcome),
            can_confidential=ctx.can(CONFIDENTIAL),
        )
    except ItemConflict as conflict:
        server = {
            "result": conflict.item.result or "",
            "outcome": conflict.item.outcome.value,
            "outcome_label": str(ITEM_OUTCOME_LABELS[conflict.item.outcome]),
            "version": conflict.item.version,
        }
        message = str(conflict)
        db.rollback()
        if wants_json(request):
            return JSONResponse(
                {"ok": False, "conflict": True, "message": message, "server": server},
                status_code=status.HTTP_409_CONFLICT,
            )
        return templates.TemplateResponse(
            request,
            "ausschuss/minutes_conflict.html",
            {
                "ctx": ctx,
                "meeting": meeting,
                "item": item,
                "server": server,
                "mine": {"result": form.result, "outcome": form.outcome},
                "minutes_url": minutes_path(ctx, meeting),
                "target": target,
                "save_url": minutes_path(ctx, meeting, f"/items/{item.id}"),
                "outcome_labels": ITEM_OUTCOME_LABELS,
            },
            status_code=status.HTTP_409_CONFLICT,
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except MeetingLocked as error:
        db.rollback()
        if wants_json(request):
            return JSONResponse(
                {"ok": False, "locked": True, "message": str(error)},
                status_code=status.HTTP_409_CONFLICT,
            )
        return refuse(request, error, minutes_path(ctx, meeting))
    except CommitteeError as error:
        db.rollback()
        return fail(request, error, target)
    db.commit()
    db.refresh(item)
    if wants_json(request):
        return JSONResponse({"ok": True, "version": item.version, "outcome": item.outcome.value})
    flash(request, _("Ergebnis gespeichert."))
    if form.next:
        # Without JavaScript "Speichern und weiter" still moves on, to the next open item
        following = next_open_item(db, meeting, item, ctx.can(CONFIDENTIAL))
        anchor = f"#item-{following.id}" if following else "#abschluss"
        target = minutes_path(ctx, meeting, anchor)
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/minutes/attendance", response_model=None)
def set_attendance_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[AttendanceForm, Form()],
):
    """Sets how a person took part, adds a guest or removes a person from the list.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: A member or a free name, and the status or ``remove``.
    :return: JSON with the status, or a redirect to the attendance; a refused entry (a member of
        another group, no person on removal, an unknown status) answers 422 for JSON.
    """
    target = minutes_path(ctx, meeting, "#teilnahme")
    try:
        require_writing(meeting)
        membership_id = parse_uuid(
            form.membership, "membership", _("Dieses Mitglied gibt es nicht.")
        )
        person = Person(membership_id=membership_id, name=form.name.strip() or None)
        if form.status == REMOVE:
            if person.membership_id is None and person.name is None:
                raise CommitteeError(_("Die Person fehlt."), "name")
            entry = find_attendance(db, meeting, person.membership_id, person.name)
            if entry is not None:
                remove_attendance(db, entry)
            result: dict = {"ok": True, "removed": True}
        else:
            try:
                answer = AttendanceStatus(form.status)
            except ValueError:
                raise CommitteeError(_("Bitte eine Antwort wählen."), "status") from None
            set_attendance(db, ctx.group, meeting, person, answer)
            result = {"ok": True, "removed": False, "status": answer.value}
    except CommitteeError as error:
        db.rollback()
        return fail(request, error, target, names={"membership_id": "membership"})
    db.commit()
    if wants_json(request):
        return JSONResponse(result)
    flash(request, _("Teilnahme gespeichert."))
    return redirect_to(target)


@router.post("/meetings/{meeting_id}/minutes/header", response_model=None)
def save_header_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[HeaderForm, Form()],
) -> RedirectResponse:
    """Saves start, end, chair and keeper of the minutes.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The times and the people.
    :return: Redirect to the page, with a toast.
    """
    try:
        chair_id = parse_uuid(
            form.chair_member, "chair_member", _("Dieses Mitglied gibt es nicht.")
        )
        keeper_id = parse_uuid(
            form.minutes_by_member, "minutes_by_member", _("Dieses Mitglied gibt es nicht.")
        )
        update_meeting(
            db,
            ctx.group,
            meeting,
            MeetingValues(
                day=meeting.day,
                title=meeting.title,
                starts_at=parse_time(form.starts_at, "starts_at"),
                ends_at=parse_time(form.ends_at, "ends_at"),
                location=meeting.location,
                online_url=meeting.online_url,
                chair=Person(chair_id, form.chair_name.strip() or None),
                minutes_by=Person(keeper_id, form.minutes_by_name.strip() or None),
            ),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, minutes_path(ctx, meeting), HEADER_FIELDS)
    db.commit()
    flash(request, _("Kopf des Protokolls gespeichert."))
    return redirect_to(minutes_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/minutes/status", response_model=None)
def change_status_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[StatusForm, Form()],
) -> RedirectResponse:
    """Takes the minutes one step: begin, hand in for review, step back, close or reopen.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``; closing and reopening need
        ``ausschuss.freigeben`` as well.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: Wanted status, reason, and the next meeting when closing.
    :return: Redirect to the page (to the meeting after a step back to ``planned``), with a toast.
    :raises HTTPException: 403 for closing or reopening without the right, 404 for a template of
        another group.
    """
    target = minutes_path(ctx, meeting)
    try:
        try:
            wanted = MeetingStatus(form.status)
        except ValueError:
            raise CommitteeError(_("Bitte einen Schritt wählen."), "status") from None
        next_meeting = None
        if form.next_meeting == "1":
            day = parse_date(form.next_day, "next_day")
            if day is None:
                raise CommitteeError(_("Bitte den Tag der nächsten Sitzung eingeben."), "next_day")
            template_id = parse_uuid(
                form.next_template, "next_template", _("Bitte eine Vorlage wählen.")
            )
            template = (
                template_in_group(db, ctx.group, template_id)
                if template_id
                else default_template(db, ctx.group)
            )
            next_meeting = NextMeeting(day, template)
        changed = change_status(
            db,
            ctx.group,
            meeting,
            wanted,
            ctx.user,
            can_release=ctx.can(RELEASE),
            reason=form.reason,
            next_meeting=next_meeting,
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except ReleaseRequired as error:
        db.rollback()
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, {"next_meeting.day": "next_day"})
    db.commit()
    messages = {
        MeetingStatus.PLANNED: _("Die Sitzung ist wieder geplant."),
        MeetingStatus.RUNNING: _("Die Sitzung läuft, das Protokoll kann geschrieben werden."),
        MeetingStatus.REVIEW: _("Das Protokoll liegt zur Durchsicht vor."),
        MeetingStatus.FINAL: _("Das Protokoll ist abgeschlossen."),
    }
    if changed.status == MeetingStatus.SIGNING:
        messages[wanted] = _("Das Protokoll ist abgeschlossen und wartet auf die Unterschriften.")
    flash(request, messages.get(wanted, _("Gespeichert.")))
    if wanted == MeetingStatus.PLANNED:
        return redirect_to(meeting_path(ctx, meeting))
    return redirect_to(target)
