# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for a project as a cost center of the bookkeeping (#693) and its budget (#701).

Below ``/api/v1/g/{slug}/organisation``: ``GET|PUT /projects/{project_id}/cost-center`` and
``GET /projects/{project_id}/budget``. The bookkeeping belongs to the club and may
be led by another group, so the first only says whether it is there, whether the project is a cost
center and under which code. Reading needs the read permission of the organisation (checked by the
registry), switching ``organisation.schreiben``; a project of another group answers 404. The budget
gives sums, never an entry, to who holds ``buchhaltung.budget`` or ``buchhaltung.lesen`` in the
group that leads the books.
"""

from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.access import ApiGroupAccess
from tutti.api.errors import ApiError
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import Group, PlanningProject
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProjectByPath
from tutti.project_links.kinds import ProjectBudget
from tutti.project_links.service import budget_access, project_costs

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])


class ProjectCostCenterOut(ResponseModel):
    """Whether a project is a cost center."""

    available: bool = Field(description="Whether a group of the club has the bookkeeping on")
    tracked: bool = Field(description="Whether entries can name the project")
    code: str | None = Field(description="Code of the cost center, `null` while not tracked")


class ProjectCostCenterIn(RequestModel):
    """The switch."""

    tracked: bool


def _answer(db: Session, group: Group, project: PlanningProject) -> ProjectCostCenterOut:
    """Reads the state of the switch.

    :param db: Database session.
    :param group: Group of the project.
    :param project: The project.
    :return: The answer.
    """
    costs = project_costs(db, group)
    code = costs.code(db, project) if costs is not None else None
    return ProjectCostCenterOut(available=costs is not None, tracked=code is not None, code=code)


@router.get("/projects/{project_id}/cost-center")
def get_cost_center_api(
    ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath
) -> ProjectCostCenterOut:
    """Tells whether a project is a cost center of the bookkeeping.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The state of the switch.
    """
    return _answer(db, ctx.group, project)


@router.put("/projects/{project_id}/cost-center")
def set_cost_center_api(
    body: ProjectCostCenterIn,
    ctx: ApiOrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
) -> ProjectCostCenterOut:
    """Switches a project on or off as a cost center of the bookkeeping.

    Switching off deletes a cost center nothing is booked on and archives one with entries.

    :param body: The switch.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The state of the switch.
    :raises HTTPException: 409 while no group of the club has the bookkeeping on.
    """
    costs = project_costs(db, ctx.group)
    if costs is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "module_off",
            _("Keine Gruppe des Vereins hat die Buchhaltung an."),
        )
    costs.switch(db, project, body.tracked)
    db.commit()
    return _answer(db, ctx.group, project)


class ProjectBudgetOut(ResponseModel):
    """What a project was planned to cost and what it costs, over all fiscal years."""

    tracked: bool = Field(description="`false` while the project is no cost center: all zero")
    planned_income: Decimal | None = Field(description="`null` when no income is planned")
    planned_expenses: Decimal | None = Field(description="`null` when no expenses are planned")
    planned_result: Decimal | None = Field(description="Planned income minus planned expenses")
    income: Decimal = Field(description="Booked income")
    expenses: Decimal = Field(description="Booked expenses")
    result: Decimal = Field(description="Income minus expenses")
    open_income: Decimal = Field(description="Income that waits as a draft or a proposal")
    open_expenses: Decimal = Field(description="Expenses that wait as a draft or a proposal")


@router.get("/projects/{project_id}/budget")
def get_project_budget_api(
    ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath
) -> ProjectBudgetOut:
    """Compares plan and actual of a project, as sums without a single entry.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The sums.
    :raises HTTPException: 409 while no group of the club has the bookkeeping on, 403 without
        ``buchhaltung.budget`` and ``buchhaltung.lesen`` in the group that leads it.
    """
    if project_costs(db, ctx.group) is None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "module_off",
            _("Keine Gruppe des Vereins hat die Buchhaltung an."),
        )
    access = budget_access(db, ctx)
    if access is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _("Dafür fehlt dir ein Recht."))
    found = access.costs.budget(db, project)
    sums = found or ProjectBudget(None, None, Decimal(0), Decimal(0), Decimal(0), Decimal(0))
    return ProjectBudgetOut(
        tracked=found is not None,
        planned_income=sums.planned_income,
        planned_expenses=sums.planned_expenses,
        planned_result=sums.planned_result,
        income=sums.income,
        expenses=sums.expenses,
        result=sums.result,
        open_income=sums.open_income,
        open_expenses=sums.open_expenses,
    )
