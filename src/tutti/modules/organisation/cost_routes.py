# SPDX-License-Identifier: AGPL-3.0-or-later
"""Switch "In der Buchhaltung als Kostenstelle führen" on the page of a project (#693).

The bookkeeping is reached only through its ``ModuleSpec`` (``ProjectCosts``): while no group of
the club has it on, the page leaves the switch out and the route goes back with a toast. The API
does the same in ``cost_api.py``.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.modules.organisation.access import OrganisationWriteAccess
from tutti.modules.organisation.routes import ProjectByPath, project_path
from tutti.project_links.service import project_costs

router = APIRouter(prefix="/g/{slug}/organisation")


@router.post("/projects/{project_id}/cost-center", response_model=None)
def set_cost_center_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    tracked: Annotated[bool, Form()] = False,
) -> Response:
    """Switches a project on or off as a cost center of the bookkeeping.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param tracked: Whether income and expenses can be booked on the project.
    :return: Redirect to the switch on the page of the project, with a refusal while no group of
        the club has the bookkeeping on.
    """
    costs = project_costs(db, ctx.group)
    if costs is None:
        flash(request, _("Keine Gruppe des Vereins hat die Buchhaltung an."), "danger")
        return redirect_to(project_path(ctx, project))
    costs.switch(db, project, tracked)
    db.commit()
    flash(
        request,
        _("Das Projekt ist jetzt eine Kostenstelle.")
        if tracked
        else _("Das Projekt ist keine Kostenstelle mehr."),
    )
    return redirect_to(f"{project_path(ctx, project)}#kostenstelle")
