# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages and forms for the topic store of the committee (#598), below ``/g/{slug}/committee``.

``GET /topics`` is the page "Themen" (open topics by rubric, filters), ``GET /topics/{id}`` the page
of one topic with its course through the meetings. The forms submit, change, tick off and delete a
topic and take topics onto the agenda of a meeting, several at once, from that page and from the
suggestions on the page of a planned meeting. Reading needs the read permission of the module (the
registry), every change ``ausschuss.schreiben`` (403 without); flagging a topic confidential needs
``ausschuss.vertraulich`` (403). Confidential topics are missing from the lists and 404 by id
without that right. A refused entry comes back as a toast on the page the form came from.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import CommitteeMeeting, CommitteeTopic, TopicStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, WRITE, CommitteeWriteAccess
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.bylaw_refs import BylawLinks
from tutti.modules.ausschuss.common import CommitteeError, Person, lock_and_reread
from tutti.modules.ausschuss.confidentiality import has_items
from tutti.modules.ausschuss.loading import meeting_in_group, topic_in_group
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.responsibles import set_topic_responsibles
from tutti.modules.ausschuss.seat_routes import member_options
from tutti.modules.ausschuss.setup_forms import (
    committee_path,
    parse_date,
    parse_membership_ids,
    parse_uuid,
    refuse,
)
from tutti.modules.ausschuss.topic_planning import take_into_meeting
from tutti.modules.ausschuss.topic_views import (
    STATUS_FILTERS,
    filter_labels,
    parse_month,
    status_labels,
    topic_detail,
    topics_page,
)
from tutti.modules.ausschuss.topics import (
    TopicValues,
    create_topic,
    delete_topic,
    set_topic_status,
    update_topic,
    values_from_topic,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class TopicForm(BaseModel):
    """Fields of the dialog "Thema"; the wish is a meeting or a month, never both."""

    title: str = ""
    description: str = ""
    rubric: str = ""
    wanted_meeting: str = ""
    wanted_month: str = ""
    confidential: str = ""
    is_motion: str = ""
    motion_by: str = ""
    received_on: str = ""
    return_to: str = ""


class StatusForm(BaseModel):
    """The new status of a topic and where to return to."""

    status: str = ""
    return_to: str = ""


class ResponsiblesForm(BaseModel):
    """The members responsible for a topic (`membership_id` once each), see #842."""

    membership_id: list[str] = []
    return_to: str = ""


# Field of the dialog a refused wish belongs to; the day of a chosen meeting is never refused
WISH_NAMES = {"wanted_for": "wanted_month"}


class ReturnForm(BaseModel):
    """Where to return to after an action."""

    return_to: str = ""


class TakeForm(BaseModel):
    """Topics to put on an agenda, the meeting (for the page "Themen") and where to return to."""

    topic_ids: list[str] = []
    meeting: str = ""
    return_to: str = ""


def topics_path(ctx: GroupContext, tail: str = "") -> str:
    """Builds the path of the page "Themen".

    :param ctx: Group context.
    :param tail: Query or anchor to add.
    :return: ``/g/<slug>/committee/topics`` plus the tail.
    """
    return committee_path(ctx, f"/topics{tail}")


def topic_path(ctx: GroupContext, topic: CommitteeTopic) -> str:
    """Builds the path of the page of one topic.

    :param ctx: Group context.
    :param topic: The topic.
    :return: ``/g/<slug>/committee/topics/<id>``.
    """
    return topics_path(ctx, f"/{topic.id}")


def wish_from(db: Session, ctx: GroupContext, form: TopicForm):
    """Reads what a topic is wanted for from the dialog.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The sent form.
    :return: The day of the chosen meeting, the first day of the chosen month, ``None`` for none.
    :raises HTTPException: 404 for a meeting of another group.
    :raises CommitteeError: when both are given or the month cannot be read.
    """
    chosen = parse_uuid(form.wanted_meeting, "wanted_meeting", _("Diese Sitzung gibt es nicht."))
    month = form.wanted_month.strip()
    if chosen is not None and month:
        raise CommitteeError(
            _("Bitte entweder eine Sitzung oder einen Monat wählen."), "wanted_month"
        )
    if chosen is not None:
        try:
            return meeting_in_group(db, ctx.group, chosen).day
        except LookupError:
            raise not_found() from None
    if month:
        day = parse_month(month)
        if day is None:
            raise CommitteeError(_("Bitte einen gültigen Monat eingeben."), "wanted_month")
        return day
    return None


def topic_values(db: Session, ctx: GroupContext, form: TopicForm, base: TopicValues) -> TopicValues:
    """Reads a topic from the sent dialog on top of the values it has.

    :param db: Database session.
    :param ctx: Group context.
    :param form: The sent form.
    :param base: Values to keep for what the dialog does not carry (who submitted it).
    :return: The values.
    :raises HTTPException: 403 for ``confidential`` without ``ausschuss.vertraulich``.
    :raises CommitteeError: for a rubric or a wish that cannot be read.
    """
    confidential = form.confidential == "1"
    if confidential and not ctx.can(CONFIDENTIAL):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    is_motion = form.is_motion == "1"
    return TopicValues(
        title=form.title,
        description=form.description.replace("\r\n", "\n") or None,
        rubric_id=parse_uuid(form.rubric, "rubric", _("Diese Rubrik gibt es nicht.")),
        requested_by=base.requested_by,
        wanted_for=wish_from(db, ctx, form),
        of_meeting=bool(form.wanted_meeting.strip()),
        confidential=confidential,
        # A motion of a member to a general meeting (#755): who put it and the day it came in;
        # without a day the service takes today
        is_motion=is_motion,
        received_on=parse_date(form.received_on, "received_on") if is_motion else None,
        motion_by=form.motion_by if is_motion else None,
    )


def get_topic(topic_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> CommitteeTopic:
    """Loads the topic of the path from the group.

    :param topic_id: Id from the path.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :return: The topic.
    :raises HTTPException: 404 for a topic of another group or a confidential one without the
        right.
    """
    try:
        return topic_in_group(db, ctx.group, topic_id, can_confidential=ctx.can(CONFIDENTIAL))
    except LookupError:
        raise not_found() from None


def get_writable_topic(
    topic_id: uuid.UUID, ctx: CommitteeWriteAccess, db: DbSession
) -> CommitteeTopic:
    """Loads the topic of the path for a change.

    :param topic_id: Id from the path.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The topic.
    :raises HTTPException: 404 for a topic of another group or a confidential one without the
        right.
    """
    return get_topic(topic_id, ctx, db)


TopicByPath = Annotated[CommitteeTopic, Depends(get_topic)]
WritableTopic = Annotated[CommitteeTopic, Depends(get_writable_topic)]


@router.get("/topics", response_class=HTMLResponse)
def show_topics(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    status_filter: Annotated[str, Query(alias="status", max_length=16)] = "open",
    rubric: Annotated[str, Query(max_length=40)] = "",
    month: Annotated[str, Query(max_length=10)] = "",
) -> HTMLResponse:
    """Shows the open topics by rubric with filters and the buttons of a writer.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module and the read permission.
    :param db: Database session of the request.
    :param status_filter: ``open``, ``deferred``, ``requested``, ``scheduled``, ``done`` or ``all``.
    :param rubric: A rubric id.
    :param month: A month ``YYYY-MM`` the topics are wished for.
    :return: The page; confidential topics are missing without the right.
    """
    page = topics_page(db, ctx, status_filter, rubric, month)
    return templates.TemplateResponse(
        request,
        "ausschuss/topics.html",
        {
            "ctx": ctx,
            "bylaw_links": BylawLinks(db, ctx),
            "page": page,
            "base": committee_path(ctx),
            "page_url": topics_path(ctx),
            "return_url": topics_path(ctx, f"?{request.url.query}" if request.url.query else ""),
            "status_filters": STATUS_FILTERS,
            "filter_labels": filter_labels(),
            "status_labels": status_labels(),
        },
    )


@router.post("/topics", response_model=None)
def create_topic_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    form: Annotated[TopicForm, Form()],
) -> RedirectResponse:
    """Submits a topic; the member who sends the form is noted as the one who asked for it.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param form: The dialog.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 for ``confidential`` without the right, 404 for a meeting of
        another group.
    """
    target = back_to(ctx, form.return_to, topics_path(ctx))
    try:
        # An app admin without membership is a stand-in that is never stored
        asker = TopicValues(
            title="",
            requested_by=Person(membership_id=ctx.membership.id if ctx.is_member else None),
        )
        create_topic(db, ctx.group, topic_values(db, ctx, form, asker))
    except HTTPException:
        db.rollback()
        raise
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, WISH_NAMES)
    db.commit()
    flash(request, _("Thema eingereicht."))
    return redirect_to(target)


@router.post("/topics/take", response_model=None)
def take_from_topics_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    form: Annotated[TakeForm, Form()],
) -> RedirectResponse:
    """Puts the topics ticked on the page "Themen" onto the agenda of the chosen meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param form: The ticked topics and the meeting.
    :return: Redirect to the page; a toast says what was done.
    :raises HTTPException: 404 for a meeting or topic of another group or a confidential topic
        without the right.
    """
    target = back_to(ctx, form.return_to, topics_path(ctx))
    try:
        chosen = parse_uuid(form.meeting, "meeting", _("Diese Sitzung gibt es nicht."))
        if chosen is None:
            raise CommitteeError(_("Bitte eine Sitzung wählen."), "meeting")
        meeting = meeting_in_group(db, ctx.group, chosen)
    except LookupError:
        raise not_found() from None
    except CommitteeError as error:
        return refuse(request, error, target)
    return _take(request, ctx, db, meeting, form, target, meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/topics", response_model=None)
def take_into_meeting_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[TakeForm, Form()],
) -> RedirectResponse:
    """Puts the topics ticked among the suggestions onto the agenda of the meeting of the path.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The ticked topics.
    :return: Redirect back to the meeting with a toast.
    :raises HTTPException: 404 for a topic of another group or a confidential one without the
        right.
    """
    target = back_to(ctx, form.return_to, meeting_path(ctx, meeting))
    return _take(request, ctx, db, meeting, form, target, target)


def _take(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: Session,
    meeting: CommitteeMeeting,
    form: TakeForm,
    target: str,
    done_target: str,
) -> RedirectResponse:
    """Takes the ticked topics into a meeting and answers.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session.
    :param meeting: The meeting.
    :param form: The ticked topics.
    :param target: Where a refusal returns to.
    :param done_target: Where success goes to.
    :return: Redirect with a toast.
    :raises HTTPException: 404 for a topic that is none of the group or confidential for the
        caller.
    """
    try:
        ids = []
        for value in form.topic_ids:
            topic_id = parse_uuid(value, "topic_ids", _("Dieses Thema gibt es nicht."))
            if topic_id is not None:
                ids.append(topic_id)
        taken = take_into_meeting(
            db, ctx.group, meeting, ids, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(
        request,
        ngettext(
            "{num} Thema auf die Tagesordnung gesetzt.",
            "{num} Themen auf die Tagesordnung gesetzt.",
            len(taken),
        ).format(num=len(taken)),
    )
    return redirect_to(done_target)


@router.get("/topics/{topic_id}", response_class=HTMLResponse)
def show_topic(
    request: Request, ctx: GroupAccess, db: DbSession, topic: TopicByPath
) -> HTMLResponse:
    """Shows one topic with its course through the meetings, newest first.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :return: The page; confidential items, decisions and tasks are missing without the right.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/topic.html",
        {
            "ctx": ctx,
            "bylaw_links": BylawLinks(db, ctx),
            "topic": topic,
            "members": member_options(db, ctx.group) if ctx.can(WRITE) else [],
            "detail": topic_detail(db, ctx, topic),
            "base": committee_path(ctx),
            "list_path": topics_path(ctx),
            "page_url": topic_path(ctx, topic),
            "status_labels": status_labels(),
        },
    )


@router.post("/topics/{topic_id}", response_model=None)
def update_topic_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    topic: WritableTopic,
    form: Annotated[TopicForm, Form()],
) -> RedirectResponse:
    """Changes a topic: title, description, rubric, wish and the confidential flag.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :param form: The dialog.
    :return: Redirect back to the page with a toast.
    :raises HTTPException: 403 for ``confidential`` without the right, 404 for a meeting of
        another group.
    """
    target = back_to(ctx, form.return_to, topic_path(ctx, topic))
    was_confidential = topic.confidential
    try:
        lock_and_reread(db, topic)
        values = topic_values(db, ctx, form, values_from_topic(topic))
        update_topic(db, ctx.group, topic, values)
    except HTTPException:
        db.rollback()
        raise
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target, WISH_NAMES)
    db.commit()
    if was_confidential and not topic.confidential and has_items(db, topic):
        flash(
            request,
            _(
                "Thema gespeichert. In offenen Protokollen bleiben seine Punkte vertraulich, "
                "in abgeschlossenen gilt wieder, was dort steht."
            ),
        )
    else:
        flash(request, _("Thema gespeichert."))
    return redirect_to(target)


@router.post("/topics/{topic_id}/status", response_model=None)
def set_topic_status_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    topic: WritableTopic,
    form: Annotated[StatusForm, Form()],
) -> RedirectResponse:
    """Ticks a topic off as done or takes it back into the store.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :param form: The new status, ``done`` or ``requested``.
    :return: Redirect back to the page with a toast.
    """
    target = back_to(ctx, form.return_to, topics_path(ctx))
    try:
        wanted = TopicStatus(form.status)
    except ValueError:
        return refuse(request, CommitteeError(_("Diesen Status gibt es nicht.")), target)
    try:
        set_topic_status(db, topic, wanted)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.post("/topics/{topic_id}/delete", response_model=None)
def delete_topic_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    topic: WritableTopic,
    form: Annotated[ReturnForm, Form()],
) -> RedirectResponse:
    """Deletes a topic; the items that dealt with it stay, without the link.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :param form: Where to return to.
    :return: Redirect to the page "Themen" (the page of the topic is gone) with a toast.
    """
    target = back_to(ctx, form.return_to, topics_path(ctx))
    if target.startswith(topic_path(ctx, topic)):
        target = topics_path(ctx)
    try:
        delete_topic(db, topic)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Thema gelöscht."))
    return redirect_to(target)


@router.post("/topics/{topic_id}/responsibles", response_model=None)
def set_topic_responsibles_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    topic: WritableTopic,
    form: Annotated[ResponsiblesForm, Form()],
) -> RedirectResponse:
    """Sets the members responsible for a topic, in addition to those of its rubric (#842).

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :param form: The members, the field ``membership_id`` once per member; none empties the list.
    :return: Redirect back to the page with a toast; a member of another group is refused.
    """
    target = back_to(ctx, form.return_to, topic_path(ctx, topic))
    try:
        set_topic_responsibles(db, ctx.group, topic, parse_membership_ids(form.membership_id))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Zuständige gespeichert."))
    return redirect_to(target)
