# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the setup of the committee below ``/api/v1/g/{slug}/committee`` (#593).

``rubrics``: ``GET|POST …/rubrics``, ``GET|PATCH|DELETE …/rubrics/{rubric_id}``,
``PUT …/rubrics/order`` (sort) and ``POST …/rubrics/defaults`` (add the usual rubrics that are
missing). ``templates``: ``GET|POST …/templates``,
``GET|PATCH|DELETE …/templates/{committee_template_id}`` and
``POST …/templates/{committee_template_id}/copy``. ``seats`` (the line-up):
``GET|POST …/seats``, ``GET|PATCH|DELETE …/seats/{seat_id}`` and ``PUT …/seats/order``.

Reading needs the read permission of the module (checked by the registry), everything that
changes needs ``ausschuss.vorlagen`` (403 without). An object of another group answers 404, a
value that breaks a rule 422 with a German message, a rubric that is still used cannot be
deleted (409, archive it). The line-up grants no rights.
"""

import uuid
from dataclasses import replace
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.models import ClockTime, Omittable, RequestModel, ResponseModel, Shown
from tutti.date_limits import HistoricDay
from tutti.db import DbSession
from tutti.history.api import add_event_routes
from tutti.models import (
    CommitteeOffice,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeTemplate,
    Group,
    MeetingKind,
    QuorumMode,
    SeatKind,
)
from tutti.modules.ausschuss.access import TEMPLATES, ApiCommitteeTemplatesAccess
from tutti.modules.ausschuss.api import CommitteeResponsibleOut, responsibles_out, unprocessable
from tutti.modules.ausschuss.assembly_rules import AssemblyRules, assembly_rules_of
from tutti.modules.ausschuss.assembly_rules_api import (
    ASSEMBLY_NAMES,
    AssemblyRulesInput,
    AssemblyRulesOut,
    assembly_rules_out,
    merged_assembly,
)
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError, Person, person_label
from tutti.modules.ausschuss.history import RUBRIC_KIND, SEAT_KIND, TEMPLATE_KIND
from tutti.modules.ausschuss.loading import rubric_in_group, seat_in_group, template_in_group
from tutti.modules.ausschuss.quorum import Rules, rules_of
from tutti.modules.ausschuss.quorum_api import (
    RULES_NAMES,
    CommitteeRulesInput,
    CommitteeRulesOut,
    merged_rules,
    rules_out,
)
from tutti.modules.ausschuss.responsibles import (
    MAX_RESPONSIBLES,
    Responsible,
    rubric_responsibles_of,
    set_rubric_responsibles,
)
from tutti.modules.ausschuss.rubrics import (
    RubricRow,
    create_default_rubrics,
    create_rubric,
    delete_rubric,
    order_rubrics,
    rename_rubric,
    rubric_row,
    rubric_rows,
    set_rubric_archived,
)
from tutti.modules.ausschuss.seats import (
    MAX_SHORT_NAME,
    SeatValues,
    create_seat,
    delete_seat,
    is_current,
    order_seats,
    seats_of,
    seats_without_read,
    update_seat,
)
from tutti.modules.ausschuss.templates import (
    BLOCKS,
    MAX_SECTIONS,
    SectionValues,
    TemplateValues,
    copy_template,
    create_template,
    delete_template,
    template_sections,
    templates_of,
    update_template,
)

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


# --- Rubrics --------------------------------------------------------------------------------


class RubricOut(ResponseModel):
    """A rubric of the agenda."""

    id: uuid.UUID
    name: str
    position: int = Field(description="Place in the order, counted from 0")
    archived: bool = Field(description="Archived rubrics are not offered for new meetings")
    meetings: int = Field(description="Sections of meetings that were made from it")
    templates: int = Field(description="Templates that list it")
    responsible_ids: list[uuid.UUID] = Field(
        description="Members responsible for the rubric and all its topics (#842), by name"
    )
    responsibles: list[CommitteeResponsibleOut] = Field(
        description="The same members with their names"
    )
    created_at: datetime
    updated_at: datetime


class RubricInput(RequestModel):
    """A new rubric."""

    name: str = Field(min_length=1, max_length=MAX_NAME)


class RubricPatch(RequestModel):
    """Changes to a rubric; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    archived: Omittable[bool] = None
    responsible_ids: Omittable[list[uuid.UUID]] = Field(
        None,
        max_length=MAX_RESPONSIBLES,
        description="Members of the group responsible for the rubric and all its topics (#842); "
        "replaces the list, `[]` empties it, a member of another group is `422`",
    )


class CommitteeOrderInput(RequestModel):
    """Ids in the wanted order; what is not listed follows in its old order."""

    ids: list[uuid.UUID] = Field(max_length=500)


def rubric_out(row: RubricRow, responsibles: list[Responsible]) -> RubricOut:
    """Converts a rubric with its use.

    :param row: The rubric and its use.
    :param responsibles: Its responsible members.
    :return: The answer.
    """
    rubric = row.rubric
    return RubricOut(
        id=rubric.id,
        name=rubric.name,
        position=rubric.position,
        archived=rubric.archived,
        meetings=row.meetings,
        templates=row.templates,
        responsible_ids=[each.membership_id for each in responsibles],
        responsibles=responsibles_out(responsibles),
        created_at=rubric.created_at,
        updated_at=rubric.updated_at,
    )


def rubrics_out(db: Session, rows: list[RubricRow]) -> list[RubricOut]:
    """Converts rubrics with their use and responsibles, reading the responsibles at once.

    :param db: Database session.
    :param rows: The rubrics and their use.
    :return: The answers in the same order.
    """
    found = rubric_responsibles_of(db, [row.rubric for row in rows])
    return [rubric_out(row, found[row.rubric.id]) for row in rows]


def get_rubric(rubric_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeRubric:
    """Loads the rubric of the path from the group.

    :param rubric_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The rubric.
    :raises HTTPException: 404 for a rubric of another group.
    """
    try:
        return rubric_in_group(db, ctx.group, rubric_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


RubricByPath = Annotated[CommitteeRubric, Depends(get_rubric)]


@router.get("/rubrics")
def list_rubrics(
    ctx: ApiGroupAccess,
    db: DbSession,
    include_archived: Annotated[bool, Query(description="Also list archived rubrics")] = True,
) -> list[RubricOut]:
    """Lists the rubrics of the group in their order.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param include_archived: ``false`` leaves out the archived rubrics.
    :return: The rubrics.
    """
    return rubrics_out(db, rubric_rows(db, ctx.group, include_archived=include_archived))


@router.post("/rubrics", status_code=status.HTTP_201_CREATED)
def create_rubric_api(
    body: RubricInput, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> RubricOut:
    """Adds a rubric at the end of the order.

    :param body: The rubric.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The new rubric.
    :raises HTTPException: 422 for an empty or taken name.
    """
    try:
        rubric = create_rubric(db, ctx.group, body.name)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return rubrics_out(db, [rubric_row(db, rubric)])[0]


@router.put("/rubrics/order")
def order_rubrics_api(
    body: CommitteeOrderInput, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> list[RubricOut]:
    """Sorts the rubrics: the listed ids come first, the rest follows in its old order.

    :param body: Rubric ids in the wanted order.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: All rubrics in the new order.
    :raises HTTPException: 404 for a rubric of another group, 422 for an id listed twice.
    """
    try:
        order_rubrics(db, ctx.group, body.ids)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return rubrics_out(db, rubric_rows(db, ctx.group))


@router.post("/rubrics/defaults", status_code=status.HTTP_201_CREATED)
def create_default_rubrics_api(ctx: ApiCommitteeTemplatesAccess, db: DbSession) -> list[RubricOut]:
    """Adds the usual rubrics of a club that the group does not have yet.

    The names follow the language of the request (``Accept-Language``).

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The rubrics that were added, empty when all exist.
    """
    created = create_default_rubrics(db, ctx.group)
    db.commit()
    return rubrics_out(db, [rubric_row(db, rubric) for rubric in created])


@router.get("/rubrics/{rubric_id}")
def get_rubric_api(ctx: ApiGroupAccess, db: DbSession, rubric: RubricByPath) -> RubricOut:
    """Reads one rubric.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :return: The rubric.
    """
    return rubrics_out(db, [rubric_row(db, rubric)])[0]


@router.patch("/rubrics/{rubric_id}")
def update_rubric_api(
    body: RubricPatch, ctx: ApiCommitteeTemplatesAccess, db: DbSession, rubric: RubricByPath
) -> RubricOut:
    """Renames or archives a rubric or sets its responsibles; meetings keep the name they copied.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :return: The changed rubric.
    :raises HTTPException: 422 for an empty or taken name.
    """
    sent = body.model_fields_set
    try:
        if "name" in sent:
            rename_rubric(db, ctx.group, rubric, body.name)
        if "archived" in sent:
            set_rubric_archived(db, rubric, body.archived)
        if "responsible_ids" in sent:
            set_rubric_responsibles(db, ctx.group, rubric, body.responsible_ids)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error, {"membership_id": "responsible_ids"}) from None
    db.commit()
    return rubrics_out(db, [rubric_row(db, rubric)])[0]


@router.delete("/rubrics/{rubric_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rubric_api(
    ctx: ApiCommitteeTemplatesAccess, db: DbSession, rubric: RubricByPath
) -> Response:
    """Deletes a rubric that no meeting and no template uses.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param rubric: Rubric from the path.
    :return: Empty answer.
    :raises HTTPException: 422 while a meeting or a template uses the rubric.
    """
    try:
        delete_rubric(db, rubric)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Templates ------------------------------------------------------------------------------


class CommitteeTemplateSectionIn(RequestModel):
    """A rubric in a template."""

    rubric_id: uuid.UUID
    blocks: list[Annotated[str, Shown(one_of=lambda: BLOCKS)]] = Field(
        default_factory=list,
        max_length=10,
        description="Building blocks: `appointments` (dates and invitations), `birthdays`",
    )
    preset: str | None = Field(
        None, max_length=MAX_TEXT, description="Markdown the preparation of a new item starts with"
    )


class CommitteeTemplateSectionOut(ResponseModel):
    """A rubric of a template with its place."""

    id: uuid.UUID
    rubric_id: uuid.UUID
    rubric_name: str
    position: int
    blocks: list[str]
    preset: str | None


class CommitteeTemplateOut(ResponseModel):
    """A template with its rubrics in order."""

    id: uuid.UUID
    name: str
    title: str | None = Field(description="Title a meeting made from it starts with")
    location: str | None
    starts_at: ClockTime | None = Field(
        serialization_alias="start_time", description="Time of day `HH:MM`, on a quarter of an hour"
    )
    ends_at: ClockTime | None = Field(
        serialization_alias="end_time", description="Time of day `HH:MM`, on a quarter of an hour"
    )
    is_default: bool = Field(description="At most one template of a group is the default")
    rules: CommitteeRulesOut = Field(
        description="Rules of procedure (#754): quorum, majority, deciding vote, lines to sign; "
        "a meeting made from the template copies them"
    )
    assembly: AssemblyRulesOut = Field(
        description="Kind of the meeting and the rules of a general meeting (#755): periods of "
        "the invitation and of motions; a meeting made from the template copies them"
    )
    sections: list[CommitteeTemplateSectionOut]
    created_at: datetime
    updated_at: datetime


class CommitteeTemplateInput(RequestModel):
    """A new template."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    title: str | None = Field(None, max_length=MAX_NAME)
    location: str | None = Field(None, max_length=MAX_NAME)
    starts_at: ClockTime | None = Field(
        None, alias="start_time", description="`HH:MM`, on a quarter of an hour"
    )
    ends_at: ClockTime | None = Field(
        None, alias="end_time", description="`HH:MM`, on a quarter of an hour"
    )
    is_default: bool = Field(False, description="Make it the default, taking it from another")
    rules: CommitteeRulesInput | None = Field(
        None, description="Rules of procedure; fields left out take their default"
    )
    assembly: AssemblyRulesInput | None = Field(
        None,
        description="Kind and rules of a general meeting (#755); fields left out take their "
        "default",
    )
    sections: list[CommitteeTemplateSectionIn] = Field(
        default_factory=list, max_length=MAX_SECTIONS
    )


class CommitteeTemplatePatch(RequestModel):
    """Changes to a template; only the fields sent change."""

    name: Omittable[str] = Field(None, min_length=1, max_length=MAX_NAME)
    title: str | None = Field(None, max_length=MAX_NAME)
    location: str | None = Field(None, max_length=MAX_NAME)
    starts_at: ClockTime | None = Field(
        None, alias="start_time", description="`HH:MM`, on a quarter of an hour"
    )
    ends_at: ClockTime | None = Field(
        None, alias="end_time", description="`HH:MM`, on a quarter of an hour"
    )
    is_default: Omittable[bool] = Field(
        None, description="`true` takes the mark from the old default, `false` leaves none"
    )
    rules: Omittable[CommitteeRulesInput] = Field(
        None, description="Rules of procedure; only the fields sent change"
    )
    assembly: Omittable[AssemblyRulesInput] = Field(
        None, description="Kind and rules of a general meeting (#755); only the fields sent change"
    )
    sections: Omittable[list[CommitteeTemplateSectionIn]] = Field(
        None, max_length=MAX_SECTIONS, description="Replaces the rubrics, in this order"
    )


# What the services check for a template and a meeting stands in two objects of the request
TEMPLATE_NAMES = RULES_NAMES | ASSEMBLY_NAMES


class CommitteeTemplateCopyInput(RequestModel):
    """Name of the copy of a template."""

    name: str | None = Field(None, max_length=MAX_NAME, description="Default: `<name> (Kopie)`")


def template_out(db: DbSession, template: CommitteeTemplate) -> CommitteeTemplateOut:
    """Converts a template with its rubrics.

    :param db: Database session.
    :param template: The template.
    :return: The answer.
    """
    return CommitteeTemplateOut(
        id=template.id,
        name=template.name,
        title=template.title,
        location=template.location,
        starts_at=template.starts_at,
        ends_at=template.ends_at,
        is_default=template.is_default,
        rules=rules_out(rules_of(template)),
        assembly=assembly_rules_out(assembly_rules_of(template)),
        sections=[
            CommitteeTemplateSectionOut(
                id=section.id,
                rubric_id=rubric.id,
                rubric_name=rubric.name,
                position=section.position,
                blocks=list(section.blocks),
                preset=section.preset,
            )
            for section, rubric in template_sections(db, template)
        ],
        created_at=template.created_at,
        updated_at=template.updated_at,
    )


def _section_values(body: list[CommitteeTemplateSectionIn]) -> list[SectionValues]:
    """Converts the rubrics of a request.

    :param body: Rubrics as sent.
    :return: Values for the service.
    """
    return [SectionValues(each.rubric_id, each.blocks, each.preset) for each in body]


def get_template(
    committee_template_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> CommitteeTemplate:
    """Loads the template of the path from the group.

    :param committee_template_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return template_in_group(db, ctx.group, committee_template_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


TemplateByPath = Annotated[CommitteeTemplate, Depends(get_template)]


@router.get("/templates")
def list_templates(ctx: ApiGroupAccess, db: DbSession) -> list[CommitteeTemplateOut]:
    """Lists the templates of the group, the default first, then by name.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The templates with their rubrics.
    """
    return [template_out(db, template) for template in templates_of(db, ctx.group)]


@router.post("/templates", status_code=status.HTTP_201_CREATED)
def create_template_api(
    body: CommitteeTemplateInput, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> CommitteeTemplateOut:
    """Creates a template; the first one of a group becomes its default.

    :param body: The template with its rubrics in order.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The new template.
    :raises HTTPException: 404 for a rubric of another group, 422 for a value that breaks a rule.
    """
    assembly = merged_assembly(AssemblyRules(), body.assembly)
    # A general meeting counts no share of the members: its default is "any", "share" is refused
    default_rules = (
        Rules(quorum_mode=QuorumMode.ANY)
        if assembly.kind == MeetingKind.GENERAL_ASSEMBLY
        else Rules()
    )
    values = TemplateValues(
        name=body.name,
        title=body.title,
        location=body.location,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        is_default=body.is_default,
        sections=_section_values(body.sections),
        rules=merged_rules(default_rules, body.rules),
        assembly=assembly,
    )
    try:
        template = create_template(db, ctx.group, values)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error, TEMPLATE_NAMES) from None
    db.commit()
    return template_out(db, template)


@router.get("/templates/{committee_template_id}")
def get_template_api(
    ctx: ApiGroupAccess, db: DbSession, template: TemplateByPath
) -> CommitteeTemplateOut:
    """Reads one template with its rubrics.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The template.
    """
    return template_out(db, template)


@router.patch("/templates/{committee_template_id}")
def update_template_api(
    body: CommitteeTemplatePatch,
    ctx: ApiCommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
) -> CommitteeTemplateOut:
    """Changes a template; only the fields sent change, ``sections`` replaces all rubrics.

    :param body: Fields to change.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The changed template.
    :raises HTTPException: 404 for a rubric of another group, 422 for a value that breaks a rule.
    """
    sent = body.model_fields_set
    current = {
        name: getattr(body if name in sent else template, name)
        for name in ("name", "title", "location", "starts_at", "ends_at", "is_default")
    }
    values = TemplateValues(
        **current,
        sections=_section_values(body.sections) if body.sections is not None else None,
        rules=merged_rules(rules_of(template), body.rules),
        assembly=merged_assembly(assembly_rules_of(template), body.assembly),
    )
    try:
        update_template(db, ctx.group, template, values)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error, TEMPLATE_NAMES) from None
    db.commit()
    return template_out(db, template)


@router.post("/templates/{committee_template_id}/copy", status_code=status.HTTP_201_CREATED)
def copy_template_api(
    body: CommitteeTemplateCopyInput,
    ctx: ApiCommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
) -> CommitteeTemplateOut:
    """Copies a template with its rubrics; the copy is never the default.

    :param body: Name of the copy.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The copy.
    :raises HTTPException: 422 for a too long name.
    """
    try:
        copy = copy_template(db, ctx.group, template, body.name)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return template_out(db, copy)


@router.delete("/templates/{committee_template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template_api(
    ctx: ApiCommitteeTemplatesAccess, db: DbSession, template: TemplateByPath
) -> Response:
    """Deletes a template; meetings made from it stay.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Empty answer.
    """
    delete_template(db, template)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Seats ----------------------------------------------------------------------------------


# What a request calls the days, by their columns and form fields (#1285)
SEAT_REQUEST_NAMES = {"active_from": "starts_on", "active_to": "ends_on"}


class SeatOut(ResponseModel):
    """A seat of the line-up."""

    id: uuid.UUID
    membership_id: uuid.UUID | None = Field(description="Member of the group, `null` for a name")
    name: str | None = Field(description="Free-text name, `null` for a member")
    display_name: str | None = Field(description="Name of the member or the free text")
    short_name: str | None = Field(description="Nickname for the minutes, unique per group")
    function: str | None
    office_id: uuid.UUID | None = Field(description="Office of the seat (`…/offices`)")
    kind: SeatKind = Field(
        description="`elected`, `appointed`, `by_election` or `acting`; the last two hold until "
        "the next ordinary general meeting"
    )
    elected_on: date | None = Field(description="Day of the election or appointment")
    elected_until: date | None = Field(description="End of the term")
    position: int = Field(description="Place in the order, counted from 0")
    starts_on: date | None = Field(description="First day; empty when nobody noted it")
    ends_on: date | None = Field(description="Last day; empty while the seat is held")
    current: bool = Field(description="`false` once the last day lies in the past")
    lacks_read: bool | None = Field(
        description=(
            "`true` when the member holds no role with `ausschuss.lesen` and cannot read the "
            "minutes; `null` for a name, an ended seat and callers without `ausschuss.vorlagen`"
        )
    )
    created_at: datetime
    updated_at: datetime


class SeatInput(RequestModel):
    """A new seat: a member or a name."""

    membership_id: uuid.UUID | None = Field(None, description="Member of the group; wins over name")
    name: str | None = Field(None, max_length=MAX_NAME, description="Free-text name, if no member")
    short_name: str | None = Field(None, max_length=MAX_SHORT_NAME, description="Nickname")
    function: str | None = Field(
        None, max_length=MAX_NAME, description="Empty takes the office name"
    )
    starts_on: HistoricDay | None = None
    ends_on: HistoricDay | None = None
    office_id: uuid.UUID | None = None
    elected_on: HistoricDay | None = None
    elected_until: HistoricDay | None = Field(
        None, description="Empty with an office and `elected_on` is suggested from its term"
    )
    kind: SeatKind = SeatKind.ELECTED


class SeatPatch(RequestModel):
    """Changes to a seat; only the fields sent change (step down with `ends_on`)."""

    membership_id: uuid.UUID | None = None
    name: str | None = Field(None, max_length=MAX_NAME)
    short_name: str | None = Field(None, max_length=MAX_SHORT_NAME)
    function: str | None = Field(None, max_length=MAX_NAME)
    starts_on: HistoricDay | None = None
    ends_on: HistoricDay | None = None
    office_id: uuid.UUID | None = None
    elected_on: HistoricDay | None = None
    elected_until: HistoricDay | None = None
    kind: Omittable[SeatKind] = None


def _seat_out(db: DbSession, seat: CommitteeSeat, lacking: set[uuid.UUID] | None) -> SeatOut:
    """Converts a seat.

    :param db: Database session.
    :param seat: The seat.
    :param lacking: Ids of the seats without the right to read; ``None`` when the caller may
        not see that.
    :return: The answer.
    """
    return SeatOut(
        id=seat.id,
        membership_id=seat.membership_id,
        name=seat.name,
        display_name=person_label(db, seat.membership_id, seat.name),
        short_name=seat.short_name,
        function=seat.function,
        office_id=seat.office_id,
        kind=seat.kind,
        elected_on=seat.elected_on,
        elected_until=seat.elected_until,
        position=seat.position,
        starts_on=seat.active_from,
        ends_on=seat.active_to,
        current=is_current(seat),
        lacks_read=(seat.id in lacking) if lacking is not None and seat.membership_id else None,
        created_at=seat.created_at,
        updated_at=seat.updated_at,
    )


def _lacking(request: Request, db: DbSession, ctx: GroupContext) -> set[uuid.UUID] | None:
    """Finds the seats whose member cannot read the minutes, for callers who may see that.

    :param request: Current request, for the cache of permissions.
    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Seat ids; ``None`` without ``ausschuss.vorlagen``.
    """
    if not ctx.can(TEMPLATES):
        return None
    shared = getattr(request.app.state, "shared", None)
    return {seat.id for seat in seats_without_read(db, ctx.group, shared)}


def get_seat(seat_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> CommitteeSeat:
    """Loads the seat of the path from the group.

    :param seat_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The seat.
    :raises HTTPException: 404 for a seat of another group.
    """
    try:
        return seat_in_group(db, ctx.group, seat_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


SeatByPath = Annotated[CommitteeSeat, Depends(get_seat)]


@router.get("/seats")
def list_seats(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    current: Annotated[bool, Query(description="Only seats that have not ended")] = False,
) -> list[SeatOut]:
    """Lists the line-up in its order.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param current: ``true`` leaves out seats whose last day has passed.
    :return: The seats.
    """
    lacking = _lacking(request, db, ctx)
    return [_seat_out(db, seat, lacking) for seat in seats_of(db, ctx.group, current_only=current)]


@router.post("/seats", status_code=status.HTTP_201_CREATED)
def create_seat_api(
    body: SeatInput, request: Request, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> SeatOut:
    """Adds a seat at the end of the line-up.

    :param body: The seat.
    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The new seat.
    :raises HTTPException: 422 for a value that breaks a rule, e.g. a taken nickname.
    """
    values = SeatValues(
        person=Person(body.membership_id, body.name),
        short_name=body.short_name,
        function=body.function,
        active_from=body.starts_on,
        active_to=body.ends_on,
        office_id=body.office_id,
        elected_on=body.elected_on,
        elected_until=body.elected_until,
        kind=body.kind,
    )
    try:
        seat = create_seat(db, ctx.group, values)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error, SEAT_REQUEST_NAMES) from None
    db.commit()
    return _seat_out(db, seat, _lacking(request, db, ctx))


@router.put("/seats/order")
def order_seats_api(
    body: CommitteeOrderInput, request: Request, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> list[SeatOut]:
    """Sorts the line-up: the listed ids come first, the rest follows in its old order.

    :param body: Seat ids in the wanted order.
    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: All seats in the new order.
    :raises HTTPException: 404 for a seat of another group, 422 for an id listed twice.
    """
    try:
        order_seats(db, ctx.group, body.ids)
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    lacking = _lacking(request, db, ctx)
    return [_seat_out(db, seat, lacking) for seat in seats_of(db, ctx.group)]


@router.get("/seats/{seat_id}")
def get_seat_api(request: Request, ctx: ApiGroupAccess, db: DbSession, seat: SeatByPath) -> SeatOut:
    """Reads one seat.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :return: The seat.
    """
    return _seat_out(db, seat, _lacking(request, db, ctx))


def _function_follows_office(
    db: Session, group: Group, seat: CommitteeSeat, values: SeatValues, sent: set[str]
) -> SeatValues:
    """Lets the function follow a new office when it only repeated the name of the old one.

    A request that sends ``office_id`` and no ``function`` moves the seat to another office; the
    function that carried the old office's name then takes the new name, so the line-up does not
    show "Kassier" at the office "Schriftführung". A typed function stays.

    :param db: Database session.
    :param group: Group of the committee.
    :param seat: The seat before the change.
    :param values: The values the request builds.
    :param sent: Names of the fields the request sent.
    :return: The values, with the function replaced where it followed the old office.
    """
    if "office_id" not in sent or "function" in sent or values.office_id == seat.office_id:
        return values
    if seat.office_id is None or values.office_id is None:
        return values
    old, new = db.get(CommitteeOffice, seat.office_id), db.get(CommitteeOffice, values.office_id)
    if old is None or new is None or new.group_id != group.id or seat.function != old.name:
        return values
    return replace(values, function=new.name)


@router.patch("/seats/{seat_id}")
def update_seat_api(
    body: SeatPatch,
    request: Request,
    ctx: ApiCommitteeTemplatesAccess,
    db: DbSession,
    seat: SeatByPath,
) -> SeatOut:
    """Changes a seat; only the fields sent change. Sending `ends_on` lets somebody step down.

    Sending `membership_id` or `name` replaces the person: only the one sent counts, so a seat
    changes from a member to a name by sending `name` and `membership_id: null`.

    :param body: Fields to change.
    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :return: The changed seat.
    :raises HTTPException: 422 for a value that breaks a rule, e.g. a taken nickname.
    """
    sent = body.model_fields_set
    if {"membership_id", "name"} & sent:
        person = Person(
            body.membership_id if "membership_id" in sent else None,
            body.name if "name" in sent else None,
        )
    else:
        person = Person(seat.membership_id, seat.name)
    values = SeatValues(
        person=person,
        active_from=body.starts_on if "starts_on" in sent else seat.active_from,
        active_to=body.ends_on if "ends_on" in sent else seat.active_to,
        **{
            name: getattr(body if name in sent else seat, name)
            for name in (
                "short_name",
                "function",
                "office_id",
                "elected_on",
                "elected_until",
                "kind",
            )
        },
    )
    values = _function_follows_office(db, ctx.group, seat, values, sent)
    try:
        update_seat(db, ctx.group, seat, values)
    except CommitteeError as error:
        db.rollback()
        raise unprocessable(error, SEAT_REQUEST_NAMES) from None
    db.commit()
    return _seat_out(db, seat, _lacking(request, db, ctx))


@router.delete("/seats/{seat_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_seat_api(ctx: ApiCommitteeTemplatesAccess, db: DbSession, seat: SeatByPath) -> Response:
    """Deletes a seat; old minutes keep the names they show.

    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param seat: Seat from the path.
    :return: Empty answer.
    """
    delete_seat(db, seat)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- History of rubrics, templates and seats (#923) ------------------------------------------

add_event_routes(
    router,
    path="/rubrics/{rubric_id}",
    kind_key=RUBRIC_KIND,
    loader=RubricByPath,
    name="rubric",
    label="a rubric",
)
add_event_routes(
    router,
    path="/templates/{committee_template_id}",
    kind_key=TEMPLATE_KIND,
    loader=TemplateByPath,
    name="committee_template",
    label="a committee template",
)
add_event_routes(
    router,
    path="/seats/{seat_id}",
    kind_key=SEAT_KIND,
    loader=SeatByPath,
    name="seat",
    label="a seat",
)
