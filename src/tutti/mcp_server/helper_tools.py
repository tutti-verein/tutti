# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the card index of helpers and their requests (#863).

``shift_tools.py`` has ``create_helpers`` (add people, read the card index and its settings) and
``project_tools.py`` puts people on the request list of a project. Here are the rest of the
routes under ``/organisation/helpers`` and ``/organisation/helper-requests``: read, change and
delete a person, take members into the card index, change circles and retention years, and read,
change and delete one request with its history.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. A dry run
reads what it names and shows what would be written, so deleting takes the two calls. It checks
the right of the real run first (``organisation.helfer``), so a member who may not write is
refused already there. The API decides on everything else: a foreign or unknown object is a 404,
a broken rule a 422.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.history.views import CorrectionInput
from tutti.mcp_server.edit_common import (
    Require,
    changed_body,
    delete_entry,
    patch_entry,
    planned,
)
from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    listed,
    refuse,
)
from tutti.mcp_server.organisation_tools import BASE, READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.shift_tools import HELPERS_RIGHT
from tutti.modules.organisation.helper_api import (
    HelperPatch,
    HelperRequestPatch,
    HelperSettingsPatch,
    MembersInput,
    RegisterInput,
    RegisterLinkInput,
)
from tutti.modules.organisation.register_link import REGISTER_READ

HelperIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the person in the card index (see create_helpers)")
]
RequestIdArg = Annotated[
    uuid.UUID,
    Field(description="UUID of the request (see list_project_requests or list_helper_projects)"),
]


def named_helper(helper: dict[str, Any]) -> dict[str, Any]:
    """Shortens a person of the card index to what a plan needs to name it.

    :param helper: A ``HelperOut``.
    :return: Id, name, circle and whether the person is archived.
    """
    return {key: helper.get(key) for key in ("id", "name", "circle", "archived")}


def named_request(request: dict[str, Any]) -> dict[str, Any]:
    """Shortens a request to what a plan needs to name it.

    :param request: A ``HelperRequestOut``.
    :return: Id, name of the person, project, answer and the shifts promised.
    """
    return {
        key: request.get(key) for key in ("id", "name", "project_id", "status", "shifts", "wishes")
    }


def register_helper_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the card index and request tools on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the writing it previews.
    """

    async def member_names(ctx: Context, group: str | None) -> dict[str, str] | None:
        """Reads the members of the group by membership id.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :return: Name per membership id, or ``None`` when the member may not list them (the
            list needs organisation.schreiben) so the API alone decides.
        :raises ToolError: Any other error of the API.
        """
        try:
            members = await call(ctx, group, "GET", f"{BASE}/members")
        except ToolError as error:
            if "403" in str(error):
                return None
            raise
        return {entry["membership_id"]: entry["name"] for entry in members}

    async def helper_of(ctx: Context, group: str | None, helper_id: uuid.UUID) -> dict[str, Any]:
        """Loads a person of the card index.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param helper_id: Id of the person.
        :return: The person (``HelperOut``).
        :raises ToolError: 404 for a person of another group.
        """
        return await call(ctx, group, "GET", f"{BASE}/helpers/{helper_id}")

    async def request_of(ctx: Context, group: str | None, request_id: uuid.UUID) -> dict[str, Any]:
        """Loads one request.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param request_id: Id of the request.
        :return: The request (``HelperRequestOut``).
        :raises ToolError: 404 for a request of another group.
        """
        return await call(ctx, group, "GET", f"{BASE}/helper-requests/{request_id}")

    # --- Card index ------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_helper(ctx: Context, helper_id: HelperIdArg, group: GroupArg = None) -> Any:
        """Get one person of the helper card index with phone, e-mail, circle, note, the member
        it is linked to and the day of the latest request (needs organisation.helfer)."""
        return await helper_of(ctx, group, helper_id)

    @server.tool(annotations=READ)
    async def list_helper_projects(
        ctx: Context, helper_id: HelperIdArg, group: GroupArg = None
    ) -> Any:
        """List the projects a person was asked for, newest first, each with the answer, the
        shifts promised and the shifts planned (needs organisation.helfer)."""
        path = f"{BASE}/helpers/{helper_id}/requests"
        rows = await read_all(lambda page: call(ctx, group, "GET", path, page))
        return listed("projects", rows)

    @server.tool(annotations=WRITE)
    async def add_helpers_from_members(
        ctx: Context,
        data: MembersInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take members of the group into the helper card index, linked so their name follows
        the member's display name (needs organisation.helfer). Members already in it are skipped.
        membership_ids are the ids of the members (see list_members);
        circle is a circle of the list in the settings."""
        await require(ctx, group, HELPERS_RIGHT)
        body = dump(data)
        if dry_run:
            known = {
                row["membership_id"]
                for archived in (False, True)
                for row in await read_all(
                    lambda page: call(ctx, group, "GET", f"{BASE}/helpers", page),
                    {"archived": archived},
                )
                if row["membership_id"]
            }
            wanted = [str(each) for each in data.membership_ids]
            names = await member_names(ctx, group)
            if names is not None:
                unknown = [each for each in wanted if each not in names]
                if unknown:
                    raise refuse(
                        422,
                        "Keine Mitglieder dieser Gruppe: " + ", ".join(unknown) + ".",
                    )
            if body["circle"] is not None:
                circles = (await call(ctx, group, "GET", f"{BASE}/helpers/settings"))["circles"]
                if body["circle"] not in circles:
                    raise refuse(
                        422,
                        f"Kreis '{body['circle']}' gibt es nicht. Kreise: {', '.join(circles)}.",
                    )

            def label(each: str) -> Any:
                return {"membership_id": each, "name": names[each]} if names else each

            return planned(
                would_add=[label(each) for each in wanted if each not in known],
                already_in_card_index=[label(each) for each in wanted if each in known],
                circle=body["circle"],
                hint="Mitglieder, die schon in der Kartei stehen, werden übersprungen.",
            )
        created = await call(ctx, group, "POST", f"{BASE}/helpers/from-members", body=body)
        return done(created=[named_helper(each) for each in created], count=len(created))

    @server.tool(annotations=READ)
    async def list_helper_register_candidates(ctx: Context, group: GroupArg = None) -> Any:
        """List the people of the member register (module Mitgliederverwaltung) that are not in
        the helper card index yet, and helpers without a link whose name matches exactly one
        register person (needs organisation.helfer and mitglieder.lesen). People who left or died
        are not offered. Needs the module switched on."""
        await require(ctx, group, HELPERS_RIGHT)
        await require(ctx, group, REGISTER_READ)
        return await call(ctx, group, "GET", f"{BASE}/helpers/register-candidates")

    @server.tool(annotations=WRITE)
    async def add_helpers_from_register(
        ctx: Context,
        data: RegisterInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take people of the member register into the helper card index, linked so name, phone
        and e-mail come from the register (phone and e-mail only when the person shares them with
        the club; needs organisation.helfer and mitglieder.lesen). People already in it are skipped.
        register_person_ids come from list_helper_register_candidates;
        circle is a circle of the list in the settings."""
        await require(ctx, group, HELPERS_RIGHT)
        await require(ctx, group, REGISTER_READ)
        body = dump(data)
        if dry_run:
            offered = {
                row["register_person_id"]: row["name"]
                for row in (await call(ctx, group, "GET", f"{BASE}/helpers/register-candidates"))[
                    "people"
                ]
            }
            wanted = [str(each) for each in data.register_person_ids]
            return planned(
                would_add=[
                    {"register_person_id": each, "name": offered[each]}
                    for each in wanted
                    if each in offered
                ],
                skipped=[each for each in wanted if each not in offered],
                circle=body["circle"],
                hint="Personen, die schon in der Kartei stehen oder nicht zum Verein gehören, "
                "werden übersprungen oder abgelehnt.",
            )
        created = await call(ctx, group, "POST", f"{BASE}/helpers/from-register", body=body)
        return done(created=[named_helper(each) for each in created], count=len(created))

    @server.tool(annotations=WRITE)
    async def link_helper_to_register(
        ctx: Context,
        helper_id: HelperIdArg,
        data: RegisterLinkInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link a person of the helper card index to a person of the member register, or remove
        the link with register_person_id null (needs organisation.helfer, for a new link also
        mitglieder.lesen). Linked people show name, phone and e-mail from the register."""
        await require(ctx, group, HELPERS_RIGHT)
        body = dump(data)
        current = await helper_of(ctx, group, helper_id)
        if body["register_person_id"] not in (None, current["register_person_id"]):
            await require(ctx, group, REGISTER_READ)
        if dry_run:
            return planned(
                helper=named_helper(current),
                register_person_id=body["register_person_id"],
                was=current["register_person_id"],
            )
        updated = await call(
            ctx, group, "PUT", f"{BASE}/helpers/{helper_id}/register-person", body=body
        )
        return done(helper=named_helper(updated))

    @server.tool(annotations=WRITE)
    async def update_helper_settings(
        ctx: Context,
        data: HelperSettingsPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the circles of the helper card index and the years without a request or duty until
        a person is suggested for deletion (needs organisation.helfer). circles replaces the whole
        list; people keep a circle that leaves it."""
        await require(ctx, group, HELPERS_RIGHT)
        body = changed_body(data)
        current = await call(ctx, group, "GET", f"{BASE}/helpers/settings")
        if dry_run:
            return planned(
                would_change=body,
                current={key: current[key] for key in body if key in current},
            )
        stored = await call(ctx, group, "PATCH", f"{BASE}/helpers/settings", body=body)
        return done(settings=stored)

    @server.tool(annotations=WRITE)
    async def update_helper(
        ctx: Context,
        helper_id: HelperIdArg,
        data: HelperPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a person of the helper card index (needs organisation.helfer); only the
        fields sent change, null empties an optional one. archived hides the person from the
        lists."""
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            right=HELPERS_RIGHT,
            load=lambda: helper_of(ctx, group, helper_id),
            name=named_helper,
            noun="helper",
            path=f"{BASE}/helpers/{helper_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_helper(
        ctx: Context,
        helper_id: HelperIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a person from the helper card index (needs organisation.helfer); their
        requests stay without name, note and wishes, their places in shift plans become
        "Person gelöscht". archived with update_helper keeps the person. With dry_run=true
        (default) it only names the person and the projects it was asked for."""

        async def projects(current: dict[str, Any]) -> str | None:
            path = f"{BASE}/helpers/{helper_id}/requests"
            rows = await read_all(lambda page: call(ctx, group, "GET", path, page))
            names = ", ".join(row["project_name"] for row in rows)
            return f"Angefragt für {len(rows)} Projekte: {names}." if rows else None

        return await delete_entry(
            call,
            require,
            ctx,
            group,
            right=HELPERS_RIGHT,
            load=lambda: helper_of(ctx, group, helper_id),
            name=named_helper,
            path=f"{BASE}/helpers/{helper_id}",
            dry_run=dry_run,
            hint=projects,
        )

    # --- Requests --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_helper_request(
        ctx: Context, request_id: RequestIdArg, group: GroupArg = None
    ) -> Any:
        """Get one request of a project: the person, the answer, who asked and when, the shifts
        promised and planned, wishes, the note and last year's answer (needs
        organisation.helfer)."""
        return await request_of(ctx, group, request_id)

    @server.tool(annotations=WRITE)
    async def update_helper_request(
        ctx: Context,
        request_id: RequestIdArg,
        data: HelperRequestPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a request, e.g. record the answer (status) and the shifts promised (needs
        organisation.helfer); only the fields sent change. Leaving "open" without naming who
        asked records the caller and today."""
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            right=HELPERS_RIGHT,
            load=lambda: request_of(ctx, group, request_id),
            name=named_request,
            noun="request",
            path=f"{BASE}/helper-requests/{request_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_helper_request(
        ctx: Context,
        request_id: RequestIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take a request off the list of a project (needs organisation.helfer); the person
        stays in the card index. With dry_run=true (default) it only names the request."""
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            right=HELPERS_RIGHT,
            load=lambda: request_of(ctx, group, request_id),
            name=named_request,
            path=f"{BASE}/helper-requests/{request_id}",
            dry_run=dry_run,
        )

    @server.tool(annotations=READ)
    async def list_helper_request_events(
        ctx: Context,
        request_id: RequestIdArg,
        group: GroupArg = None,
        event: Annotated[str | None, Field(max_length=32, description="Only this event")] = None,
        page: Annotated[int, Field(ge=1, le=10000)] = 1,
    ) -> Any:
        """Read the history of a request, newest first, 50 events per page (needs
        organisation.helfer)."""
        params = {"event": event, "page": page}
        return await call(ctx, group, "GET", f"{BASE}/helper-requests/{request_id}/events", params)

    @server.tool(annotations=WRITE)
    async def add_helper_request_event(
        ctx: Context,
        request_id: RequestIdArg,
        data: CorrectionInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a correction note to the history of a request (needs organisation.helfer).
        Earlier events stay unchanged."""
        await require(ctx, group, HELPERS_RIGHT)
        current = await request_of(ctx, group, request_id)
        body = dump(data)
        if not body["note"].strip():
            raise ToolError("Tutti antwortet 422: Bitte eine Notiz angeben.")
        if dry_run:
            return planned(request=named_request(current), would_add=body)
        event = await call(
            ctx, group, "POST", f"{BASE}/helper-requests/{request_id}/events", body=body
        )
        return done(event=event)
