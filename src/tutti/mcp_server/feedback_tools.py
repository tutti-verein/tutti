# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the feedback of an event (#620).

During and after a fête the helpers note what went wrong or could be better ("Zu wenig Becher an
der Theke"), afterwards someone evaluates the entries and carries the good ideas into the template
of next year. These tools give an assistant the same steps as the feedback page of a project:

- ``get_feedback`` reads the entries of a project with filters; whoever evaluates sees all, every
  other member only their own (``scope`` says which).
- ``add_feedback`` notes one or several entries, e.g. dictated after the event.
- ``evaluate_feedback`` sets status, category and importance of entries and merges entries that
  say the same.
- ``apply_feedback_to_template`` turns an entry marked ``adopt`` into a change of a template.

The writing tools run as a dry run unless the assistant passes ``dry_run=false``, and the dry run
already checks what the API would refuse (empty or long text, an entry twice, unknown entries), so
errors show before anything is written. ``add_feedback`` derives a ``client_id`` per entry from the
member, the project and the text: calling it again with the same list returns the entries made
first instead of noting them twice (the API is idempotent on ``client_id``).

Every tool goes through the API of the group (``call`` of ``tools.py``), so the rules of the API
apply: noting needs ``organisation.lesen`` or working in the project with ``organisation.eigene``,
evaluating ``organisation.feedback`` or the lead of the project, confirming a change of a template
also ``organisation.vorlagen``. As in ``tools.py`` the docstring of each tool is its description;
the parameters are described in their ``Field``.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, time
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from tutti.api.errors import STATUS_MESSAGES
from tutti.i18n import SUPPORTED, translations
from tutti.mcp_server.gateway import McpUser
from tutti.mcp_server.organisation_tools import (
    BASE,
    MAX_BATCH,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
    ProjectIdArg,
    find_template,
)
from tutti.mcp_server.people import fold
from tutti.mcp_server.shift_tools import Require
from tutti.modules.organisation.blueprint_doc import Offset
from tutti.modules.organisation.feedback import MAX_TEXT
from tutti.modules.organisation.service import MAX_NAME

FEEDBACK_RIGHT = "organisation.feedback"
TEMPLATES_RIGHT = "organisation.vorlagen"
# Namespace of the client ids the tool derives, so a repeated call finds the entries made first
CLIENT_ID_NAMESPACE = uuid.UUID("5d0f6b1e-6c8a-4f39-9d5e-62080a7f2b20")

CATEGORIES = Literal["setup", "technology", "catering", "staff", "process", "other"]
STATUSES = Literal["new", "adopt", "later", "rejected", "done"]
IMPORTANCES = Literal["low", "normal", "high"]
SORTS = Literal["newest", "oldest", "category", "status", "importance"]
CHANGE_KINDS = Literal["task", "checklist_item", "reschedule"]

FeedbackIdArg = Annotated[uuid.UUID, Field(description="UUID of the entry (see get_feedback)")]
UserOf = Callable[[Context], McpUser]

NOT_EVALUATING = (
    "Tutti antwortet 403: Auswerten darf nur, wer das Recht organisation.feedback hat oder das "
    "Projekt leitet."
)
NOT_TEMPLATES = (
    "Tutti antwortet 403: Namen aus der Vorlage aufzulösen braucht das Recht "
    "organisation.vorlagen (Projekt und Vorlage lesen)."
)
NOT_FOUND = (
    "Tutti antwortet 404: Projekt oder Eintrag nicht gefunden. Feedback erfasst, wer "
    "organisation.lesen hat oder im Projekt eingeteilt ist; fremde Einträge sieht nur, wer "
    "auswertet."
)


# --- Helpers -----------------------------------------------------------------------------------


def reword(error: ToolError, forbidden: str = NOT_EVALUATING) -> ToolError:
    """Turns the bare 403 and 404 of the feedback routes into a sentence the user understands.

    The routes answer 403 and 404 with the general text of the status (a 404 must not tell whether
    the object exists); 409 and 422 say what is wrong and stay as they are.

    :param error: Error of ``call``.
    :param forbidden: Message for a 403.
    :return: The error to raise.
    """
    text = str(error)
    # The gateway names no language, so the answer comes in the one of the installation
    bare = {translations(language).gettext(STATUS_MESSAGES[403]) for language in SUPPORTED}
    if text in {f"Tutti antwortet 403: {message}" for message in bare}:
        return ToolError(forbidden)
    if text.startswith("Tutti antwortet 404"):
        return ToolError(NOT_FOUND)
    return error


def pick_key(entries: list[dict[str, Any]], wanted: str, name_field: str, what: str) -> str:
    """Finds the short key of a package, checklist or task of a template document.

    A key (``p1``, ``c1``, ``t1``) is taken as it is; a name must fit exactly one entry (exactly,
    else as part of the name, accents and case ignored).

    :param entries: ``packages``, ``checklists`` or ``tasks`` of the template document.
    :param wanted: Key or name as the caller gave it.
    :param name_field: ``name`` for packages and checklists, ``title`` for tasks.
    :param what: German word for the kind, for the message.
    :return: The key of the entry.
    :raises ToolError: When no or several entries fit, naming the ones there are.
    """
    text = wanted.strip()
    for entry in entries:
        if entry["key"].casefold() == text.casefold():
            return entry["key"]
    folded = fold(text)
    exact = [entry for entry in entries if fold(entry[name_field]) == folded]
    found = exact or [entry for entry in entries if folded in fold(entry[name_field])]
    if len(found) == 1:
        return found[0]["key"]
    listed = ", ".join(f"{entry[name_field]} ({entry['key']})" for entry in (found or entries))
    if found:
        raise ToolError(f"Mehrere {what} passen zu „{text}“: {listed}. Bitte genauer angeben.")
    raise ToolError(
        f"{what} „{text}“ gibt es in der Vorlage nicht. Vorhanden: {listed or 'keine'}."
    )


def clean(text: str) -> str:
    """Trims a text as the service does (Windows line breaks become one).

    :param text: Entered text.
    :return: The trimmed text.
    """
    return text.replace("\r\n", "\n").strip()


def text_problem(text: str) -> str | None:
    """Checks the text of an entry with the rules of ``feedback.clean_text``.

    :param text: The trimmed text.
    :return: The German message of the broken rule, ``None`` when it passes.
    """
    if not text:
        return "Bitte einen Text eingeben."
    if len(text) > MAX_TEXT:
        return f"Der Text darf höchstens {MAX_TEXT} Zeichen lang sein."
    return None


def client_id_for(user_id: uuid.UUID, project_id: uuid.UUID, text: str) -> uuid.UUID:
    """Derives the ``client_id`` of an entry, the same for the same member, project and text.

    :param user_id: The member noting it.
    :param project_id: The project.
    :param text: The trimmed text; spaces and case do not count.
    :return: A UUID, stable across calls.
    """
    return uuid.uuid5(CLIENT_ID_NAMESPACE, f"{user_id}:{project_id}:{fold(text)}")


def compact_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Shortens an entry of the API to what the assistant needs to talk about it.

    :param entry: An entry of ``GET /projects/{id}/feedback``.
    :return: Id, text, details, author, merged entries, number of photos and the change of a
        template made from it; empty details left out.
    """
    short: dict[str, Any] = {
        "id": entry["id"],
        "text": entry["text"],
        "status": entry["status"],
        "category": entry["category"],
        "importance": entry["importance"],
        "phase": entry["phase"],
        "author": entry["author_name"],
        "own": entry["own"],
        "noted_at": entry["noted_at"],
    }
    for key in ("package_id", "task_id", "shift_id"):
        if entry.get(key):
            short[key] = entry[key]
    if entry.get("merged"):
        short["merged"] = [
            {"id": each["id"], "text": each["text"], "author": each["author_name"]}
            for each in entry["merged"]
        ]
    if entry.get("photos"):
        short["photos"] = len(entry["photos"])
    if entry.get("applied_change_summary"):
        short["applied"] = entry["applied_change_summary"]
    return short


def author_matches(name: str, author: str | None) -> bool:
    """Tells whether an author fits a name: every word of the name is a word of the author.

    :param name: Name as the user gives it, e.g. "Anna".
    :param author: Name of the author of an entry.
    :return: True when it fits.
    """
    return set(fold(name).split()) <= set(fold(author or "").split())


# --- Inputs ------------------------------------------------------------------------------------


class FeedbackDraft(BaseModel):
    """An entry to note with ``add_feedback``."""

    text: str = Field(
        max_length=4 * MAX_TEXT, description=f"The entry, plain text, at most {MAX_TEXT} characters"
    )
    category: CATEGORIES | None = Field(
        None,
        description="setup (Aufbau), technology (Technik), catering (Verpflegung), staff "
        "(Personal), process (Ablauf) or other",
    )
    importance: IMPORTANCES | None = None


class FeedbackEvaluation(BaseModel):
    """Status and details of one entry to set with ``evaluate_feedback``."""

    feedback_id: uuid.UUID
    status: STATUSES | None = Field(
        None,
        description="new, adopt (übernehmen), later (später), rejected (verworfen) or done; "
        "leave out to keep it",
    )
    category: CATEGORIES | Literal["none"] | None = Field(
        None, description="Category; none removes it, leave out to keep it"
    )
    importance: IMPORTANCES | Literal["none"] | None = Field(
        None, description="Importance; none removes it, leave out to keep it"
    )


class FeedbackMerge(BaseModel):
    """Entries that say the same, merged into one with ``evaluate_feedback``."""

    target_id: uuid.UUID = Field(description="Entry that stays in the list")
    ids: list[uuid.UUID] = Field(
        min_length=1, max_length=MAX_BATCH, description="Entries merged into the target"
    )


# --- Tools -------------------------------------------------------------------------------------


def register_feedback_tools(
    server: MCPServer, call: CallApi, require: Require, user_of: UserOf
) -> None:
    """Registers the tools for the feedback of events on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission.
    :param user_of: Reads the member of the tool call.
    """

    async def read_entries(
        ctx: Context,
        group: str | None,
        project_id: uuid.UUID,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Reads the entries of a project the member may see.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: The project.
        :param params: Filters of the list.
        :return: Answer of ``GET /projects/{id}/feedback``.
        :raises ToolError: 404 with an explanation when the member may not note feedback there.
        """
        try:
            return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/feedback", params)
        except ToolError as error:
            raise reword(error) from error

    async def evaluates(
        ctx: Context, group: str | None, project_id: uuid.UUID, entries: list[dict[str, Any]]
    ) -> bool:
        """Tells whether the member evaluates the feedback of a project and so sees all entries.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: The project.
        :param entries: Entries of the project the member sees.
        :return: True with ``organisation.feedback`` or when the API says so (``can_evaluate``,
            computed from the rights and the lead of the project, never from names); an empty list
            has nothing to evaluate, so only the right counts.
        """
        try:
            await require(ctx, group, FEEDBACK_RIGHT)
        except ToolError:
            pass
        else:
            return True
        return any(entry.get("can_evaluate") is True for entry in entries)

    @server.tool(annotations=READ)
    async def get_feedback(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        category: Annotated[
            CATEGORIES | Literal["none"] | None,
            Field(description="Only this category, none for entries without one"),
        ] = None,
        status: Annotated[STATUSES | None, Field(description="Only this status")] = None,
        author: Annotated[
            str | None, Field(description="Only entries of this author (name or part of it)")
        ] = None,
        query: Annotated[
            str | None, Field(max_length=200, description="Words the text must contain")
        ] = None,
        sort: Annotated[SORTS, Field(description="Order of the list")] = "newest",
    ) -> dict[str, Any]:
        """Get the feedback of a project (an event): what helpers noted during or after it,
        with category, importance, status (new, adopt, later, rejected, done), phase (before,
        during, after the event days), author, the entries merged into it and the change of a
        template made from it. scope says whether the list holds all entries (whoever evaluates:
        organisation.feedback or the lead of the project) or only the member's own. counts gives
        the number per status of the listed entries."""
        params: dict[str, Any] = {"sort": sort}
        if category:
            params["category"] = category
        if status:
            params["status"] = status
        if query and query.strip():
            params["q"] = query.strip()
        entries = await read_entries(ctx, group, project_id, params)
        if author and author.strip():
            entries = [entry for entry in entries if author_matches(author, entry["author_name"])]
        sees_all = await evaluates(ctx, group, project_id, entries)
        counts: dict[str, int] = {}
        for entry in entries:
            counts[entry["status"]] = counts.get(entry["status"], 0) + 1
        return {
            "project_id": str(project_id),
            "scope": "all" if sees_all else "own",
            "count": len(entries),
            "counts": counts,
            "entries": [compact_entry(entry) for entry in entries],
        }

    @server.tool(annotations=WRITE)
    async def add_feedback(
        ctx: Context,
        project_id: ProjectIdArg,
        entries: Annotated[
            list[FeedbackDraft],
            Field(min_length=1, max_length=MAX_BATCH, description="The entries to note"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Note feedback for a project (an event) in the name of the member, one entry per
        point, e.g. dictated after the fête ("Zu wenig Becher an der Theke"). Runs as a dry run
        by default and writes nothing; already the dry run checks the text (not empty, at most
        2000 characters) and the same point twice in the list. Entries the member already
        noted with the same text are listed under existing and not noted again, also when the
        call is repeated. With dry_run=false the entries are noted one by one, refused ones are
        listed under failed. Needs organisation.lesen, or working in the project with
        organisation.eigene; nobody notes anonymously."""
        user = user_of(ctx)
        known = await read_entries(ctx, group, project_id)
        by_client = {entry["client_id"]: entry for entry in known if entry.get("client_id")}
        errors: list[dict[str, Any]] = []
        planned: list[dict[str, Any]] = []
        existing: list[dict[str, Any]] = []
        seen: set[uuid.UUID] = set()
        for index, draft in enumerate(entries, start=1):
            text = clean(draft.text)
            problem = text_problem(text)
            client_id = client_id_for(user.id, project_id, text)
            if problem is None and client_id in seen:
                problem = "Dieser Punkt steht doppelt in der Liste."
            if problem:
                errors.append({"entry": index, "text": text[:80], "error": problem})
                continue
            seen.add(client_id)
            found = by_client.get(str(client_id))
            if found is not None:
                existing.append({"id": found["id"], "text": found["text"]})
                continue
            body = {"text": text, "client_id": str(client_id)}
            if draft.category:
                body["category"] = draft.category
            if draft.importance:
                body["importance"] = draft.importance
            planned.append(body)
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Einträge korrigieren.",
            }
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "new": [
                    {key: value for key, value in body.items() if key != "client_id"}
                    for body in planned
                ],
                "existing": existing,
                "note": "Nichts geschrieben. Zum Erfassen noch einmal mit dry_run=false aufrufen.",
            }
        started = datetime.now(UTC)
        created = []
        failed = []
        for body in planned:
            try:
                entry = await call(
                    ctx, group, "POST", f"{BASE}/projects/{project_id}/feedback", body=body
                )
            except ToolError as error:
                failed.append({"text": body["text"][:80], "error": str(reword(error))})
                continue
            # A repeat answers 200 with the entry made first; it was made before this call
            if datetime.fromisoformat(entry["created_at"]) < started:
                existing.append({"id": entry["id"], "text": entry["text"]})
                continue
            created.append({"id": entry["id"], "text": entry["text"], "phase": entry["phase"]})
        return {
            "dry_run": False,
            "written": bool(created),
            "created": created,
            "existing": existing,
            "failed": failed,
        }

    @server.tool(annotations=WRITE)
    async def evaluate_feedback(
        ctx: Context,
        project_id: ProjectIdArg,
        changes: Annotated[
            list[FeedbackEvaluation] | None,
            Field(
                max_length=MAX_BATCH,
                description="Entries with the status, category or importance to set",
            ),
        ] = None,
        merges: Annotated[
            list[FeedbackMerge] | None,
            Field(
                max_length=MAX_BATCH,
                description="Entries that say the same, merged into a target that stays listed",
            ),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Evaluate the feedback of a project: set the status of entries (adopt = carry into
        the template, later, rejected, done), correct category and importance, and merge
        entries that say the same into one (their texts and authors stay at it). Runs as a dry
        run by default and writes nothing; the dry run checks that every entry belongs to the
        project and that a target is not merged into itself or into another entry. With errors
        nothing is written. With dry_run=false the changes come first, then the merges, one by
        one; refused ones are listed under failed. Needs organisation.feedback or the lead of
        the project. Afterwards carry entries marked adopt into the template with
        apply_feedback_to_template."""
        if not changes and not merges:
            raise ToolError("Keine Änderungen und nichts zum Zusammenführen angegeben.")
        entries = await read_entries(ctx, group, project_id)
        if not await evaluates(ctx, group, project_id, entries):
            raise ToolError(NOT_EVALUATING)
        listed = {entry["id"]: entry for entry in entries}
        merged_ids = {each["id"] for entry in entries for each in entry.get("merged") or []}
        errors: list[dict[str, Any]] = []
        planned_changes: list[tuple[str, dict[str, Any], str]] = []
        for change in changes or []:
            key = str(change.feedback_id)
            if key not in listed and key not in merged_ids:
                errors.append(
                    {"feedback_id": key, "error": "Diesen Eintrag hat das Projekt nicht."}
                )
                continue
            body: dict[str, Any] = {}
            if change.status:
                body["status"] = change.status
            if change.category:
                body["category"] = None if change.category == "none" else change.category
            if change.importance:
                body["importance"] = None if change.importance == "none" else change.importance
            if not body:
                errors.append({"feedback_id": key, "error": "Nichts zu ändern angegeben."})
                continue
            text = listed[key]["text"] if key in listed else ""
            planned_changes.append((key, body, text))
        planned_merges: list[tuple[str, list[str]]] = []
        for merge in merges or []:
            target = str(merge.target_id)
            ids = list(dict.fromkeys(str(each) for each in merge.ids))
            if target not in listed:
                problem = (
                    "Das Ziel ist selbst zusammengeführt."
                    if target in merged_ids
                    else "Diesen Eintrag hat das Projekt nicht."
                )
                errors.append({"target_id": target, "error": problem})
                continue
            if target in ids:
                errors.append(
                    {
                        "target_id": target,
                        "error": "Ein Eintrag lässt sich nicht in sich selbst zusammenführen.",
                    }
                )
                continue
            unknown = [each for each in ids if each not in listed and each not in merged_ids]
            if unknown:
                errors.append(
                    {
                        "target_id": target,
                        "error": f"Diese Einträge hat das Projekt nicht: {', '.join(unknown)}.",
                    }
                )
                continue
            planned_merges.append((target, ids))
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Einträge korrigieren.",
            }
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "changes": [
                    {"feedback_id": key, "text": text, **body}
                    for key, body, text in planned_changes
                ],
                "merges": [
                    {
                        "target_id": target,
                        "target": listed[target]["text"],
                        "merged": [
                            listed[each]["text"] if each in listed else each for each in ids
                        ],
                    }
                    for target, ids in planned_merges
                ],
                "note": "Nichts geschrieben. Zum Auswerten noch einmal mit dry_run=false aufrufen.",
            }
        changed = []
        failed = []
        for key, body, text in planned_changes:
            try:
                entry = await call(ctx, group, "PATCH", f"{BASE}/feedback/{key}", body=body)
            except ToolError as error:
                failed.append({"feedback_id": key, "error": str(reword(error))})
                continue
            changed.append({"feedback_id": key, "text": text, "status": entry["status"]})
        merged = []
        for target, ids in planned_merges:
            try:
                entry = await call(
                    ctx,
                    group,
                    "POST",
                    f"{BASE}/projects/{project_id}/feedback/merge",
                    body={"target_id": target, "ids": ids},
                )
            except ToolError as error:
                failed.append({"target_id": target, "error": str(reword(error))})
                continue
            merged.append({"target_id": target, "merged": len(entry["merged"])})
        return {
            "dry_run": False,
            "written": bool(changed or merged),
            "changes": changed,
            "merges": merged,
            "failed": failed,
        }

    @server.tool(annotations=WRITE)
    async def apply_feedback_to_template(
        ctx: Context,
        feedback_id: FeedbackIdArg,
        kind: Annotated[
            CHANGE_KINDS,
            Field(
                description="task (new task in the template), checklist_item (new item of a "
                "checklist) or reschedule (move a task of the template to other days)"
            ),
        ],
        group: GroupArg = None,
        template: Annotated[
            str | None,
            Field(
                description="Name or UUID of the template; leave out for the template the "
                "project was made from"
            ),
        ] = None,
        title: Annotated[
            str | None,
            Field(
                max_length=MAX_NAME, description="Title; leave out for the first line of the entry"
            ),
        ] = None,
        description: Annotated[
            str | None,
            Field(max_length=MAX_TEXT, description="New task: leave out for the whole entry"),
        ] = None,
        starts_offset: Annotated[
            Offset | None,
            Field(description="Task: first day in days from the event day, negative before it"),
        ] = None,
        due_offset: Annotated[
            Offset | None,
            Field(description="Task: due day in days from the event day, negative before it"),
        ] = None,
        role: Annotated[
            str | None,
            Field(max_length=MAX_NAME, description="Function responsible for the task or item"),
        ] = None,
        checklist_name: Annotated[
            str | None,
            Field(max_length=MAX_NAME, description="New item: name of a new checklist for it"),
        ] = None,
        at_time: Annotated[
            time | None, Field(description="New item: time of day, HH:MM on a quarter hour")
        ] = None,
        package: Annotated[
            str | None,
            Field(
                max_length=MAX_NAME,
                description="New task: name (or key such as p1) of an existing work package of "
                "the template; leave out for none",
            ),
        ] = None,
        checklist: Annotated[
            str | None,
            Field(
                max_length=MAX_NAME,
                description="New item: name (or key such as c1) of an existing checklist of the "
                "template; leave out and set checklist_name for a new one",
            ),
        ] = None,
        task: Annotated[
            str | None,
            Field(
                max_length=MAX_NAME,
                description="Reschedule: title (or key such as t1) of the task of the template",
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Carry an entry marked adopt (see evaluate_feedback) into a template, so next year's
        project has it: a new task with its days relative to the event day, a new checklist
        item, or a task of the template moved to other days. By default only a preview of what
        would change (template, title, days, checklist, origin) and nothing is written; needs
        organisation.feedback or the lead of the project. With dry_run=false the template is
        changed, the new entry names the project as its origin and the feedback turns done;
        that needs organisation.vorlagen as well. Package, checklist and task are given by name
        (or key); the tool reads the template and looks them up, which needs
        organisation.vorlagen as well; ambiguous or unknown names are reported with the
        existing ones. The API refuses entries not marked adopt,
        merged entries and changes that break a rule of templates (422 with the reason)."""
        body: dict[str, Any] = {
            "confirm": not dry_run,
            "kind": kind,
            "title": title,
            "description": description,
            "starts_offset": starts_offset,
            "due_offset": due_offset,
            "role": role,
            "checklist_name": checklist_name,
            "at_time": at_time.strftime("%H:%M") if at_time else None,
        }
        if not dry_run:
            await require(ctx, group, TEMPLATES_RIGHT)
        if template and template.strip():
            try:
                body["template_id"] = str(uuid.UUID(template.strip()))
            except ValueError:
                # A name needs the list of templates, which only organisation.vorlagen reads
                templates = await call(ctx, group, "GET", f"{BASE}/templates")
                body["template_id"] = find_template(templates, template)["id"]
        if package or checklist or task:
            try:
                if "template_id" not in body:
                    entry = await call(ctx, group, "GET", f"{BASE}/feedback/{feedback_id}")
                    project = await call(
                        ctx, group, "GET", f"{BASE}/projects/{entry['project_id']}"
                    )
                    if not project.get("origin_template_id"):
                        raise ToolError(
                            "Das Projekt stammt aus keiner Vorlage. Bitte template angeben."
                        )
                    body["template_id"] = project["origin_template_id"]
                document = (
                    await call(ctx, group, "GET", f"{BASE}/templates/{body['template_id']}")
                )["document"]
            except ToolError as error:
                raise reword(error, NOT_TEMPLATES) from error
            if package:
                body["package_id"] = pick_key(
                    document["packages"], package, "name", "Arbeitspakete"
                )
            if checklist:
                body["checklist_id"] = pick_key(
                    document["checklists"], checklist, "name", "Checklisten"
                )
            if task:
                body["task_id"] = pick_key(document["tasks"], task, "title", "Aufgaben")
        body = {key: value for key, value in body.items() if value is not None}
        try:
            answer = await call(
                ctx, group, "POST", f"{BASE}/feedback/{feedback_id}/apply-to-template", body=body
            )
        except ToolError as error:
            raise reword(error) from error
        return {
            "dry_run": dry_run,
            "written": bool(answer["applied"]),
            **answer,
            "note": (
                "Vorlage geändert, der Eintrag steht auf done."
                if answer["applied"]
                else "Nichts geschrieben. Zum Übernehmen noch einmal mit dry_run=false aufrufen."
            ),
        }
