# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the export of a single module of a group (#924).

``/api/v1/g/{slug}/export`` does what *Administration → Export* of the group does on the web,
with the same functions of ``tutti.groups.module_export``: list the parts of the group the member
may export, list the exports of one part, start one and download the finished ZIP. A part is a
module key (``noten``, ``inventar``, ``organisation``, ``ausschuss``, ``import`` and any module
that declares a table export) or ``allgemein`` for the core data of the group.

Who may use a part is decided by ``module_export_denial``: a module the group has switched off or
that cannot be exported answers 404 (before any right is looked at), a member without the setup or
the read right of the module 403, an outsider or a foreign group 404. The archive holds only what
the requester may read, the download asks for the rights again. The job is the one of the account
export (``AccountExport``) and runs in the background, so a start answers 202 and the list shows
the state; one export per module and group runs at a time (409).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiGroupAccess, ApiGroupAccessAlsoReadOnly, GroupContext
from tutti.api.accounts import export_out
from tutti.api.answers import ZIP, file_answer
from tutti.api.errors import refusal
from tutti.api.models import ResponseModel
from tutti.api.paging import Paging
from tutti.api.schemas import ExportOut, ExportPage
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.filestore import file_store
from tutti.groups.account_export import ExportRunningError
from tutti.groups.core_tables import CORE_KEY
from tutti.groups.module_export import (
    exportable_modules,
    list_module_exports,
    module_export_denial,
    readable_module_export_file,
    start_module_export,
)
from tutti.i18n import _

router = APIRouter(prefix="/api/v1/g/{slug}/export", tags=["groups"])


class ExportPartOut(ResponseModel):
    """A part of the group the member may export on its own (#924)."""

    key: str = Field(description="Module key, or `allgemein` for the core data of the group")
    name: str = Field(description="Name of the part, in the language of the request")


def export_context(module: str, ctx: ApiGroupAccessAlsoReadOnly) -> GroupContext:
    """Checks that the member may export the part named in the path, also in a read-only account.

    :param module: Module key or ``allgemein`` from the path.
    :param ctx: Group context of the Bearer token's user.
    :return: The same context.
    :raises HTTPException: 404 for a part the group has off or that cannot be exported, 403 for a
        member without its setup or read right.
    """
    denial = module_export_denial(ctx, module)
    if denial is not None:
        raise HTTPException(denial)
    return ctx


ExportAccess = Annotated[GroupContext, Depends(export_context)]


@router.get("")
def list_export_parts(ctx: ApiGroupAccess) -> list[ExportPartOut]:
    """Lists the parts of the group the member may export, the core part first.

    :param ctx: Group context of the Bearer token's user.
    :return: One entry per part the member holds the rights for; empty for a plain member.
    """
    parts = [
        (CORE_KEY, _("Allgemein")),
        *((spec.key, spec.label) for spec in exportable_modules()),
    ]
    return [
        ExportPartOut(key=key, name=shown(label))
        for key, label in parts
        if module_export_denial(ctx, key) is None
    ]


@router.get("/{module}")
def list_exports(ctx: ExportAccess, module: str, db: DbSession, paging: Paging) -> ExportPage:
    """Lists the exports of one part, newest first, without those the member may not read.

    :param ctx: Group context of a member who may export the part.
    :param module: Module key or ``allgemein``.
    :param db: Database session of the request.
    :param paging: The page.
    :return: The export jobs.
    """
    return ExportPage(**paging.cut(list_module_exports(db, ctx, module), export_out))


@router.post("/{module}", status_code=status.HTTP_202_ACCEPTED)
def start_export(
    request: Request,
    background: BackgroundTasks,
    ctx: ExportAccess,
    module: str,
    db: DbSession,
) -> ExportOut:
    """Starts the export of one part in the background.

    :param request: Current request.
    :param background: Runs the job after the response.
    :param ctx: Group context of a member who may export the part.
    :param module: Module key or ``allgemein``.
    :param db: Database session of the request.
    :return: The queued job, to be polled with the list.
    :raises HTTPException: 409 while an export of this part runs.
    """
    settings = request.app.state.settings
    try:
        export = start_module_export(
            db, settings, background, request.app.state.session_factory, ctx, module
        )
    except ExportRunningError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return export_out(export)


@router.get(
    "/{module}/{module_export_id}/download",
    response_class=Response,
    responses=file_answer(ZIP, ranges=True),
)
def download_export(
    request: Request, ctx: ExportAccess, module: str, module_export_id: uuid.UUID, db: DbSession
) -> Response:
    """Downloads a finished export of one part.

    :param request: Current request.
    :param ctx: Group context of a member who may export the part.
    :param module: Module key or ``allgemein``.
    :param module_export_id: Export from the path.
    :param db: Database session of the request.
    :return: The ZIP file.
    :raises HTTPException: 404 for an export of another group or part, an unfinished or an
        expired one, or one built with rights the member does not hold.
    """
    settings = request.app.state.settings
    stored = readable_module_export_file(db, settings, ctx, module, module_export_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        return file_store(settings).response(
            request,
            stored,
            "application/zip",
            {"Cache-Control": "no-store"},
            filename=f"tutti-{module}-{ctx.group.slug}.zip",
        )
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
