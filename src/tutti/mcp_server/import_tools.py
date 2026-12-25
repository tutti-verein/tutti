# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the import assistant of sheet music (#861).

List the jobs of the group, read one, read its review (the parts the assistant found, its
suggestions and the choices), confirm a reviewed job as a score set and delete a job. The upload
of the PDFs is a file upload and stays in the app, as does the preview picture of a page. Every
route needs the permission ``import.verwenden``; the API refuses others with 403.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``: the dry
run reads the job, checks what the API would refuse (not finished, running) and names what would
be written or deleted. Deleting is a tool here by decision of 14.12.2026.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    listed,
    plan,
    refuse,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.modules.importer.api import ConfirmBody

BASE = "/imports"

JobArg = Annotated[uuid.UUID, Field(description="UUID of the import job (list_imports)")]


def register_import_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the import assistant on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_imports(ctx: Context, group: GroupArg = None) -> Any:
        """List the import jobs of the group, newest first, with status (queued, running, done,
        failed), progress, page count and queue position (needs import.verwenden). Jobs are
        created by uploading PDFs in the app."""
        return listed("jobs", await read_all(lambda page: call(ctx, group, "GET", BASE, page)))

    @server.tool(annotations=READ)
    async def get_import(ctx: Context, job_id: JobArg, group: GroupArg = None) -> Any:
        """Get one import job with its progress and place in the queue (needs import.verwenden)."""
        return await call(ctx, group, "GET", f"{BASE}/{job_id}")

    @server.tool(annotations=READ)
    async def review_import(ctx: Context, job_id: JobArg, group: GroupArg = None) -> Any:
        """Read the review of a finished import job: suggested title, composer and arranger, a
        matching catalog piece, the score sets the parts can be added to, the parts found (page
        numbers, recognized instrument, tuning and part, confidence) and the instruments to choose
        from (needs import.verwenden). Refused with 409 while the job is not finished."""
        return await call(ctx, group, "GET", f"{BASE}/{job_id}/review")

    @server.tool(annotations=WRITE)
    async def confirm_import(
        ctx: Context,
        job_id: JobArg,
        data: ConfirmBody,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Save a reviewed import job as a score set with its parts (needs import.verwenden):
        the piece (title, or piece_id of an existing one), optionally target_score_set_id to add
        the parts to an existing score set, and the parts with instrument_id, part, tuning and
        pages (discard drops one). Take the values from review_import. Nothing is saved on an
        error: 422 for invalid input, 409 for a taken archive number or while the job is not
        finished, 404 when it was confirmed or deleted meanwhile (look for the score set).
        Confirming also completes the lineup of the score set with the new parts."""
        review = await call(ctx, group, "GET", f"{BASE}/{job_id}/review")
        body = dump(data)
        if dry_run:
            return plan(job=review["job"], would_confirm=body)
        confirmed = await call(ctx, group, "POST", f"{BASE}/{job_id}/confirm", body=body)
        return done(score_set_id=confirmed["score_set_id"])

    @server.tool(annotations=DELETE)
    async def delete_import(
        ctx: Context, job_id: JobArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an import job with its uploaded file (needs import.verwenden); score sets made
        from it stay. Refused with 409 while the job is running. With dry_run=true (default) it
        only names the job; call again with dry_run=false to delete."""
        job = await call(ctx, group, "GET", f"{BASE}/{job_id}")
        if job["status"] == "running":
            raise refuse(409, "Der Import läuft gerade.")
        if dry_run:
            return plan(would_delete=job)
        await call(ctx, group, "DELETE", f"{BASE}/{job_id}")
        return done(deleted=job)
