# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cost centers: groups, projects and custom ones (#692, #693).

Every group of the club has one from the start (``ensure_group_centers`` and
``center_events.py``). A project gets one when somebody switches it on (``track_project``). In the
export for DATEV the code goes to KOST2, because the SKR 42 reserves KOST1 for the sphere. Nothing
here commits.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import case, func, select, true
from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import (
    AccountingBankRule,
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingProposalLine,
    AccountingRecurringLine,
    CostCenterKind,
    Group,
    PlanningProject,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.center_codes import CODE_PATTERN, NAME_LENGTH, free_code
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import clean_name, lock_books


def _clean_code(
    db: Session, account_id: uuid.UUID, code: str, center_id: uuid.UUID | None = None
) -> str:
    """Checks the code of a cost center.

    :param db: Database session.
    :param account_id: The account.
    :param code: Code as entered.
    :param center_id: The cost center that gets it, when it exists already.
    :return: The code without blanks around it.
    :raises AccountingError: When DATEV would not take it or it is taken, whatever its case.
    """
    code = code.strip()
    if not CODE_PATTERN.fullmatch(code):
        raise AccountingError(
            _("Das Kürzel darf nur Buchstaben ohne Umlaute, Ziffern und $ & % * + - / enthalten."),
            field="code",
        )
    if db.scalar(
        select(AccountingCostCenter.id).where(
            AccountingCostCenter.account_id == account_id,
            func.upper(AccountingCostCenter.code) == code.upper(),
            AccountingCostCenter.id != center_id if center_id is not None else true(),
        )
    ):
        raise AccountingError(
            _("Das Kürzel %(code)s gibt es schon.") % {"code": code},
            409,
            "code",
            api_code="already_exists",
        )
    return code


def create_cost_center(
    db: Session,
    account_id: uuid.UUID,
    *,
    name: str,
    code: str,
    group: Group | None = None,
    project: PlanningProject | None = None,
) -> AccountingCostCenter:
    """Adds a cost center.

    :param db: Database session.
    :param account_id: The account.
    :param name: Name.
    :param code: Short form for DATEV, unique in the account.
    :param group: Group of the account it stands for.
    :param project: Project it stands for, instead of a group; its group belongs to the account.
    :return: The new cost center, flushed.
    :raises AccountingError: For no name, a bad or taken code, an object of another account or one
        that has a cost center already.
    :raises ValueError: For a group and a project at once.
    """
    if group is not None and project is not None:
        raise ValueError("a cost center stands for a group or a project")
    lock_books(db, account_id)
    name, code = clean_name(name, NAME_LENGTH), _clean_code(db, account_id, code)
    owner = group or (db.get(Group, project.group_id) if project is not None else None)
    if owner is not None and owner.account_id != account_id:
        raise AccountingError(_("Diese Gruppe gehört nicht zum Konto."))
    if owner is not None and db.scalar(
        select(AccountingCostCenter.id).where(
            AccountingCostCenter.account_id == account_id,
            AccountingCostCenter.group_id == group.id
            if group is not None
            else AccountingCostCenter.planning_project_id == project.id,
        )
    ):
        raise AccountingError(
            _("Dafür gibt es schon eine Kostenstelle."), 409, api_code="already_exists"
        )
    row = AccountingCostCenter(
        account_id=account_id,
        name=name,
        code=code,
        kind=CostCenterKind.PROJECT
        if project is not None
        else CostCenterKind.GROUP
        if group is not None
        else CostCenterKind.CUSTOM,
        group_id=group.id if group is not None else None,
        planning_project_id=project.id if project is not None else None,
    )
    db.add(row)
    db.flush()
    return row


# ---- groups and projects -------------------------------------------------------------------


def ensure_group_centers(db: Session, account_id: uuid.UUID) -> int:
    """Gives every group of the club that has none a cost center of its own.

    Called when the bookkeeping is switched on; later groups get theirs from ``center_events.py``.

    :param db: Database session.
    :param account_id: The account.
    :return: How many were added.
    """
    lock_books(db, account_id)
    present = db.scalars(
        select(AccountingCostCenter).where(AccountingCostCenter.account_id == account_id)
    ).all()
    codes = {row.code for row in present}
    known = {row.group_id for row in present}
    groups = db.scalars(select(Group).where(Group.account_id == account_id).order_by(Group.name))
    missing = [group for group in groups if group.id not in known]
    for group in missing:
        code = free_code(codes, group.slug)
        codes.add(code)
        db.add(
            AccountingCostCenter(
                account_id=account_id,
                name=group.name[:NAME_LENGTH],
                code=code,
                kind=CostCenterKind.GROUP,
                group_id=group.id,
            )
        )
    db.flush()
    return len(missing)


def project_center(db: Session, project: PlanningProject) -> AccountingCostCenter | None:
    """Finds the cost center of a project.

    :param db: Database session.
    :param project: The project.
    :return: The cost center, also an archived one, ``None`` without.
    """
    account_id = select(Group.account_id).where(Group.id == project.group_id).scalar_subquery()
    return db.scalar(
        select(AccountingCostCenter).where(
            AccountingCostCenter.account_id == account_id,
            AccountingCostCenter.planning_project_id == project.id,
        )
    )


def project_code(db: Session, project: PlanningProject) -> str | None:
    """Reads the code of the cost center of a project, for the page of the project.

    :param db: Database session.
    :param project: The project.
    :return: The code, ``None`` without a cost center or with an archived one.
    """
    center = project_center(db, project)
    return center.code if center is not None and not center.archived else None


def track_project(db: Session, project: PlanningProject, tracked: bool) -> None:
    """Switches a project on or off as a cost center.

    Switching off deletes a cost center without entries and archives one with entries.

    :param db: Database session.
    :param project: The project.
    :param tracked: Whether the bookkeeping offers it.
    """
    account_id = db.scalar(select(Group.account_id).where(Group.id == project.group_id))
    lock_books(db, account_id)
    center = project_center(db, project)
    if tracked and center is None:
        codes = set(
            db.scalars(
                select(AccountingCostCenter.code).where(
                    AccountingCostCenter.account_id == account_id
                )
            )
        )
        create_cost_center(
            db,
            account_id,
            name=project.name,
            code=free_code(codes, project.name),
            project=project,
        )
    elif tracked:
        center.archived = False
    elif center is not None and find_cost_center(db, account_id, center.id).entries:
        center.archived = True
    elif center is not None:
        db.delete(center)
    db.flush()


# ---- list, change, delete ------------------------------------------------------------------


@dataclass(frozen=True)
class CenterRow:
    """A cost center with its use.

    :param entries: How many lines of entries, proposals and recurring entries, how many rules for
        transactions of the bank, expense claims and lines of a budget name it; then it can only be
        archived.
    """

    center: AccountingCostCenter
    entries: int

    @property
    def deletable(self) -> bool:
        """Tells whether it may be deleted.

        :return: ``False`` with entries or while its group or project exists.
        """
        return not (self.entries or self.center.group_id or self.center.planning_project_id)


def list_cost_centers(
    db: Session, account_id: uuid.UUID, only: uuid.UUID | None = None
) -> list[CenterRow]:
    """Lists the cost centers of the club.

    :param db: Database session.
    :param account_id: The account.
    :param only: Id of the one wanted.
    :return: Cost centers of groups, of projects and custom ones, each by name.
    """
    model = AccountingCostCenter
    counts = [
        select(func.count())
        .select_from(line)
        .where(line.cost_center_id == model.id)
        .correlate(model)
        .scalar_subquery()
        for line in (
            AccountingEntryLine,
            AccountingProposalLine,
            AccountingRecurringLine,
            AccountingBankRule,
            AccountingExpenseClaim,
            AccountingBudgetLine,
        )
    ]
    query = select(model, sum(counts[1:], counts[0])).where(model.account_id == account_id)
    if only is not None:
        query = query.where(model.id == only)
    order = case(
        (model.kind == CostCenterKind.GROUP, 0), (model.kind == CostCenterKind.PROJECT, 1), else_=2
    )
    return [
        CenterRow(center, entries)
        for center, entries in db.execute(query.order_by(order, model.name, model.code))
    ]


def find_cost_center(db: Session, account_id: uuid.UUID, center_id: uuid.UUID) -> CenterRow:
    """Loads a cost center of the club with its use.

    :param db: Database session.
    :param account_id: The account.
    :param center_id: Its id.
    :return: The cost center.
    :raises UnknownObjectError: When the club has none with this id.
    """
    rows = list_cost_centers(db, account_id, center_id)
    if not rows:
        raise UnknownObjectError
    return rows[0]


def update_cost_center(
    db: Session, account_id: uuid.UUID, center_id: uuid.UUID, changes: Mapping[str, Any]
) -> AccountingCostCenter:
    """Changes name, code or the archive mark of a cost center.

    :param db: Database session.
    :param account_id: The account.
    :param center_id: Its id.
    :param changes: New values by column name; what is left out stays.
    :return: The changed cost center, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For no name or a bad or taken code.
    """
    lock_books(db, account_id)
    center = find_cost_center(db, account_id, center_id).center
    if "name" in changes:
        center.name = clean_name(changes["name"], NAME_LENGTH)
    if "code" in changes and changes["code"].strip() != center.code:
        center.code = _clean_code(db, account_id, changes["code"], center.id)
    if "archived" in changes:
        center.archived = changes["archived"]
    db.flush()
    return center


def delete_cost_center(db: Session, account_id: uuid.UUID, center_id: uuid.UUID) -> None:
    """Deletes a cost center without entries that stands for no group and no project.

    :param db: Database session.
    :param account_id: The account.
    :param center_id: Its id.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it has to stay.
    """
    lock_books(db, account_id)
    row = find_cost_center(db, account_id, center_id)
    if not row.deletable:
        raise AccountingError(
            _("Diese Kostenstelle wird benutzt. Archiviere sie, statt sie zu löschen."),
            409,
            api_code="in_use",
        )
    db.delete(row.center)
    db.flush()
