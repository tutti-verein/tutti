# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the organisation module (#455, #588): projects, tasks, checklists.

The questions an assistant gets most ("What is still open for the summer fete?", "Who has
overdue tasks?") and the entries it makes most ("Make tasks out of these minutes", "Tick off
'print posters'", "Plan the spring concert from the template") get tools of their own, so the
assistant does not have to look up paths with ``describe_api``. Every tool goes through the API
of the group (``call`` of ``tools.py``), so the rights of the member apply: 403 without the
right, 404 when the module is switched off or the object belongs to another group.

Decisions of 05.12.2026: tools with many changes (``create_tasks``, ``plan_from_template``) run as
a dry run unless the assistant passes ``dry_run=false``; single changes (``update_task``,
``check_items``) are written at once. A responsible person given by name becomes the membership
when exactly one member matches, free text when none does; several matches return a question
instead of a guess.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, time
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field, ValidationError

from tutti.models import ProjectKind, TaskPriority, TaskStatus
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    MAX_NOTE,
    PlanningError,
    check_time,
)
from tutti.modules.organisation.task_api import TaskInput, TaskPatch

# Sends one request to the API of a group: (ctx, group, method, tail, params, body) -> JSON
CallApi = Callable[..., Awaitable[Any]]

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
BASE = "/organisation"
# Most tasks or checklist items one call writes; a protocol rarely has more
MAX_BATCH = 100
# Most items of one checklist a call writes, as many as the API takes with a new list
MAX_ITEMS = 500
# Fields of a task the tools hand back, enough to talk about it and to change it
TASK_FIELDS = (
    "id",
    "title",
    "status",
    "priority",
    "package_id",
    "assignee_membership_id",
    "assignee_name",
    "starts_on",
    "due_on",
    "due_time",
    "overdue",
)

GroupArg = Annotated[
    str | None,
    Field(
        description="Slug of the group (see list_groups); may be left out when the member "
        "belongs to only one group"
    ),
]
ProjectIdArg = Annotated[uuid.UUID, Field(description="UUID of the project (see list_projects)")]
DryRunArg = Annotated[
    bool,
    Field(
        description="true (default): only show what would be written; false: write it. Show "
        "the user the dry run and write only after they agreed"
    ),
]
AssigneeArg = Annotated[
    str | None,
    Field(
        description="Name of the responsible person. Exactly one matching member becomes that "
        "member, no match is kept as free text, several matches return a question; empty text "
        "removes the person"
    ),
]
AssigneeIdArg = Annotated[
    uuid.UUID | None,
    Field(description="Membership of the responsible member, wins over a name (after a question)"),
]

PLAN_STEPS = """\
Plan with the organisation tools of Tutti; write nothing before the user agreed.

1. Find the project with list_projects (or the template with plan_from_template). Read it with \
get_project: work packages, tasks, milestones, checklists, so nothing is entered twice.
2. From the text, minutes or template, make a plan: one task per thing to do with a short \
title in the imperative ("Plakate drucken"), the responsible person as they are named in the \
text, a due day where the text gives one, the work package it belongs to. Do not invent \
people or dates.
3. Call create_tasks (or plan_from_template) with dry_run=true and show the result as a table: \
title, work package (new or existing), person (member or free text), due day.
4. If the tool returns a question (a name fits several members), ask the user which member is \
meant and pass assignee_membership_id.
5. Only after the user agreed, call the same tool again with dry_run=false.

The same way for the other parts of an event: checklists with create_checklist, the shift plan \
with get_shift_plan and create_shifts, people with create_helpers (card index) and the places \
with assign_helpers; each dry run first, shown as a table, written after the user agreed.
"""

# Description of create_tasks; clients without prompts read the steps of plan_event here
CREATE_TASKS_DESCRIPTION = f"""\
Enter several tasks in a project at once, e.g. from meeting minutes or a plan. Runs as a dry run \
by default: it shows the tasks, the work packages it would create and how each name was matched \
(member or free text), and writes nothing. It also checks the rules of a task (times on a \
quarter of an hour, a time needs its day, the due day not before the start), so the dry run shows \
the errors the real run would hit; with errors or an open question nothing is written.

With dry_run=false the new work packages come first, then the tasks one by one. When Tutti \
refuses one of them on the way, the ones before stay written: the answer lists the created \
packages, the created tasks and the failed ones with the reason, and written is true as soon as \
anything was written. Correct and send only the failed ones again.

{PLAN_STEPS}"""


def task_problem(draft: "TaskDraft") -> str | None:
    """Checks the rules of the service for a new task before anything is written.

    The same rules as ``service._apply_task`` for the fields a draft has, so the dry run reports
    what the real run would refuse; whether a member belongs to the group checks the API.

    :param draft: The task to enter.
    :return: The German message of the first broken rule, ``None`` when it passes.
    """
    try:
        due_time = check_time(draft.due_time, "due_time")
    except PlanningError as error:
        return str(error)
    if due_time is not None and draft.due_on is None:
        return "Eine Uhrzeit braucht einen Tag."
    if draft.starts_on is not None and draft.due_on is not None and draft.due_on < draft.starts_on:
        return "Der Fälligkeitstag liegt vor dem Beginn."
    return None


class TaskDraft(BaseModel):
    """One task to enter with ``create_tasks``."""

    title: str = Field(min_length=1, max_length=MAX_NAME, description="Short, in the imperative")
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    package: str | None = Field(
        None,
        max_length=MAX_NAME,
        description="Name of the work package; a name the project does not have yet creates it",
    )
    assignee: AssigneeArg = None
    assignee_membership_id: AssigneeIdArg = None
    starts_on: date | None = None
    due_on: date | None = None
    due_time: time | None = Field(None, description="HH:MM on a quarter of an hour, needs due_on")
    priority: TaskPriority = TaskPriority.NORMAL


class ChecklistItemDraft(BaseModel):
    """One item to enter with ``create_checklist``."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    at_time: time | None = Field(None, description="HH:MM on a quarter of an hour, optional")
    assignee: AssigneeArg = None
    assignee_membership_id: AssigneeIdArg = None


def template_parts(document: dict[str, Any]) -> dict[str, Any]:
    """Counts what a template brings besides tasks: checklists, shift plan and list to bring.

    :param document: ``document`` of ``GET /templates/{id}``.
    :return: Figures per part the template has, empty parts left out.
    """
    parts: dict[str, Any] = {}
    checklists = document.get("checklists") or []
    if checklists:
        parts["checklists"] = {
            "count": len(checklists),
            "items": sum(len(entry.get("items") or []) for entry in checklists),
        }
    extras = document.get("extras") or {}
    shifts = extras.get("shifts") or {}
    if shifts.get("days") or shifts.get("areas"):
        parts["shift_plan"] = {
            "days": len(shifts.get("days") or []),
            "areas": len(shifts.get("areas") or []),
            "shifts": len(shifts.get("shifts") or []),
            "places": sum(entry.get("needed", 1) for entry in shifts.get("shifts") or []),
        }
    bring = extras.get("bring") or {}
    if bring.get("categories"):
        parts["bring_list"] = {"categories": len(bring["categories"])}
    return parts


def fold(text: str) -> str:
    """Brings a name into the form names are compared in: no accents, no case, single spaces.

    :param text: A name.
    :return: The folded name.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(plain.casefold().split())


def match_members(name: str, members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Finds the members a name stands for.

    The whole name wins; otherwise every word of the name has to be a word of the member's
    name, so "Anna" finds "Anna Beispiel" but not "Annabell Muster".

    :param name: Name as the user or the text gives it.
    :param members: Answer of ``GET /organisation/members``.
    :return: The members that fit, none, one or several.
    """
    wanted = fold(name)
    exact = [member for member in members if fold(member["name"]) == wanted]
    if exact:
        return exact
    words = set(wanted.split())
    return [member for member in members if words <= set(fold(member["name"]).split())]


def member_person(membership_id: str, name: str | None, match: str = "member") -> dict[str, Any]:
    """Describes a member as a resolved person.

    :param membership_id: Membership in the group.
    :param name: Name of the member.
    :param match: How it was found: ``member`` or ``suggestion``.
    :return: ``membership_id``, ``name`` and ``match``.
    """
    return {"membership_id": membership_id, "name": name, "match": match}


class People:
    """Turns names into persons of the API and collects the names that fit several members.

    :param members: Answer of ``GET /organisation/members``.
    """

    def __init__(self, members: list[dict[str, Any]]) -> None:
        """Keeps the members of the group.

        :param members: Answer of ``GET /organisation/members``.
        """
        self.members = members
        self.ambiguous: list[dict[str, Any]] = []

    def resolve(self, name: str | None, membership_id: uuid.UUID | None) -> dict[str, Any] | None:
        """Turns a name or a membership into the person fields of the API.

        :param name: Name given, empty text for nobody, ``None`` for not given.
        :param membership_id: Membership given, wins over the name.
        :return: ``membership_id``, ``name`` and ``match`` (member, text or none); ``None`` when
            nothing was given or the name fits several members (then noted in ``ambiguous``).
        :raises ToolError: For a membership that is not one of the group.
        """
        if membership_id is not None:
            found = [m for m in self.members if m["membership_id"] == str(membership_id)]
            if not found:
                raise ToolError(f"{membership_id} ist keine Mitgliedschaft dieser Gruppe.")
            return member_person(str(membership_id), found[0]["name"])
        if name is None:
            return None
        if not name.strip():
            return {"membership_id": None, "name": None, "match": "none"}
        found = match_members(name, self.members)
        if len(found) == 1:
            return member_person(found[0]["membership_id"], found[0]["name"])
        if not found:
            return {"membership_id": None, "name": name.strip(), "match": "text"}
        if not any(entry["name"] == name for entry in self.ambiguous):
            self.ambiguous.append({"name": name, "candidates": found})
        return None

    def question(self) -> dict[str, Any] | None:
        """Builds the question for names that fit several members.

        :return: The answer of a tool that wrote nothing, ``None`` when every name was clear.
        """
        if not self.ambiguous:
            return None
        names = ", ".join(f'"{entry["name"]}"' for entry in self.ambiguous)
        return {
            "written": False,
            "question": f"Mehrere Mitglieder passen zu {names}. Welches Mitglied ist gemeint? "
            "Rufe das Tool noch einmal mit der membership_id auf (assignee_membership_id) "
            "oder mit dem vollen Namen.",
            "ambiguous": self.ambiguous,
        }


def person_fields(person: dict[str, Any] | None, prefix: str) -> dict[str, Any]:
    """Writes a resolved person as the fields of a body.

    :param person: Result of ``People.resolve`` or ``None``.
    :param prefix: ``assignee`` or ``lead``.
    :return: ``<prefix>_membership_id`` and ``<prefix>_name``; empty for ``None``.
    """
    if person is None:
        return {}
    return {
        f"{prefix}_membership_id": person["membership_id"],
        f"{prefix}_name": None if person["membership_id"] else person["name"],
    }


def compact_task(task: dict[str, Any]) -> dict[str, Any]:
    """Shortens a task of the API to what the assistant needs.

    :param task: A task of the API (``TaskOut`` or one of its subclasses).
    :return: The fields of ``TASK_FIELDS``, with the project name where the API has one.
    """
    short = {field: task.get(field) for field in TASK_FIELDS}
    if "project_name" in task:
        short["project_id"] = task["project_id"]
        short["project_name"] = task["project_name"]
    return short


def project_overview(
    project: dict[str, Any],
    packages: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    milestones: list[dict[str, Any]],
    checklists: list[dict[str, Any]],
) -> dict[str, Any]:
    """Puts a project together from the answers of its routes: tasks below their packages.

    :param project: Answer of ``GET /projects/{id}``.
    :param packages: Answer of ``GET /projects/{id}/packages``.
    :param tasks: Answer of ``GET /projects/{id}/tasks``.
    :param milestones: Answer of ``GET /projects/{id}/milestones``.
    :param checklists: Answer of ``GET /projects/{id}/checklists``.
    :return: The project with ``packages`` (each with its tasks), ``tasks_without_package``,
        ``milestones`` and ``checklists`` with their items.
    """
    by_package: dict[str | None, list[dict[str, Any]]] = {}
    for task in tasks:
        by_package.setdefault(task["package_id"], []).append(compact_task(task))
    return {
        **project,
        "packages": [
            {
                "id": package["id"],
                "name": package["name"],
                "assignee_name": package["assignee_name"],
                "progress": package["progress"],
                "tasks": by_package.get(package["id"], []),
            }
            for package in packages
        ],
        "tasks_without_package": by_package.get(None, []),
        "milestones": [
            {
                "id": milestone["id"],
                "name": milestone["name"],
                "due_on": milestone["due_on"],
                "due_time": milestone["due_time"],
                "state": milestone["state"],
            }
            for milestone in milestones
        ],
        "checklists": [
            {
                "id": checklist["id"],
                "name": checklist["name"],
                "package_id": checklist["package_id"],
                "checked": checklist["checked"],
                "total": checklist["total"],
                "items": [
                    {
                        "id": item["id"],
                        "title": item["title"],
                        "checked": item["checked"],
                        "assignee_name": item["assignee_name"],
                        "at_time": item["at_time"],
                    }
                    for item in checklist["items"]
                ],
            }
            for checklist in checklists
        ],
    }


def filter_open_tasks(
    tasks: list[dict[str, Any]], assignee: str | None, project: str | None, overdue: bool
) -> list[dict[str, Any]]:
    """Filters the open tasks of all projects.

    :param tasks: Answer of ``GET /organisation/tasks``.
    :param assignee: Part of the name or the membership id of the responsible person, ``-``
        for tasks without anybody.
    :param project: Project id or part of its name.
    :param overdue: Only tasks past their due day.
    :return: The tasks that pass, shortened.
    """
    found = []
    for task in tasks:
        if overdue and not task["overdue"]:
            continue
        if (
            project
            and project != task["project_id"]
            and fold(project) not in fold(task["project_name"])
        ):
            continue
        if assignee is not None:
            if assignee == "-":
                if task["assignee_name"] or task["assignee_membership_id"]:
                    continue
            elif assignee != task["assignee_membership_id"] and (
                fold(assignee) not in fold(task["assignee_name"] or "")
            ):
                continue
        found.append(compact_task(task))
    return found


def find_template(templates: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Picks a template by its id or name.

    :param templates: Answer of ``GET /organisation/templates``.
    :param wanted: UUID or name (or a unique part of it).
    :return: The template.
    :raises ToolError: When none or several fit.
    """
    by_id = [entry for entry in templates if entry["id"] == wanted.strip()]
    if by_id:
        return by_id[0]
    folded = fold(wanted)
    exact = [entry for entry in templates if fold(entry["name"]) == folded]
    found = exact or [entry for entry in templates if folded in fold(entry["name"])]
    if len(found) == 1:
        return found[0]
    names = ", ".join(entry["name"] for entry in (found or templates)) or "keine"
    if found:
        raise ToolError(f"Mehrere Vorlagen passen: {names}. Bitte genauer angeben.")
    raise ToolError(f"Keine Vorlage passt. Vorhanden: {names}.")


def register_organisation_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the organisation module on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def load_people(ctx: Context, group: str | None) -> People:
        """Reads the members of the group to choose a responsible person from.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :return: The resolver; reading it needs ``organisation.schreiben``, so a dry run is
            refused like the writing itself.
        :raises ToolError: 403 without the right to write, 404 when the module is off.
        """
        return People(await call(ctx, group, "GET", f"{BASE}/members"))

    @server.tool(annotations=READ)
    async def list_projects(
        ctx: Context,
        group: GroupArg = None,
        query: Annotated[str, Field(description="Words of name, place or description")] = "",
        kind: Annotated[
            Literal["event", "project"] | None,
            Field(description="Only events (with event days) or only projects"),
        ] = None,
        show: Annotated[
            Literal["", "closed", "all", "draft", "planning", "running", "done", "cancelled"],
            Field(description="Empty: not over yet; closed: done and cancelled; all; one status"),
        ] = "",
    ) -> dict[str, Any]:
        """List the projects and events of the organisation module of a group with status,
        event days, progress of the tasks and the next milestone. Current ones come first, by
        their next day."""
        params = {"q": query, "kind": ProjectKind(kind) if kind else None, "show": show}
        projects = await call(ctx, group, "GET", f"{BASE}/projects", params)
        return {"count": len(projects), "projects": projects}

    @server.tool(annotations=READ)
    async def get_project(ctx: Context, project_id: ProjectIdArg, group: GroupArg = None) -> Any:
        """Get one project compactly: its data and progress, the work packages with their
        tasks (status, person, due day, overdue), tasks without a package, the milestones and
        the checklists with their items. Use it to see what is still open."""
        base = f"{BASE}/projects/{project_id}"
        project = await call(ctx, group, "GET", base)
        packages = await call(ctx, group, "GET", f"{base}/packages")
        tasks = await call(ctx, group, "GET", f"{base}/tasks")
        milestones = await call(ctx, group, "GET", f"{base}/milestones")
        checklists = await call(ctx, group, "GET", f"{base}/checklists")
        return project_overview(project, packages, tasks, milestones, checklists)

    @server.tool(annotations=READ)
    async def list_open_tasks(
        ctx: Context,
        group: GroupArg = None,
        assignee: Annotated[
            str | None,
            Field(
                description="Part of the name or the membership id of the responsible person; "
                "'-' for tasks without anybody"
            ),
        ] = None,
        project: Annotated[
            str | None, Field(description="Project id or part of the project name")
        ] = None,
        overdue: Annotated[bool, Field(description="Only tasks past their due day")] = False,
    ) -> dict[str, Any]:
        """List the tasks still to do (open or in progress) of all projects that are not over,
        the next due first, with project, person, due day and whether they are overdue. Answers
        questions like "Who has overdue tasks?" or "What does Anna still have to do?"."""
        tasks = await call(ctx, group, "GET", f"{BASE}/tasks")
        found = filter_open_tasks(tasks, assignee, project, overdue)
        return {"count": len(found), "tasks": found}

    @server.tool(annotations=WRITE, description=CREATE_TASKS_DESCRIPTION)
    async def create_tasks(
        ctx: Context,
        project_id: ProjectIdArg,
        tasks: Annotated[
            list[TaskDraft], Field(min_length=1, max_length=MAX_BATCH, description="The tasks")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter several tasks in a project at once (description: CREATE_TASKS_DESCRIPTION)."""
        base = f"{BASE}/projects/{project_id}"
        project = await call(ctx, group, "GET", base)
        people = await load_people(ctx, group)
        packages = await call(ctx, group, "GET", f"{base}/packages")
        package_ids = {fold(entry["name"]): entry["id"] for entry in packages}
        planned = []
        errors: list[dict[str, str]] = []
        new_packages: list[str] = []
        for draft in tasks:
            person = people.resolve(draft.assignee, draft.assignee_membership_id)
            package_name = draft.package.strip() if draft.package else None
            if (
                package_name
                and fold(package_name) not in package_ids
                and fold(package_name) not in map(fold, new_packages)
            ):
                new_packages.append(package_name)
            body = {
                "title": draft.title,
                "description": draft.description,
                "starts_on": draft.starts_on,
                "due_on": draft.due_on,
                "due_time": draft.due_time,
                "priority": draft.priority,
                **person_fields(person, "assignee"),
            }
            try:
                TaskInput.model_validate(body)
            except ValidationError as error:
                errors.append({"title": draft.title, "error": f"Ungültige Angaben: {error}"})
            else:
                problem = task_problem(draft)
                if problem:
                    errors.append({"title": draft.title, "error": problem})
            planned.append((draft, package_name, person, body))
        question = people.question()
        if question:
            return question
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Aufgaben korrigieren.",
            }
        preview = [
            {
                "title": draft.title,
                "package": package_name,
                "assignee": person,
                "starts_on": draft.starts_on,
                "due_on": draft.due_on,
                "due_time": draft.due_time.strftime("%H:%M") if draft.due_time else None,
                "priority": draft.priority,
            }
            for draft, package_name, person, _ in planned
        ]
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "project": project["name"],
                "new_packages": new_packages,
                "tasks": preview,
                "note": "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen.",
            }
        packages_created = []
        failed = []
        for name in new_packages:
            try:
                created = await call(ctx, group, "POST", f"{base}/packages", body={"name": name})
            except ToolError as error:
                failed.append({"package": name, "error": str(error)})
                continue
            package_ids[fold(name)] = created["id"]
            packages_created.append({"id": created["id"], "name": created["name"]})
        written = []
        for draft, package_name, _, body in planned:
            if package_name and fold(package_name) not in package_ids:
                failed.append(
                    {"title": draft.title, "error": f"Arbeitspaket „{package_name}“ fehlt."}
                )
                continue
            payload = TaskInput.model_validate(
                {**body, "package_id": package_ids[fold(package_name)] if package_name else None}
            ).model_dump(mode="json")
            try:
                task = await call(ctx, group, "POST", f"{base}/tasks", body=payload)
            except ToolError as error:
                failed.append({"title": draft.title, "error": str(error)})
                continue
            written.append(compact_task(task))
        return {
            "dry_run": False,
            "written": bool(written or packages_created),
            "project": project["name"],
            "packages_created": packages_created,
            "tasks": written,
            "failed": failed,
        }

    @server.tool(annotations=WRITE)
    async def update_task(
        ctx: Context,
        task_id: Annotated[uuid.UUID, Field(description="UUID of the task")],
        group: GroupArg = None,
        status: Annotated[
            Literal["open", "in_progress", "done", "dropped"] | None,
            Field(description="done ticks the task off; dropped: no longer needed"),
        ] = None,
        assignee: AssigneeArg = None,
        assignee_membership_id: AssigneeIdArg = None,
        title: Annotated[str | None, Field(min_length=1, max_length=MAX_NAME)] = None,
        description: Annotated[
            str | None, Field(max_length=MAX_DESCRIPTION, description="Empty text clears it")
        ] = None,
        starts_on: date | None = None,
        due_on: date | None = None,
        due_time: Annotated[time | None, Field(description="HH:MM on a quarter of an hour")] = None,
        priority: Literal["low", "normal", "high"] | None = None,
        note: Annotated[
            str | None, Field(max_length=MAX_NOTE, description="A note to add to the task")
        ] = None,
    ) -> Any:
        """Change one task directly: status (e.g. tick it off with done), responsible person,
        days, title, description, priority, or add a note. Only the fields you pass change; this
        tool cannot clear days. Find the task with get_project or list_open_tasks first."""
        patch: dict[str, Any] = {
            "title": title,
            "starts_on": starts_on,
            "due_on": due_on,
            "due_time": due_time,
            "priority": TaskPriority(priority) if priority else None,
            "status": TaskStatus(status) if status else None,
        }
        patch = {key: value for key, value in patch.items() if value is not None}
        if description is not None:
            patch["description"] = description or None
        if assignee is not None or assignee_membership_id is not None:
            people = await load_people(ctx, group)
            person = people.resolve(assignee, assignee_membership_id)
            question = people.question()
            if question:
                return question
            patch.update(person_fields(person, "assignee"))
        if not patch and not note:
            raise ToolError("Keine Änderung angegeben.")
        path = f"{BASE}/tasks/{task_id}"
        result = None
        if patch:
            try:
                body = TaskPatch.model_validate(patch).model_dump(mode="json", exclude_unset=True)
            except ValidationError as error:
                raise ToolError(f"Ungültige Angaben: {error}") from error
            result = await call(ctx, group, "PATCH", path, body=body)
        if note:
            result = await call(ctx, group, "POST", f"{path}/notes", body={"note": note})
        return result

    @server.tool(annotations=WRITE)
    async def check_items(
        ctx: Context,
        item_ids: Annotated[
            list[uuid.UUID],
            Field(
                min_length=1,
                max_length=MAX_BATCH,
                description="UUIDs of checklist items (see get_project)",
            ),
        ],
        group: GroupArg = None,
        checked: Annotated[
            bool, Field(description="true ticks the items off, false clears the tick")
        ] = True,
    ) -> dict[str, Any]:
        """Tick off items of checklists directly (or clear the tick). An item already ticked
        stays as it was, with who ticked it and when."""
        done = []
        failed = []
        for item_id in item_ids:
            try:
                item = await call(
                    ctx,
                    group,
                    "POST",
                    f"{BASE}/checklist-items/{item_id}/check",
                    body={"checked": checked},
                )
            except ToolError as error:
                failed.append({"id": str(item_id), "error": str(error)})
                continue
            done.append(item)
        if not done:
            raise ToolError(failed[0]["error"])
        return {"items": done, "failed": failed}

    @server.tool(annotations=WRITE)
    async def create_checklist(
        ctx: Context,
        project_id: ProjectIdArg,
        name: Annotated[str, Field(min_length=1, max_length=MAX_NAME)],
        items: Annotated[
            list[ChecklistItemDraft],
            Field(max_length=MAX_ITEMS, description="Items in their order"),
        ],
        group: GroupArg = None,
        package: Annotated[
            str | None,
            Field(max_length=MAX_NAME, description="Name of an existing work package, optional"),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter a checklist with its items in a project, e.g. one sheet of last year's
        checklist: items with an optional time and responsible person. When the project already
        has a checklist of this name, the items are added at its end instead. Runs as a dry run
        by default: shows the items and how each name was matched (member or free text) and
        writes nothing. Already the dry run checks the rules (times on a quarter of an hour, an
        existing work package); with errors or an open question nothing is written. A new
        checklist is written at once with all its items. Needs organisation.schreiben."""
        base = f"{BASE}/projects/{project_id}"
        project = await call(ctx, group, "GET", base)
        people = await load_people(ctx, group)
        title = " ".join(name.split())
        errors: list[dict[str, str]] = []
        package_id = None
        if package:
            packages = await call(ctx, group, "GET", f"{base}/packages")
            found = [entry for entry in packages if fold(entry["name"]) == fold(package)]
            if found:
                package_id = found[0]["id"]
            else:
                names = ", ".join(entry["name"] for entry in packages) or "keine"
                errors.append(
                    {"package": package, "error": f"Dieses Arbeitspaket fehlt. Vorhanden: {names}."}
                )
        lists = await call(ctx, group, "GET", f"{base}/checklists")
        same = [entry for entry in lists if fold(entry["name"]) == fold(title)]
        target = same[0] if same else None
        planned = []
        for draft in items:
            person = people.resolve(draft.assignee, draft.assignee_membership_id)
            try:
                at_time = check_time(draft.at_time, "at_time")
            except PlanningError as error:
                errors.append({"title": draft.title, "error": str(error)})
                continue
            body = {
                "title": draft.title.strip(),
                "at_time": at_time.strftime("%H:%M") if at_time else None,
                **person_fields(person, "assignee"),
            }
            planned.append((body, person))
        question = people.question()
        if question:
            return question
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Einträge korrigieren.",
            }
        preview = [
            {"title": body["title"], "at_time": body["at_time"], "assignee": person}
            for body, person in planned
        ]
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "project": project["name"],
                "checklist": title,
                "existing_checklist_id": target["id"] if target else None,
                "existing_items": len(target["items"]) if target else 0,
                "items": preview,
                "note": "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen."
                + (" Die Einträge kommen an das Ende der vorhandenen Liste." if target else ""),
            }
        if target is None:
            created = await call(
                ctx,
                group,
                "POST",
                f"{base}/checklists",
                body={
                    "name": title,
                    "package_id": package_id,
                    "items": [body for body, _ in planned],
                },
            )
            return {
                "dry_run": False,
                "written": True,
                "checklist_id": created["id"],
                "checklist": created["name"],
                "items": [{"id": item["id"], "title": item["title"]} for item in created["items"]],
                "failed": [],
            }
        written = []
        failed = []
        for body, _ in planned:
            try:
                item = await call(
                    ctx, group, "POST", f"{BASE}/checklists/{target['id']}/items", body=body
                )
            except ToolError as error:
                failed.append({"title": body["title"], "error": str(error)})
                continue
            written.append({"id": item["id"], "title": item["title"]})
        return {
            "dry_run": False,
            "written": bool(written),
            "checklist_id": target["id"],
            "checklist": target["name"],
            "items": written,
            "failed": failed,
        }

    @server.tool(annotations=WRITE)
    async def update_checklist_item(
        ctx: Context,
        item_id: Annotated[uuid.UUID, Field(description="UUID of the item (see get_project)")],
        group: GroupArg = None,
        title: Annotated[str | None, Field(min_length=1, max_length=MAX_NAME)] = None,
        at_time: Annotated[time | None, Field(description="HH:MM on a quarter of an hour")] = None,
        clear_time: Annotated[bool, Field(description="true removes the time")] = False,
        assignee: AssigneeArg = None,
        assignee_membership_id: AssigneeIdArg = None,
        position: Annotated[
            int | None, Field(ge=0, description="New place in the list, 0 is the first")
        ] = None,
    ) -> Any:
        """Change one checklist item directly: title, time, responsible person or its place in
        the list (to reorder). Only the fields you pass change. Tick items off with
        check_items. Needs organisation.schreiben."""
        patch: dict[str, Any] = {}
        if title is not None:
            patch["title"] = title
        if clear_time:
            patch["at_time"] = None
        elif at_time is not None:
            try:
                patch["at_time"] = check_time(at_time, "at_time").strftime("%H:%M")  # type: ignore[union-attr]
            except PlanningError as error:
                raise ToolError(str(error)) from error
        if position is not None:
            patch["position"] = position
        if assignee is not None or assignee_membership_id is not None:
            people = await load_people(ctx, group)
            person = people.resolve(assignee, assignee_membership_id)
            question = people.question()
            if question:
                return question
            patch.update(person_fields(person, "assignee"))
        if not patch:
            raise ToolError("Keine Änderung angegeben.")
        return await call(ctx, group, "PATCH", f"{BASE}/checklist-items/{item_id}", body=patch)

    @server.tool(annotations=WRITE)
    async def plan_from_template(
        ctx: Context,
        template: Annotated[str, Field(description="UUID or name of the template")],
        anchor: Annotated[date, Field(description="Event day of an event, first day of a project")],
        group: GroupArg = None,
        name: Annotated[
            str | None,
            Field(
                min_length=1,
                max_length=MAX_NAME,
                description="Name of the new project; left out: name of the template and year",
            ),
        ] = None,
        lead: Annotated[
            str | None,
            Field(description="Name of the project lead; left out takes the suggestion"),
        ] = None,
        lead_membership_id: AssigneeIdArg = None,
        people: Annotated[
            dict[str, str] | None,
            Field(
                description="Person per function of the template, by name or membership id; "
                "functions left out take the suggestion from the last project"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Plan a new project from a template for recurring events, e.g. the spring concert or
        a yearly fête: all tasks, milestones and checklists move to the new anchor day, and the
        shift plan (days, areas, shifts, places needed, functions of the responsible people)
        and the list to bring come along when the template has them; the persons come from the
        last project of the template unless given. Shifts come without people: fill them with
        assign_helpers. Runs as a dry run by default: shows the days, entries, persons and what
        else the template brings (parts) and writes nothing."""
        templates = await call(ctx, group, "GET", f"{BASE}/templates")
        chosen = find_template(templates, template)
        content = await call(ctx, group, "GET", f"{BASE}/templates/{chosen['id']}")
        members = await load_people(ctx, group)
        preview = await call(
            ctx, group, "GET", f"{BASE}/templates/{chosen['id']}/preview", {"anchor": anchor}
        )
        names = {entry["membership_id"]: entry["name"] for entry in members.members}

        def suggestion(entry: dict[str, Any]) -> dict[str, Any]:
            """Writes a suggested person of the preview as a resolved person.

            :param entry: ``RolePersonOut`` of the preview.
            :return: Person with ``match`` ``suggestion`` (or ``none`` without anybody).
            """
            if entry["membership_id"]:
                found = names.get(entry["membership_id"])
                return member_person(entry["membership_id"], found, "suggestion")
            if entry["name"]:
                return {"membership_id": None, "name": entry["name"], "match": "suggestion"}
            return {"membership_id": None, "name": None, "match": "none"}

        roles = [entry["role"] for entry in preview["people"]]
        unknown = sorted(set(people or {}) - set(roles))
        if unknown:
            raise ToolError(
                f"Diese Funktionen hat die Vorlage nicht: {', '.join(unknown)}. "
                f"Vorhanden: {', '.join(roles) or 'keine'}."
            )
        chosen_people = {}
        for entry in preview["people"]:
            given = (people or {}).get(entry["role"])
            if given is None:
                chosen_people[entry["role"]] = suggestion(entry)
                continue
            try:
                as_id = uuid.UUID(given)
            except ValueError:
                as_id = None
            resolved = members.resolve(None if as_id else given, as_id)
            if resolved is not None:
                chosen_people[entry["role"]] = resolved
        if lead is None and lead_membership_id is None:
            chosen_lead: dict[str, Any] | None = suggestion(preview["lead"])
        else:
            chosen_lead = members.resolve(lead, lead_membership_id)
        question = members.question()
        if question:
            return question
        project_name = name or f"{chosen['name']} {anchor.year}"
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "template": chosen["name"],
                "name": project_name,
                "anchor": anchor,
                "starts_on": preview["starts_on"],
                "ends_on": preview["ends_on"],
                "event_starts_on": preview["event_starts_on"],
                "event_ends_on": preview["event_ends_on"],
                "lead": chosen_lead,
                "people": chosen_people,
                "rows": preview["rows"],
                "parts": template_parts(content["document"]),
                "note": "Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen.",
            }
        if chosen_lead is None:
            # Not reachable: a lead is only None while a question is open, answered above
            raise ToolError("Die Projektleitung ist unklar, bitte angeben.")
        body = {
            "name": project_name,
            "anchor": anchor.isoformat(),
            "lead": {
                "membership_id": chosen_lead["membership_id"],
                "name": None if chosen_lead["membership_id"] else chosen_lead["name"],
            },
            "people": [
                {
                    "role": role,
                    "membership_id": person["membership_id"],
                    "name": None if person["membership_id"] else person["name"],
                }
                for role, person in chosen_people.items()
            ],
        }
        created = await call(
            ctx, group, "POST", f"{BASE}/templates/{chosen['id']}/projects", body=body
        )
        return {"dry_run": False, "written": True, "project": created}
