# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the schedule of a project in the organisation module (#446).

``…/projects/{project_id}/timeline`` shows the Gantt chart (``gantt.py``) with the names in a
column that stays put while the chart scrolls sideways, the legend and the same rows as a table
below, which is the text alternative. The unit of the axis follows the length of the project and
can be chosen (``?scale=day|week|month``). Dates change through the forms of tasks, packages and
milestones, not by dragging (decision of 05.12.2026), so every row links to its entry on the
project page. ``…/timeline.pdf`` sends the print version in A4 or A3 landscape
(``timeline_pdf.py``); drawing is not cached, so the limit ``timeline`` keeps a user from loading
the server. Both need the read permission of the module (checked by the registry); a project of
another group answers 404.
"""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import PlanningProject
from tutti.modules.organisation.gantt import Href, gantt, legend, period_text
from tutti.modules.organisation.routes import ProjectByPath, project_path
from tutti.modules.organisation.timeline import (
    ROW_KIND_LABELS,
    SCALE_LABELS,
    RowKind,
    TimelineRow,
    parse_scale,
    project_timeline,
)
from tutti.modules.organisation.timeline_pdf import (
    PAPER_LABELS,
    Paper,
    TimelinePrint,
    render_timeline,
)
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Anchors of the entries on the project page, by kind of row
ANCHORS = {RowKind.PACKAGE: "package", RowKind.TASK: "task", RowKind.MILESTONE: "milestone"}


def row_href(ctx: GroupContext, project: PlanningProject) -> Href:
    """Builds the function that gives the page a row of the schedule links to.

    :param ctx: Group context.
    :param project: The project.
    :return: A function from a row to its entry on the project page (``#task-<id>``).
    """
    base = project_path(ctx, project)

    def href(row: TimelineRow) -> str | None:
        """Gives the anchor of a row on the project page.

        :param row: The row.
        :return: The path with anchor.
        """
        anchor = ANCHORS.get(row.kind)
        return f"{base}#{anchor}-{row.id}" if anchor else base

    return href


def paper_of(value: str) -> Paper:
    """Reads the chosen paper size.

    :param value: ``a4`` or ``a3``; anything else counts as A4.
    :return: The paper.
    """
    try:
        return Paper(value)
    except ValueError:
        return Paper.A4


@router.get("/projects/{project_id}/timeline", response_class=HTMLResponse)
def show_timeline(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    scale: Annotated[str, Query(max_length=16)] = "",
) -> HTMLResponse:
    """Shows the schedule of a project as Gantt chart with table.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param scale: ``day``, ``week`` or ``month``; anything else picks by the length.
    :return: The page; without any date an empty state instead of the chart.
    """
    timeline = project_timeline(db, project)
    chosen = parse_scale(scale)
    href = row_href(ctx, project)
    chart = gantt(
        timeline, href, scale=chosen, label=_("Zeitplan von {name}").format(name=project.name)
    )
    return templates.TemplateResponse(
        request,
        "organisation/timeline.html",
        {
            "ctx": ctx,
            "project": project,
            "base": project_path(ctx, project),
            "timeline": timeline,
            "chart": chart,
            "legend": legend(),
            "href": href,
            "scale": chosen.value if chosen else "",
            "shown_scale": chart.scale.value if chart else timeline.scale.value,
            "scales": {key.value: label for key, label in SCALE_LABELS.items()},
            "papers": {key.value: label for key, label in PAPER_LABELS.items()},
            "kind_labels": {key.value: label for key, label in ROW_KIND_LABELS.items()},
            "period_text": period_text,
        },
    )


@router.get("/projects/{project_id}/timeline.pdf")
def timeline_pdf(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    paper: Annotated[str, Query(max_length=8)] = Paper.A4.value,
    scale: Annotated[str, Query(max_length=16)] = "",
) -> Response:
    """Sends the schedule of a project as PDF in landscape.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param paper: ``a4`` (default) or ``a3``.
    :param scale: ``day``, ``week`` or ``month``; anything else picks by the length.
    :return: The PDF as download.
    :raises HTTPException: 429 above the limit ``timeline``.
    """
    enforce(request, "timeline", str(ctx.user.id))
    timeline = project_timeline(db, project)
    sheet = TimelinePrint(
        timeline=timeline,
        project_name=project.name,
        group_name=ctx.group.name,
        drawn_on=today(),
        scale=parse_scale(scale) or timeline.scale,
        paper=paper_of(paper),
    )
    file_name = _("Zeitplan {name}").format(name=project.name) + ".pdf"
    return Response(
        render_timeline(sheet),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(file_name)}",
            "Cache-Control": "private, no-store",
        },
    )
