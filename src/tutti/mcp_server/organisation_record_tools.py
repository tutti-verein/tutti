# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the single records of the organisation module (#863).

``project_tools.py`` and ``organisation_tools.py`` create what hangs on a project and read the
whole plan. Here are the routes that read, change and delete one record after it exists: the
contacts of the group and their links to projects, the documents and notes of a project, its
milestones, the reservations of inventory items and the links to setlists.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. A dry run
reads the record it names and shows what would change or go, so a deletion takes two calls. The
rights are those of the API: a tool never checks them itself, a missing right is the 403 of the
route, a foreign or unknown record a 404. A record the API cannot read by its id alone
(milestones, contact links, setlist links) is read through its project, so these tools take
``project_id`` too; an id of another project is a 404 like an unknown one.

Not here, because they are no JSON: the file and the preview of a document, which are listed in
``tests/test_mcp_api_coverage.py``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    listed,
    not_found,
    plan,
    refuse,
)
from tutti.mcp_server.organisation_tools import (
    BASE,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
    ProjectIdArg,
)
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.shift_tools import Require
from tutti.modules.organisation.contact_api import ContactInput, ContactLinkPatch, ContactPatch
from tutti.modules.organisation.document_api import DocumentPatch
from tutti.modules.organisation.link_api import ReservationPatch
from tutti.modules.organisation.milestone_api import MilestonePatch
from tutti.modules.organisation.note_api import ProjectNotePatch

WRITE_RIGHT = "organisation.schreiben"
HELPERS_RIGHT = "organisation.helfer"

DRY_RUN_NOTE = "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen."

ContactIdArg = Annotated[uuid.UUID, Field(description="UUID of the contact (see list_contacts)")]
ContactLinkIdArg = Annotated[
    uuid.UUID,
    Field(description="UUID of the link of a contact to the project (see list_project_contacts)"),
]
DocumentIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the document (see list_project_documents)")
]
NoteIdArg = Annotated[uuid.UUID, Field(description="UUID of the note (see list_project_notes)")]
MilestoneIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the milestone (see get_project); the event day has none")
]
ReservationIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the reservation (see list_project_reservations)")
]
ReferenceIdArg = Annotated[
    uuid.UUID, Field(description="UUID of the link (see list_project_setlists)")
]


def planned(**fields: Any) -> dict[str, Any]:
    """Builds the answer of a dry run with the usual note that nothing was written.

    :param fields: What would be written, with the record it concerns.
    :return: The answer of ``plan`` with ``note``.
    """
    return plan(note=DRY_RUN_NOTE, **fields)


def named(entry: dict[str, Any], *keys: str) -> dict[str, Any]:
    """Shortens a record of the API to what a plan needs to name it.

    :param entry: The record as JSON.
    :param keys: Fields to keep.
    :return: The id and the fields named; ones the record lacks are ``None``.
    """
    return {key: entry.get(key) for key in ("id", *keys)}


def find_row(rows: list[dict[str, Any]], wanted: uuid.UUID, what: str) -> dict[str, Any]:
    """Finds a record in the list of its project.

    :param rows: The list as the API answers it.
    :param wanted: Id of the record.
    :param what: Name of the record for the error, e.g. ``Den Meilenstein``.
    :return: The record.
    :raises ToolError: 404 when the project has no such record.
    """
    for row in rows:
        if row.get("id") == str(wanted):
            return row
    raise not_found(f"{what} {wanted}")


def refuse_emptied(body: dict[str, Any], *fields: str) -> None:
    """Refuses a required field that is sent empty, like the API does.

    :param body: The body of a patch, only the fields sent.
    :param fields: Fields that need a value.
    :raises ToolError: 422 for the first such field.
    """
    for field in fields:
        if field in body and body[field] is None:
            raise refuse(422, f"Das Feld {field} braucht einen Wert.")


def register_organisation_record_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools of the single records on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the real run.
    """

    async def change(
        ctx: Context,
        group: str | None,
        path: str,
        current: dict[str, Any],
        keys: tuple[str, ...],
        body: dict[str, Any],
        dry_run: bool,
        **extra: Any,
    ) -> dict[str, Any]:
        """Changes a record, or names the change in a dry run.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param path: Path of the record below the group.
        :param current: The record as read before.
        :param keys: Fields that name the record in the answer.
        :param body: The fields to change.
        :param dry_run: Only name what would change.
        :param extra: Further fields of the dry run, e.g. a hint.
        :return: The plan, or the changed record under ``changed``.
        :raises ToolError: When nothing is to change.
        """
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        if dry_run:
            return planned(record=named(current, *keys), would_change=body, **extra)
        return done(changed=await call(ctx, group, "PATCH", path, body=body))

    async def remove(
        ctx: Context,
        group: str | None,
        path: str,
        current: dict[str, Any],
        keys: tuple[str, ...],
        dry_run: bool,
        hint: str,
    ) -> dict[str, Any]:
        """Deletes a record, or names it in a dry run.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param path: Path of the record below the group.
        :param current: The record as read before.
        :param keys: Fields that name the record in the answer.
        :param dry_run: Only name what would go.
        :param hint: What happens to what hangs on the record.
        :return: The plan, or the deleted record under ``deleted``.
        """
        if dry_run:
            return planned(would_delete=named(current, *keys), hint=hint)
        await call(ctx, group, "DELETE", path)
        return done(deleted=named(current, *keys))

    async def project_rows(
        ctx: Context, group: str | None, project_id: uuid.UUID, tail: str
    ) -> list[dict[str, Any]]:
        """Reads a list that hangs on a project.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: Id of the project.
        :param tail: Name of the list below the project, e.g. ``milestones``.
        :return: The rows.
        """
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/{tail}")

    # --- Contacts --------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_contacts(
        ctx: Context,
        group: GroupArg = None,
        query: Annotated[str, Field(max_length=200, description="Search in name and company")] = "",
    ) -> dict[str, Any]:
        """List the contacts of the group by name (suppliers, authorities, venues). Phone,
        e-mail and note are null unless the member has organisation.helfer (details is false
        then)."""
        rows = await read_all(
            lambda page: call(ctx, group, "GET", f"{BASE}/contacts", page), {"q": query}
        )
        return listed("contacts", rows)

    @server.tool(annotations=READ)
    async def get_contact(ctx: Context, contact_id: ContactIdArg, group: GroupArg = None) -> Any:
        """Get one contact of the group. Phone, e-mail and note are null unless the member has
        organisation.helfer."""
        return await call(ctx, group, "GET", f"{BASE}/contacts/{contact_id}")

    @server.tool(annotations=WRITE)
    async def create_contact(
        ctx: Context,
        data: ContactInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a contact to the group (needs organisation.helfer). Link it to a project with
        add_project_contact."""
        await require(ctx, group, HELPERS_RIGHT)
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(contact=await call(ctx, group, "POST", f"{BASE}/contacts", body=body))

    @server.tool(annotations=WRITE)
    async def update_contact(
        ctx: Context,
        contact_id: ContactIdArg,
        data: ContactPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a contact (needs organisation.helfer); only the fields sent change, null
        empties an optional one. The change shows in every project the contact is linked to."""
        await require(ctx, group, HELPERS_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/contacts/{contact_id}")
        body = dump(data, only_set=True)
        refuse_emptied(body, "name")
        return await change(
            ctx, group, f"{BASE}/contacts/{contact_id}", current, ("name", "company"), body, dry_run
        )

    @server.tool(annotations=DELETE)
    async def delete_contact(
        ctx: Context,
        contact_id: ContactIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a contact from the group (needs organisation.helfer). Its links stay in the
        projects, without the contact. With dry_run=true (default) it only names the contact."""
        await require(ctx, group, HELPERS_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/contacts/{contact_id}")
        return await remove(
            ctx,
            group,
            f"{BASE}/contacts/{contact_id}",
            current,
            ("name", "company"),
            dry_run,
            "Die Verknüpfungen in Projekten bleiben ohne den Kontakt stehen.",
        )

    @server.tool(annotations=WRITE)
    async def update_contact_link(
        ctx: Context,
        project_id: ProjectIdArg,
        contact_link_id: ContactLinkIdArg,
        data: ContactLinkPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the role of a contact in a project (needs organisation.schreiben); an empty
        role removes it. project_id is the project the link belongs to."""
        await require(ctx, group, WRITE_RIGHT)
        rows = await project_rows(ctx, group, project_id, "contacts")
        current = find_row(rows, contact_link_id, "Die Verknüpfung")
        body = dump(data, only_set=True)
        return await change(
            ctx,
            group,
            f"{BASE}/contact-links/{contact_link_id}",
            {**current, "name": (current.get("contact") or {}).get("name")},
            ("name", "role"),
            body,
            dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_contact_link(
        ctx: Context,
        project_id: ProjectIdArg,
        contact_link_id: ContactLinkIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove a contact from a project (needs organisation.schreiben); the contact stays
        in the group. project_id is the project the link belongs to."""
        await require(ctx, group, WRITE_RIGHT)
        rows = await project_rows(ctx, group, project_id, "contacts")
        current = find_row(rows, contact_link_id, "Die Verknüpfung")
        return await remove(
            ctx,
            group,
            f"{BASE}/contact-links/{contact_link_id}",
            {**current, "name": (current.get("contact") or {}).get("name")},
            ("name", "role"),
            dry_run,
            "Der Kontakt bleibt in der Gruppe und in anderen Projekten.",
        )

    # --- Documents -------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_document(ctx: Context, document_id: DocumentIdArg, group: GroupArg = None) -> Any:
        """Get the data of one document or photo of a project: title, file name, size, task.
        The file itself cannot be fetched through the assistant."""
        return await call(ctx, group, "GET", f"{BASE}/documents/{document_id}")

    @server.tool(annotations=WRITE)
    async def update_document(
        ctx: Context,
        document_id: DocumentIdArg,
        data: DocumentPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the title of a document or the task it belongs to (needs
        organisation.schreiben); only the fields sent change, an empty title removes it and
        task_id null detaches it from the task. The file stays as it is."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/documents/{document_id}")
        body = dump(data, only_set=True)
        extra: dict[str, Any] = {}
        if dry_run and body.get("task_id"):
            task = await call(ctx, group, "GET", f"{BASE}/tasks/{body['task_id']}")
            extra["task_title"] = task.get("title")
        return await change(
            ctx,
            group,
            f"{BASE}/documents/{document_id}",
            current,
            ("title", "filename", "task_id"),
            body,
            dry_run,
            **extra,
        )

    @server.tool(annotations=DELETE)
    async def delete_document(
        ctx: Context,
        document_id: DocumentIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a document or photo of a project with its file (needs organisation.schreiben).
        With dry_run=true (default) it only names the document."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/documents/{document_id}")
        return await remove(
            ctx,
            group,
            f"{BASE}/documents/{document_id}",
            current,
            ("title", "filename", "kind", "size_bytes"),
            dry_run,
            "Die Datei und ihre Vorschau werden gelöscht und lassen sich nicht zurückholen.",
        )

    # --- Notes -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_note(ctx: Context, note_id: NoteIdArg, group: GroupArg = None) -> Any:
        """Get one note of a project with its whole text, day, work package and author."""
        return await call(ctx, group, "GET", f"{BASE}/notes/{note_id}")

    @server.tool(annotations=WRITE)
    async def update_note(
        ctx: Context,
        note_id: NoteIdArg,
        data: ProjectNotePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a note of a project (needs organisation.schreiben); only the fields sent
        change, the author stays. body replaces the whole text."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/notes/{note_id}")
        body = dump(data, only_set=True)
        refuse_emptied(body, "title")
        return await change(
            ctx, group, f"{BASE}/notes/{note_id}", current, ("title", "noted_on"), body, dry_run
        )

    @server.tool(annotations=DELETE)
    async def delete_note(
        ctx: Context,
        note_id: NoteIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a note of a project (needs organisation.schreiben). With dry_run=true
        (default) it only names the note."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/notes/{note_id}")
        return await remove(
            ctx,
            group,
            f"{BASE}/notes/{note_id}",
            current,
            ("title", "noted_on", "author_name"),
            dry_run,
            "Der Text der Notiz geht verloren.",
        )

    # --- Milestones ------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def update_milestone(
        ctx: Context,
        project_id: ProjectIdArg,
        milestone_id: MilestoneIdArg,
        data: MilestonePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a milestone of a project (needs organisation.schreiben): name, day, time,
        work package, what it waits for (replaces the whole list) or reached_on (the day it
        was reached, null opens it again). Only the fields sent change. project_id is the
        project the milestone belongs to."""
        await require(ctx, group, WRITE_RIGHT)
        rows = await project_rows(ctx, group, project_id, "milestones")
        current = find_row(rows, milestone_id, "Den Meilenstein")
        body = dump(data, only_set=True)
        refuse_emptied(body, "name", "due_on")
        return await change(
            ctx,
            group,
            f"{BASE}/milestones/{milestone_id}",
            current,
            ("name", "due_on", "state"),
            body,
            dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_milestone(
        ctx: Context,
        project_id: ProjectIdArg,
        milestone_id: MilestoneIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a milestone of a project (needs organisation.schreiben). Whatever waited for
        it no longer does. project_id is the project the milestone belongs to."""
        await require(ctx, group, WRITE_RIGHT)
        rows = await project_rows(ctx, group, project_id, "milestones")
        current = find_row(rows, milestone_id, "Den Meilenstein")
        return await remove(
            ctx,
            group,
            f"{BASE}/milestones/{milestone_id}",
            current,
            ("name", "due_on", "state"),
            dry_run,
            "Aufgaben und Meilensteine, die auf ihn warten, warten danach auf nichts mehr.",
        )

    # --- Reservations and links to setlists --------------------------------------------------

    @server.tool(annotations=READ)
    async def get_reservation(
        ctx: Context, reservation_id: ReservationIdArg, group: GroupArg = None
    ) -> Any:
        """Get one reservation of an inventory item for a project with its period, units, note
        and hints (404 while the inventory is off or not readable)."""
        return await call(ctx, group, "GET", f"{BASE}/reservations/{reservation_id}")

    @server.tool(annotations=WRITE)
    async def update_reservation(
        ctx: Context,
        reservation_id: ReservationIdArg,
        data: ReservationPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change period, units or note of a reservation (needs organisation.schreiben); only
        the fields sent change, the item stays. Refused with 422 for a wrong period or more
        units than the stock has."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/reservations/{reservation_id}")
        body = dump(data, only_set=True)
        refuse_emptied(body, "starts_on", "ends_on", "quantity")
        return await change(
            ctx,
            group,
            f"{BASE}/reservations/{reservation_id}",
            current,
            ("object_label", "starts_on", "ends_on", "quantity"),
            body,
            dry_run,
            hints=current.get("hints"),
        )

    @server.tool(annotations=DELETE)
    async def delete_reservation(
        ctx: Context,
        reservation_id: ReservationIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Cancel a reservation of an inventory item (needs organisation.schreiben); the item
        is free again. With dry_run=true (default) it only names the reservation."""
        await require(ctx, group, WRITE_RIGHT)
        current = await call(ctx, group, "GET", f"{BASE}/reservations/{reservation_id}")
        return await remove(
            ctx,
            group,
            f"{BASE}/reservations/{reservation_id}",
            current,
            ("object_label", "starts_on", "ends_on", "quantity"),
            dry_run,
            "Der Gegenstand ist für den Zeitraum wieder frei.",
        )

    @server.tool(annotations=DELETE)
    async def delete_project_setlist_link(
        ctx: Context,
        project_id: ProjectIdArg,
        reference_id: ReferenceIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the link between a project and a setlist (needs organisation.schreiben); the
        setlist stays. project_id is the project the link belongs to (404 while the score
        archive is off or not readable)."""
        await require(ctx, group, WRITE_RIGHT)
        rows = await project_rows(ctx, group, project_id, "setlists")
        current = find_row(rows, reference_id, "Die Verknüpfung")
        return await remove(
            ctx,
            group,
            f"{BASE}/references/{reference_id}",
            current,
            ("label", "detail", "day"),
            dry_run,
            "Die Setlist bleibt bestehen, nur die Verknüpfung mit dem Projekt geht.",
        )
