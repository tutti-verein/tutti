# SPDX-License-Identifier: AGPL-3.0-or-later
"""The plan of a project with relative days (#448): what templates, copies and exports share.

A ``Blueprint`` holds the packages, tasks, milestones, dependencies and checklists of a plan with
days as offsets to the anchor day, the first event day (``anchor_of``). Times of day stay as they
are. It is the one shape every way of reusing a plan goes through:

- a project becomes a blueprint (``read_project``) to be saved as a template or copied;
- a template becomes a blueprint (``read_template``) to make a project, be edited or exported;
- a blueprint becomes a project (``write_project``) on a new anchor day, or the content of a
  template (``write_template``).

Responsible people are a function in free text (``role``, e.g. "Kassier"). A blueprint read from
a project also carries the person (``person``) for "Nächstes Mal planen"; templates and exports
never store a person. Statuses, ticks and done dates are not part of a blueprint at all.

Parts of a plan added later (shifts #541, requests #542, the list of what to bring #544) register
a ``CopyPart`` in ``COPY_PARTS``. Each part reads its data relative to the anchor day, writes it
into a new project, checks it on import and moves it when the whole project is shifted; templates
keep the data in ``planning_templates.extras`` under the key of the part, so a new part needs no
table of its own for its share of a template.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.date_limits import any_day, day_problem
from tutti.i18n import _, format_day, ngettext
from tutti.models import (
    Group,
    PlanningProject,
    PlanningTemplate,
    PlanningTemplateChecklist,
    PlanningTemplateChecklistItem,
    PlanningTemplateDependency,
    PlanningTemplateMilestone,
    PlanningTemplatePackage,
    PlanningTemplateTask,
    ProjectKind,
    ProjectStatus,
    TaskPriority,
)
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    create_checklist,
)
from tutti.modules.organisation.checklists import checklists as project_checklists
from tutti.modules.organisation.checklists import items as checklist_items
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    MilestoneValues,
    PackageValues,
    Person,
    PlanningError,
    ProjectValues,
    TaskValues,
    add_dependencies,
    check_time,
    create_milestones,
    create_packages,
    create_project,
    create_tasks,
    members_with_user,
    milestones,
    packages,
    predecessor_of,
    project_dependencies,
    successor_of,
    tasks,
)

# Most days an offset may lie away from the anchor day, about ten years
MAX_OFFSET = 3660
# Most event days of a template
MAX_EVENT_DAYS = 60
# Most entries of each kind in one blueprint, so a crafted import cannot flood the database
MAX_ENTRIES = 1000
# Most entries of all kinds together, checklist items included, in one blueprint; one template
# is written in one request, so this bounds its work as well
MAX_TOTAL_ENTRIES = 2000


@dataclass
class PackagePlan:
    """A work package with relative days.

    :param key: Key inside the blueprint, referenced by tasks, milestones and checklists.
    :param name: Name.
    :param description: Free description.
    :param role: Function of the responsible person, e.g. "Getränkewart".
    :param starts: First day as offset, empty when its tasks give it.
    :param ends: Last day as offset.
    :param person: Responsible person, only when read from a project for a copy.
    """

    key: str
    name: str
    description: str | None = None
    role: str | None = None
    starts: int | None = None
    ends: int | None = None
    person: Person | None = None


@dataclass
class TaskPlan:
    """A task with relative days.

    :param key: Key inside the blueprint.
    :param title: Title.
    :param package: Key of its work package, or none.
    :param description: Free description.
    :param role: Function of the responsible person.
    :param starts: First day as offset.
    :param start_time: Time of day on the first day.
    :param due: Due day as offset.
    :param due_time: Time of day on the due day.
    :param priority: How urgent it is.
    :param depends_on: Keys of the tasks and milestones it waits for.
    :param person: Responsible person, only when read from a project for a copy.
    :param origin: Name of the project whose feedback added or changed it (#620), templates only.
    """

    key: str
    title: str
    package: str | None = None
    description: str | None = None
    role: str | None = None
    starts: int | None = None
    start_time: time | None = None
    due: int | None = None
    due_time: time | None = None
    priority: TaskPriority = TaskPriority.NORMAL
    depends_on: list[str] = field(default_factory=list)
    person: Person | None = None
    origin: str | None = None


@dataclass
class MilestonePlan:
    """A milestone with a relative day.

    :param key: Key inside the blueprint.
    :param name: Name.
    :param due: Day as offset, required.
    :param due_time: Time of day.
    :param package: Key of its work package, or none.
    :param depends_on: Keys of the tasks and milestones it waits for.
    """

    key: str
    name: str
    due: int
    due_time: time | None = None
    package: str | None = None
    depends_on: list[str] = field(default_factory=list)


@dataclass
class ItemPlan:
    """An item of a checklist, without a tick.

    :param title: What to do or bring.
    :param role: Function of the responsible person.
    :param at_time: Time of day on a quarter of an hour.
    :param person: Responsible person, only when read from a project for a copy.
    :param origin: Name of the project whose feedback added it (#620), templates only.
    """

    title: str
    role: str | None = None
    at_time: time | None = None
    person: Person | None = None
    origin: str | None = None


@dataclass
class ChecklistPlan:
    """A checklist with its items.

    :param key: Key inside the blueprint.
    :param name: Name.
    :param package: Key of its work package, or none.
    :param items: Items in their order.
    """

    key: str
    name: str
    package: str | None = None
    items: list[ItemPlan] = field(default_factory=list)


@dataclass
class Blueprint:
    """A whole plan with relative days, see the head of the module.

    :param name: Name of the template or project.
    :param kind: Event or project without an event day.
    :param description: Free description.
    :param location: Where it takes place.
    :param event_days: Number of event days, ``None`` for a project.
    :param starts: First day of the planning as offset.
    :param ends: Last day of the planning as offset.
    :param lead_role: Function of the project lead.
    :param lead: Project lead, only when read from a project for a copy.
    :param packages: Work packages in their order.
    :param tasks: Tasks in their order.
    :param milestones: Milestones.
    :param checklists: Checklists in their order.
    :param extras: Data of the parts in ``COPY_PARTS`` by their key.
    """

    name: str
    kind: ProjectKind = ProjectKind.EVENT
    description: str | None = None
    location: str | None = None
    event_days: int | None = 1
    starts: int | None = None
    ends: int | None = None
    lead_role: str | None = None
    lead: Person | None = None
    packages: list[PackagePlan] = field(default_factory=list)
    tasks: list[TaskPlan] = field(default_factory=list)
    milestones: list[MilestonePlan] = field(default_factory=list)
    checklists: list[ChecklistPlan] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    def roles(self) -> list[str]:
        """Lists the functions responsible for entries, in order of appearance.

        The function of the lead counts only when an entry names it too, the lead is asked for
        on its own.

        :return: Distinct functions.
        """
        found: list[str] = []
        named = [
            *(each.role for each in self.packages),
            *(each.role for each in self.tasks),
            *(item.role for each in self.checklists for item in each.items),
        ]
        for role in named:
            if role and role not in found:
                found.append(role)
        return found


@dataclass(frozen=True)
class Anchor:
    """The day the entries of a new project count from.

    :param day: The anchor day of the new project.
    :param origin: The anchor day of the project that is copied, ``None`` for a template. It tells
        whether the day of an entry was wrong before the copy already.
    """

    day: date
    origin: date | None = None


@dataclass(frozen=True)
class CopyPart:
    """A part of a plan that templates and copies carry besides the core (#541, #542, #544).

    :param key: Key of the part in ``Blueprint.extras`` and ``planning_templates.extras``.
    :param read_project: Reads the data of a project relative to its anchor day (``None`` for a
        project without one); the result must be JSON (lists, dicts, text, numbers).
    :param write_project: Writes the data into a new project: database session, group, project,
        data, anchor day of the new project, and whether persons of a copy are kept.
    :param check: Checks data from an import or the API and returns it cleaned; raises
        ``PlanningError`` with a German message.
    :param shift: Moves the data of a project by a number of days, or ``None`` when the part has
        no days of its own.
    """

    key: str
    read_project: Callable[[Session, PlanningProject, date | None], Any]
    write_project: Callable[[Session, Group, PlanningProject, Any, Anchor, bool], None]
    check: Callable[[Any], Any]
    shift: Callable[[Session, PlanningProject, int], None] | None = None


# Parts registered by later modules of the organisation (shifts, requests, lists to bring)
COPY_PARTS: list[CopyPart] = []


# --- Days -----------------------------------------------------------------------------------


def anchor_of(project: PlanningProject) -> date | None:
    """Gives the anchor day of a project: the first event day, else the first day of planning.

    :param project: The project.
    :return: The day, ``None`` when the project has neither.
    """
    return project.event_starts_on or project.starts_on


def offset_of(day: date | None, anchor: date | None) -> int | None:
    """Turns a day into days from the anchor day.

    :param day: The day or ``None``.
    :param anchor: The anchor day.
    :return: Days, negative before the anchor; ``None`` for no day.
    :raises PlanningError: for a day without an anchor day to count from.
    """
    if day is None:
        return None
    if anchor is None:
        raise PlanningError(
            _(
                "Das Projekt braucht einen Veranstaltungstag oder einen Beginn, damit sich die "
                "Termine als Abstand zu ihm speichern lassen."
            ),
            "event_starts_on",
        )
    return (day - anchor).days


def day_at(offset: int, anchor: Anchor, name: str) -> date:
    """Turns days from the anchor day into the day of an entry.

    A typing error in the year, of the entry or of an anchor day, must become a message. Only a day
    that was wrong before already, stored before the rule for days (#1183), comes along like in
    ``service.add_days``, as long as a calendar has the new one.

    :param offset: Days, negative before the anchor.
    :param anchor: The anchor day.
    :param name: What the day belongs to, for the message.
    :return: The day.
    :raises PlanningError: when no calendar has the day, or for one of a year that cannot be meant.
    """
    try:
        day = anchor.day + timedelta(days=offset)
    except OverflowError:
        raise PlanningError(
            _(
                "„{name}“ liegt vom {day} aus gerechnet außerhalb des Kalenders. Bitte bei beiden "
                "das Jahr prüfen."
            ).format(name=name, day=format_day(anchor.day)),
            "anchor",
        ) from None
    problem = day_problem(day)
    if problem is None or (
        anchor.origin is not None and day_problem(anchor.origin + timedelta(days=offset))
    ):
        return day
    if abs(offset) > MAX_OFFSET:
        # The new day is fine; the slip is in the old one, from which every entry counts
        problem = _(
            "„{name}“ läge dann am {day}. Bitte prüfe im bisherigen Projekt das Jahr von „{name}“ "
            "und vom Veranstaltungstag oder ersten Tag."
        ).format(name=name, day=format_day(day))
    raise PlanningError(problem, "anchor")


def day_of(offset: int | None, anchor: Anchor, name: str) -> date | None:
    """Turns days from the anchor day into the day of an entry that may have none.

    :param offset: Days, negative before the anchor; ``None`` for no day.
    :param anchor: The anchor day.
    :param name: What the day belongs to, for the message.
    :return: The day, ``None`` for no offset.
    :raises PlanningError: see ``day_at``.
    """
    return None if offset is None else day_at(offset, anchor, name)


def project_days(plan: Blueprint, anchor: Anchor) -> tuple[date | None, date | None, date]:
    """Computes the days of the project itself on an anchor day.

    :param plan: The blueprint.
    :param anchor: The anchor day.
    :return: First and last day of the planning, and the last day of the event.
    :raises PlanningError: see ``day_at``.
    """
    # A project without an event begins on the anchor day
    starts = 0 if plan.starts is None and plan.kind != ProjectKind.EVENT else plan.starts
    return (
        day_of(starts, anchor, _("Beginn der Planung")),
        day_of(plan.ends, anchor, _("Ende der Planung")),
        day_at((plan.event_days or 1) - 1, anchor, _("Letzter Tag")),
    )


def describe_offset(offset: int | None, kind: ProjectKind = ProjectKind.EVENT) -> str:
    """Writes an offset for people, e.g. "42 Tage vorher".

    :param offset: Days from the anchor day, ``None`` for no day.
    :param kind: Kind of the plan, a project counts from its first day.
    :return: German text, empty for no day.
    """
    if offset is None:
        return ""
    anchor = _("am Veranstaltungstag") if kind == ProjectKind.EVENT else _("am ersten Tag")
    if offset == 0:
        return anchor
    days = abs(offset)
    if offset < 0:
        return ngettext("{num} Tag vorher", "{num} Tage vorher", days).format(num=days)
    return ngettext("{num} Tag danach", "{num} Tage danach", days).format(num=days)


# --- Checks ---------------------------------------------------------------------------------


def _text(value: str | None, field_name: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Trims a text and checks its length.

    :param value: The text.
    :param field_name: Field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The trimmed text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = (value or "").strip()
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field_name,
        )
    return trimmed or None


def _required(value: str | None, field_name: str, label: str) -> str:
    """Trims a text that must not be empty.

    :param value: The text.
    :param field_name: Field for the message.
    :param label: German name of the field.
    :return: The trimmed text.
    :raises PlanningError: when it is empty or too long.
    """
    trimmed = _text(value, field_name, label)
    if trimmed is None:
        raise PlanningError(_("{label} fehlt.").format(label=label), field_name)
    return trimmed


def _offset(value: int | None, field_name: str) -> int | None:
    """Checks that an offset stays within about ten years of the anchor day.

    :param value: Days or ``None``.
    :param field_name: Field for the message.
    :return: The value.
    :raises PlanningError: when it lies too far away.
    """
    if value is not None and abs(value) > MAX_OFFSET:
        raise PlanningError(
            _("Ein Termin darf höchstens {max} Tage vom Veranstaltungstag entfernt sein.").format(
                max=MAX_OFFSET
            ),
            field_name,
        )
    return value


def _period(first: int | None, last: int | None, field_name: str, label: str) -> None:
    """Checks that a period does not end before it starts.

    :param first: First day as offset.
    :param last: Last day as offset.
    :param field_name: Field of the last day.
    :param label: German name of the last day.
    :raises PlanningError: when the last day lies before the first.
    """
    if first is not None and last is not None and last < first:
        raise PlanningError(_("{label} liegt vor dem Beginn.").format(label=label), field_name)


def check_head(plan: Blueprint) -> Blueprint:
    """Checks name, kind, period and functions of a blueprint, without its entries.

    :param plan: The blueprint.
    :return: A copy with trimmed texts.
    :raises PlanningError: when a value breaks a rule.
    """
    if plan.kind == ProjectKind.EVENT:
        if plan.event_days is None or not 1 <= plan.event_days <= MAX_EVENT_DAYS:
            raise PlanningError(
                _("Eine Veranstaltung dauert 1 bis {max} Tage.").format(max=MAX_EVENT_DAYS),
                "event_days",
            )
    elif plan.event_days is not None:
        raise PlanningError(
            _("Ein Projekt ohne Veranstaltung hat keine Veranstaltungstage."), "kind"
        )
    elif plan.starts not in (None, 0):
        # The first day is the anchor of a project without an event; any other offset would
        # move every day once more each time the project is saved and planned again
        raise PlanningError(
            _(
                "Bei einem Projekt ohne Veranstaltung ist der Beginn der Tag, an dem alles hängt; "
                "er bleibt leer oder 0."
            ),
            "starts",
        )
    _period(_offset(plan.starts, "starts"), _offset(plan.ends, "ends"), "ends", _("Das Ende"))
    return replace(
        plan,
        name=_required(plan.name, "name", _("Der Name")),
        description=_text(plan.description, "description", _("Die Beschreibung"), MAX_DESCRIPTION),
        location=_text(plan.location, "location", _("Der Ort")),
        lead_role=_text(plan.lead_role, "lead_role", _("Die Funktion")),
    )


def check_package(entry: PackagePlan) -> PackagePlan:
    """Checks one work package.

    :param entry: The package.
    :return: A copy with trimmed texts.
    :raises PlanningError: when a value breaks a rule.
    """
    _period(_offset(entry.starts, "starts"), _offset(entry.ends, "ends"), "ends", _("Das Ende"))
    return replace(
        entry,
        name=_required(entry.name, "name", _("Der Name")),
        description=_text(entry.description, "description", _("Die Beschreibung"), MAX_DESCRIPTION),
        role=_text(entry.role, "role", _("Die Funktion")),
    )


def check_task(entry: TaskPlan) -> TaskPlan:
    """Checks one task: days, times on the quarter hour, a time only with a day.

    :param entry: The task.
    :return: A copy with trimmed texts.
    :raises PlanningError: when a value breaks a rule.
    """
    start_time = check_time(entry.start_time, "start_time")
    due_time = check_time(entry.due_time, "due_time")
    if start_time is not None and entry.starts is None:
        raise PlanningError(_("Eine Uhrzeit braucht einen Tag."), "starts")
    if due_time is not None and entry.due is None:
        raise PlanningError(_("Eine Uhrzeit braucht einen Tag."), "due")
    _period(_offset(entry.starts, "starts"), _offset(entry.due, "due"), "due", _("Die Fälligkeit"))
    if (
        entry.starts is not None
        and entry.starts == entry.due
        and start_time is not None
        and due_time is not None
        and due_time < start_time
    ):
        raise PlanningError(_("Die Uhrzeit liegt vor dem Beginn."), "due_time")
    return replace(
        entry,
        title=_required(entry.title, "title", _("Der Titel")),
        description=_text(entry.description, "description", _("Die Beschreibung"), MAX_DESCRIPTION),
        role=_text(entry.role, "role", _("Die Funktion")),
        start_time=start_time,
        due_time=due_time,
    )


def check_milestone(entry: MilestonePlan) -> MilestonePlan:
    """Checks one milestone.

    :param entry: The milestone.
    :return: A copy with trimmed texts.
    :raises PlanningError: when a value breaks a rule.
    """
    _offset(entry.due, "due")
    return replace(
        entry,
        name=_required(entry.name, "name", _("Der Name")),
        due_time=check_time(entry.due_time, "due_time"),
    )


def check_checklist(entry: ChecklistPlan) -> ChecklistPlan:
    """Checks one checklist with its items.

    :param entry: The checklist.
    :return: A copy with trimmed texts.
    :raises PlanningError: when a value breaks a rule; the field of an item has its
        place (``items.1.title``).
    """
    if len(entry.items) > MAX_ENTRIES:
        raise PlanningError(
            _("Eine Liste hat höchstens {max} Punkte.").format(max=MAX_ENTRIES), "items"
        )
    checked: list[ItemPlan] = []
    for index, item in enumerate(entry.items):
        try:
            checked.append(
                replace(
                    item,
                    title=_required(item.title, "title", _("Der Punkt")),
                    role=_text(item.role, "role", _("Die Funktion")),
                    at_time=check_time(item.at_time, "at_time"),
                )
            )
        except PlanningError as error:
            raise PlanningError(
                _("Punkt {number}: {error}").format(number=index + 1, error=error),
                f"items.{index}.{error.field}",
            ) from None
    return replace(entry, name=_required(entry.name, "name", _("Der Name")), items=checked)


def _has_cycle(edges: dict[str, list[str]]) -> bool:
    """Tells whether entries wait for each other in a circle, in one pass over all edges.

    An iterative depth-first search with three marks (unvisited, on the current path, done)
    visits every key and every edge once, so a long chain costs O(keys + edges) and no
    recursion limit applies.

    :param edges: Keys each key waits for.
    :return: ``True`` when a path leads back to a key on it.
    """
    on_path, done = 1, 2
    state: dict[str, int] = {}
    for start in edges:
        if state.get(start):
            continue
        state[start] = on_path
        stack = [(start, iter(edges.get(start, [])))]
        while stack:
            node, successors = stack[-1]
            for successor in successors:
                mark = state.get(successor)
                if mark == on_path:
                    return True
                if mark is None:
                    state[successor] = on_path
                    stack.append((successor, iter(edges.get(successor, []))))
                    break
            else:
                state[node] = done
                stack.pop()
    return False


def check_blueprint(plan: Blueprint) -> Blueprint:
    """Checks a whole blueprint, e.g. from an import, as the forms check a project.

    Keys must be unique, references must name a package, task or milestone of the blueprint, and
    no entry may wait for itself in a circle. The message names the entry.

    :param plan: The blueprint.
    :return: A checked copy with trimmed texts and cleaned extras.
    :raises PlanningError: for the first value that breaks a rule; the field is a path such as
        ``tasks.3.due``, or none when it is about all entries together.
    """
    head = check_head(plan)
    for path, kind, entries in (
        ("packages", _("Arbeitspakete"), plan.packages),
        ("tasks", _("Aufgaben"), plan.tasks),
        ("milestones", _("Meilensteine"), plan.milestones),
        ("checklists", _("Checklisten"), plan.checklists),
    ):
        if len(entries) > MAX_ENTRIES:
            raise PlanningError(
                _("Höchstens {max} {kind} je Vorlage.").format(max=MAX_ENTRIES, kind=kind), path
            )
    total = (
        len(plan.packages)
        + len(plan.tasks)
        + len(plan.milestones)
        + sum(1 + len(each.items) for each in plan.checklists)
    )
    if total > MAX_TOTAL_ENTRIES:
        raise PlanningError(
            _("Eine Vorlage hat höchstens {max} Einträge und Checklistenpunkte zusammen.").format(
                max=MAX_TOTAL_ENTRIES
            )
        )
    keys: set[str] = set()

    def unique(key: str, path: str) -> None:
        """Checks that a key appears once.

        :param key: The key.
        :param path: Field path for the message.
        :raises PlanningError: for a key used twice or an empty one.
        """
        if not key or key in keys:
            raise PlanningError(
                _("Der Schlüssel „{key}“ ist leer oder doppelt.").format(key=key), path
            )
        keys.add(key)

    def checked[T](entries: list[T], check: Callable[[T], T], path: str, label: str) -> list[T]:
        """Checks every entry of a list and names the entry in the message.

        :param entries: The entries.
        :param check: Check of one entry.
        :param path: Name of the list in the field path.
        :param label: German name of one entry.
        :return: The checked entries.
        :raises PlanningError: for the first entry that breaks a rule.
        """
        result: list[T] = []
        for index, entry in enumerate(entries):
            try:
                result.append(check(entry))
            except PlanningError as error:
                raise PlanningError(
                    _("{label} {number}: {error}").format(
                        label=label, number=index + 1, error=error
                    ),
                    f"{path}.{index}.{error.field}",
                ) from None
        return result

    package_list = checked(plan.packages, check_package, "packages", _("Arbeitspaket"))
    task_list = checked(plan.tasks, check_task, "tasks", _("Aufgabe"))
    milestone_list = checked(plan.milestones, check_milestone, "milestones", _("Meilenstein"))
    checklist_list = checked(plan.checklists, check_checklist, "checklists", _("Checkliste"))
    for index, package in enumerate(package_list):
        unique(package.key, f"packages.{index}.key")
    package_keys = set(keys)
    for path, entries in (("tasks", task_list), ("milestones", milestone_list)):
        for index, entry in enumerate(entries):
            unique(entry.key, f"{path}.{index}.key")
    for index, entry in enumerate(checklist_list):
        unique(entry.key, f"checklists.{index}.key")
    waiting = {each.key for each in task_list} | {each.key for each in milestone_list}
    edges: dict[str, list[str]] = {}
    for path, entries in (
        ("tasks", task_list),
        ("milestones", milestone_list),
        ("checklists", checklist_list),
    ):
        for index, entry in enumerate(entries):
            if entry.package is not None and entry.package not in package_keys:
                raise PlanningError(
                    _("Das Arbeitspaket „{key}“ gibt es in der Vorlage nicht.").format(
                        key=entry.package
                    ),
                    f"{path}.{index}.package",
                )
            for key in getattr(entry, "depends_on", []):
                if key not in waiting or key == entry.key:
                    raise PlanningError(
                        _(
                            "„{key}“ ist keine andere Aufgabe und kein anderer Meilenstein der "
                            "Vorlage."
                        ).format(key=key),
                        f"{path}.{index}.depends_on",
                    )
            if hasattr(entry, "depends_on"):
                edges[entry.key] = list(dict.fromkeys(entry.depends_on))
    if _has_cycle(edges):
        raise PlanningError(
            _("Zwei Einträge der Vorlage warten im Kreis aufeinander."), "depends_on"
        )
    extras: dict[str, Any] = {}
    parts = {part.key: part for part in COPY_PARTS}
    for key, data in plan.extras.items():
        # Data of a part this installation does not know is dropped, not refused
        if key in parts:
            extras[key] = parts[key].check(data)
    return replace(
        head,
        packages=package_list,
        tasks=[replace(each, depends_on=edges[each.key]) for each in task_list],
        milestones=[replace(each, depends_on=edges[each.key]) for each in milestone_list],
        checklists=checklist_list,
        extras=extras,
    )


# --- Reading --------------------------------------------------------------------------------


def _person(membership_id: uuid.UUID | None, name: str | None) -> Person | None:
    """Builds the stored person of an entry.

    :param membership_id: Membership, if a member is responsible.
    :param name: Stored name.
    :return: The person, ``None`` for nobody.
    """
    if membership_id is not None:
        return Person(membership_id=membership_id, name=name)
    if name:
        return Person(name=name)
    return None


def read_project(db: Session, project: PlanningProject) -> Blueprint:
    """Reads a project as blueprint, with days relative to its anchor day.

    Statuses, ticks and done dates are left out; persons are kept for copies, ``write_template``
    drops them. Keys are the ids of the rows.

    :param db: Database session.
    :param project: The project.
    :return: The blueprint.
    :raises PlanningError: when the project has days but neither event day nor first day.
    """
    anchor = anchor_of(project)
    if project.kind == ProjectKind.EVENT and project.event_starts_on is None and anchor:
        # Days would count from the first day of planning and land on the event day of the next
        # project, which moves every day; better ask for the event day
        raise PlanningError(
            _(
                "Die Veranstaltung hat noch keinen Veranstaltungstag. Bitte zuerst einen "
                "eintragen, die Termine zählen von ihm aus."
            ),
            "event_starts_on",
        )
    event_days = None
    if project.kind == ProjectKind.EVENT:
        event_days = 1
        if project.event_starts_on and project.event_ends_on:
            event_days = (project.event_ends_on - project.event_starts_on).days + 1
    plan = Blueprint(
        name=project.name,
        kind=project.kind,
        description=project.description,
        location=project.location,
        event_days=event_days,
        starts=offset_of(project.starts_on, anchor),
        ends=offset_of(project.ends_on, anchor),
        lead_role=project.lead_role,
        lead=_person(project.lead_membership_id, project.lead_name),
    )
    package_rows = packages(db, project)
    plan.packages = [
        PackagePlan(
            key=str(row.id),
            name=row.name,
            description=row.description,
            role=row.assignee_role,
            starts=offset_of(row.starts_on, anchor),
            ends=offset_of(row.ends_on, anchor),
            person=_person(row.assignee_membership_id, row.assignee_name),
        )
        for row in package_rows
    ]
    waits: dict[str, list[str]] = {}
    for dependency in project_dependencies(db, project.id):
        waits.setdefault(str(successor_of(dependency)[1]), []).append(
            str(predecessor_of(dependency)[1])
        )
    plan.tasks = [
        TaskPlan(
            key=str(row.id),
            title=row.title,
            package=str(row.package_id) if row.package_id else None,
            description=row.description,
            role=row.assignee_role,
            starts=offset_of(row.starts_on, anchor),
            start_time=row.start_time,
            due=offset_of(row.due_on, anchor),
            due_time=row.due_time,
            priority=row.priority,
            depends_on=waits.get(str(row.id), []),
            person=_person(row.assignee_membership_id, row.assignee_name),
        )
        for row in tasks(db, project)
    ]
    plan.milestones = [
        MilestonePlan(
            key=str(row.id),
            name=row.name,
            due=offset_of(row.due_on, anchor) or 0,
            due_time=row.due_time,
            package=str(row.package_id) if row.package_id else None,
            depends_on=waits.get(str(row.id), []),
        )
        for row in milestones(db, project)
    ]
    plan.checklists = [
        ChecklistPlan(
            key=str(row.id),
            name=row.name,
            package=str(row.package_id) if row.package_id else None,
            items=[
                ItemPlan(
                    title=item.title,
                    role=item.assignee_role,
                    at_time=item.at_time,
                    person=_person(item.assignee_membership_id, item.assignee_name),
                )
                for item in checklist_items(db, row)
            ],
        )
        for row in project_checklists(db, project)
    ]
    plan.extras = {part.key: part.read_project(db, project, anchor) for part in COPY_PARTS}
    return plan


def read_template(db: Session, template: PlanningTemplate) -> Blueprint:
    """Reads a template as blueprint; keys are the ids of its rows.

    :param db: Database session.
    :param template: The template, loaded restricted to the group.
    :return: The blueprint, without persons.
    """
    plan = Blueprint(
        name=template.name,
        kind=template.kind,
        description=template.description,
        location=template.location,
        event_days=template.event_days,
        starts=template.starts_offset,
        ends=template.ends_offset,
        lead_role=template.lead_role,
        extras=dict(template.extras or {}),
    )
    plan.packages = [
        PackagePlan(
            key=str(row.id),
            name=row.name,
            description=row.description,
            role=row.assignee_role,
            starts=row.starts_offset,
            ends=row.ends_offset,
        )
        for row in db.scalars(
            select(PlanningTemplatePackage)
            .where(PlanningTemplatePackage.template_id == template.id)
            .order_by(PlanningTemplatePackage.position, PlanningTemplatePackage.name)
        )
    ]
    waits: dict[uuid.UUID, list[str]] = {}
    for dependency in db.scalars(
        select(PlanningTemplateDependency).where(
            PlanningTemplateDependency.template_id == template.id
        )
    ):
        successor = dependency.task_id or dependency.milestone_id
        predecessor = dependency.predecessor_task_id or dependency.predecessor_milestone_id
        waits.setdefault(successor, []).append(str(predecessor))  # type: ignore[arg-type]
    plan.tasks = [
        TaskPlan(
            key=str(row.id),
            title=row.title,
            package=str(row.package_id) if row.package_id else None,
            description=row.description,
            role=row.assignee_role,
            starts=row.starts_offset,
            start_time=row.start_time,
            due=row.ends_offset,
            due_time=row.due_time,
            priority=row.priority,
            depends_on=waits.get(row.id, []),
            origin=row.origin,
        )
        for row in db.scalars(
            select(PlanningTemplateTask)
            .where(PlanningTemplateTask.template_id == template.id)
            .order_by(PlanningTemplateTask.position, PlanningTemplateTask.title)
        )
    ]
    milestone_rows = db.scalars(
        select(PlanningTemplateMilestone).where(
            PlanningTemplateMilestone.template_id == template.id
        )
    ).all()
    plan.milestones = [
        MilestonePlan(
            key=str(row.id),
            name=row.name,
            due=row.due_offset,
            due_time=row.due_time,
            package=str(row.package_id) if row.package_id else None,
            depends_on=waits.get(row.id, []),
        )
        for row in sorted(
            milestone_rows, key=lambda each: (each.due_offset, each.due_time or time.min, each.name)
        )
    ]
    checklist_rows = db.scalars(
        select(PlanningTemplateChecklist)
        .where(PlanningTemplateChecklist.template_id == template.id)
        .order_by(PlanningTemplateChecklist.position, PlanningTemplateChecklist.name)
    ).all()
    items_by_list: dict[uuid.UUID, list[ItemPlan]] = {}
    if checklist_rows:
        for item in db.scalars(
            select(PlanningTemplateChecklistItem)
            .where(
                PlanningTemplateChecklistItem.checklist_id.in_([row.id for row in checklist_rows])
            )
            .order_by(PlanningTemplateChecklistItem.position)
        ):
            items_by_list.setdefault(item.checklist_id, []).append(
                ItemPlan(
                    title=item.title,
                    role=item.assignee_role,
                    at_time=item.at_time,
                    origin=item.origin,
                )
            )
    plan.checklists = [
        ChecklistPlan(
            key=str(row.id),
            name=row.name,
            package=str(row.package_id) if row.package_id else None,
            items=items_by_list.get(row.id, []),
        )
        for row in checklist_rows
    ]
    return plan


# --- Writing --------------------------------------------------------------------------------


def _row_id(key: str, keep_ids: bool) -> uuid.UUID:
    """Gives the id of a new template row: its key when the key is an id kept from the template.

    :param key: Key of the entry.
    :param keep_ids: Whether keys that are ids become the ids again (editing a template).
    :return: The id.
    """
    if keep_ids:
        try:
            return uuid.UUID(key)
        except ValueError:
            pass
    return uuid.uuid4()


def write_template(
    db: Session, template: PlanningTemplate, plan: Blueprint, keep_ids: bool = False
) -> PlanningTemplate:
    """Replaces head and content of a template with a checked blueprint.

    Persons are dropped, only functions are stored. With ``keep_ids`` the rows keep the ids of
    their keys, so links to single entries of a template stay valid while it is edited; keys of
    an import are never ids of this database.

    :param db: Database session, the caller commits; ``template`` is added and flushed.
    :param template: The template, new or loaded restricted to the group.
    :param plan: The blueprint, checked with ``check_blueprint``.
    :param keep_ids: Whether keys that are ids become the ids of the rows again.
    :return: The template, flushed.
    """
    template.name = plan.name
    template.kind = plan.kind
    template.description = plan.description
    template.location = plan.location
    template.event_days = plan.event_days
    template.starts_offset = plan.starts
    template.ends_offset = plan.ends
    template.lead_role = plan.lead_role
    template.extras = dict(plan.extras)
    db.add(template)
    db.flush()
    for model in (
        PlanningTemplateDependency,
        PlanningTemplateChecklist,
        PlanningTemplateMilestone,
        PlanningTemplateTask,
        PlanningTemplatePackage,
    ):
        # Through the session, so the old rows leave its identity map before rows with the same
        # ids come back; the items of a checklist go with the database cascade
        for row in db.scalars(select(model).where(model.template_id == template.id)):
            db.delete(row)
        db.flush()
    group_id = template.group_id
    ids: dict[str, uuid.UUID] = {}
    for position, package in enumerate(plan.packages):
        ids[package.key] = _row_id(package.key, keep_ids)
        db.add(
            PlanningTemplatePackage(
                id=ids[package.key],
                group_id=group_id,
                template_id=template.id,
                name=package.name,
                description=package.description,
                position=position,
                assignee_role=package.role,
                starts_offset=package.starts,
                ends_offset=package.ends,
            )
        )
    db.flush()
    for position, task in enumerate(plan.tasks):
        ids[task.key] = _row_id(task.key, keep_ids)
        db.add(
            PlanningTemplateTask(
                id=ids[task.key],
                group_id=group_id,
                template_id=template.id,
                package_id=ids.get(task.package) if task.package else None,
                title=task.title,
                description=task.description,
                position=position,
                assignee_role=task.role,
                starts_offset=task.starts,
                start_time=task.start_time,
                ends_offset=task.due,
                due_time=task.due_time,
                priority=task.priority,
                origin=task.origin,
            )
        )
    for milestone in plan.milestones:
        ids[milestone.key] = _row_id(milestone.key, keep_ids)
        db.add(
            PlanningTemplateMilestone(
                id=ids[milestone.key],
                group_id=group_id,
                template_id=template.id,
                package_id=ids.get(milestone.package) if milestone.package else None,
                name=milestone.name,
                due_offset=milestone.due,
                due_time=milestone.due_time,
            )
        )
    db.flush()
    task_keys = {each.key for each in plan.tasks}
    for entry in [*plan.tasks, *plan.milestones]:
        for key in entry.depends_on:
            if key not in ids:
                continue
            is_task = entry.key in task_keys
            db.add(
                PlanningTemplateDependency(
                    id=uuid.uuid4(),
                    group_id=group_id,
                    template_id=template.id,
                    task_id=ids[entry.key] if is_task else None,
                    milestone_id=None if is_task else ids[entry.key],
                    predecessor_task_id=ids[key] if key in task_keys else None,
                    predecessor_milestone_id=None if key in task_keys else ids[key],
                )
            )
    for position, checklist in enumerate(plan.checklists):
        ids[checklist.key] = _row_id(checklist.key, keep_ids)
        db.add(
            PlanningTemplateChecklist(
                id=ids[checklist.key],
                group_id=group_id,
                template_id=template.id,
                package_id=ids.get(checklist.package) if checklist.package else None,
                name=checklist.name,
                position=position,
            )
        )
        db.flush()
        for item_position, item in enumerate(checklist.items):
            db.add(
                PlanningTemplateChecklistItem(
                    id=uuid.uuid4(),
                    group_id=group_id,
                    checklist_id=ids[checklist.key],
                    title=item.title,
                    position=item_position,
                    assignee_role=item.role,
                    at_time=item.at_time,
                    origin=item.origin,
                )
            )
    db.flush()
    return template


def keep_origin[T](old: T, new: T) -> T:
    """Carries where a template entry came from (#620) into its edited form.

    A form knows nothing of the origin; a task keeps it, the items of a checklist keep it by title,
    so an item changed into something else no longer claims to come from the feedback.

    :param old: The entry as the template held it.
    :param new: The entry built from the form, with the same key.
    :return: ``new`` with the origins of ``old`` where it has none of its own.
    """
    if isinstance(old, TaskPlan) and isinstance(new, TaskPlan) and new.origin is None:
        return replace(new, origin=old.origin)  # type: ignore[return-value]
    if isinstance(old, ChecklistPlan) and isinstance(new, ChecklistPlan):
        origins = {item.title: item.origin for item in old.items if item.origin}
        items = [
            item if item.origin else replace(item, origin=origins.get(item.title))
            for item in new.items
        ]
        return replace(new, items=items)  # type: ignore[return-value]
    return new


@dataclass(frozen=True)
class Assignment:
    """Who takes over in the new project: persons by function and the lead.

    :param people: Person for each function; a missing function leaves the entries without one.
    :param lead: Project lead.
    :param keep_people: For copies: entries keep the person read from the project, functions
        without a person there take ``people``.
    """

    people: dict[str, Person] = field(default_factory=dict)
    lead: Person = Person()
    keep_people: bool = False


def _who(person: Person | None, role: str | None, assignment: Assignment) -> Person:
    """Picks the person of an entry in the new project.

    :param person: Person read from the old project, if any.
    :param role: Function of the entry.
    :param assignment: Choices for the new project.
    :return: The person, empty for nobody.
    """
    if assignment.keep_people and person is not None:
        return person
    if role and role in assignment.people:
        return assignment.people[role]
    return Person()


def _member_ids(plan: Blueprint, assignment: Assignment) -> set[uuid.UUID | None]:
    """Collects the members who take over something in the new project.

    :param plan: The blueprint.
    :param assignment: Choices for the new project.
    :return: Their memberships, with ``None`` for persons who are no members.
    """
    people = [assignment.lead, *assignment.people.values()]
    if assignment.keep_people:
        items = [item for entry in plan.checklists for item in entry.items]
        people += [plan.lead, *(each.person for each in [*plan.packages, *plan.tasks, *items])]
    return {person.membership_id for person in people if person is not None}


@any_day()
def write_project(
    db: Session,
    group: Group,
    plan: Blueprint,
    name: str,
    anchor: date,
    assignment: Assignment,
    status: ProjectStatus = ProjectStatus.PLANNING,
    origin: date | None = None,
) -> PlanningProject:
    """Creates a project from a blueprint on an anchor day, through the services of the module.

    Every day becomes anchor day plus offset; times stay. Functions stay next to the persons, so
    the following project can suggest them again. The history records the project and its tasks
    as created. The caller sets ``origin_template_id`` and ``origin_project_id``. ``day_at`` checks
    the days, the services take them as they come: a slip in the year of one entry of a project
    does not keep the others from being copied.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param plan: The blueprint, checked.
    :param name: Name of the new project.
    :param anchor: First event day, or first day of a project without an event.
    :param assignment: Persons by function and the lead.
    :param status: Status of the new project.
    :param origin: Anchor day of the project the blueprint was read from, for a copy.
    :return: The new project, flushed.
    :raises PlanningError: when a value breaks a rule of the project services, e.g. a member
        that left the group in the meantime.
    """
    event = plan.kind == ProjectKind.EVENT
    base = Anchor(anchor, origin)
    starts_on, ends_on, last_event_day = project_days(plan, base)
    # Held until the end, so no entry reads its member again
    _members = members_with_user(db, group, _member_ids(plan, assignment))
    project = create_project(
        db,
        group,
        ProjectValues(
            name=name,
            kind=plan.kind,
            description=plan.description,
            location=plan.location,
            starts_on=starts_on,
            ends_on=ends_on,
            event_starts_on=anchor if event else None,
            event_ends_on=last_event_day if event and last_event_day != anchor else None,
            status=status,
            lead=assignment.lead if not assignment.keep_people or plan.lead is None else plan.lead,
        ),
    )
    project.lead_role = plan.lead_role
    new_packages = create_packages(
        db,
        group,
        project,
        [
            PackageValues(
                name=entry.name,
                description=entry.description,
                assignee=_who(entry.person, entry.role, assignment),
                starts_on=day_of(entry.starts, base, entry.name),
                ends_on=day_of(entry.ends, base, entry.name),
            )
            for entry in plan.packages
        ],
        [entry.role for entry in plan.packages],
    )
    package_ids = {
        entry.key: package.id for entry, package in zip(plan.packages, new_packages, strict=True)
    }
    new_tasks = create_tasks(
        db,
        group,
        project,
        [
            TaskValues(
                title=entry.title,
                description=entry.description,
                package_id=package_ids.get(entry.package) if entry.package else None,
                assignee=_who(entry.person, entry.role, assignment),
                starts_on=day_of(entry.starts, base, entry.title),
                start_time=entry.start_time,
                due_on=day_of(entry.due, base, entry.title),
                due_time=entry.due_time,
                priority=entry.priority,
            )
            for entry in plan.tasks
        ],
        [entry.role for entry in plan.tasks],
    )
    new_milestones = create_milestones(
        db,
        group,
        project,
        [
            MilestoneValues(
                name=entry.name,
                due_on=day_at(entry.due, base, entry.name),
                due_time=entry.due_time,
                package_id=package_ids.get(entry.package) if entry.package else None,
            )
            for entry in plan.milestones
        ],
    )
    waiting = [
        *zip(plan.tasks, new_tasks, strict=True),
        *zip(plan.milestones, new_milestones, strict=True),
    ]
    made = {entry.key: item for entry, item in waiting}
    add_dependencies(
        db,
        [
            (item, made[key])
            for entry, item in waiting
            for key in dict.fromkeys(entry.depends_on)
            if key in made
        ],
    )
    for entry in plan.checklists:
        create_checklist(
            db,
            group,
            project,
            ChecklistValues(
                name=entry.name,
                package_id=package_ids.get(entry.package) if entry.package else None,
            ),
            [
                ItemValues(
                    title=item.title,
                    assignee=_who(item.person, item.role, assignment),
                    at_time=item.at_time,
                )
                for item in entry.items
            ],
            [item.role for item in entry.items],
        )
    for part in COPY_PARTS:
        if part.key in plan.extras:
            part.write_project(
                db, group, project, plan.extras[part.key], base, assignment.keep_people
            )
    db.flush()
    return project


def package_names(plan: Blueprint) -> dict[str, str]:
    """Gives the names of the work packages of a blueprint by key.

    :param plan: The blueprint.
    :return: Name by key.
    """
    return {each.key: each.name for each in plan.packages}
