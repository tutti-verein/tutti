# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the export of a single module in the group administration (#728).

``/g/{slug}/admin/export/<module>`` lists the finished exports of one module of the group and
starts a new one; ``POST`` on the same path starts it, ``.../<id>/download`` downloads a finished
ZIP. There is one set of routes per module (and one for the core part ``allgemein``), registered in
a loop, so each carries the right of its module as ``RequirePermission`` and the route sweep of
the tests sees it. A module the group has switched off or that has no export answers 404 (before
the right is looked at), a member without the module's setup right 403, an outsider or a foreign
group 404. The job and its rules are in ``module_export``; the download asks for the right again, so
whoever lost it can no longer fetch an archive they started earlier.
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccessAlsoReadOnly, GroupContext, RequirePermission
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.account_export import (
    EXPORT_RETENTION_DAYS,
    ExportRunningError,
)
from tutti.groups.core_tables import CORE_KEY
from tutti.groups.module_export import export_permission as permission_of
from tutti.groups.module_export import (
    export_rights,
    exportable_modules,
    list_module_exports,
    module_export_denial,
    module_export_running,
    readable_module_export_file,
    start_module_export,
)
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.modules import module_of
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin/export", tags=["groups"])


class RequireModuleExport(RequirePermission):
    """Lets through whoever holds the setup and the read right of a module the group has on."""

    def __init__(self, key: str) -> None:
        """Stores the module and its export permission.

        :param key: Module key, or ``allgemein`` for the core.
        """
        super().__init__(permission_of(key) or "")
        self.key = key

    def __call__(self, context: GroupAccessAlsoReadOnly) -> GroupContext:
        """Checks the switch of the module first, then the right.

        Also in a read-only account: exporting changes nothing in the group (#1044).

        :param context: Group context of the request.
        :return: The same context.
        :raises HTTPException: 404 when the module is off, 403 without the setup right or without
            the read right of the module (``module_export_denial``).
        """
        denial = module_export_denial(context, self.key)
        if denial is not None:
            raise HTTPException(denial)
        return context


def module_label(key: str) -> str:
    """Names a module for the page in the language of the request.

    :param key: Module key, or ``allgemein`` for the core.
    :return: The translated label.
    """
    spec = module_of(key)
    return shown(spec.label) if spec else _("Allgemein")


def _register(key: str) -> None:
    """Adds the three routes of one module to the router.

    :param key: Module key, or ``allgemein`` for the core.
    """
    access = Depends(RequireModuleExport(key))

    def page(request: Request, db: DbSession, ctx: GroupContext = access) -> HTMLResponse:
        """Shows the exports of the module and the button for a new one.

        :param request: Current request.
        :param db: Database session of the request.
        :param ctx: Group context of a member who may export the module.
        :return: The page.
        """
        return templates.TemplateResponse(
            request,
            "admin/module_export.html",
            {
                "ctx": ctx,
                "module_key": key,
                "module_name": module_label(key),
                "exports": list_module_exports(db, ctx, key),
                "export_base": f"/g/{ctx.group.slug}/admin/export/{key}",
                "retention_days": EXPORT_RETENTION_DAYS,
                # True when the module has restricted data this person may not read
                # True while any export of the module runs, also one of someone else
                "any_running": module_export_running(db, ctx.group, key),
                "restricted": any(not ctx.can(right) for right in export_rights(key)),
            },
        )

    def start(
        request: Request,
        background: BackgroundTasks,
        db: DbSession,
        ctx: GroupContext = access,
    ) -> Response:
        """Starts the export of the module in the background.

        :param request: Current request, the message is queued in its session.
        :param background: Runs the job after the response.
        :param db: Database session of the request.
        :param ctx: Group context of a member who may export the module.
        :return: Redirect back to the page.
        """
        settings = request.app.state.settings
        try:
            start_module_export(
                db, settings, background, request.app.state.session_factory, ctx, key
            )
        except ExportRunningError as error:
            flash(request, str(error), "warning")
            return redirect_to(f"/g/{ctx.group.slug}/admin/export/{key}")
        flash(request, _("Der Export läuft. Lade die Seite neu, bis er fertig ist."), "info")
        return redirect_to(f"/g/{ctx.group.slug}/admin/export/{key}")

    def download(
        request: Request,
        db: DbSession,
        module_export_id: uuid.UUID,
        ctx: GroupContext = access,
    ) -> Response:
        """Downloads a finished export of the module.

        :param request: Current request.
        :param db: Database session of the request.
        :param module_export_id: Export from the path.
        :param ctx: Group context of a member who may export the module.
        :return: The ZIP file.
        :raises HTTPException: 404 for an export of another group or module, an unfinished or an
            expired one, or one built with rights the requester does not hold.
        """
        settings = request.app.state.settings
        stored = readable_module_export_file(db, settings, ctx, key, module_export_id)
        if stored is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        try:
            return file_store(settings).response(
                request,
                stored,
                "application/zip",
                {"Cache-Control": "no-store"},
                filename=f"tutti-{key}-{ctx.group.slug}.zip",
            )
        except FileNotFoundError as error:
            raise HTTPException(status.HTTP_404_NOT_FOUND) from error

    router.add_api_route(
        f"/{key}", page, methods=["GET"], name=f"export_page_{key}", response_class=HTMLResponse
    )
    router.add_api_route(
        f"/{key}", start, methods=["POST"], name=f"export_start_{key}", response_model=None
    )
    router.add_api_route(
        f"/{key}/{{module_export_id}}/download",
        download,
        methods=["GET"],
        name=f"export_download_{key}",
        response_model=None,
    )


for _spec in exportable_modules():
    _register(_spec.key)
_register(CORE_KEY)
