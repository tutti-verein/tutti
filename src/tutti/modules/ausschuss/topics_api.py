# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the topic store of the committee (#598).

Below ``/api/v1/g/{slug}/committee``: ``GET|POST /topics``, ``GET|PATCH|DELETE /topics/{topic_id}``
(the single topic with its course through the meetings),
``GET /meetings/{meeting_id}/topic-suggestions`` and ``POST /meetings/{meeting_id}/topics``
(take topics onto the agenda). Reading needs the read permission of the module (checked by the
registry), writing ``ausschuss.schreiben`` (403 without; members without it cannot submit topics
for now). An object of another group and a confidential topic without ``ausschuss.vertraulich``
answer 404 and are missing from every list, suggestion and course; flagging a topic confidential
needs that right (403). A value that breaks a rule answers 422, closed minutes 409.
Deleting a topic keeps the agenda items that dealt with it.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import (
    CommitteeRubric,
    CommitteeTaskStatus,
    CommitteeTopic,
    DecisionResult,
    ItemOutcome,
    TopicStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, ApiCommitteeWriteAccess
from tutti.modules.ausschuss.api import (
    CommitteeResponsibleOut,
    not_found,
    refused,
    responsibles_out,
)
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    MAX_TEXT,
    CommitteeError,
    Person,
    label_from,
    lock_and_reread,
    membership_names,
)
from tutti.modules.ausschuss.decisions import decision_number
from tutti.modules.ausschuss.loading import topic_in_group
from tutti.modules.ausschuss.meetings_api import CommitteeItemOut, MeetingByPath, _item_out
from tutti.modules.ausschuss.responsibles import (
    MAX_RESPONSIBLES,
    responsibles_split,
    set_topic_responsibles,
)
from tutti.modules.ausschuss.topic_planning import (
    MAX_TAKE,
    TopicHistoryEntry,
    suggestions,
    take_into_meeting,
    topic_history,
)
from tutti.modules.ausschuss.topics import (
    TopicValues,
    create_topic,
    delete_topic,
    list_topics,
    set_topic_status,
    update_topic,
    values_from_topic,
)
from tutti.modules.ausschuss.visibility import item_numbers

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Answers ---------------------------------------------------------------------------------


class CommitteeTopicPersonOut(ResponseModel):
    """Who submitted a topic."""

    membership_id: uuid.UUID | None = Field(description="Member of the group, `null` for a name")
    name: str | None = Field(description="Free-text name, `null` for a member")
    display_name: str | None = Field(description="Name of the member or the free text")


class CommitteeTopicOut(ResponseModel):
    """A topic of the topic store."""

    id: uuid.UUID
    title: str
    description: str | None = Field(description="Markdown")
    rubric_id: uuid.UUID | None = Field(description="Rubric the topic belongs to")
    status: TopicStatus = Field(
        description="`requested`, `scheduled` (on the agenda of a meeting), `deferred` or `done`"
    )
    requested_by: CommitteeTopicPersonOut | None = Field(
        description="Who submitted the topic; `null` for none (e.g. a topic from a postponed item)"
    )
    wanted_for: date | None = Field(
        description="Day of the meeting the topic is wanted for, or a day of the month it is "
        "wanted in (by convention the first); a meeting of that day or month matches"
    )
    confidential: bool
    is_motion: bool = Field(description="A motion of a member for a general meeting (#755)")
    received_on: date | None = Field(
        description="Day a motion came in; set to today for a motion without a day"
    )
    motion_by: str | None = Field(description="Who put the motion, as text (#755)")
    responsible_ids: list[uuid.UUID] = Field(
        description="Members responsible for the topic itself, in addition to those of its rubric "
        "(#842), by name"
    )
    responsibles: list[CommitteeResponsibleOut] = Field(
        description="The same members with their names"
    )
    effective_responsibles: list[CommitteeResponsibleOut] = Field(
        description="Everyone responsible: the members of its rubric plus its own, each once"
    )
    created_at: datetime
    updated_at: datetime


class CommitteeTopicPage(PageOut[CommitteeTopicOut]):
    """One page of the topic store."""


class CommitteeTopicDecisionOut(ResponseModel):
    """A decision taken while a topic was on the agenda."""

    id: uuid.UUID
    number: str | None = Field(description="`2026-007`; `null` while the minutes are open")
    text: str
    result: DecisionResult = Field(description="`accepted` or `rejected`")


class CommitteeTopicTaskOut(ResponseModel):
    """A task that came out of a topic's item."""

    id: uuid.UUID
    title: str
    status: CommitteeTaskStatus = Field(description="`open`, `in_progress`, `done` or `dropped`")
    due_on: date | None


class CommitteeTopicHistoryOut(ResponseModel):
    """What happened with a topic in one meeting."""

    meeting_id: uuid.UUID
    meeting_day: date
    meeting_title: str | None
    section_name: str
    item_id: uuid.UUID
    item_title: str
    outcome: ItemOutcome = Field(description="`open`, `done` or `deferred`")
    preparation: str | None = Field(description="Markdown")
    result: str | None = Field(description="Markdown")
    decisions: list[CommitteeTopicDecisionOut]
    tasks: list[CommitteeTopicTaskOut]


class CommitteeTopicDetailOut(CommitteeTopicOut):
    """A topic with its course through the meetings."""

    history: list[CommitteeTopicHistoryOut] = Field(
        description="Every item that dealt with the topic, newest meeting first, with decisions "
        "and tasks; confidential items are missing without `ausschuss.vertraulich`"
    )


class CommitteeTopicSuggestionOut(CommitteeTopicOut):
    """A topic suggested for a meeting."""

    reason: str = Field(
        description="`wanted` (wanted for the day or month of the meeting), `deferred` or `open`"
    )


def topics_out(db: Session, topics: list[CommitteeTopic]) -> list[CommitteeTopicOut]:
    """Converts topics.

    :param db: Database session.
    :param topics: The topics, in the order to answer.
    :return: The answers.
    """
    people = membership_names(db, (topic.requested_by_membership_id for topic in topics))
    responsibles = _responsible_fields(db, topics)
    return [CommitteeTopicOut(**_fields(topic, people, responsibles)) for topic in topics]


def _responsible_fields(db: Session, topics: list[CommitteeTopic]) -> dict[uuid.UUID, dict]:
    """Reads the responsibles of many topics for the answers with a fixed number of queries (#842).

    :param db: Database session.
    :param topics: The topics.
    :return: The three responsible fields by topic id.
    """
    own, effective = responsibles_split(db, topics)
    return {
        topic.id: {
            "responsible_ids": [each.membership_id for each in own[topic.id]],
            "responsibles": responsibles_out(own[topic.id]),
            "effective_responsibles": responsibles_out(effective[topic.id]),
        }
        for topic in topics
    }


def _fields(
    topic: CommitteeTopic, people: dict[uuid.UUID, str], responsibles: dict[uuid.UUID, dict]
) -> dict:
    """Collects the fields all answers about a topic share.

    :param topic: The topic.
    :param people: Display names of the submitters by membership id (``membership_names``).
    :param responsibles: The responsible fields by topic id (`_responsible_fields`).
    :return: Values by field name.
    """
    person = None
    if topic.requested_by_membership_id is not None or topic.requested_by_name is not None:
        person = CommitteeTopicPersonOut(
            membership_id=topic.requested_by_membership_id,
            name=topic.requested_by_name,
            display_name=label_from(
                people, topic.requested_by_membership_id, topic.requested_by_name
            ),
        )
    return {
        "id": topic.id,
        "title": topic.title,
        "description": topic.description,
        "rubric_id": topic.rubric_id,
        "status": topic.status,
        "requested_by": person,
        "wanted_for": topic.wanted_for,
        "confidential": topic.confidential,
        "is_motion": topic.is_motion,
        "received_on": topic.received_on,
        "motion_by": topic.motion_by,
        **responsibles[topic.id],
        "created_at": topic.created_at,
        "updated_at": topic.updated_at,
    }


def history_out(entries: list[TopicHistoryEntry]) -> list[CommitteeTopicHistoryOut]:
    """Converts the course of a topic.

    :param entries: Entries from ``topic_planning.topic_history``.
    :return: The answers in the same order.
    """
    return [
        CommitteeTopicHistoryOut(
            meeting_id=entry.meeting.id,
            meeting_day=entry.meeting.day,
            meeting_title=entry.meeting.title,
            section_name=entry.section.name,
            item_id=entry.item.id,
            item_title=entry.item.title,
            outcome=entry.item.outcome,
            preparation=entry.item.preparation,
            result=entry.item.result,
            decisions=[
                CommitteeTopicDecisionOut(
                    id=decision.id,
                    number=decision_number(decision),
                    text=decision.text,
                    result=decision.result,
                )
                for decision in entry.decisions
            ],
            tasks=[
                CommitteeTopicTaskOut(
                    id=task.id, title=task.title, status=task.status, due_on=task.due_on
                )
                for task in entry.tasks
            ],
        )
        for entry in entries
    ]


# --- Inputs ----------------------------------------------------------------------------------


class CommitteeTopicInput(RequestModel):
    """A new topic; the caller is noted as the one who submitted it."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_TEXT, description="Markdown")
    rubric_id: uuid.UUID | None = Field(
        None, description="Rubric of the group; the agenda item lands in its section"
    )
    wanted_for: date | None = Field(
        None,
        description="Day of the meeting wanted, or a day (the first) of the month wanted",
    )
    confidential: bool = Field(False, description="Needs `ausschuss.vertraulich`")
    is_motion: bool = Field(False, description="A motion for a general meeting (#755)")
    received_on: date | None = Field(None, description="Day the motion came in; default today")
    motion_by: str | None = Field(None, max_length=MAX_NAME, description="Who put the motion")


class CommitteeTopicPatch(RequestModel):
    """Changes to a topic; only the fields sent change."""

    title: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_TEXT, description="Markdown")
    rubric_id: uuid.UUID | None = None
    wanted_for: date | None = None
    confidential: Omittable[bool] = Field(None, description="Needs `ausschuss.vertraulich`")
    is_motion: Omittable[bool] = None
    received_on: date | None = None
    motion_by: str | None = Field(None, max_length=MAX_NAME)
    responsible_ids: Omittable[list[uuid.UUID]] = Field(
        None,
        max_length=MAX_RESPONSIBLES,
        description="Members of the group responsible for the topic in addition to those of its "
        "rubric (#842); replaces the list, `[]` empties it, a member of another group is `422`",
    )
    status: Omittable[TopicStatus] = Field(
        None,
        description="Only `requested` (take a finished topic back) or `done` (settle it); "
        "`scheduled` and `deferred` come from the agenda, and a `scheduled` topic cannot be "
        "changed by hand (`409`)",
    )


class CommitteeTopicsInput(RequestModel):
    """Topics to put on the agenda of a meeting."""

    topic_ids: Annotated[list[uuid.UUID], Shown(max_items=MAX_TAKE)] = Field(
        min_length=1, description="Topics in the order they are put on the agenda"
    )


# --- Loading ---------------------------------------------------------------------------------


def get_topic(topic_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeTopic:
    """Loads the topic of the path from the group.

    :param topic_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The topic.
    :raises HTTPException: 404 for a topic of another group or a confidential one the caller may
        not see.
    """
    try:
        return topic_in_group(db, ctx.group, topic_id, can_confidential=ctx.can(CONFIDENTIAL))
    except LookupError:
        raise not_found() from None


TopicByPath = Annotated[CommitteeTopic, Depends(get_topic)]


def _require_confidential(ctx: ApiGroupAccess, confidential: bool | None) -> None:
    """Checks that only a caller with the right flags a topic confidential.

    :param ctx: Group context of the request.
    :param confidential: The flag as sent.
    :raises HTTPException: 403 when it is set without ``ausschuss.vertraulich``.
    """
    if confidential and not ctx.can(CONFIDENTIAL):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Für vertrauliche Themen fehlt das Recht.")
        )


def _check_rubric(db: Session, ctx: ApiGroupAccess, rubric_id: uuid.UUID | None) -> None:
    """Checks that a rubric is one of the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param rubric_id: Rubric as sent, or none.
    :raises HTTPException: 404 for a rubric of another group.
    """
    if rubric_id is None:
        return
    rubric = db.get(CommitteeRubric, rubric_id)
    if rubric is None or rubric.group_id != ctx.group.id:
        raise not_found()


# --- Routes ----------------------------------------------------------------------------------


@router.get("/topics")
def list_topics_api(
    ctx: ApiGroupAccess,
    db: DbSession,
    paging: Paging,
    status_filter: Annotated[
        TopicStatus | None,
        Query(alias="status", description="Only this status; without, everything not `done`"),
    ] = None,
    rubric_id: Annotated[uuid.UUID | None, Query(description="Only topics of this rubric")] = None,
    wanted_month: Annotated[
        str | None,
        Query(
            pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
            description="Only topics noted for this month, `YYYY-MM`",
        ),
    ] = None,
) -> CommitteeTopicPage:
    """Lists the topics of the topic store, by wanted day (those without one last).

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param status_filter: Only this status (query parameter ``status``).
    :param rubric_id: Only topics of this rubric.
    :param wanted_month: Only topics noted for this month.
    :return: The page; confidential ones are missing without ``ausschuss.vertraulich``.
    """
    month = date.fromisoformat(f"{wanted_month}-01") if wanted_month else None
    found = list_topics(
        db,
        ctx.group,
        ctx.can(CONFIDENTIAL),
        statuses=(status_filter,) if status_filter is not None else None,
        rubric_id=rubric_id,
        wanted_month=month,
    )
    return CommitteeTopicPage(**paging.of(topics_out(db, paging.slice(found)), len(found)))


@router.post("/topics", status_code=status.HTTP_201_CREATED)
def create_topic_api(
    body: CommitteeTopicInput, ctx: ApiCommitteeWriteAccess, db: DbSession
) -> CommitteeTopicOut:
    """Puts a topic into the store, status `requested`; the caller is noted as the submitter.

    :param body: The topic.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :return: The new topic.
    :raises HTTPException: 403 for `confidential` without ``ausschuss.vertraulich``, 404 for a
        rubric of another group, 422 for a value that breaks a rule.
    """
    _require_confidential(ctx, body.confidential)
    _check_rubric(db, ctx, body.rubric_id)
    try:
        topic = create_topic(
            db,
            ctx.group,
            TopicValues(
                title=body.title,
                description=body.description,
                rubric_id=body.rubric_id,
                # An app admin without membership is a stand-in that is never stored
                requested_by=Person(membership_id=ctx.membership.id if ctx.is_member else None),
                wanted_for=body.wanted_for,
                confidential=body.confidential,
                is_motion=body.is_motion,
                received_on=body.received_on,
                motion_by=body.motion_by,
            ),
        )
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    return topics_out(db, [topic])[0]


@router.get("/topics/{topic_id}")
def get_topic_api(
    ctx: ApiGroupAccess, db: DbSession, topic: TopicByPath
) -> CommitteeTopicDetailOut:
    """Reads a topic with its course through the meetings, newest first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :return: The topic and `history`.
    """
    entries = topic_history(db, topic, ctx.can(CONFIDENTIAL))
    return CommitteeTopicDetailOut(
        **_fields(
            topic,
            membership_names(db, [topic.requested_by_membership_id]),
            _responsible_fields(db, [topic]),
        ),
        history=history_out(entries),
    )


@router.patch("/topics/{topic_id}")
def update_topic_api(
    body: CommitteeTopicPatch, ctx: ApiCommitteeWriteAccess, db: DbSession, topic: TopicByPath
) -> CommitteeTopicOut:
    """Changes a topic; only the fields sent change.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :return: The changed topic.
    :raises HTTPException: 403 for `confidential` without ``ausschuss.vertraulich``, 404 for a
        rubric of another group, 422 for a value that breaks a rule, `null` for a field that
        cannot be empty, or a status other than `requested` and `done`.
    """
    sent = body.model_dump(exclude_unset=True)
    _require_confidential(ctx, sent.get("confidential"))
    if "rubric_id" in sent:
        _check_rubric(db, ctx, sent["rubric_id"])
    try:
        changes = {
            key: sent[key]
            for key in (
                "title",
                "description",
                "rubric_id",
                "wanted_for",
                "confidential",
                "is_motion",
                "received_on",
                "motion_by",
            )
            if key in sent
        }
        lock_and_reread(db, topic)  # The fields not sent stay as they are by now
        if changes:
            update_topic(db, ctx.group, topic, replace(values_from_topic(topic), **changes))
        if "status" in sent:
            set_topic_status(db, topic, body.status)  # type: ignore[arg-type]
        if "responsible_ids" in sent:
            set_topic_responsibles(db, ctx.group, topic, body.responsible_ids or [])
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error, {"membership_id": "responsible_ids"}) from None
    db.commit()
    return topics_out(db, [topic])[0]


@router.delete("/topics/{topic_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_topic_api(ctx: ApiCommitteeWriteAccess, db: DbSession, topic: TopicByPath) -> Response:
    """Deletes a topic; the agenda items that dealt with it stay, without the link.

    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param topic: Topic from the path.
    :return: Empty answer.
    """
    try:
        delete_topic(db, topic)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/meetings/{meeting_id}/topic-suggestions")
def list_topic_suggestions(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> list[CommitteeTopicSuggestionOut]:
    """Lists the topics worth putting on the agenda of a meeting.

    First the topics wanted for the day or month of the meeting (`reason` `wanted`), then the
    others that wait: `deferred` before `open`, the longest waiting first. Topics wanted for a
    later month are not suggested yet.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The suggestions in the order to show them.
    """
    found = suggestions(db, ctx.group, meeting, ctx.can(CONFIDENTIAL))
    people = membership_names(db, (entry.topic.requested_by_membership_id for entry in found))
    responsibles = _responsible_fields(db, [entry.topic for entry in found])
    return [
        CommitteeTopicSuggestionOut(
            **_fields(entry.topic, people, responsibles), reason=entry.reason
        )
        for entry in found
    ]


@router.post("/meetings/{meeting_id}/topics", status_code=status.HTTP_201_CREATED)
def take_topics_api(
    body: CommitteeTopicsInput,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> list[CommitteeItemOut]:
    """Puts topics on the agenda of a planned or running meeting, several at once.

    Every topic becomes an item at the end of the section of its rubric (`Sonstiges` without
    one; a section is added if the meeting has none) and is `scheduled`. All or none.

    :param body: Ids of the topics.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The new items in the order of the ids.
    :raises HTTPException: 404 for a topic of another group or a confidential one the caller may
        not see, 409 when the minutes are closed, 422 when the meeting is not planned or running,
        an id is listed twice or a topic is on an agenda already or done.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    try:
        created = take_into_meeting(
            db, ctx.group, meeting, body.topic_ids, can_confidential=can_confidential
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from None
    db.commit()
    numbers = item_numbers(db, meeting, can_confidential)
    return [_item_out(item, numbers[item.id]) for item in created]
