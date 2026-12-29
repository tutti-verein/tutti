# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the shared instrument list and its synonyms (#920).

The list steers the recognition of parts and the lineup. A group reads it with the standard
synonyms and its own, adds synonyms of its own account and, while the installation has a single
account, adds, moves and sorts instruments into registers. Renaming and deleting instruments is the
business of the app admin, whose routes lie outside any group and stay closed for the assistant.

The tools go through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: whoever writes in the score archive (or runs the group while the archive is off, 403
otherwise). Tools that change data run as a dry run unless the assistant passes ``dry_run=false``.
The dry run checks what the API would refuse that it can see (the right, a list changed only by the
app admin, a name that exists) and reports it as the same error.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold

BASE = "/instruments"

SECTIONS = Literal["partitur", "holz", "blech", "schlagwerk", "sonstiges"]

InstrumentArg = Annotated[
    str,
    Field(
        description="UUID of the instrument, or its name as list_instruments shows it (ignoring "
        "case); an unknown one is an error that names a few instruments"
    ),
]


def find_instrument(items: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Finds an instrument by id or by name.

    :param items: The instruments of the list (``InstrumentOut`` of the API).
    :param wanted: UUID or name, as the assistant passes it.
    :return: The instrument.
    :raises ToolError: When none matches; the message names the first instruments.
    """
    text = wanted.strip()
    for item in items:
        if item["id"] == text:
            return item
    for item in items:
        if fold(item["name"]) == fold(text):
            return item
    names = ", ".join(item["name"] for item in items[:12])
    raise ToolError(
        f"Tutti antwortet 404: Das Instrument „{wanted}“ gibt es nicht. Zum Beispiel: {names}."
    )


def compact_instrument(item: dict[str, Any]) -> dict[str, Any]:
    """Shortens an instrument of the API.

    :param item: An instrument (``InstrumentOut``).
    :return: Id, name, register and the synonyms with their scope.
    """
    return {
        "id": item["id"],
        "name": item["name"],
        "section": item["section"],
        "synonyms": [{"synonym": s["synonym"], "scope": s["scope"]} for s in item["synonyms"]],
    }


def refuse_shared_list(listing: dict[str, Any]) -> None:
    """Refuses a change of the list itself like the API does with several accounts.

    :param listing: The list answer (``InstrumentListOut``).
    :raises ToolError: With status 403 in the text when only the app admin may change the list.
    """
    if not listing["can_add"]:
        raise ToolError("Tutti antwortet 403: Die Instrumentenliste pflegt der App-Admin.")


def refuse_spelling_taken(items: list[dict[str, Any]], text: str) -> None:
    """Refuses a spelling an instrument or a visible synonym has already, like the API does.

    The API checks synonyms of other accounts as well, which a group cannot see; this check only
    catches what is visible, the real run decides.

    :param items: The instruments of the list.
    :param text: The wanted name or synonym.
    :raises ToolError: With status 409 in the text when the spelling exists (ignoring case).
    """
    wanted = fold(text.strip())
    for item in items:
        spellings = [item["name"], *(s["synonym"] for s in item["synonyms"])]
        if any(fold(spelling) == wanted for spelling in spellings):
            raise ToolError(
                f"Tutti antwortet 409: „{text.strip()}“ gibt es schon ({item['name']})."
            )


def register_instrument_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the instrument list on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_instruments(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the shared instrument list in score order, each with its register (partitur,
        holz, blech, schlagwerk, sonstiges) and the synonyms that count for the group: the
        standard ones and those of its account. can_add tells whether the group may change the
        list itself (false with several accounts: then only the app admin does). Needs the right
        to write in the score archive (noten.schreiben) or, to choose the instrument of an item,
        in the inventory (inventar.schreiben)."""
        listing = await call(ctx, group, "GET", BASE)
        return {
            "count": len(listing["instruments"]),
            "can_add": listing["can_add"],
            "instruments": [compact_instrument(item) for item in listing["instruments"]],
        }

    @server.tool(annotations=WRITE)
    async def add_instrument(
        ctx: Context,
        name: Annotated[
            str, Field(max_length=200, description="Name without tuning (no 'Klarinette in B')")
        ],
        group: GroupArg = None,
        section: Annotated[SECTIONS, Field(description="Register")] = "sonstiges",
        after: Annotated[
            str | None,
            Field(
                description="Name or UUID of the instrument it follows, or 'start' for the top; "
                "left out it goes behind the last instrument of the register"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add an instrument to the shared list (needs noten.schreiben). Refused with 403 when
        the installation has several accounts (only the app admin changes the list then), with
        409 when the name exists, 422 when it carries a tuning."""
        listing = await call(ctx, group, "GET", BASE)
        refuse_shared_list(listing)
        refuse_spelling_taken(listing["instruments"], name)
        place = ""
        if after is not None:
            place = (
                "start"
                if fold(after) == "start"
                else find_instrument(listing["instruments"], after)["id"]
            )
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_create": {"name": name.strip(), "section": section, "after": after},
            }
        created = await call(
            ctx, group, "POST", BASE, body={"name": name, "section": section, "after": place}
        )
        return {"dry_run": False, "written": True, "instrument": compact_instrument(created)}

    @server.tool(annotations=WRITE)
    async def update_instrument(
        ctx: Context,
        instrument: InstrumentArg,
        section: Annotated[SECTIONS, Field(description="New register")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the register of an instrument of the shared list (needs noten.schreiben;
        403 with several accounts). Renaming and deleting an instrument is for the app admin in
        Tutti."""
        listing = await call(ctx, group, "GET", BASE)
        refuse_shared_list(listing)
        current = find_instrument(listing["instruments"], instrument)
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "instrument": compact_instrument(current),
                "would_set_section": section,
            }
        changed = await call(
            ctx, group, "PATCH", f"{BASE}/{current['id']}", body={"section": section}
        )
        return {"dry_run": False, "written": True, "instrument": compact_instrument(changed)}

    @server.tool(annotations=WRITE)
    async def move_instrument(
        ctx: Context,
        instrument: InstrumentArg,
        direction: Annotated[Literal["up", "down"], Field(description="One place up or down")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Move an instrument one place up or down in the shared list (needs noten.schreiben;
        403 with several accounts). The first and the last stay where they are."""
        listing = await call(ctx, group, "GET", BASE)
        refuse_shared_list(listing)
        current = find_instrument(listing["instruments"], instrument)
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "instrument": compact_instrument(current),
                "would_move": direction,
            }
        moved = await call(
            ctx, group, "POST", f"{BASE}/{current['id']}/move", body={"direction": direction}
        )
        return {
            "dry_run": False,
            "written": True,
            "order": [item["name"] for item in moved["instruments"]],
        }

    @server.tool(annotations=WRITE)
    async def order_instruments(
        ctx: Context,
        instruments: Annotated[
            list[str],
            Field(
                max_length=500,
                description="Names or UUIDs first to last; instruments left out follow behind in "
                "their order",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the order of the shared instrument list (needs noten.schreiben; 403 with several
        accounts). It decides the lineup, the part list and the downloads."""
        listing = await call(ctx, group, "GET", BASE)
        refuse_shared_list(listing)
        ids = [find_instrument(listing["instruments"], item)["id"] for item in instruments]
        if len(set(ids)) != len(ids):
            raise ToolError("Tutti antwortet 422: Ein Instrument steht mehrfach in der Liste.")
        if dry_run:
            return {"dry_run": True, "written": False, "would_put_first": len(ids)}
        ordered = await call(ctx, group, "PUT", f"{BASE}/order", body={"ids": ids})
        return {
            "dry_run": False,
            "written": True,
            "order": [item["name"] for item in ordered["instruments"]],
        }

    @server.tool(annotations=WRITE)
    async def add_instrument_synonym(
        ctx: Context,
        instrument: InstrumentArg,
        synonym: Annotated[
            str, Field(max_length=200, description="Spelling the import assistant should know")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a spelling to an instrument that counts in the account of the group (needs
        noten.schreiben). Refused with 409 when an instrument or a synonym that counts there has
        the spelling already."""
        listing = await call(ctx, group, "GET", BASE)
        current = find_instrument(listing["instruments"], instrument)
        refuse_spelling_taken(listing["instruments"], synonym)
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "instrument": current["name"],
                "would_add": synonym.strip(),
            }
        changed = await call(
            ctx, group, "POST", f"{BASE}/{current['id']}/synonyms", body={"synonym": synonym}
        )
        return {"dry_run": False, "written": True, "instrument": compact_instrument(changed)}

    @server.tool(annotations=DELETE)
    async def delete_instrument_synonym(
        ctx: Context,
        instrument: InstrumentArg,
        synonym: Annotated[str, Field(description="The spelling to remove, ignoring case")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove a spelling of the own account from an instrument (needs noten.schreiben). The
        standard synonyms stay, they belong to the app admin: 404 for those."""
        listing = await call(ctx, group, "GET", BASE)
        current = find_instrument(listing["instruments"], instrument)
        own = [
            item
            for item in current["synonyms"]
            if item["scope"] == "own" and fold(item["synonym"]) == fold(synonym)
        ]
        if not own:
            raise ToolError(
                f"Tutti antwortet 404: Das Synonym „{synonym}“ von {current['name']} gibt es in "
                "diesem Konto nicht."
            )
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "instrument": current["name"],
                "would_delete": own[0]["synonym"],
            }
        await call(ctx, group, "DELETE", f"{BASE}/{current['id']}/synonyms/{own[0]['id']}")
        return {
            "dry_run": False,
            "written": True,
            "instrument": current["name"],
            "deleted": own[0]["synonym"],
        }
