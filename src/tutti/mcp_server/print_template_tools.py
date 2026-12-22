# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the default texts of the printed sheets of the organisation (#926).

A group keeps one set of default texts per kind of printed sheet (today the info sheet for the
helpers); every new project starts with them. The tools read the texts of all kinds, save the
texts of one kind and bring the built-in texts back. The info sheet of a single project is in
``project_tools.py``.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``; a dry run
shows the texts in force next to the ones that would be saved. The rights are those of the API
(``organisation.schichten``): a tool never checks them itself, a missing right is the 403 of the
route, an unknown kind a 404.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, listed, plan, refuse
from tutti.mcp_server.organisation_tools import BASE, READ, WRITE, CallApi, DryRunArg, GroupArg

PrintKindArg = Annotated[
    str, Field(description="Key of the kind of sheet (see list_print_templates), e.g. info_sheet")
]
DRY_RUN_NOTE = "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen."


def register_print_template_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools for the default texts of printed sheets.

    :param server: The MCP server.
    :param call: Function that calls the API as the signed-in member.
    """

    @server.tool(annotations=READ)
    async def list_print_templates(ctx: Context, group: str | None = None) -> dict[str, Any]:
        """List the default texts of the group for every kind of printed sheet (needs
        organisation.schichten): per text its label, the built-in text and the text in force.
        own is false while the built-in texts apply. Texts may hold placeholders such as
        {vorname}, {fest}, {verein}."""
        return listed("print_templates", await call(ctx, group, "GET", f"{BASE}/print-templates"))

    @server.tool(annotations=WRITE)
    async def set_print_template(
        ctx: Context,
        print_kind: PrintKindArg,
        texts: Annotated[
            dict[str, str | None],
            Field(
                description="Text by key (see list_print_templates); a key left out is saved empty"
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Save the default texts of one kind of printed sheet (needs organisation.schichten).
        It replaces all texts of the kind: a text left out is saved empty and then left out of
        the sheet, so read list_print_templates first and send everything that should stay.
        New projects start with these texts; existing projects keep their own."""
        if dry_run:
            kinds = await call(ctx, group, "GET", f"{BASE}/print-templates")
            current = next((kind for kind in kinds if kind["key"] == print_kind), None)
            if current is None:
                raise refuse(404, "Diese Art von Zettel gibt es nicht.")
            return plan(note=DRY_RUN_NOTE, kind=print_kind, current=current, would_store=texts)
        saved = await call(
            ctx, group, "PUT", f"{BASE}/print-templates/{print_kind}", body={"texts": texts}
        )
        return done(print_template=saved)

    @server.tool(annotations=DELETE)
    async def reset_print_template(
        ctx: Context,
        print_kind: PrintKindArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Bring back the built-in texts of one kind of printed sheet (needs
        organisation.schichten). The saved default texts of the group are lost; projects keep
        their own texts. With dry_run=true (default) it shows the texts that would be dropped."""
        if dry_run:
            kinds = await call(ctx, group, "GET", f"{BASE}/print-templates")
            current = next((kind for kind in kinds if kind["key"] == print_kind), None)
            if current is None:
                raise refuse(404, "Diese Art von Zettel gibt es nicht.")
            return plan(note=DRY_RUN_NOTE, kind=print_kind, would_drop=current)
        reset = await call(ctx, group, "DELETE", f"{BASE}/print-templates/{print_kind}")
        return done(print_template=reset)
