# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the history of setlists, projects, tasks, committee and books (#923).

Two tools serve all of these objects: one reads the history, one adds a correction. The kind of
object is an argument, so the list of tools stays short; the history of score sets, inventory
items and requests of helpers has its own tools (``list_score_events`` and the like). The tools go
through the API of the group, so the rights of the member apply (the history of an object needs the
right of the module) and the correction names the member.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. As in
``tools.py`` the docstring of each tool is its description for the assistant and has no ``:param``
lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import done, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

# Path of each kind of object below the group; the id is appended or stands for ``{id}``
PATHS = {
    "setlist": "/setlists",
    "project": "/organisation/projects",
    "task": "/organisation/tasks",
    "cash_register": "/organisation/cash-registers",
    "drinks": "/organisation/projects/{id}/drinks",
    "meeting": "/committee/meetings",
    "rubric": "/committee/rubrics",
    "committee_template": "/committee/templates",
    "seat": "/committee/seats",
    "office": "/committee/offices",
    "accounting_entry": "/accounting/entries",
    "accounting_document": "/accounting/documents",
}
ObjectTypeArg = Annotated[
    Literal[
        "setlist",
        "project",
        "task",
        "cash_register",
        "drinks",
        "meeting",
        "rubric",
        "committee_template",
        "seat",
        "office",
        "accounting_entry",
        "accounting_document",
    ],
    Field(
        description="Kind of object: setlist, project, task, cash_register and drinks (of the "
        "organisation; drinks with the UUID of their project), meeting, rubric, "
        "committee_template, seat and office (of the committee), "
        "accounting_entry and accounting_document (entry and receipt of the bookkeeping)"
    ),
]
ObjectIdArg = Annotated[uuid.UUID, Field(description="UUID of the object")]


def events_path(object_type: str, object_id: uuid.UUID) -> str:
    """Builds the path of the history of an object.

    :param object_type: Key of ``PATHS``.
    :param object_id: Id of the object.
    :return: Path below the group.
    :raises ToolError: For an unknown kind of object.
    """
    base = PATHS.get(object_type)
    if base is None:
        raise ToolError(f"Unbekannte Objektart {object_type!r}.")
    path = base.format(id=object_id) if "{id}" in base else f"{base}/{object_id}"
    return f"{path}/events"


def register_history_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the history on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_history_events(
        ctx: Context,
        object_type: ObjectTypeArg,
        object_id: ObjectIdArg,
        group: GroupArg = None,
        event: Annotated[str | None, Field(description="Only this event, e.g. correction")] = None,
        page: Annotated[int, Field(ge=1, description="Page from 1, 50 events each")] = 1,
    ) -> dict[str, Any]:
        """Read the history of a setlist, project, task or an object of the committee (meeting,
        rubric, committee_template, seat, office), newest first, 50 events per page, each with
        what happened, who did it and when. Needs the right to read the history of that object;
        the history of score sets, items and requests has its own tools."""
        params: dict[str, Any] = {"page": page}
        if event:
            params["event"] = event
        return await call(ctx, group, "GET", events_path(object_type, object_id), params)

    @server.tool(annotations=WRITE)
    async def add_history_correction(
        ctx: Context,
        object_type: ObjectTypeArg,
        object_id: ObjectIdArg,
        note: Annotated[
            str, Field(max_length=2000, description="Text of the correction, not empty")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a correction to the history of a setlist, project, task or an object of the
        committee. Earlier events stay as they are; the correction names the member. Needs the
        right to write in that object. Refused with 422 for a blank note."""
        path = events_path(object_type, object_id)
        if not note.strip():
            raise ToolError("Tutti antwortet 422: Bitte eine Notiz angeben.")
        if dry_run:
            await call(ctx, group, "GET", path, {"page": 1})  # 404 for an unknown object
            return plan(would_add={"note": note.strip()})
        event = await call(ctx, group, "POST", path, body={"note": note})
        return done(event=event)
