# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for setlist templates and copies of setlists (#854).

A template keeps the pieces and headings of a setlist (kind ``event``) or of a repertoire folder
(kind ``repertoire``). The tools list, save, rename and delete templates and copy a setlist into a
new planned one, all through the API of the group (``call`` of ``tools.py``), so the rights of the
member apply: the templates and copying need ``noten.schreiben`` (403 otherwise).

The assistant speaks of ``setlist`` and ``folder``; the API calls them ``event`` and
``repertoire``. Tools that change data run as a dry run unless the assistant passes
``dry_run=false``. The dry run checks what the API would refuse (unknown setlist or template, name
taken) and reports it as the same error. Creating a setlist from a template is part of
``create_setlist`` (#851), not of this file.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import fold
from tutti.modules.noten.api import Location, TypeName

BASE = "/setlist-templates"
API_KIND = {"setlist": "event", "folder": "repertoire"}
TOOL_KIND = {value: key for key, value in API_KIND.items()}

SetlistArg = Annotated[
    str,
    Field(
        description="UUID of the setlist or folder, or its name as list_setlists shows it "
        "(ignoring case); an unknown or ambiguous one is an error"
    ),
]
TemplateArg = Annotated[
    str,
    Field(
        description="UUID of the template, or its name as list_setlist_templates shows it "
        "(ignoring case); give the id when a setlist and a folder template share a name"
    ),
]
NameArg = Annotated[str, Field(max_length=100, description="Name, at most 100 characters")]


def find_by_id_or_name(items: list[dict[str, Any]], wanted: str, what: str) -> dict[str, Any]:
    """Finds one entry of a list by id or by name.

    :param items: Entries with ``id`` and ``name``.
    :param wanted: UUID or name, as the assistant passes it.
    :param what: Word for the entries in the error text (e.g. "Die Vorlage").
    :return: The entry.
    :raises ToolError: 404 when none matches, 409 when the name matches several.
    """
    text = wanted.strip()
    for item in items:
        if item["id"] == text:
            return item
    matches = [item for item in items if fold(item["name"]) == fold(text)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ToolError(
            f"Tutti antwortet 409: {what} „{wanted}“ gibt es mehrfach, bitte die UUID nennen: "
            + ", ".join(f"{item['id']} ({item['name']})" for item in matches)
            + "."
        )
    raise ToolError(f"Tutti antwortet 404: {what} „{wanted}“ gibt es nicht.")


def refuse_name_taken(templates: list[dict[str, Any]], name: str, kind: str, own_id: str | None):
    """Refuses a name another template of the same kind has already, like the API does.

    :param templates: All templates of the group.
    :param name: The wanted name.
    :param kind: Kind of the template (``event`` or ``repertoire``).
    :param own_id: Id of the template being renamed, which may keep its name; ``None`` on save.
    :raises ToolError: With status 409 in the text when the name is taken (ignoring case).
    """
    for item in templates:
        if item["kind"] == kind and item["id"] != own_id and item["name"].lower() == name.lower():
            raise ToolError("Tutti antwortet 409: Es gibt schon eine Vorlage mit diesem Namen.")


def compact_template(item: dict[str, Any]) -> dict[str, Any]:
    """Shortens a template of the API.

    :param item: A template (``SetlistTemplateOut``).
    :return: Id, name, kind as ``setlist``/``folder`` and the entries.
    """
    return {
        "id": item["id"],
        "name": item["name"],
        "kind": TOOL_KIND.get(item["kind"], item["kind"]),
        "entries": item["entries"],
    }


def register_setlist_template_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of setlist templates and copies on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_setlist_templates(
        ctx: Context,
        group: GroupArg = None,
        kind: Annotated[
            Literal["setlist", "folder"] | None,
            Field(description="Only setlist templates or only folder templates; left out: both"),
        ] = None,
    ) -> dict[str, Any]:
        """List the templates of a group by name: saved pieces and headings to start a setlist
        or a repertoire folder from, each with its entries (needs noten.schreiben)."""
        query = {"kind": API_KIND[kind]} if kind else None
        found = await call(ctx, group, "GET", BASE, params=query)
        return {"count": len(found), "templates": [compact_template(item) for item in found]}

    @server.tool(annotations=WRITE)
    async def save_setlist_as_template(
        ctx: Context,
        setlist: SetlistArg,
        name: NameArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Save the pieces and headings of a setlist or folder, also a played one, as a template
        of the same kind (needs noten.schreiben). Type, date and place are not kept. Refused
        with 409 when a template of this kind has the name already."""
        found = await read_all(lambda page: call(ctx, group, "GET", "/setlists", page))
        current = find_by_id_or_name(found, setlist, "Die Setlist")
        wanted = name.strip()
        templates = await call(ctx, group, "GET", BASE)
        refuse_name_taken(templates, wanted, current["kind"], None)
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_create": {
                    "name": wanted,
                    "kind": TOOL_KIND.get(current["kind"], current["kind"]),
                    "from_setlist": current["name"],
                },
            }
        saved = await call(
            ctx, group, "POST", f"/setlists/{current['id']}/template", body={"name": name}
        )
        return {"dry_run": False, "written": True, "template": compact_template(saved)}

    @server.tool(annotations=WRITE)
    async def update_setlist_template(
        ctx: Context,
        template: TemplateArg,
        name: NameArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Rename a setlist or folder template (needs noten.schreiben). Refused with 409 when
        another template of this kind has the name."""
        templates = await call(ctx, group, "GET", BASE)
        current = find_by_id_or_name(templates, template, "Die Vorlage")
        wanted = name.strip()
        refuse_name_taken(templates, wanted, current["kind"], current["id"])
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "template": {"id": current["id"], "name": current["name"]},
                "would_change": {"name": wanted},
            }
        changed = await call(ctx, group, "PUT", f"{BASE}/{current['id']}", body={"name": name})
        return {"dry_run": False, "written": True, "template": compact_template(changed)}

    @server.tool(annotations=DELETE)
    async def delete_setlist_template(
        ctx: Context,
        template: TemplateArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a setlist or folder template (needs noten.schreiben). Setlists made from it
        stay as they are. A template is a setting of the group, like a setlist type."""
        templates = await call(ctx, group, "GET", BASE)
        current = find_by_id_or_name(templates, template, "Die Vorlage")
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_delete": {"id": current["id"], "name": current["name"]},
            }
        await call(ctx, group, "DELETE", f"{BASE}/{current['id']}")
        return {
            "dry_run": False,
            "written": True,
            "deleted": {"id": current["id"], "name": current["name"]},
        }

    @server.tool(annotations=WRITE)
    async def copy_setlist(
        ctx: Context,
        setlist: SetlistArg,
        group: GroupArg = None,
        name: Annotated[
            TypeName | None,
            Field(description="Name of the copy; left out gives 'Kopie von <name>'"),
        ] = None,
        event_date: Annotated[
            str | None, Field(description="Date of the copy (YYYY-MM-DD); not for a folder")
        ] = None,
        location: Annotated[
            Location | None, Field(description="Place of the copy; not for a folder")
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Copy a setlist or folder, also a played one, into a new planned one (needs
        noten.schreiben). The copy takes pieces, headings, type and sort order, but not the
        recordings, the share link, the played state, nor date and place of the original; a
        folder stays a folder and takes only the name."""
        found = await read_all(lambda page: call(ctx, group, "GET", "/setlists", page))
        current = find_by_id_or_name(found, setlist, "Die Setlist")
        # The default name depends on the language of the group, so a dry run only names the pattern
        wanted = (
            name.strip()
            if name and name.strip()
            else f"(default name: 'Kopie von {current['name']}', by the language of the group)"
        )
        if dry_run:
            folder = current["kind"] == "repertoire"
            return {
                "dry_run": True,
                "written": False,
                "would_copy": {
                    "from": current["name"],
                    "name": wanted,
                    "kind": TOOL_KIND.get(current["kind"], current["kind"]),
                    "event_date": None if folder else event_date,
                    "location": None if folder else location,
                    "status": "planned",
                },
            }
        body = {"name": name, "event_date": event_date, "location": location}
        copy = await call(ctx, group, "POST", f"/setlists/{current['id']}/copy", body=body)
        return {"dry_run": False, "written": True, "setlist": copy}
