# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the letters of the committee (#1433): letters, templates and
letterhead. The address book they take recipients from is shared, see ``address_tools.py``.

Every tool goes through the API of the group (``call`` of ``tools.py``), so the rights of the
member apply: reading needs ``ausschuss.lesen``, letters ``ausschuss.schreiben``, templates and
letterhead ``ausschuss.vorlagen``, deleting a sent letter also ``ausschuss.freigeben``. A sent
letter is never changed: the API answers 409 and the tool passes that on. Tools that change data
run as a dry run unless the assistant passes ``dry_run=false``; a dry run reads what it names, so
deleting takes two calls.

Tutti sends no letter itself, neither here nor on the page. The PDF is a file and stays with the
member, who opens it in Tutti.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.committee_setup_tools import named, pick, planned
from tutti.mcp_server.inventory_common import DELETE, done, dump, listed, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.shift_tools import Require
from tutti.modules.ausschuss.access import RELEASE, TEMPLATES
from tutti.modules.ausschuss.access import WRITE as WRITE_PERMISSION
from tutti.modules.ausschuss.common import MAX_NAME
from tutti.modules.ausschuss.letters_api import (
    CommitteeLetterInput,
    CommitteeLetterPatch,
    LetterSettingsBody,
    LetterTemplateInput,
    LetterTemplatePatch,
)

BASE = "/committee"

LetterIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the letter (see list_committee_letters)")
]
LetterTemplateIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the template (see list_committee_letter_templates)")
]


def register_committee_letter_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the letter tools of the committee module on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the real call.
    """

    async def get(
        ctx: Context, group: str | None, tail: str, params: dict[str, Any] | None = None
    ) -> Any:
        """Reads a route of the committee.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param tail: Path below ``/committee``.
        :param params: Query parameters.
        :return: The JSON of the API.
        :raises ToolError: As ``call``.
        """
        return await call(ctx, group, "GET", f"{BASE}{tail}", params)

    async def write(
        ctx: Context, group: str | None, method: str, tail: str, body: Any = None
    ) -> Any:
        """Writes to a route of the committee.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: ``POST``, ``PATCH``, ``PUT`` or ``DELETE``.
        :param tail: Path below ``/committee``.
        :param body: JSON body.
        :return: The JSON of the API, ``None`` for a delete.
        :raises ToolError: As ``call``.
        """
        return await call(ctx, group, method, f"{BASE}{tail}", None, body)

    def changes_of(data: Any) -> dict[str, Any]:
        """Takes the fields the assistant sent from an input model.

        :param data: A model of the API.
        :return: The fields sent.
        :raises ToolError: When none was sent.
        """
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        return body

    def letter_name(letter: dict[str, Any]) -> dict[str, Any]:
        """Shortens a letter to what names it in a plan.

        :param letter: The letter of the API.
        :return: Id, subject, status and days.
        """
        return named(letter, "subject", "status", "written_on", "sent_on")

    def refuse_sent(letter: dict[str, Any]) -> None:
        """Refuses a change to a sent letter in the dry run like the API does.

        :param letter: The letter of the API.
        :raises ToolError: 409 for a sent letter.
        """
        if letter["status"] == "sent":
            raise refuse(409, "Das Schreiben ist verschickt und kann nicht mehr geändert werden.")

    async def template_of(ctx: Context, group: str | None, template_id: uuid.UUID) -> Any:
        """Finds a template of a letter.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param template_id: The template.
        :return: The template of the API.
        :raises ToolError: 404 when the group has no such template.
        """
        return pick(await get(ctx, group, "/letter-templates"), template_id, "Die Vorlage")

    # --- Letters ----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_letters(
        ctx: Context,
        group: GroupArg = None,
        status: Annotated[
            Literal["draft", "sent"] | None, Field(description="Only drafts or only sent letters")
        ] = None,
        project_id: Annotated[
            uuid.UUID | None,
            Field(description="Only letters of this project (needs organisation.lesen)"),
        ] = None,
        q: Annotated[
            str,
            Field(max_length=MAX_NAME, description="Text in subject, letter or recipient"),
        ] = "",
    ) -> dict[str, Any]:
        """List the letters (Schreiben) of the committee, such as invitations to other clubs:
        drafts first, then the newest, each with its recipients but without its text."""
        params = {"status": status, "project_id": str(project_id) if project_id else None, "q": q}
        rows = await read_all(
            lambda page: get(ctx, group, "/letters", page), {k: v for k, v in params.items() if v}
        )
        return listed("letters", rows)

    @server.tool(annotations=READ)
    async def get_committee_letter(
        ctx: Context, letter_id: LetterIdArg, group: GroupArg = None
    ) -> Any:
        """Read a letter (Schreiben) with its text, its recipients and the placeholders that have
        no value yet (open_points). The PDF is opened in Tutti."""
        return await get(ctx, group, f"/letters/{letter_id}")

    @server.tool(annotations=WRITE)
    async def create_committee_letter(
        ctx: Context,
        data: CommitteeLetterInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write a new draft of a letter (Schreiben) in the design of the club (needs
        ausschuss.schreiben). Name a template to start from its texts; place and signer come from
        the last letter unless you send them. Recipients come from the address book (address_id
        of list_addresses)
        or with their own data. With dry_run=true (default) it only shows what would be sent."""
        await require(ctx, group, WRITE_PERMISSION)
        body = changes_of(data)
        if dry_run:
            if data.letter_template_id is not None:
                await template_of(ctx, group, data.letter_template_id)
            return planned(would_create=body)
        return done(letter=await write(ctx, group, "POST", "/letters", body))

    @server.tool(annotations=WRITE)
    async def update_committee_letter(
        ctx: Context,
        letter_id: LetterIdArg,
        data: CommitteeLetterPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a draft; only the fields sent change, `recipients` replaces the whole list
        (needs ausschuss.schreiben). A sent letter cannot be changed (409), copy it instead. With
        dry_run=true (default) it shows the letter as it is and the changes."""
        await require(ctx, group, WRITE_PERMISSION)
        body = changes_of(data)
        if dry_run:
            current = await get(ctx, group, f"/letters/{letter_id}")
            refuse_sent(current)
            return planned(letter=current, would_change=body)
        return done(letter=await write(ctx, group, "PATCH", f"/letters/{letter_id}", body))

    @server.tool(annotations=DELETE)
    async def delete_committee_letter(
        ctx: Context, letter_id: LetterIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a letter (needs ausschuss.schreiben). A sent letter goes with its filed PDF and
        also needs ausschuss.freigeben. With dry_run=true (default) it only names the letter."""
        await require(ctx, group, WRITE_PERMISSION)
        current = await get(ctx, group, f"/letters/{letter_id}")
        if current["status"] == "sent":
            await require(ctx, group, RELEASE)
        if dry_run:
            return planned(would_delete=letter_name(current))
        await write(ctx, group, "DELETE", f"/letters/{letter_id}")
        return done(deleted=letter_name(current))

    @server.tool(annotations=WRITE)
    async def mark_committee_letter_sent(
        ctx: Context, letter_id: LetterIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Mark a letter as sent: Tutti files its PDF and closes it for changes (needs
        ausschuss.schreiben). Tutti itself sends nothing, the member mails or posts the PDF, so
        call this only when they say it went out. This cannot be undone. With dry_run=true
        (default) it shows the letter with the placeholders that still have no value; with one of
        them the API refuses."""
        await require(ctx, group, WRITE_PERMISSION)
        if dry_run:
            current = await get(ctx, group, f"/letters/{letter_id}")
            refuse_sent(current)
            return planned(
                would_mark_sent=letter_name(current),
                recipients=[each["name"] for each in current["recipients"]],
                open_points=current["open_points"],
            )
        return done(letter=await write(ctx, group, "POST", f"/letters/{letter_id}/mark-sent"))

    @server.tool(annotations=WRITE)
    async def copy_committee_letter(
        ctx: Context, letter_id: LetterIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Make a new draft with the texts and recipients of a letter, sent or not, and the day of
        today (needs ausschuss.schreiben). With dry_run=true (default) it only names the
        letter."""
        await require(ctx, group, WRITE_PERMISSION)
        if dry_run:
            current = await get(ctx, group, f"/letters/{letter_id}")
            return planned(would_copy=letter_name(current))
        return done(letter=await write(ctx, group, "POST", f"/letters/{letter_id}/copy"))

    # --- Templates and letterhead -----------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_committee_letter_templates(
        ctx: Context, group: GroupArg = None
    ) -> dict[str, Any]:
        """List the templates of letters (Briefvorlagen) with their texts and placeholders.
        list_committee_templates lists those of the meetings instead."""
        return listed("letter_templates", await get(ctx, group, "/letter-templates"))

    @server.tool(annotations=WRITE)
    async def create_committee_letter_template(
        ctx: Context,
        data: LetterTemplateInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a template of a letter (needs ausschuss.vorlagen). With dry_run=true (default) it
        only shows the template."""
        await require(ctx, group, TEMPLATES)
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(letter_template=await write(ctx, group, "POST", "/letter-templates", body))

    @server.tool(annotations=WRITE)
    async def update_committee_letter_template(
        ctx: Context,
        letter_template_id: LetterTemplateIdArg,
        data: LetterTemplatePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a template of a letter; only the fields sent change and letters written from it
        stay as they are (needs ausschuss.vorlagen). With dry_run=true (default) it shows the
        template as it is and the changes."""
        await require(ctx, group, TEMPLATES)
        body = changes_of(data)
        path = f"/letter-templates/{letter_template_id}"
        if dry_run:
            current = await template_of(ctx, group, letter_template_id)
            return planned(letter_template=current, would_change=body)
        return done(letter_template=await write(ctx, group, "PATCH", path, body))

    @server.tool(annotations=DELETE)
    async def delete_committee_letter_template(
        ctx: Context,
        letter_template_id: LetterTemplateIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a template of a letter; letters written from it stay (needs
        ausschuss.vorlagen). With dry_run=true (default) it only names the template."""
        await require(ctx, group, TEMPLATES)
        current = await template_of(ctx, group, letter_template_id)
        if dry_run:
            return planned(would_delete=named(current))
        await write(ctx, group, "DELETE", f"/letter-templates/{letter_template_id}")
        return done(deleted=named(current))

    @server.tool(annotations=READ)
    async def get_committee_letter_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read the sender line and the footer printed on every letter of the committee."""
        return await get(ctx, group, "/letter-settings")

    @server.tool(annotations=WRITE)
    async def set_committee_letter_settings(
        ctx: Context, data: LetterSettingsBody, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Change the sender line and the footer of the letters; a field left out stays as it is
        (needs ausschuss.vorlagen). Sent letters keep theirs. With dry_run=true (default) it shows
        the settings now and after."""
        await require(ctx, group, TEMPLATES)
        changes = changes_of(data)
        current = await get(ctx, group, "/letter-settings")
        merged = {**current, **changes}
        if dry_run:
            return planned(current=current, would_set=merged)
        return done(settings=await write(ctx, group, "PUT", "/letter-settings", merged))
