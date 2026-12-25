# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the setlist types of a group (#853): Konzert, Probe, Umzug, ...

Every event setlist has one type its group defines. The tools list the types with the number of
setlists that use them and create, rename, move and delete them, all through the API of the group
(``call`` of ``tools.py``), so the rights of the member apply: reading is open to every member, the
writing tools need ``noten.schreiben`` (403 otherwise).

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. The dry run
checks what the API would refuse (name taken, type in use, last type) and reports it as the same
error, so the answer to a plan and to the real write agree. Deleting is a tool here, unlike for
most data, because a type is a setting of the group and only an unused type can go.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.api.models import ListPlace
from tutti.mcp_server.inventory_common import DELETE
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold

BASE = "/setlist-types"

TypeArg = Annotated[
    str,
    Field(
        description="UUID of the type, or its name as list_setlist_types shows it (ignoring "
        "case); an unknown one is an error that names the existing types"
    ),
]


def find_type(types: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Finds a type by id or by name.

    :param types: The types of the group (``SetlistTypeOut`` of the API).
    :param wanted: UUID or name, as the assistant passes it.
    :return: The type.
    :raises ToolError: When none matches; the message names the types there are.
    """
    text = wanted.strip()
    for item in types:
        if item["id"] == text:
            return item
    for item in types:
        if fold(item["name"]) == fold(text):
            return item
    names = ", ".join(item["name"] for item in types)
    raise ToolError(f"Tutti antwortet 404: Den Typ „{wanted}“ gibt es nicht. Vorhanden: {names}.")


def refuse_name_taken(types: list[dict[str, Any]], name: str, own_id: str | None) -> None:
    """Refuses a name another type of the group has already, like the API does.

    :param types: The types of the group.
    :param name: The wanted name.
    :param own_id: Id of the type being renamed, which may keep its own name; ``None`` on create.
    :raises ToolError: With status 409 in the text when the name is taken (ignoring case).
    """
    for item in types:
        if item["id"] != own_id and fold(item["name"]) == fold(name):
            raise ToolError(
                f"Tutti antwortet 409: Es gibt schon einen Typ „{item['name']}“ in dieser Gruppe."
            )


def compact_type(item: dict[str, Any]) -> dict[str, Any]:
    """Shortens a type of the API.

    :param item: A type (``SetlistTypeOut``).
    :return: Id, name, position and the number of setlists with it.
    """
    return {key: item[key] for key in ("id", "name", "position", "setlist_count")}


def register_setlist_type_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the setlist types on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_setlist_types(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the setlist types of a group (e.g. Konzert, Probe, Umzug) in their order, each
        with the number of setlists that use it. A group without types gets the defaults on
        first use. Setlists show their type as type_name; list_setlists can filter by it."""
        types = await call(ctx, group, "GET", BASE)
        return {"count": len(types), "types": [compact_type(item) for item in types]}

    @server.tool(annotations=WRITE)
    async def create_setlist_type(
        ctx: Context,
        name: Annotated[
            str,
            Field(
                max_length=100,
                description="Name, at most 100 characters, unique in the group ignoring case",
            ),
        ],
        group: GroupArg = None,
        position: Annotated[
            ListPlace | None,
            Field(ge=0, description="Place in the list counted from 0; left out means last"),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a setlist type to a group (needs noten.schreiben). Refused with 409 when the
        group has a type with this name already."""
        types = await call(ctx, group, "GET", BASE)
        refuse_name_taken(types, name.strip(), None)
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_create": {"name": name.strip(), "position": position},
                "existing": [item["name"] for item in types],
            }
        created = await call(ctx, group, "POST", BASE, body={"name": name, "position": position})
        return {"dry_run": False, "written": True, "type": compact_type(created)}

    @server.tool(annotations=WRITE)
    async def update_setlist_type(
        ctx: Context,
        setlist_type: TypeArg,
        group: GroupArg = None,
        name: Annotated[
            str | None, Field(max_length=100, description="New name; left out keeps it")
        ] = None,
        position: Annotated[
            ListPlace | None,
            Field(ge=0, description="New place in the list counted from 0; left out keeps it"),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Rename a setlist type and/or move it in the list (needs noten.schreiben). Setlists
        keep the type, they show the new name. Refused with 409 when another type has the name."""
        if name is None and position is None:
            raise ToolError("Keine Änderung angegeben: name oder position nötig.")
        types = await call(ctx, group, "GET", BASE)
        current = find_type(types, setlist_type)
        if name is not None:
            refuse_name_taken(types, name.strip(), current["id"])
        if dry_run:
            would = {"name": name.strip() if name is not None else None, "position": position}
            return {
                "dry_run": True,
                "written": False,
                "type": compact_type(current),
                "would_change": {key: value for key, value in would.items() if value is not None},
            }
        body = {"name": name, "position": position}
        changed = await call(ctx, group, "PUT", f"{BASE}/{current['id']}", body=body)
        return {"dry_run": False, "written": True, "type": compact_type(changed)}

    @server.tool(annotations=DELETE)
    async def delete_setlist_type(
        ctx: Context,
        setlist_type: TypeArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a setlist type that no setlist uses (needs noten.schreiben). Refused with 409
        while setlists still have the type (change their type first) and for the last type of
        the group."""
        types = await call(ctx, group, "GET", BASE)
        current = find_type(types, setlist_type)
        if current["setlist_count"]:
            raise ToolError(
                f"Tutti antwortet 409: Der Typ „{current['name']}“ wird noch von "
                f"{current['setlist_count']} Setlist(s) verwendet. Zuerst deren Typ ändern."
            )
        if len(types) == 1:
            raise ToolError(
                f"Tutti antwortet 409: „{current['name']}“ ist der letzte Typ der Gruppe."
            )
        if dry_run:
            return {"dry_run": True, "written": False, "would_delete": compact_type(current)}
        await call(ctx, group, "DELETE", f"{BASE}/{current['id']}")
        return {"dry_run": False, "written": True, "deleted": compact_type(current)}
