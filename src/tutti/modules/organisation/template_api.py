# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for templates, copies and shifts below ``/api/v1/g/{slug}/organisation`` (#448).

``GET|POST …/templates`` list the templates and create one,
``GET|PUT|DELETE …/templates/{template_id}`` read, replace and delete one. A template travels as
the same document as the file of export and import (``blueprint_doc.TemplateDocument``): days as
offsets to the event day, persons only as functions. ``GET …/templates/{template_id}/preview``
computes the days on an anchor day and suggests the persons of the previous project,
``POST …/templates/{template_id}/projects`` creates a project from it.
``GET …/projects/{project_id}/people`` lists the persons of a project with their functions,
``POST …/projects/{project_id}/template`` saves a project as template,
``POST …/projects/{project_id}/copy`` plans it once more on a new day ("Nächstes Mal planen") and
``POST …/projects/{project_id}/shift`` moves every day of it.

Templates need ``organisation.vorlagen``; creating a project from one also
``organisation.schreiben`` (403 without), copy and shift ``organisation.schreiben``. A template or
project of another group answers 404, a value that breaks a rule 422 with a German message.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import Field

from tutti.access import GroupContext
from tutti.api.errors import refused_field
from tutti.api.models import ClockTime, RequestModel, ResponseModel
from tutti.api.versions import SEEN_VERSION, SeenText, lock_and_compare
from tutti.db import DbSession
from tutti.fingerprint import fingerprint
from tutti.i18n import _
from tutti.models import PlanningTemplate, ProjectKind
from tutti.modules.organisation.access import (
    CASH,
    HELPERS,
    WRITE,
    ApiOrganisationTemplatesAccess,
    ApiOrganisationWriteAccess,
)
from tutti.modules.organisation.api import ProjectByPath, ProjectOut, _single_out, unprocessable
from tutti.modules.organisation.blueprint import (
    MAX_OFFSET,
    Assignment,
    anchor_of,
    read_project,
    read_template,
)
from tutti.modules.organisation.blueprint_doc import TemplateDocument, to_blueprint, to_document
from tutti.modules.organisation.drinks import keep_drinks, shown_plan
from tutti.modules.organisation.helpers import copy_parts
from tutti.modules.organisation.plan_templates import (
    TemplateRow,
    copy_project,
    create_template,
    delete_template,
    last_project_of,
    people_of,
    plan_preview,
    project_from_template,
    replace_template,
    save_as_template,
    shift_project,
    shift_project_to,
    suggest_lead,
    suggest_people,
    template_in_group,
    template_rows,
)
from tutti.modules.organisation.service import MAX_NAME, Person, PlanningError, member_choices

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

# Most functions one request assigns, far more than a template names
MAX_ROLES = 200
# Fields of an entry of the template document by their name in a blueprint
DOCUMENT_FIELDS = {"starts": "starts_offset", "ends": "ends_offset", "due": "due_offset"}


class TemplateSummaryOut(ResponseModel):
    """A template in the list, with the number of its entries."""

    id: uuid.UUID
    name: str
    kind: ProjectKind = Field(description="`event` with event days, `project` without")
    description: str | None
    event_days: int | None = Field(description="Number of event days, `null` for `project`")
    lead_role: str | None = Field(description="Function of the project lead")
    source_project_id: uuid.UUID | None = Field(
        description="Project it was last saved from, `null` without one or when it is gone"
    )
    packages: int = Field(description="Work packages")
    tasks: int = Field(description="Tasks")
    milestones: int = Field(description="Milestones")
    checklists: int = Field(description="Checklists")
    projects: int = Field(description="Projects made from it that still exist")
    updated_at: datetime


class TemplateOut(ResponseModel):
    """A template with its whole content."""

    id: uuid.UUID
    source_project_id: uuid.UUID | None = Field(
        description="Project it was last saved from, `null` without one or when it is gone"
    )
    created_at: datetime
    updated_at: datetime
    document: TemplateDocument = Field(
        description="Content, the same as the file of the export; its own `version` names the "
        "format"
    )
    version: str = Field(description="Changes with the content, send it with the `PUT`; opaque")


class TemplateReplaceInput(RequestModel):
    """The whole content a template shall have."""

    document: TemplateDocument = Field(description="New content, as in the answer of `GET`")
    version: SeenText = Field(description=SEEN_VERSION)


class PersonInput(RequestModel):
    """A person: a member of the group or a name without an account."""

    membership_id: uuid.UUID | None = Field(None, description="Membership of the group")
    name: str | None = Field(None, max_length=MAX_NAME, description="Free-text name, if no member")


class RolePersonInput(PersonInput):
    """The person who takes over a function of the template."""

    role: str = Field(min_length=1, max_length=MAX_NAME, description="Function of the template")


class RolePersonOut(ResponseModel):
    """A function of the template with the person suggested for it."""

    role: str = Field(description="Function of the template")
    membership_id: uuid.UUID | None = Field(description="Suggested member")
    name: str | None = Field(description="Suggested name without an account, `null` for a member")


class PreviewRowOut(ResponseModel):
    """One entry as it would be created on the anchor day."""

    kind: Literal["package", "task", "milestone", "checklist"] = Field(
        description="`package`, `task`, `milestone` or `checklist`"
    )
    name: str
    package: str | None = Field(description="Name of its work package")
    starts_on: date | None
    start_time: ClockTime | None = Field(description="`HH:MM`")
    due_on: date | None = Field(description="Due day, day of the milestone or last day")
    due_time: ClockTime | None = Field(description="`HH:MM`")
    role: str | None = Field(description="Function of the responsible person")
    items: int = Field(description="Items of a checklist")


class PreviewOut(ResponseModel):
    """A project from the template on an anchor day, before it is created."""

    anchor: date
    starts_on: date | None = Field(description="First day of the planning")
    ends_on: date | None = Field(description="Last day of the planning")
    event_starts_on: date | None
    event_ends_on: date | None
    previous_project_id: uuid.UUID | None = Field(
        description="Last project of the template, source of the suggestions"
    )
    lead: RolePersonOut = Field(description="Suggested lead, `role` is the function of the lead")
    people: list[RolePersonOut] = Field(description="Each function with its suggested person")
    rows: list[PreviewRowOut] = Field(description="Entries by day, without day last")


class UseInput(RequestModel):
    """A project from a template."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    anchor: date = Field(description="Event day for `event`, first day for `project`")
    lead: PersonInput | None = Field(
        None, description="Project lead; missing takes the suggestion, `{}` leaves it empty"
    )
    people: list[RolePersonInput] | None = Field(
        None,
        max_length=MAX_ROLES,
        description="Person per function; missing takes the suggestions, a function not listed "
        "stays without a person",
    )


class RoleOfPersonInput(RequestModel):
    """The function a person of the project stands for in the template."""

    person_key: str = Field(
        min_length=3,
        max_length=MAX_NAME + 2,
        description="`m:<membership id>` for a member, `n:<name>` for a name without an account",
    )
    role: str = Field(max_length=MAX_NAME, description="Function, empty for none")


class SaveInput(RequestModel):
    """A project saved as template."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    template_id: uuid.UUID | None = Field(
        None, description="Template to replace; missing creates a new one"
    )
    lead_role: str | None = Field(None, max_length=MAX_NAME, description="Function of the lead")
    roles: list[RoleOfPersonInput] = Field(
        default_factory=list,
        max_length=MAX_ROLES,
        description="Function per person of the project; a person not listed keeps the "
        "function the entry has",
    )


class CopyInput(RequestModel):
    """The project planned once more on a new day."""

    name: str = Field(min_length=1, max_length=MAX_NAME)
    anchor: date = Field(description="New event day for `event`, new first day for `project`")
    keep_people: bool = Field(True, description="Entries keep their responsible persons")
    requests: bool = Field(
        False,
        description=(
            "Put everybody on the request list of helpers (#542) on the list of the copy, with "
            "status `open`; needs `organisation.helfer`"
        ),
    )


class ShiftInput(RequestModel):
    """Moves every day of a project; send `anchor` or `days`."""

    anchor: date | None = Field(None, description="New event day or first day")
    days: int | None = Field(
        None, ge=-MAX_OFFSET, le=MAX_OFFSET, description="Days to move by, negative earlier"
    )


class PersonOfProjectOut(ResponseModel):
    """A person responsible for something in the project, for ``roles`` of the template."""

    person_key: str = Field(description="`m:<membership id>` or `n:<name>`")
    name: str | None = Field(description="Name as stored")
    role: str | None = Field(description="Function the entries have so far")


def summary_out(row: TemplateRow) -> TemplateSummaryOut:
    """Converts a template of the list.

    :param row: Template with its counts.
    :return: The answer.
    """
    template = row.template
    return TemplateSummaryOut(
        id=template.id,
        name=template.name,
        kind=template.kind,
        description=template.description,
        event_days=template.event_days,
        lead_role=template.lead_role,
        source_project_id=template.source_project_id,
        packages=row.packages,
        tasks=row.tasks,
        milestones=row.milestones,
        checklists=row.checklists,
        projects=row.projects,
        updated_at=template.updated_at,
    )


def template_out(db: DbSession, ctx: GroupContext, template: PlanningTemplate) -> TemplateOut:
    """Converts a template with its content.

    :param db: Database session.
    :param ctx: Group context; prices of the drinks need ``organisation.kasse`` (#1005).
    :param template: The template.
    :return: The answer.
    """
    document = to_document(shown_plan(ctx, read_template(db, template)))
    return TemplateOut(
        id=template.id,
        source_project_id=template.source_project_id,
        created_at=template.created_at,
        updated_at=template.updated_at,
        document=document,
        version=fingerprint(document.model_dump(mode="json")),
    )


def get_template(
    template_id: uuid.UUID, ctx: ApiOrganisationTemplatesAccess, db: DbSession
) -> PlanningTemplate:
    """Loads the template of the path from the group.

    :param template_id: Id from the path.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return template_in_group(db, ctx.group, template_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


TemplateByPath = Annotated[PlanningTemplate, Depends(get_template)]


def _member(value: uuid.UUID | None, members: set[uuid.UUID], field: str) -> uuid.UUID | None:
    """Checks a chosen member against the group.

    :param value: Membership id sent.
    :param members: Memberships of the group.
    :param field: Path of the field in the request.
    :return: The id, ``None`` for none.
    :raises HTTPException: 422 for a membership of another group.
    """
    if value is not None and value not in members:
        raise refused_field(field, _("Diese Person ist kein Mitglied der Gruppe."))
    return value


def _at_document(error: PlanningError, before: str = "") -> PlanningError:
    """Names the field of a refused template as its document does.

    :param error: Error of a blueprint, whose days have shorter names (``tasks.2.due``).
    :param before: Path of the document in the request.
    :return: The error; a circle of entries waiting for each other is about none of them.
    """
    if error.field is not None:
        path, dot, name = error.field.rpartition(".")
        if not path.startswith("extras"):
            name = DOCUMENT_FIELDS.get(name, name)
        error.field = f"{before}{path}{dot}{name}" if path or name != "depends_on" else None
    return error


def _role_person(role: str, person: Person) -> RolePersonOut:
    """Converts a suggested person.

    :param role: Function.
    :param person: The person, empty for nobody.
    :return: The answer.
    """
    return RolePersonOut(role=role, membership_id=person.membership_id, name=person.name)


@router.get("/templates")
def list_templates(ctx: ApiOrganisationTemplatesAccess, db: DbSession) -> list[TemplateSummaryOut]:
    """Lists the templates of the group by name.

    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :return: The templates with the number of their entries.
    """
    return [summary_out(row) for row in template_rows(db, ctx.group)]


@router.post("/templates", status_code=status.HTTP_201_CREATED)
def create_template_api(
    body: TemplateDocument, ctx: ApiOrganisationTemplatesAccess, db: DbSession
) -> TemplateOut:
    """Creates a template from a document, e.g. an exported file.

    :param body: The template.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :return: The new template.
    :raises HTTPException: 422 when a value breaks a rule (offsets, quarter hours, references).
    """
    try:
        template = create_template(db, ctx.group, keep_drinks(ctx, to_blueprint(body)))
    except PlanningError as error:
        db.rollback()
        raise unprocessable(_at_document(error)) from None
    db.commit()
    return template_out(db, ctx, template)


@router.get("/templates/{template_id}")
def get_template_api(
    ctx: ApiOrganisationTemplatesAccess, template: TemplateByPath, db: DbSession
) -> TemplateOut:
    """Reads a template with its whole content.

    The drinks and their prices are only part of it with ``organisation.kasse`` (#1005).

    :param ctx: Group context with ``organisation.vorlagen``.
    :param template: Template from the path.
    :param db: Database session of the request.
    :return: The template.
    """
    return template_out(db, ctx, template)


@router.put("/templates/{template_id}")
def replace_template_api(
    body: TemplateReplaceInput,
    ctx: ApiOrganisationTemplatesAccess,
    template: TemplateByPath,
    db: DbSession,
) -> TemplateOut:
    """Replaces the whole content of a template.

    Without ``organisation.kasse`` its drinks stay as they are, whatever is sent (#1005).

    :param body: The new content and the version it is based on.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param template: Template from the path.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 422 when a value breaks a rule, 409 when the template no longer has the
        `version` sent.
    """
    lock_and_compare(
        db, [ctx.group.id], body.version, lambda: template_out(db, ctx, template).version
    )
    try:
        plan = keep_drinks(ctx, to_blueprint(body.document), lambda: read_template(db, template))
        replace_template(db, template, plan)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(_at_document(error, "document.")) from None
    db.commit()
    return template_out(db, ctx, template)


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template_api(template: TemplateByPath, db: DbSession) -> Response:
    """Deletes a template; projects made from it stay.

    :param template: Template from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    """
    delete_template(db, template)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/templates/{template_id}/preview")
def preview_template_api(
    template: TemplateByPath,
    db: DbSession,
    anchor: Annotated[date, Query(description="Event day or first day of the new project")],
) -> PreviewOut:
    """Computes a project from the template on an anchor day and suggests its persons.

    The persons come from the last project of the template: for each function, who held it most
    often there.

    :param template: Template from the path.
    :param db: Database session of the request.
    :param anchor: The anchor day.
    :return: Days, entries and suggestions; nothing is written.
    :raises HTTPException: 422 when no calendar has one of the days.
    """
    plan = read_template(db, template)
    previous = last_project_of(db, template)
    roles = plan.roles()
    suggested = suggest_people(db, previous, roles)
    try:
        preview = plan_preview(plan, anchor)
    except PlanningError as error:
        raise unprocessable(error) from None
    return PreviewOut(
        anchor=preview.anchor,
        starts_on=preview.starts_on,
        ends_on=preview.ends_on,
        event_starts_on=preview.event_starts_on,
        event_ends_on=preview.event_ends_on,
        previous_project_id=previous.id if previous else None,
        lead=_role_person(plan.lead_role or "", suggest_lead(previous)),
        people=[_role_person(role, suggested.get(role, Person())) for role in roles],
        rows=[
            PreviewRowOut(
                kind=row.kind,
                name=row.name,
                package=row.package or None,
                starts_on=row.starts_on,
                start_time=row.start_time,
                due_on=row.due_on,
                due_time=row.due_time,
                role=row.role,
                items=row.items,
            )
            for row in preview.rows
        ],
    )


def _require_write(ctx: GroupContext) -> None:
    """Lets only members through who may also create projects.

    :param ctx: Group context with ``organisation.vorlagen``.
    :raises HTTPException: 403 without ``organisation.schreiben``.
    """
    if not ctx.can(WRITE):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


@router.post("/templates/{template_id}/projects", status_code=status.HTTP_201_CREATED)
def create_from_template_api(
    body: UseInput, ctx: ApiOrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
) -> ProjectOut:
    """Creates a project from a template; persons left out take the suggestions.

    The project is not linked to the template: it remembers the template and the previous
    project as origin, a later change of the template does not touch it.

    :param body: Name, anchor day and persons.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The new project.
    :raises HTTPException: 403 without ``organisation.schreiben``; 422 without anchor day for a
        template with days or for a member of another group.
    """
    _require_write(ctx)
    members = {each for each, __ in member_choices(db, ctx.group)}
    previous = last_project_of(db, template)
    plan = read_template(db, template)
    if body.people is None:
        people = suggest_people(db, previous, plan.roles())
    else:
        people = {
            each.role: Person(
                membership_id=_member(each.membership_id, members, f"people.{place}.membership_id"),
                name=each.name,
            )
            for place, each in enumerate(body.people)
        }
    if body.lead is None:
        lead = suggest_lead(previous)
    else:
        chosen = _member(body.lead.membership_id, members, "lead.membership_id")
        lead = Person(membership_id=chosen, name=body.lead.name)
    try:
        project = project_from_template(
            db, ctx.group, template, body.name, body.anchor, Assignment(people=people, lead=lead)
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_out(db, project)


@router.get("/projects/{project_id}/people")
def project_people_api(
    ctx: ApiOrganisationTemplatesAccess, db: DbSession, project: ProjectByPath
) -> list[PersonOfProjectOut]:
    """Lists the persons responsible in a project, the keys for ``roles`` of a template.

    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: Persons with their function so far.
    :raises HTTPException: 422 when the project has days but no anchor day.
    """
    del ctx
    try:
        plan = read_project(db, project)
    except PlanningError as error:
        raise unprocessable(error) from None
    return [
        PersonOfProjectOut(person_key=key, name=name, role=role)
        for key, name, role in people_of(plan)
    ]


@router.post("/projects/{project_id}/template", status_code=status.HTTP_201_CREATED)
def save_as_template_api(
    body: SaveInput, ctx: ApiOrganisationTemplatesAccess, db: DbSession, project: ProjectByPath
) -> TemplateOut:
    """Saves a project as template: days relative, persons as functions, no statuses or ticks.

    :param body: Name, template to replace and the function per person.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The template.
    :raises HTTPException: 404 for a template of another group; 422 when the project has days
        but no anchor day or a value breaks a rule.
    """
    target = None
    if body.template_id is not None:
        try:
            target = template_in_group(db, ctx.group, body.template_id)
        except LookupError:
            raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    roles = {each.person_key: each.role for each in body.roles}
    try:
        template = save_as_template(
            db,
            ctx.group,
            project,
            body.name,
            roles,
            body.lead_role,
            target,
            # Functions land in the project only for those who may change it
            write_back=ctx.can(WRITE),
            keep_drinks=not ctx.can(CASH),
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return template_out(db, ctx, template)


@router.post("/projects/{project_id}/copy", status_code=status.HTTP_201_CREATED)
def copy_project_api(
    body: CopyInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ProjectOut:
    """Plans a project once more on a new day ("Nächstes Mal planen"), without a template.

    Days move with the anchor day; statuses, ticks and done dates stay behind, contacts come
    along. The copy names the project as its ``origin_project_id``. With ``requests`` the people
    on the request list of helpers come along as open requests (#542).

    :param body: Name, new anchor day, whether the persons stay and the requests come along.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The new project.
    :raises HTTPException: 403 for ``requests`` without ``organisation.helfer``, 422 without
        anchor day for a project with days.
    """
    if body.requests and not ctx.can(HELPERS):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    try:
        copy = copy_project(
            db,
            ctx.group,
            project,
            body.name,
            body.anchor,
            body.keep_people,
            copy_parts(body.requests),
        )
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_out(db, copy)


@router.post("/projects/{project_id}/shift")
def shift_project_api(
    body: ShiftInput, ctx: ApiOrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> ProjectOut:
    """Moves every day of a project, to a new anchor day or by a number of days.

    :param body: ``anchor`` (needs an event day or first day) or ``days``.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The project with its new days.
    :raises HTTPException: 422 for neither or both values, an anchor day for a project without
        one, the day it has already, zero days or more than ten years.
    """
    del ctx
    if (body.anchor is None) == (body.days is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, _("Bitte entweder anchor oder days angeben.")
        )
    if body.anchor is not None and anchor_of(project) is None:
        raise refused_field(
            "anchor", _("Das Projekt hat keinen Tag, an dem es hängt; bitte days angeben.")
        )
    try:
        if body.anchor is not None:
            shift_project_to(db, project, body.anchor)
        else:
            shift_project(db, project, body.days or 0)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return _single_out(db, project)
