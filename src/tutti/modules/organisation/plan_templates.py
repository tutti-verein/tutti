# SPDX-License-Identifier: AGPL-3.0-or-later
"""Templates, copies and shifts of projects (#448): the rules both pages and API use.

Decisions of 05.12.2026: Tutti brings no templates of its own, only the demo data and the docs
show examples. Responsible people stand in a template as a function in free text ("Kassier");
when a project is made from it, people are assigned and the app suggests the person who held the
function in the previous project. A project stays not tied to its template: it remembers where it
came from (``origin_template_id``) and the project it follows (``origin_project_id``,
``previous_project``), changes flow back through "Als Vorlage speichern".

- ``project_from_template``: a new project on an anchor day, every day computed, people assigned
  by function; ``plan_preview`` shows the result before.
- ``save_as_template``: a project becomes a new template or replaces one, days relative to the
  event day; statuses, ticks and done dates are left out. People become functions; the functions
  are written back to the project, so the next project finds the same people again.
- ``copy_project`` ("Nächstes Mal planen"): a project, usually finished, copied onto a new day
  without a template, with its contacts (``contacts.copy_links``); its review is shown before.
- ``shift_project``: every day of a project moves by a number of days.

Templates are loaded restricted to the group (``template_in_group``), an id of another group
raises ``LookupError``. Input that breaks a rule raises ``PlanningError``.
"""

import uuid
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import date, time

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tutti.change_seq import lock_groups
from tutti.date_limits import check_days
from tutti.history.service import jsonable, record_event
from tutti.i18n import _, _l
from tutti.models import (
    Group,
    Membership,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningMilestone,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
    PlanningTemplate,
    PlanningTemplateChecklist,
    PlanningTemplateMilestone,
    PlanningTemplatePackage,
    PlanningTemplateTask,
    ProjectKind,
    ProjectStatus,
)
from tutti.modules.organisation.blueprint import (
    COPY_PARTS,
    MAX_OFFSET,
    Anchor,
    Assignment,
    Blueprint,
    ItemPlan,
    anchor_of,
    check_blueprint,
    day_of,
    project_days,
    read_project,
    read_template,
    write_project,
    write_template,
)
from tutti.modules.organisation.checklists import items as checklist_items
from tutti.modules.organisation.contacts import copy_links
from tutti.modules.organisation.drink_copies import DRINKS_PART_KEY
from tutti.modules.organisation.module_links import shift_reservations
from tutti.modules.organisation.service import (
    PROJECT_FIELDS,
    PROJECT_KIND,
    Person,
    PlanningError,
    _changes,
    _snapshot,
    add_days,
)
from tutti.modules.organisation.tasks import person_key

# German name of the function of the project lead when the template names none
LEAD_LABEL = _l("Projektleitung")


@dataclass(frozen=True)
class TemplateRow:
    """A template in the list, with the number of its entries.

    :param template: The template.
    :param packages: Number of work packages.
    :param tasks: Number of tasks.
    :param milestones: Number of milestones.
    :param checklists: Number of checklists.
    :param projects: Projects made from it.
    """

    template: PlanningTemplate
    packages: int = 0
    tasks: int = 0
    milestones: int = 0
    checklists: int = 0
    projects: int = 0


def template_in_group(db: Session, group: Group, template_id: uuid.UUID) -> PlanningTemplate:
    """Loads a template of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param template_id: Id of the template.
    :return: The template.
    :raises LookupError: when it does not exist in this group.
    """
    template = db.get(PlanningTemplate, template_id)
    if template is None or template.group_id != group.id:
        raise LookupError(template_id)
    return template


def templates(db: Session, group: Group) -> list[PlanningTemplate]:
    """Lists the templates of a group by name.

    :param db: Database session.
    :param group: The group.
    :return: The templates.
    """
    return list(
        db.scalars(
            select(PlanningTemplate)
            .where(PlanningTemplate.group_id == group.id)
            .order_by(func.lower(PlanningTemplate.name), PlanningTemplate.id)
        )
    )


def template_rows(db: Session, group: Group) -> list[TemplateRow]:
    """Lists the templates of a group with the number of their entries, in five queries.

    :param db: Database session.
    :param group: The group.
    :return: Rows by name of the template.
    """
    found = templates(db, group)
    ids = [each.id for each in found]
    if not ids:
        return []

    def count(column: object, where: object) -> dict[uuid.UUID, int]:
        """Counts rows per template.

        :param column: Column holding the template id.
        :param where: Condition restricting to the templates of the group.
        :return: Number per template.
        """
        return dict(db.execute(select(column, func.count()).where(where).group_by(column)).all())  # type: ignore[arg-type,call-overload]

    packages = count(
        PlanningTemplatePackage.template_id, PlanningTemplatePackage.template_id.in_(ids)
    )
    tasks = count(PlanningTemplateTask.template_id, PlanningTemplateTask.template_id.in_(ids))
    milestones = count(
        PlanningTemplateMilestone.template_id, PlanningTemplateMilestone.template_id.in_(ids)
    )
    checklists = count(
        PlanningTemplateChecklist.template_id, PlanningTemplateChecklist.template_id.in_(ids)
    )
    projects = count(
        PlanningProject.origin_template_id, PlanningProject.origin_template_id.in_(ids)
    )
    return [
        TemplateRow(
            template=each,
            packages=packages.get(each.id, 0),
            tasks=tasks.get(each.id, 0),
            milestones=milestones.get(each.id, 0),
            checklists=checklists.get(each.id, 0),
            projects=projects.get(each.id, 0),
        )
        for each in found
    ]


def create_template(db: Session, group: Group, plan: Blueprint) -> PlanningTemplate:
    """Creates a template from a blueprint, e.g. an import or a new empty template.

    :param db: Database session, the caller commits.
    :param group: Group of the template.
    :param plan: The blueprint; it is checked here.
    :return: The new template, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    checked = check_blueprint(plan)
    template = PlanningTemplate(id=uuid.uuid4(), group_id=group.id, extras={})
    return write_template(db, template, checked)


def replace_template(db: Session, template: PlanningTemplate, plan: Blueprint) -> PlanningTemplate:
    """Replaces the whole content of a template, e.g. from the API.

    :param db: Database session, the caller commits.
    :param template: The template, loaded with ``template_in_group``.
    :param plan: The new content; it is checked here.
    :return: The template, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    return write_template(db, template, check_blueprint(plan))


def edit_template(
    db: Session, template: PlanningTemplate, change: Callable[[Blueprint], Blueprint]
) -> PlanningTemplate:
    """Changes one part of a template, e.g. one task from its form, and checks the whole.

    The rows keep their ids, so the pages can link single entries. Saves of the group run one
    after the other and read the template as it is by then, so none undoes another. Call it before
    the first change of the request.

    :param db: Database session, the caller commits.
    :param template: The template, loaded with ``template_in_group``.
    :param change: Takes the blueprint of the template and returns the changed one.
    :return: The template, flushed.
    :raises PlanningError: when the change breaks a rule; the field is the one of the form. Also
        when the template was deleted meanwhile.
    """
    lock_groups(db, [template.group_id])
    db.expire_all()
    try:
        plan = change(read_template(db, template))
    except ObjectDeletedError:
        raise PlanningError(_("Die Vorlage gibt es nicht mehr.")) from None
    return write_template(db, template, check_blueprint(plan), keep_ids=True)


def delete_template(db: Session, template: PlanningTemplate) -> None:
    """Deletes a template; projects made from it stay and forget their origin.

    :param db: Database session, the caller commits.
    :param template: The template, loaded with ``template_in_group``.
    """
    db.delete(template)
    db.flush()


# --- Previous project and suggestions ---------------------------------------------------------


def previous_project(db: Session, project: PlanningProject) -> PlanningProject | None:
    """Gives the project this one follows ("Vorjahr"), for suggestions and reviews.

    It is the project it was copied from, or the last project of its template when it was made
    from one (``origin_project_id`` in both cases). Later parts (#542 requests, #544 lists) take
    last year's data from it.

    :param db: Database session.
    :param project: The project.
    :return: The previous project of the same group, ``None`` without one.
    """
    if project.origin_project_id is None:
        return None
    previous = db.get(PlanningProject, project.origin_project_id)
    if previous is None or previous.group_id != project.group_id:
        return None
    return previous


def last_project_of(db: Session, template: PlanningTemplate) -> PlanningProject | None:
    """Gives the latest project of a template: made from it, or the project it was saved from.

    :param db: Database session.
    :param template: The template.
    :return: The project with the latest anchor day, ``None`` without one.
    """
    candidates = list(
        db.scalars(
            select(PlanningProject).where(
                PlanningProject.group_id == template.group_id,
                (PlanningProject.origin_template_id == template.id)
                | (PlanningProject.id == template.source_project_id),
            )
        )
    )
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda each: (anchor_of(each) or date.min, each.created_at, str(each.id)),
    )


def suggest_people(
    db: Session, previous: PlanningProject | None, roles: list[str]
) -> dict[str, Person]:
    """Suggests a person for every function: who held it most often in the previous project.

    Members who left the group are no longer suggested (their membership is gone), a free-text
    name is.

    :param db: Database session.
    :param previous: The previous project, ``None`` for no suggestions.
    :param roles: The functions of the template.
    :return: Person by function, only for functions somebody held.
    """
    if previous is None or not roles:
        return {}
    votes: dict[str, Counter[tuple[uuid.UUID | None, str | None]]] = {}

    def vote(role: str | None, membership_id: uuid.UUID | None, name: str | None) -> None:
        """Counts one entry of the previous project.

        :param role: Function of the entry.
        :param membership_id: Responsible member.
        :param name: Stored name.
        """
        if role in roles and (membership_id or name):
            key = (membership_id, None if membership_id else name)
            votes.setdefault(role, Counter())[key] += 1

    vote(previous.lead_role, previous.lead_membership_id, previous.lead_name)
    for model in (PlanningPackage, PlanningTask):
        for row in db.execute(
            select(model.assignee_role, model.assignee_membership_id, model.assignee_name).where(
                model.project_id == previous.id, model.assignee_role.is_not(None)
            )
        ):
            vote(*row)
    for row in db.execute(
        select(
            PlanningChecklistItem.assignee_role,
            PlanningChecklistItem.assignee_membership_id,
            PlanningChecklistItem.assignee_name,
        )
        .join(PlanningChecklist, PlanningChecklist.id == PlanningChecklistItem.checklist_id)
        .where(
            PlanningChecklist.project_id == previous.id,
            PlanningChecklistItem.assignee_role.is_not(None),
        )
    ):
        vote(*row)
    suggestions: dict[str, Person] = {}
    for role, counter in votes.items():
        (membership_id, name), __ = counter.most_common(1)[0]
        suggestions[role] = Person(membership_id=membership_id, name=name)
    return suggestions


def suggest_lead(previous: PlanningProject | None) -> Person:
    """Suggests the lead of the previous project as lead of the new one.

    :param previous: The previous project.
    :return: The person, empty without a previous project or lead.
    """
    if previous is None:
        return Person()
    if previous.lead_membership_id is not None:
        return Person(membership_id=previous.lead_membership_id)
    return Person(name=previous.lead_name)


# --- Preview ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class PreviewRow:
    """One entry of a plan as it would be created on an anchor day.

    :param kind: ``package``, ``task``, ``milestone`` or ``checklist``.
    :param name: Name or title.
    :param package: Name of its work package, empty for none.
    :param starts_on: First day, if any.
    :param start_time: Time on the first day.
    :param due_on: Due day or day of the milestone.
    :param due_time: Time on that day.
    :param role: Function of the responsible person.
    :param items: Number of items of a checklist.
    """

    kind: str
    name: str
    package: str = ""
    starts_on: date | None = None
    start_time: time | None = None
    due_on: date | None = None
    due_time: time | None = None
    role: str | None = None
    items: int = 0


@dataclass(frozen=True)
class PlanPreview:
    """What a project from a blueprint would look like on an anchor day.

    :param anchor: The anchor day.
    :param starts_on: First day of the planning.
    :param ends_on: Last day of the planning.
    :param event_starts_on: First event day, for events.
    :param event_ends_on: Last event day, for events of several days.
    :param rows: Entries, by day.
    """

    anchor: date
    starts_on: date | None
    ends_on: date | None
    event_starts_on: date | None
    event_ends_on: date | None
    rows: list[PreviewRow]


def plan_preview(plan: Blueprint, anchor: date) -> PlanPreview:
    """Computes the days of a blueprint on an anchor day, without writing anything.

    :param plan: The blueprint.
    :param anchor: The anchor day.
    :return: The preview; rows without a day come last.
    :raises PlanningError: when one of the days has a year that cannot be meant (``day_at``).
    """
    base = Anchor(anchor)
    names = {each.key: each.name for each in plan.packages}
    rows = [
        PreviewRow(
            "package",
            each.name,
            starts_on=day_of(each.starts, base, each.name),
            due_on=day_of(each.ends, base, each.name),
            role=each.role,
        )
        for each in plan.packages
    ]
    rows += [
        PreviewRow(
            "task",
            each.title,
            names.get(each.package or "", ""),
            day_of(each.starts, base, each.title),
            each.start_time,
            day_of(each.due, base, each.title),
            each.due_time,
            each.role,
        )
        for each in plan.tasks
    ]
    rows += [
        PreviewRow(
            "milestone",
            each.name,
            names.get(each.package or "", ""),
            due_on=day_of(each.due, base, each.name),
            due_time=each.due_time,
        )
        for each in plan.milestones
    ]
    rows += [
        PreviewRow("checklist", each.name, names.get(each.package or "", ""), items=len(each.items))
        for each in plan.checklists
    ]
    rows.sort(
        key=lambda row: (
            (row.due_on or row.starts_on) is None,
            row.due_on or row.starts_on or date.min,
            row.due_time or row.start_time or time.min,
        )
    )
    event = plan.kind == ProjectKind.EVENT
    starts_on, ends_on, last = project_days(plan, base)
    return PlanPreview(
        anchor=anchor,
        starts_on=starts_on,
        ends_on=ends_on,
        event_starts_on=anchor if event else None,
        event_ends_on=last if event and last != anchor else None,
        rows=rows,
    )


def _check_anchor(anchor: date | None) -> date:
    """Checks that an anchor day was given.

    :param anchor: The day or ``None``.
    :return: The day.
    :raises PlanningError: without a day or for one of a year that cannot be meant.
    """
    if anchor is None:
        raise PlanningError(_("Bitte den Veranstaltungstag angeben."), "anchor")
    check_days(PlanningError, anchor=anchor)
    return anchor


# --- Project from template ----------------------------------------------------------------


def project_from_template(
    db: Session,
    group: Group,
    template: PlanningTemplate,
    name: str,
    anchor: date | None,
    assignment: Assignment,
) -> PlanningProject:
    """Creates a project from a template on an anchor day (#448).

    The project remembers the template and, as previous project, the latest project of the same
    template; it is not tied to the template beyond that.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param template: The template, loaded with ``template_in_group``.
    :param name: Name of the new project.
    :param anchor: First event day, or first day of a project without an event.
    :param assignment: Person by function and the lead; functions left out stay without one.
    :return: The new project, flushed, in status "In Planung".
    :raises PlanningError: when a value breaks a rule.
    """
    day = _check_anchor(anchor)
    previous = last_project_of(db, template)
    project = write_project(
        db, group, read_template(db, template), name, day, replace(assignment, keep_people=False)
    )
    project.origin_template_id = template.id
    project.origin_project_id = previous.id if previous is not None else None
    db.flush()
    return project


# --- Project as template ------------------------------------------------------------------


def people_of(plan: Blueprint) -> list[tuple[str, str, str | None]]:
    """Lists the responsible people of a project read as blueprint, for "Als Vorlage speichern".

    :param plan: The blueprint read from a project, with persons.
    :return: Person key (``tasks.person_key``), stored name and the function already noted, in
        order of appearance; the lead is not part of it.
    """
    found: dict[str, tuple[str, str, str | None]] = {}
    entries = [
        *((each.person, each.role) for each in plan.packages),
        *((each.person, each.role) for each in plan.tasks),
        *((item.person, item.role) for each in plan.checklists for item in each.items),
    ]
    for person, role in entries:
        if person is None:
            continue
        key = person_key(person.membership_id, person.name)
        if key in found:
            found[key] = (key, found[key][1], found[key][2] or role)
        else:
            found[key] = (key, person.name or "", role)
    return list(found.values())


def save_as_template(
    db: Session,
    group: Group,
    project: PlanningProject,
    name: str,
    roles: dict[str, str],
    lead_role: str | None = None,
    template: PlanningTemplate | None = None,
    write_back: bool = False,
    keep_drinks: bool = False,
) -> PlanningTemplate:
    """Saves a project as a new template or as the new content of an existing one (#448).

    Days become offsets to the event day; statuses, ticks, done dates and persons are left out.
    Each person becomes the function given for them in ``roles``. With ``write_back`` the
    functions also land in the entries of the project, so the next project can suggest the same
    person; that changes the project and is only for those who may write it.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param name: Name of the template.
    :param roles: Function by person key (``tasks.person_key``); a person without one leaves
        the entry without a function, unless the entry already had one.
    :param lead_role: Function of the lead; empty keeps the function the project has.
    :param template: Template to replace, loaded with ``template_in_group``; ``None`` creates one.
    :param write_back: Write the functions into the project as well (``organisation.schreiben``).
    :param keep_drinks: Leave the drinks of the replaced template as they are, for somebody without
        ``organisation.kasse``, who does not see them.
    :return: The template, flushed.
    :raises PlanningError: when the project has days but no anchor day, or a value breaks a rule.
    """
    plan = read_project(db, project)

    def role_of(person: Person | None, role: str | None) -> str | None:
        """Picks the function of an entry.

        :param person: Responsible person of the entry.
        :param role: Function the entry has.
        :return: The function given for the person, else the one it had.
        """
        if person is None:
            return role
        given = (roles.get(person_key(person.membership_id, person.name)) or "").strip()
        return given or role

    plan = replace(
        plan,
        name=name,
        lead_role=(lead_role or "").strip() or plan.lead_role,
        packages=[replace(each, role=role_of(each.person, each.role)) for each in plan.packages],
        tasks=[replace(each, role=role_of(each.person, each.role)) for each in plan.tasks],
        checklists=[
            replace(
                each,
                items=[replace(item, role=role_of(item.person, item.role)) for item in each.items],
            )
            for each in plan.checklists
        ],
    )
    if keep_drinks and template is not None:
        others = {key: part for key, part in plan.extras.items() if key != DRINKS_PART_KEY}
        kept = template.extras.get(DRINKS_PART_KEY)
        plan = replace(plan, extras=others | ({DRINKS_PART_KEY: kept} if kept else {}))
    checked = check_blueprint(plan)
    if write_back:
        _write_back_roles(db, project, checked)
    target = template or PlanningTemplate(id=uuid.uuid4(), group_id=group.id, extras={})
    target.source_project_id = project.id
    return write_template(db, target, checked)


def _write_back_roles(db: Session, project: PlanningProject, plan: Blueprint) -> None:
    """Writes the functions of a blueprint read from a project back into its rows.

    :param db: Database session.
    :param project: The project the blueprint was read from; keys are the ids of its rows.
    :param plan: The checked blueprint.
    """
    project.lead_role = plan.lead_role
    for model, entries in (
        (PlanningPackage, plan.packages),
        (PlanningTask, plan.tasks),
    ):
        for entry in entries:
            row = db.get(model, uuid.UUID(entry.key))
            if row is not None and row.project_id == project.id:
                row.assignee_role = entry.role
    for entry in plan.checklists:
        checklist = db.get(PlanningChecklist, uuid.UUID(entry.key))
        if checklist is None or checklist.project_id != project.id:
            continue
        # The same order as read_project, so each item gets the function read for it
        rows = checklist_items(db, checklist)
        for row, item in zip(rows, entry.items, strict=False):
            row.assignee_role = item.role
    db.flush()


# --- Copy and shift -------------------------------------------------------------------------


def copy_project(
    db: Session,
    group: Group,
    project: PlanningProject,
    name: str,
    anchor: date | None,
    keep_people: bool = True,
    parts: Collection[str] | None = None,
) -> PlanningProject:
    """Plans a project once more on a new day, without a template ("Nächstes Mal planen", #448).

    Every day moves with the anchor day, statuses, ticks and done dates are left out, contacts
    come along (``contacts.copy_links``). The copy follows the project (``origin_project_id``)
    and keeps its template as origin.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project to copy, loaded with ``project_in_group``.
    :param name: Name of the copy.
    :param anchor: New first event day, or first day of a project without an event.
    :param keep_people: Whether the responsible people come along; else only their functions.
    :param parts: Keys of the parts of ``COPY_PARTS`` that come along, ``None`` for all. The
        requests of helpers (#542) come only when asked for, the routes pass their key then.
    :return: The new project, flushed, in status "In Planung".
    :raises PlanningError: when a value breaks a rule or the project has no anchor day.
    """
    day = _check_anchor(anchor)
    plan = read_project(db, project)
    if parts is not None:
        plan.extras = {key: data for key, data in plan.extras.items() if key in parts}
    copy = write_project(
        db,
        group,
        plan,
        name,
        day,
        Assignment(
            keep_people=keep_people, lead=plan.lead or Person() if keep_people else Person()
        ),
        origin=anchor_of(project),
    )
    copy.origin_project_id = project.id
    copy.origin_template_id = project.origin_template_id
    copy_links(db, project, copy)
    db.flush()
    return copy


def _moved(day: date | None, days: int) -> date | None:
    """Moves a day.

    :param day: The day or ``None``.
    :param days: Days to move by.
    :return: The moved day, ``None`` for none.
    :raises PlanningError: see ``add_days``.
    """
    return None if day is None else add_days(day, days)


def _reread(db: Session, project: PlanningProject) -> None:
    """Locks the group and has the project read again, as somebody else may have just moved it.

    :param db: Database session.
    :param project: The project; when it was deleted meanwhile, the next look at it raises
        ``ObjectDeletedError``, which answers the request with 404.
    """
    lock_groups(db, [project.group_id])
    db.expire(project)


def shift_project(db: Session, project: PlanningProject, days: int) -> PlanningProject:
    """Moves every day of a project by a number of days, see ``_shift``.

    :param db: Database session, the caller commits.
    :param project: The project, loaded with ``project_in_group``.
    :param days: Days to move by, negative moves earlier.
    :return: The project, flushed.
    :raises PlanningError: in the field ``days`` for zero days, more than ten years or a day that
        must not move that far (``add_days``).
    """
    if days == 0:
        raise PlanningError(_("Bitte eine Zahl von Tagen ungleich 0 angeben."), "days")
    _reread(db, project)
    try:
        _shift(db, project, days)
    except PlanningError as error:
        # Here the number of days says how far, not a new day
        error.field = "days"
        raise
    return project


def shift_project_to(db: Session, project: PlanningProject, anchor: date) -> int:
    """Moves every day of a project so that it takes place on another day, see ``_shift``.

    :param db: Database session, the caller commits.
    :param project: The project, loaded with ``project_in_group``.
    :param anchor: New day of the event, or first day of the planning (``anchor_of``).
    :return: Days it moved by, negative for earlier.
    :raises PlanningError: in the field ``anchor`` for a project without such a day, the day it has
        already, more than ten years or a day that must not move that far (``add_days``).
    """
    # Before counting the days: somebody else may have moved the project to this day just now
    _reread(db, project)
    old = anchor_of(project)
    if old is None:
        raise PlanningError(
            _("Das Projekt hat keinen Tag, an dem es hängt. Bitte gib eine Zahl von Tagen an."),
            "anchor",
        )
    check_days(PlanningError, anchor=anchor)
    days = (anchor - old).days
    if days == 0:
        raise PlanningError(_("Der neue Tag ist derselbe wie bisher."), "anchor")
    _shift(db, project, days)
    return days


def _shift(db: Session, project: PlanningProject, days: int) -> None:
    """Moves every day of a project, e.g. when the event day changes (#448).

    Planning period, event days, work packages set by hand, tasks, milestones and reservations
    of material (#453) move; days that
    record what happened (reached, finished, closed) stay. The history of the project records the
    changed days as event ``shifted``.

    :param db: Database session.
    :param project: The project, read again under the lock of its group.
    :param days: Days to move by, not zero.
    :raises PlanningError: in the field ``anchor`` for more than ten years or a day that must not
        move that far (``add_days``).
    """
    if abs(days) > MAX_OFFSET:
        raise PlanningError(_("Höchstens {max} Tage auf einmal.").format(max=MAX_OFFSET), "anchor")
    before = _snapshot(project, PROJECT_FIELDS)
    for name in ("starts_on", "ends_on", "event_starts_on", "event_ends_on"):
        setattr(project, name, _moved(getattr(project, name), days))
    for package in db.scalars(
        select(PlanningPackage).where(PlanningPackage.project_id == project.id)
    ):
        package.starts_on = _moved(package.starts_on, days)
        package.ends_on = _moved(package.ends_on, days)
    for task in db.scalars(select(PlanningTask).where(PlanningTask.project_id == project.id)):
        task.starts_on = _moved(task.starts_on, days)
        task.due_on = _moved(task.due_on, days)
    for milestone in db.scalars(
        select(PlanningMilestone).where(PlanningMilestone.project_id == project.id)
    ):
        milestone.due_on = add_days(milestone.due_on, days)
    for part in COPY_PARTS:
        if part.shift is not None:
            part.shift(db, project, days)
    # Reservations of inventory (#453) move with the event; templates and copies leave them out
    shift_reservations(db, project, days)
    db.flush()
    changes = _changes(before, _snapshot(project, PROJECT_FIELDS))
    record_event(
        db,
        group_id=project.group_id,
        kind=PROJECT_KIND,
        object_id=project.id,
        event="shifted",
        data={"days": days, "changes": {key: jsonable(value) for key, value in changes.items()}},
    )


def member_ids(db: Session, group: Group) -> set[uuid.UUID]:
    """Lists the memberships of a group, to check chosen people.

    :param db: Database session.
    :param group: The group.
    :return: Membership ids.
    """
    return set(db.scalars(select(Membership.id).where(Membership.group_id == group.id)))


# Statuses a project from a template or a copy starts in
NEW_PROJECT_STATUS = ProjectStatus.PLANNING


# --- Items of a template checklist as text ----------------------------------------------------

# Separator between an item and its function in the text of a template checklist
ROLE_SEPARATOR = " | "


def items_text(items: list[ItemPlan]) -> str:
    """Writes the items of a template checklist as text, one per line.

    :param items: The items.
    :return: Lines like ``15:00 Anstich | Vorsitz``.
    """
    lines = []
    for item in items:
        line = item.title
        if item.at_time is not None:
            line = f"{item.at_time.strftime('%H:%M')} {line}"
        if item.role:
            line = f"{line}{ROLE_SEPARATOR}{item.role}"
        lines.append(line)
    return "\n".join(lines)


def parse_items(text: str) -> list[ItemPlan]:
    """Reads the items of a template checklist from text, one per line.

    A line may start with a time ``HH:MM`` and end with ``| Funktion``; empty lines are skipped.

    :param text: The text of the form.
    :return: The items in their order; ``check_checklist`` checks them.
    :raises PlanningError: in the field ``items`` for a time that cannot be read.
    """
    found: list[ItemPlan] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        title, __, role = line.partition("|")
        title = title.strip()
        at_time = None
        head, __, rest = title.partition(" ")
        if len(head) == 5 and head[2] == ":" and head.replace(":", "").isdigit():
            try:
                at_time = time.fromisoformat(head)
            except ValueError:
                raise PlanningError(
                    _("Zeile {number}: Die Uhrzeit stimmt nicht.").format(number=number), "items"
                ) from None
            title = rest.strip()
        found.append(ItemPlan(title=title, role=role.strip() or None, at_time=at_time))
    return found
