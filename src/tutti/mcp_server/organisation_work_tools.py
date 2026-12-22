# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for tasks, checklists and feedback entries of a project (#863).

``organisation_tools.py`` creates and changes tasks and checklist items in bulk and reads the whole
plan. Here are the routes for one record: reading a task, deleting a task, a checklist or an item
or a feedback entry, changing and resetting a checklist, and the page "Meine Aufgaben" of the
member (``…/organisation/mine``) with the three things a member may do there on their own tasks:
set the status, add a note, tick a checklist item.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. A dry run
reads the record it names and shows what would change or go. The rights are those of the API: a
tool never checks them itself, a missing right is the 403 of the route, a foreign or unknown
record a 404. Ticking a task off is ``update_task`` with ``status=done``, which uses the route
``POST …/tasks/{task_id}/done``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, dump
from tutti.mcp_server.organisation_record_tools import (
    WRITE_RIGHT,
    find_row,
    named,
    planned,
    refuse_emptied,
)
from tutti.mcp_server.organisation_tools import (
    BASE,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
)
from tutti.mcp_server.shift_tools import Require
from tutti.modules.organisation.checklist_api import ChecklistPatch
from tutti.modules.organisation.service import MAX_NOTE

OWN_RIGHT = "organisation.eigene"
NOT_LISTED = (
    "Nicht in Meine Aufgaben aufgeführt, die API entscheidet beim echten Aufruf "
    "(sie kennt auch ältere und entfallene Aufgaben)."
)

TaskIdArg = Annotated[uuid.UUID, Field(description="UUID of the task (see get_project)")]
ChecklistIdArg = Annotated[uuid.UUID, Field(description="UUID of the checklist (see get_project)")]
ItemIdArg = Annotated[uuid.UUID, Field(description="UUID of the checklist item")]
FeedbackIdArg = Annotated[uuid.UUID, Field(description="UUID of the feedback entry")]
TASK_KEYS = ("title", "status", "due_on", "assignee_name")


def register_organisation_work_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools of tasks, checklists, own tasks and feedback on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the real run.
    """

    async def listed_own(
        ctx: Context, group: str | None, wanted: uuid.UUID, lists: tuple[str, ...]
    ) -> dict[str, Any] | None:
        """Looks a record up on the page "Meine Aufgaben" for the name in a dry run.

        The page lists only open tasks and those finished in the last 14 days, while the routes
        accept every task assigned to the member, so a miss is no refusal.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param wanted: Id of the task or item.
        :param lists: Names of the lists of the page to search.
        :return: The record as the page lists it, or ``None``.
        """
        mine = await call(ctx, group, "GET", f"{BASE}/mine")
        rows = [row for name in lists for row in mine[name]]
        return next((row for row in rows if row.get("id") == str(wanted)), None)

    # --- Tasks -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_task(ctx: Context, task_id: TaskIdArg, group: GroupArg = None) -> Any:
        """Get one task of a project with all its fields, what it waits for and its notes, the
        newest first."""
        return await call(ctx, group, "GET", f"{BASE}/tasks/{task_id}")

    @server.tool(annotations=DELETE)
    async def delete_task(
        ctx: Context,
        task_id: TaskIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a task entered by mistake with its notes and dependencies (needs
        organisation.schreiben); set status dropped with update_task for one that no longer
        applies. With dry_run=true (default) it only names the task."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/tasks/{task_id}")
        if dry_run:
            return planned(
                would_delete=named(current, *TASK_KEYS),
                hint="Notizen und Abhängigkeiten der Aufgabe gehen mit.",
            )
        await call(ctx, group, "DELETE", f"{BASE}/tasks/{task_id}")
        return done(deleted=named(current, *TASK_KEYS))

    # --- Own tasks -------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_my_organisation_tasks(ctx: Context, group: GroupArg = None) -> Any:
        """Get the page "Meine Aufgaben" of the signed-in member in the organisation module:
        open tasks (next due first), tasks finished in the last 14 days, checklist items
        assigned to them and their shifts and duties. Unlike list_my_tasks it has the notes and
        the ids the three tools set_my_task_status, add_my_task_note and
        check_my_checklist_item need."""
        return await call(ctx, group, "GET", f"{BASE}/mine")

    @server.tool(annotations=WRITE)
    async def set_my_task_status(
        ctx: Context,
        task_id: TaskIdArg,
        status: Annotated[
            Literal["open", "in_progress", "done"],
            Field(description="dropped stays with the organisers"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the status of a task assigned to the signed-in member (needs organisation.eigene
        only, not organisation.schreiben). Works for every task assigned to the member, also
        an old finished one; refused with 422 for a task the organisers dropped or one of a
        finished project, which a dry run does not check."""
        await require(ctx, group, OWN_RIGHT)
        if dry_run:
            current = await listed_own(ctx, group, task_id, ("open", "recently_done"))
            return planned(
                task=named(current, *TASK_KEYS) if current else {"id": str(task_id)},
                would_set={"status": status},
                **({} if current else {"hint": NOT_LISTED}),
            )
        task = await call(
            ctx, group, "POST", f"{BASE}/mine/{task_id}/status", body={"status": status}
        )
        return done(task=task)

    @server.tool(annotations=WRITE)
    async def add_my_task_note(
        ctx: Context,
        task_id: TaskIdArg,
        note: Annotated[str, Field(min_length=1, max_length=MAX_NOTE)],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a note to a task assigned to the signed-in member (needs organisation.eigene
        only). Works for every task assigned to the member; refused with 422 for a task the
        organisers dropped or one of a finished project, which a dry run does not check."""
        await require(ctx, group, OWN_RIGHT)
        if dry_run:
            current = await listed_own(ctx, group, task_id, ("open", "recently_done"))
            return planned(
                task=named(current, *TASK_KEYS) if current else {"id": str(task_id)},
                would_add_note=note,
                **({} if current else {"hint": NOT_LISTED}),
            )
        task = await call(ctx, group, "POST", f"{BASE}/mine/{task_id}/notes", body={"note": note})
        return done(task=task)

    @server.tool(annotations=WRITE)
    async def check_my_checklist_item(
        ctx: Context,
        item_id: ItemIdArg,
        group: GroupArg = None,
        checked: Annotated[
            bool, Field(description="true ticks the item off, false clears the tick")
        ] = True,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Tick off a checklist item assigned to the signed-in member, or clear the tick (needs
        organisation.eigene only). Refused with 422 for an item of a finished or cancelled
        project, which a dry run does not check."""
        await require(ctx, group, OWN_RIGHT)
        keys = ("title", "checklist_name", "project_name", "checked")
        if dry_run:
            current = await listed_own(ctx, group, item_id, ("checklist_items",))
            return planned(
                item=named(current, *keys) if current else {"id": str(item_id)},
                would_set={"checked": checked},
                **({} if current else {"hint": NOT_LISTED}),
            )
        item = await call(
            ctx,
            group,
            "POST",
            f"{BASE}/mine/checklist-items/{item_id}/check",
            body={"checked": checked},
        )
        return done(item=item)

    # --- Checklists ------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_checklist(
        ctx: Context, checklist_id: ChecklistIdArg, group: GroupArg = None
    ) -> Any:
        """Get one checklist of a project with all its items in their order, each with time,
        responsible person and tick, and how many are ticked off."""
        return await call(ctx, group, "GET", f"{BASE}/checklists/{checklist_id}")

    @server.tool(annotations=WRITE)
    async def update_checklist(
        ctx: Context,
        checklist_id: ChecklistIdArg,
        data: ChecklistPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a checklist (needs organisation.schreiben): name, work package or its place
        among the lists of the project. Only the fields sent change. The items change with
        update_checklist_item."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/checklists/{checklist_id}")
        body = dump(data, only_set=True)
        refuse_emptied(body, "name", "position")
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        if dry_run:
            return planned(checklist=named(current, "name", "position"), would_change=body)
        changed = await call(ctx, group, "PATCH", f"{BASE}/checklists/{checklist_id}", body=body)
        return done(checklist=changed)

    @server.tool(annotations=WRITE)
    async def reset_checklist(
        ctx: Context,
        checklist_id: ChecklistIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Clear every tick of a checklist, e.g. for the second day of a festival (needs
        organisation.schreiben). With dry_run=true (default) it counts the ticks that would go."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/checklists/{checklist_id}")
        if dry_run:
            return planned(
                checklist=named(current, "name"),
                would_clear=current["checked"],
                of=current["total"],
            )
        reset = await call(ctx, group, "POST", f"{BASE}/checklists/{checklist_id}/reset")
        return done(checklist=reset)

    @server.tool(annotations=DELETE)
    async def delete_checklist(
        ctx: Context,
        checklist_id: ChecklistIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a checklist with all its items (needs organisation.schreiben). With
        dry_run=true (default) it only names the list and counts its items."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/checklists/{checklist_id}")
        keys = ("name", "total", "checked")
        if dry_run:
            return planned(
                would_delete=named(current, *keys), hint="Alle Punkte der Liste gehen mit."
            )
        await call(ctx, group, "DELETE", f"{BASE}/checklists/{checklist_id}")
        return done(deleted=named(current, *keys))

    @server.tool(annotations=DELETE)
    async def delete_checklist_item(
        ctx: Context,
        checklist_id: ChecklistIdArg,
        item_id: ItemIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete one item of a checklist (needs organisation.schreiben). checklist_id is the
        list the item belongs to. With dry_run=true (default) it only names the item."""
        await require(ctx, group, WRITE_RIGHT)
        items = await call(ctx, group, "GET", f"{BASE}/checklists/{checklist_id}/items")
        current = find_row(items, item_id, "Den Punkt")
        keys = ("title", "at_time", "checked")
        if dry_run:
            return planned(would_delete=named(current, *keys))
        await call(ctx, group, "DELETE", f"{BASE}/checklist-items/{item_id}")
        return done(deleted=named(current, *keys))

    # --- Feedback --------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def unmerge_feedback(
        ctx: Context,
        feedback_id: FeedbackIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take a feedback entry out of the entry it was merged into, so it is listed on its own
        again (needs organisation.feedback or the project lead). An entry that is not merged
        stays as it is. With dry_run=true (default) it only names the entry and its target."""
        current = await call(ctx, group, "GET", f"{BASE}/feedback/{feedback_id}")
        keys = ("text", "status", "author_name")
        if dry_run:
            return planned(
                would_unmerge=named(current, *keys),
                merged_into=current.get("merged_into_id"),
                hint="Der Eintrag erscheint wieder einzeln in der Liste.",
            )
        entry = await call(ctx, group, "POST", f"{BASE}/feedback/{feedback_id}/unmerge")
        return done(feedback=named(entry, *keys))

    @server.tool(annotations=DELETE)
    async def delete_feedback(
        ctx: Context,
        feedback_id: FeedbackIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a feedback entry of a project with its photos (needs organisation.feedback or
        the project lead; the author may delete their own entries). Entries merged into it are
        listed again. With dry_run=true (default) it only names the entry."""
        current = await call(ctx, group, "GET", f"{BASE}/feedback/{feedback_id}")
        keys = ("text", "status", "author_name")
        if dry_run:
            return planned(
                would_delete=named(current, *keys),
                photos=len(current.get("photos") or []),
                merged=len(current.get("merged") or []),
                hint="Die Fotos werden gelöscht, zusammengeführte Einträge erscheinen wieder.",
            )
        await call(ctx, group, "DELETE", f"{BASE}/feedback/{feedback_id}")
        return done(deleted=named(current, *keys))
