# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the personal settings of the member (#922).

Accent, color mode and language belong to the member and sit outside any group (``PATCH /me``,
``call_user``); the start group, the own instruments, the columns of the score list and the
recording links of "Meine Mappe" are set through the routes of a group the member belongs to. The
settings of a member are never those of another, so the rights are those of a member.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. As in
``tools.py`` the docstring of each tool is its description for the assistant and has no ``:param``
lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.api.schemas import AccentKey
from tutti.mcp_server.core_tools import CallUser
from tutti.mcp_server.instrument_tools import find_instrument
from tutti.mcp_server.inventory_common import DELETE
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.modules.noten.api import ScoreColumns

PROFILE = "/profile"
SETTING_FIELDS = (
    "accent",
    "color_mode",
    "language",
    "start_group",
    "score_columns",
    "show_recordings",
)


def register_profile_tools(server: MCPServer, call: CallApi, call_user: CallUser) -> None:
    """Registers the tools of the personal settings on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param call_user: Sends one request to a route of the member outside any group.
    """

    async def current(ctx: Context) -> dict[str, Any]:
        """Reads the settings of the member.

        :param ctx: Context of the tool call.
        :return: The fields of ``SETTING_FIELDS`` of ``GET /me``.
        """
        me = await call_user(ctx, "GET", "/me")
        return {key: me[key] for key in SETTING_FIELDS}

    @server.tool(annotations=READ)
    async def get_my_settings(ctx: Context) -> dict[str, Any]:
        """Get the personal settings of the member: accent color, color mode (light, dark,
        system or null while the device decides), language of the web pages (de, en or null while
        the browser decides), the slug of the start group, the columns of the score list (null
        for the default) and whether Meine Mappe shows the recording links."""
        return await current(ctx)

    @server.tool(annotations=WRITE)
    async def update_my_settings(
        ctx: Context,
        accent: Annotated[
            AccentKey | None, Field(description="Key of an accent color, left out: unchanged")
        ] = None,
        color_mode: Annotated[
            Literal["light", "dark", "system"] | None,
            Field(description="Color mode of the interface, left out: unchanged"),
        ] = None,
        language: Annotated[
            Literal["de", "en", "auto"] | None,
            Field(
                description="Language of the web pages; auto lets the browser decide again, "
                "left out: unchanged"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the accent color, color mode and language of the member. They hold on every
        device and in the web pages. Fields left out stay as they are. Refused with 422 for an
        accent that is not in the palette. The API itself keeps answering in the language of
        the request."""
        body: dict[str, Any] = {}
        if accent is not None:
            body["accent"] = accent
        if color_mode is not None:
            body["color_mode"] = color_mode
        if language is not None:
            body["language"] = None if language == "auto" else language
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_set": body,
                "now": await current(ctx),
            }
        if not body:
            return {"dry_run": False, "written": False, "now": await current(ctx)}
        await call_user(ctx, "PATCH", "/me", body)
        return {"dry_run": False, "written": True, "now": await current(ctx)}

    @server.tool(annotations=WRITE)
    async def set_my_start_group(
        ctx: Context,
        start: Annotated[
            bool,
            Field(description="True opens this group right after the login, false takes it back"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Make a group the start group of the member (the start page opens it at once), or
        take that back. Taking back only counts while this group is the start group."""
        if dry_run:
            await call(ctx, group, "GET", f"{PROFILE}/instruments")  # 404 without a membership
            return {"dry_run": True, "written": False, "would_set_start": start}
        answer = await call(ctx, group, "PUT", f"{PROFILE}/start-group", body={"start": start})
        return {"dry_run": False, "written": True, "start": answer["start"]}

    @server.tool(annotations=READ)
    async def list_my_instruments(ctx: Context, group: GroupArg = None) -> dict[str, Any]:
        """List the instruments the member plays in a group (id of the entry, instrument,
        tuning, part) and the instruments one can choose from (id, name, whether it is the
        score)."""
        own = await call(ctx, group, "GET", f"{PROFILE}/instruments")
        options = await call(ctx, group, "GET", f"{PROFILE}/instruments/options")
        return {"count": len(own), "instruments": own, "options": options}

    @server.tool(annotations=WRITE)
    async def add_my_instrument(
        ctx: Context,
        instrument: Annotated[
            str,
            Field(
                description="UUID or name of the instrument as list_my_instruments shows it "
                "(ignoring case)"
            ),
        ],
        tuning: Annotated[
            str | None, Field(description='Tuning such as "B", left out for every tuning')
        ] = None,
        part: Annotated[
            str | None, Field(description='Part such as "2" or "Solo", left out for every part')
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add an instrument to the own profile in a group; an entry the member has already is
        kept. Tuning and part do not apply to the score. The first instrument can finish the
        setup of the profile."""
        options = await call(ctx, group, "GET", f"{PROFILE}/instruments/options")
        found = find_instrument(options, instrument)
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                "would_add": {"instrument": found["name"], "tuning": tuning, "part": part},
            }
        entry = await call(
            ctx,
            group,
            "POST",
            f"{PROFILE}/instruments",
            body={"instrument_id": found["id"], "tuning": tuning, "part": part},
        )
        return {"dry_run": False, "written": True, "entry": entry}

    @server.tool(annotations=DELETE)
    async def remove_my_instrument(
        ctx: Context,
        entry_id: Annotated[
            uuid.UUID, Field(description="Id of the entry as list_my_instruments shows it")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove an instrument from the own profile in a group. Only the own entries can be
        removed (404 otherwise)."""
        if dry_run:
            own = await call(ctx, group, "GET", f"{PROFILE}/instruments")
            entry = next((item for item in own if item["id"] == str(entry_id)), None)
            if entry is None:
                raise ToolError("Tutti antwortet 404: Diesen Eintrag gibt es im Profil nicht.")
            return {"dry_run": True, "written": False, "would_remove": entry}
        await call(ctx, group, "DELETE", f"{PROFILE}/instruments/{entry_id}")
        return {"dry_run": False, "written": True, "removed": str(entry_id)}

    @server.tool(annotations=WRITE)
    async def set_my_score_columns(
        ctx: Context,
        columns: Annotated[
            ScoreColumns | None,
            Field(
                description="Keys of the fields the score list shows next to the title; an "
                "empty list shows the title only, null goes back to the default. Unknown keys "
                "are dropped"
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Choose the fields the score list shows next to the title. The choice belongs to the
        member and holds in every group."""
        if dry_run:
            await call(ctx, group, "GET", f"{PROFILE}/instruments")  # 404 without a membership
            return {
                "dry_run": True,
                "written": False,
                "would_set": columns,
                "now": (await current(ctx))["score_columns"],
            }
        answer = await call(ctx, group, "PUT", f"{PROFILE}/columns", body={"columns": columns})
        return {"dry_run": False, "written": True, "columns": answer["columns"]}

    @server.tool(annotations=WRITE)
    async def set_my_folder_recordings(
        ctx: Context,
        show: Annotated[
            bool, Field(description="True shows the recording links, false hides them")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Show or hide the recording link of each piece in Meine Mappe. The choice belongs to
        the member and holds in every folder."""
        if dry_run:
            await call(ctx, group, "GET", f"{PROFILE}/instruments")  # 404 without a membership
            return {
                "dry_run": True,
                "written": False,
                "would_set": show,
                "now": (await current(ctx))["show_recordings"],
            }
        answer = await call(ctx, group, "PUT", "/folder/recordings", body={"show": show})
        return {"dry_run": False, "written": True, "show": answer["show"]}
