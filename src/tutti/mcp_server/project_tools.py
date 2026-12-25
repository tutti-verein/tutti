# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the projects of the organisation module and their templates (#863).

``organisation_tools.py`` has the tools for the daily questions (``list_projects``,
``get_project``, ``create_tasks``, ``plan_from_template``). Here are the rest of the routes under
``/organisation/projects`` and the writing routes of ``/organisation/templates``: create, change,
copy, move and delete a project, save it as a template, the info sheet and the review, and the
lists that hang on a project (contacts, notes, helper requests, reservations, setlists, list to
bring, committee, cost center and budget of the bookkeeping, documents, people of the shift plan).

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. A dry run
reads what it names (the project or the template) and shows what would be written, so deleting
takes the two calls. The rights are those of the API: a tool never checks them itself, a missing
right is the 403 of the route, a foreign or unknown object a 404.

Not here, because they are no JSON: the upload of a document (``POST .../documents``, a file) and
the PDF and Excel downloads of a project; they are listed in ``tests/test_mcp_api_coverage.py``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.i18n import _
from tutti.mcp_server.edit_common import Require, changed_body, delete_entry, loaded, patch_entry
from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    listed,
    plan,
    refuse,
    refuse_for_assistant,
)
from tutti.mcp_server.organisation_tools import (
    BASE,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
    ProjectIdArg,
    find_template,
)
from tutti.models import RequestStatus
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.api import ProjectInput, ProjectPatch
from tutti.modules.organisation.blueprint_doc import TemplateDocument
from tutti.modules.organisation.bring_api import BringCategoryInput
from tutti.modules.organisation.contact_api import ContactLinkInput
from tutti.modules.organisation.helper_api import HelperRequestInput
from tutti.modules.organisation.info_sheet_api import InfoSheetFields
from tutti.modules.organisation.link_api import ReferenceInput, ReservationInput
from tutti.modules.organisation.milestone_api import MilestoneInput
from tutti.modules.organisation.note_api import ProjectNoteInput, ReviewInput
from tutti.modules.organisation.task_api import PackagePatch
from tutti.modules.organisation.template_api import CopyInput, SaveInput, ShiftInput

TemplateArg = Annotated[
    str,
    Field(description="UUID or name of the template (see list_project_templates)"),
]

DRY_RUN_NOTE = "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen."
REGISTERS_UNCHECKED = (
    f"Kassen und Getränkelieferungen sind nicht geprüft, dafür fehlt das Recht {CASH}. Gehören "
    "welche zum Projekt, lehnt Tutti das Löschen ab."
)


def planned(**fields: Any) -> dict[str, Any]:
    """Builds the answer of a dry run with the usual note that nothing was written.

    :param fields: What would be written, with the object it concerns.
    :return: The answer of ``plan`` with ``note``.
    """
    return plan(note=DRY_RUN_NOTE, **fields)


def template_summary(document: dict[str, Any]) -> dict[str, Any]:
    """Shortens the content of a template to what a plan needs to name it.

    :param document: A ``TemplateDocument`` as JSON.
    :return: Name, kind, and the number of its entries.
    """
    return {
        "name": document.get("name"),
        "kind": document.get("kind"),
        "event_days": document.get("event_days"),
        "packages": len(document.get("packages") or []),
        "tasks": len(document.get("tasks") or []),
        "milestones": len(document.get("milestones") or []),
        "checklists": len(document.get("checklists") or []),
    }


def register_project_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the project and template tools of the organisation module on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the writing it previews.
    """

    async def project_of(ctx: Context, group: str | None, project_id: uuid.UUID) -> dict[str, Any]:
        """Loads a project of the group.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param project_id: Id of the project.
        :return: The project (``ProjectOut``).
        :raises ToolError: 404 for a project of another group.
        """
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}")

    async def has_closed_register(
        ctx: Context, group: str | None, project_id: uuid.UUID
    ) -> bool | None:
        """Tells whether a project has a closed cash register, which an assistant leaves alone.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param project_id: Id of the project.
        :return: Whether it has one, ``None`` when the member may not see all registers; the API
            checks again when it deletes.
        :raises ToolError: When the registers cannot be read, except for the missing right.
        """
        try:
            await require(ctx, group, CASH)
        except ToolError as error:
            if CASH not in str(error):
                raise
            return None
        path = f"{BASE}/projects/{project_id}/cash-registers"
        registers = await call(ctx, group, "GET", path)
        return any(register["status"] == "closed" for register in registers)

    async def template_of(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a template of the group by its id or name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or name (or a unique part of it).
        :return: The entry of the list (``TemplateSummaryOut``).
        :raises ToolError: When none or several templates fit.
        """
        templates = await call(ctx, group, "GET", f"{BASE}/templates")
        return find_template(templates, wanted)

    def named(project: dict[str, Any]) -> dict[str, Any]:
        """Shortens a project to what a plan needs to name it.

        :param project: A ``ProjectOut``.
        :return: Id, name, kind and status.
        """
        return {key: project.get(key) for key in ("id", "name", "kind", "status")}

    async def add_to_project(
        ctx: Context,
        group: str | None,
        project_id: uuid.UUID,
        tail: str,
        body: dict[str, Any],
        dry_run: bool,
    ) -> dict[str, Any]:
        """Writes one entry that hangs on a project, or names it in a dry run.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param project_id: Id of the project.
        :param tail: Path below the project, e.g. ``/notes``.
        :param body: The JSON body.
        :param dry_run: Only name what would be written.
        :return: The plan, or the written entry under ``created``.
        """
        project = await project_of(ctx, group, project_id)
        if dry_run:
            return planned(project=named(project), would_create=body)
        created = await call(ctx, group, "POST", f"{BASE}/projects/{project_id}{tail}", body=body)
        return done(project=named(project), created=created)

    # --- Reading ---------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_project_timeline(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """Get the schedule of a project as the Gantt chart shows it: rows (packages, tasks,
        milestones) with their computed periods, the dependencies between them (violated ones
        are marked), the event days and the axis."""
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/timeline")

    @server.tool(annotations=READ)
    async def get_project_info_sheet(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """Get the info sheet for the helpers of a project (needs organisation.schichten): the
        texts, the contact, the picture and the switches. own is false while the project uses
        the default texts of the group."""
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/info-sheet")

    @server.tool(annotations=READ)
    async def get_project_review(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """Get the review ("Rückblick") of a project: plain text, who wrote it and when; text is
        null without a review."""
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/review")

    @server.tool(annotations=READ)
    async def list_project_people(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List the persons responsible for something in a project (needs
        organisation.vorlagen), each with its person_key (m:<membership id> or n:<name>) and
        function so far. The keys are what save_project_as_template takes in roles."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/people")
        return listed("people", rows)

    @server.tool(annotations=READ)
    async def list_project_contacts(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List the contacts linked to a project with their role in it (phone and e-mail only
        for members who may see the details); deleted contacts come last."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/contacts")
        return listed("contacts", rows)

    @server.tool(annotations=READ)
    async def list_project_notes(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List the notes of a project, the newest day first, with title, text, day, author and
        work package."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/notes")
        return listed("notes", rows)

    @server.tool(annotations=READ)
    async def list_project_requests(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        answer: Annotated[
            RequestStatus | None, Field(description="Only requests with this answer")
        ] = None,
        mine: Annotated[bool, Field(description="Only requests the caller asked")] = False,
        circle: Annotated[str, Field(max_length=200, description="Only this circle")] = "",
        query: Annotated[str, Field(max_length=200, description="Search in the names")] = "",
    ) -> Any:
        """List the request list of helpers of a project (needs organisation.helfer): who was
        asked, the answer, notes and last year's answer, by name."""
        params = {"status": answer, "mine": mine, "circle": circle, "q": query}
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/requests", params)
        return listed("requests", rows)

    @server.tool(annotations=READ)
    async def list_project_reservations(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List the inventory items reserved for a project, by first day, with period, units,
        note and hints (404 while the inventory is off or not readable)."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/reservations")
        return listed("reservations", rows)

    @server.tool(annotations=READ)
    async def list_project_setlists(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List the setlists linked to a project, by day of the setlist (404 while the score
        archive is off or not readable)."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/setlists")
        return listed("setlists", rows)

    @server.tool(annotations=READ)
    async def get_project_bring_list(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """Get the list to bring of a project: per day the categories with what is needed, the
        pledges and the figures, and last year's list for comparison."""
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/bring-list")

    @server.tool(annotations=READ)
    async def get_project_committee(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List where the committee dealt with a project ("Besprochen im Ausschuss"): meetings,
        newest first, with the decisions. Empty while the committee is off or the member may
        not read it."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/committee")
        return listed("discussions", rows)

    @server.tool(annotations=READ)
    async def get_project_cost_center(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """Tell whether a project is a cost center of the bookkeeping (Kostenstelle), so income and
        expenses can be booked on it. available is false while no group of the club keeps books."""
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/cost-center")

    @server.tool(annotations=WRITE)
    async def set_project_cost_center(
        ctx: Context,
        project_id: ProjectIdArg,
        tracked: Annotated[bool, Field(description="Whether entries can name the project")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Make a project a cost center of the bookkeeping or stop that (needs
        organisation.schreiben). Entries that name it stay as they are. With dry_run=true (default)
        it only shows the state now."""
        path = f"{BASE}/projects/{project_id}/cost-center"
        if dry_run:
            return plan(cost_center=await call(ctx, group, "GET", path), would_track=tracked)
        return done(cost_center=await call(ctx, group, "PUT", path, body={"tracked": tracked}))

    @server.tool(annotations=READ)
    async def get_project_budget(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """Compare what a project planned and what was booked for it (Budget): income, expenses and
        result, plus what still waits as a draft or a proposal. Only sums, never an entry. Needs
        buchhaltung.budget or buchhaltung.lesen in the group that leads the books; tracked is false
        while the project is no cost center."""
        return await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/budget")

    @server.tool(annotations=READ)
    async def list_project_documents(
        ctx: Context, project_id: ProjectIdArg, group: GroupArg = None
    ) -> Any:
        """List the documents and photos of a project, each newest first, with title, kind and
        task. Only the list: the files themselves cannot be fetched or uploaded through the
        assistant."""
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/documents")
        return listed("documents", rows)

    @server.tool(annotations=READ)
    async def list_shift_plan_people(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        overlaps: Annotated[
            bool, Field(description="Only people whose shifts overlap, also with other projects")
        ] = False,
    ) -> Any:
        """List every person of the shift plan of a project with their shifts and duties, by
        name; overlaps marks duties that overlap another one of the same person in this project,
        overlaps_elsewhere names the shifts at the same time in other open projects of the
        group."""
        params = {"overlaps": overlaps}
        rows = await call(
            ctx, group, "GET", f"{BASE}/projects/{project_id}/shift-plan/people", params
        )
        return listed("people", rows)

    @server.tool(annotations=READ)
    async def list_project_templates(ctx: Context, group: GroupArg = None) -> Any:
        """List the templates for recurring projects (needs organisation.vorlagen): id, name,
        kind, description, number of event days, packages, tasks, milestones and checklists, and
        how many projects still exist that were made from it. Use the id or name in
        plan_from_template and the template tools."""
        rows = await call(ctx, group, "GET", f"{BASE}/templates")
        return listed("templates", rows)

    @server.tool(annotations=READ)
    async def get_project_template(
        ctx: Context, template: TemplateArg, group: GroupArg = None
    ) -> Any:
        """Get a template with its whole content (needs organisation.vorlagen): work packages,
        tasks, milestones, checklists, shift plan, list to bring and functions. Read it before
        update_project_template, which replaces the whole document."""
        chosen = await template_of(ctx, group, template)
        return await call(ctx, group, "GET", f"{BASE}/templates/{chosen['id']}")

    # --- Projects --------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def create_project(
        ctx: Context,
        data: ProjectInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create an empty project or event (needs organisation.schreiben). For a recurring
        event use plan_from_template instead. lead_membership_id (a member) wins over
        lead_name (free text)."""
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        return done(project=await call(ctx, group, "POST", f"{BASE}/projects", body=body))

    @server.tool(annotations=WRITE)
    async def update_project(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ProjectPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a project (needs organisation.schreiben); only the fields sent change, null
        empties an optional one. status done or cancelled finishes the project."""
        project = await project_of(ctx, group, project_id)
        body = dump(data, only_set=True)
        if not body:
            raise ToolError("Keine Änderung angegeben.")
        if dry_run:
            return planned(project=named(project), would_change=body)
        changed = await call(ctx, group, "PATCH", f"{BASE}/projects/{project_id}", body=body)
        return done(project=changed)

    @server.tool(annotations=DELETE)
    async def delete_project(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a project for good, with its tasks, milestones, checklists, shift plan,
        documents and history (needs organisation.schreiben, with cash registers or deliveries of
        drinks organisation.kasse too). Meant for projects entered by mistake; set status cancelled
        with update_project for everything that existed. A project with a closed cash register is
        refused with 403: a person deletes it in Tutti. With dry_run=true (default) it only names
        the project and its progress; without organisation.kasse it cannot check the registers and
        says so under notes."""
        project = await project_of(ctx, group, project_id)
        if dry_run:
            closed = await has_closed_register(ctx, group, project_id)
            if closed:
                raise refuse_for_assistant(
                    _("Das Löschen eines Projekts mit einer abgeschlossenen Kasse")
                )
            return planned(
                would_delete=named(project),
                progress=project.get("progress"),
                notes=[REGISTERS_UNCHECKED] if closed is None else [],
            )
        await call(ctx, group, "DELETE", f"{BASE}/projects/{project_id}")
        return done(deleted=named(project))

    @server.tool(annotations=WRITE)
    async def copy_project(
        ctx: Context,
        project_id: ProjectIdArg,
        data: CopyInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Plan a project once more on a new day ("Nächstes Mal planen", needs
        organisation.schreiben): days move with the anchor, statuses, ticks and done dates stay
        behind, contacts come along. requests puts the helper request list on the copy and
        needs organisation.helfer. Unlike plan_from_template it needs no template."""
        project = await project_of(ctx, group, project_id)
        body = dump(data)
        if dry_run:
            return planned(project=named(project), would_copy=body)
        copy = await call(ctx, group, "POST", f"{BASE}/projects/{project_id}/copy", body=body)
        return done(source=named(project), project=copy)

    @server.tool(annotations=WRITE)
    async def move_project_days(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ShiftInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Move every day of a project (needs organisation.schreiben), either to a new anchor
        day (event day or first day) or by a number of days, negative earlier. Send exactly
        one of anchor and days."""
        project = await project_of(ctx, group, project_id)
        body = dump(data)
        if dry_run:
            return planned(
                project=named(project),
                current_days={
                    key: project.get(key)
                    for key in ("starts_on", "ends_on", "event_starts_on", "event_ends_on")
                },
                would_move=body,
                hint="Alle Tage des Projekts verschieben sich.",
            )
        moved = await call(ctx, group, "POST", f"{BASE}/projects/{project_id}/shift", body=body)
        return done(project=moved)

    @server.tool(annotations=WRITE)
    async def save_project_as_template(
        ctx: Context,
        project_id: ProjectIdArg,
        data: SaveInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Save a project as a template (needs organisation.vorlagen): days become relative,
        persons become functions (roles: function per person_key of list_project_people), no
        statuses or ticks. template_id replaces that template, otherwise a new one is made."""
        project = await project_of(ctx, group, project_id)
        body = dump(data)
        if dry_run:
            return planned(project=named(project), would_save=body)
        template = await call(
            ctx, group, "POST", f"{BASE}/projects/{project_id}/template", body=body
        )
        return done(template=template)

    # --- Info sheet and review -------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def set_project_info_sheet(
        ctx: Context,
        project_id: ProjectIdArg,
        data: InfoSheetFields,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Store the info sheet for the helpers of a project (needs organisation.schichten).
        It replaces the whole sheet: a text left out is stored empty and a switch left out is
        on, so read get_project_info_sheet first and send everything that should stay."""
        project = await project_of(ctx, group, project_id)
        body = dump(data)
        if dry_run:
            current = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/info-sheet")
            return planned(project=named(project), current=current, would_store=body)
        sheet = await call(ctx, group, "PUT", f"{BASE}/projects/{project_id}/info-sheet", body=body)
        return done(info_sheet=sheet)

    @server.tool(annotations=DELETE)
    async def reset_project_info_sheet(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Drop the own texts of the info sheet of a project, so it uses the default texts of
        the group again (needs organisation.schichten). The own texts, contact and picture are
        lost; with dry_run=true (default) it shows them first."""
        project = await project_of(ctx, group, project_id)
        if dry_run:
            current = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/info-sheet")
            return planned(project=named(project), would_drop=current if current["own"] else None)
        sheet = await call(ctx, group, "DELETE", f"{BASE}/projects/{project_id}/info-sheet")
        return done(info_sheet=sheet)

    @server.tool(annotations=WRITE)
    async def set_project_review(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ReviewInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write the review ("Rückblick") of a project (needs organisation.schreiben). It
        replaces the text; an empty text removes the review."""
        project = await project_of(ctx, group, project_id)
        body = dump(data)
        if dry_run:
            current = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/review")
            return planned(project=named(project), current_text=current["text"], would_store=body)
        review = await call(ctx, group, "PUT", f"{BASE}/projects/{project_id}/review", body=body)
        return done(review=review)

    # --- Entries that hang on a project ----------------------------------------------------

    @server.tool(annotations=WRITE)
    async def add_project_contact(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ContactLinkInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link a contact of the group to a project with its role there, e.g. "Standbetreuer"
        (needs organisation.schreiben)."""
        return await add_to_project(ctx, group, project_id, "/contacts", dump(data), dry_run)

    @server.tool(annotations=WRITE)
    async def add_project_note(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ProjectNoteInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a note to a project, written by the member (needs organisation.schreiben):
        title, plain text, day (left out: today) and optionally a work package of the project."""
        return await add_to_project(ctx, group, project_id, "/notes", dump(data), dry_run)

    @server.tool(annotations=WRITE)
    async def add_project_milestone(
        ctx: Context,
        project_id: ProjectIdArg,
        data: MilestoneInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a milestone to a project (needs organisation.schreiben): name, day, optional
        time on a quarter of an hour, work package, and what it waits for (depends_on, tasks and
        milestones of the project)."""
        return await add_to_project(ctx, group, project_id, "/milestones", dump(data), dry_run)

    @server.tool(annotations=WRITE)
    async def add_project_requests(
        ctx: Context,
        project_id: ProjectIdArg,
        data: HelperRequestInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Put people of the helper card index on the request list of a project (needs
        organisation.helfer); people already on it are skipped. person_ids are the ids of the
        card index (see create_helpers); status is the answer to start with."""
        return await add_to_project(ctx, group, project_id, "/requests", dump(data), dry_run)

    @server.tool(annotations=WRITE)
    async def copy_previous_requests(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Put every person of the previous project on the request list, open ("Vorjahr
        übernehmen", needs organisation.helfer). Notes of the people stay, notes and wishes of
        last year's requests do not come along. 422 when the project has no previous project."""
        project = await project_of(ctx, group, project_id)
        if dry_run:
            previous_id = project.get("origin_project_id")
            if previous_id is None:
                raise refuse(422, "Das Projekt hat kein Vorjahresprojekt.")
            try:
                previous = await project_of(ctx, group, uuid.UUID(str(previous_id)))
            except ToolError as error:
                if "404" not in str(error):
                    raise
                raise refuse(422, "Das Projekt hat kein Vorjahresprojekt.") from None
            return planned(
                project=named(project),
                previous_project=named(previous),
                hint="Alle Personen des Vorgängerprojekts kämen offen auf die Anfrageliste.",
            )
        taken = await call(ctx, group, "POST", f"{BASE}/projects/{project_id}/requests/previous")
        return done(project=named(project), **taken)

    @server.tool(annotations=WRITE)
    async def add_project_reservation(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ReservationInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Reserve an inventory item for a period of a project (needs organisation.schreiben).
        object_id is the UUID of the item (see search_inventory); units above 1 only for a
        stock. The answer carries hints, e.g. a clash with a loan."""
        return await add_to_project(ctx, group, project_id, "/reservations", dump(data), dry_run)

    @server.tool(annotations=WRITE)
    async def add_reservation_checklist(
        ctx: Context,
        project_id: ProjectIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Make the checklist "Material" of a project from its reservations, or add what it
        lacks (needs organisation.schreiben). 409 without reservations."""
        project = await project_of(ctx, group, project_id)
        if dry_run:
            reserved = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/reservations")
            return planned(
                project=named(project),
                reservations=len(reserved),
                hint="Die Checkliste Material entstünde aus den Reservierungen.",
            )
        made = await call(
            ctx, group, "POST", f"{BASE}/projects/{project_id}/reservations/checklist"
        )
        return done(project=named(project), **made)

    @server.tool(annotations=WRITE)
    async def add_project_setlist(
        ctx: Context,
        project_id: ProjectIdArg,
        data: ReferenceInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link a setlist of the group to a project (needs organisation.schreiben). 422 for a
        setlist of another group, 409 for one linked already."""
        return await add_to_project(ctx, group, project_id, "/setlists", dump(data), dry_run)

    @server.tool(annotations=WRITE)
    async def add_project_bring_category(
        ctx: Context,
        project_id: ProjectIdArg,
        data: BringCategoryInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a category to a day of the list to bring of a project, e.g. "Kuchen" (needs
        organisation.helfer). day_id is a day of the shift plan (see get_shift_plan); needed is
        the number of pledges wanted."""
        return await add_to_project(
            ctx, group, project_id, "/bring-categories", dump(data), dry_run
        )

    # --- Work packages ---------------------------------------------------------------------

    async def package_of(
        ctx: Context, group: str | None, project_id: uuid.UUID, package_id: uuid.UUID
    ) -> dict[str, Any]:
        """Finds a work package in its project.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param project_id: Id of the project.
        :param package_id: Id of the package.
        :return: The package (``PackageOut``).
        :raises ToolError: 404 when the project does not have the package.
        """
        rows = await call(ctx, group, "GET", f"{BASE}/projects/{project_id}/packages")
        for row in rows:
            if row["id"] == str(package_id):
                return row
        raise refuse(404, "Das Arbeitspaket gibt es in diesem Projekt nicht.")

    def named_package(package: dict[str, Any]) -> dict[str, Any]:
        """Shortens a work package to what a plan needs to name it.

        :param package: A ``PackageOut``.
        :return: Id, name, responsible person and progress.
        """
        return {key: package.get(key) for key in ("id", "name", "assignee_name", "progress")}

    @server.tool(annotations=WRITE)
    async def update_work_package(
        ctx: Context,
        project_id: ProjectIdArg,
        package_id: Annotated[
            uuid.UUID, Field(description="UUID of the work package (get_project)")
        ],
        data: PackagePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a work package of a project (needs organisation.schreiben): name,
        description, responsible person, first and last day; position moves it. Only the fields
        sent change."""
        await require(ctx, group, "organisation.schreiben")
        package = await package_of(ctx, group, project_id, package_id)
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right="organisation.schreiben",
            load=loaded(package),
            name=named_package,
            noun="package",
            path=f"{BASE}/packages/{package_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_work_package(
        ctx: Context,
        project_id: ProjectIdArg,
        package_id: Annotated[
            uuid.UUID, Field(description="UUID of the work package (get_project)")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a work package (needs organisation.schreiben); its tasks and milestones stay
        in the project without a package. With dry_run=true (default) it only names the
        package."""
        await require(ctx, group, "organisation.schreiben")
        package = await package_of(ctx, group, project_id, package_id)
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right="organisation.schreiben",
            load=loaded(package),
            name=named_package,
            path=f"{BASE}/packages/{package_id}",
            dry_run=dry_run,
            hint="Aufgaben und Meilensteine bleiben im Projekt, ohne Arbeitspaket.",
        )

    # --- Templates -------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def create_project_template(
        ctx: Context,
        data: TemplateDocument,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a template for recurring projects from a whole document (needs
        organisation.vorlagen): days as offsets to the anchor day, times as HH:MM, persons only
        as functions, entries linked by keys. Usually save_project_as_template is easier."""
        body = dump(data)
        if dry_run:
            return planned(would_create=template_summary(body))
        template = await call(ctx, group, "POST", f"{BASE}/templates", body=body)
        return done(template=template)

    @server.tool(annotations=WRITE)
    async def update_project_template(
        ctx: Context,
        template: TemplateArg,
        data: TemplateDocument,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Replace the whole content of a template (needs organisation.vorlagen); everything
        not in the document is gone from the template, projects made from it stay. Read it with
        get_project_template first if parts should be kept."""
        chosen = await template_of(ctx, group, template)
        current = await call(ctx, group, "GET", f"{BASE}/templates/{chosen['id']}")
        body = dump(data)
        if dry_run:
            return planned(
                template={"id": chosen["id"], "name": chosen["name"]},
                current=template_summary(current["document"]),
                would_replace_with=template_summary(body),
            )
        # A save between reading and writing is refused with 409
        replacement = {"document": body, "version": current["version"]}
        saved = await call(ctx, group, "PUT", f"{BASE}/templates/{chosen['id']}", body=replacement)
        return done(template=saved)

    @server.tool(annotations=DELETE)
    async def delete_project_template(
        ctx: Context,
        template: TemplateArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a template (needs organisation.vorlagen); projects made from it stay. With
        dry_run=true (default) it only names the template."""
        chosen = await template_of(ctx, group, template)
        current = await call(ctx, group, "GET", f"{BASE}/templates/{chosen['id']}")
        summary = {"id": chosen["id"], **template_summary(current["document"])}
        if dry_run:
            return planned(would_delete=summary)
        await call(ctx, group, "DELETE", f"{BASE}/templates/{chosen['id']}")
        return done(deleted=summary)
