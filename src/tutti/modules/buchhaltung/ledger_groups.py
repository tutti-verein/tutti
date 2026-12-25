# SPDX-License-Identifier: AGPL-3.0-or-later
"""Groups of ledger accounts, e.g. "Noten und Instrumente" (#701).

They give the chart of accounts an order people understand: the budget may be planned per group,
and the report for the assembly (#703) lists income and expenses by them. The shipped chart brings a
set of groups, a club changes them freely. A group is either for income or for expenses, and an
account belongs to at most one of its own side (``side_of``). Money accounts and what only passes
through belong to none. Nothing here commits, the caller has checked the rights.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from tutti.i18n import _
from tutti.models import (
    AccountingBudgetLine,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    EntryDirection,
    LedgerKind,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.charts import ChartGroup
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import clean_name, lock_books

# Longest name of a group, as the column holds it
NAME_LENGTH = 100
# Far more than a report can show in a readable way
MAX_GROUPS = 100
# The two sides of a budget and of a report, in the order they are shown
SIDES = (EntryDirection.IN, EntryDirection.OUT)


def side_of(kind: LedgerKind) -> EntryDirection | None:
    """Tells on which side of a budget or report a ledger account stands.

    :param kind: Kind of the account.
    :return: Income or expenses; ``None`` for money accounts and what only passes through.
    """
    if kind == LedgerKind.INCOME:
        return EntryDirection.IN
    if kind in {LedgerKind.EXPENSE, LedgerKind.ASSET, LedgerKind.TAX}:
        return EntryDirection.OUT
    return None


@dataclass(frozen=True)
class GroupRow:
    """A group with its use.

    :param ledgers: How many ledger accounts belong to it, archived ones included.
    :param budget_lines: How many plans name it; with any it cannot be deleted.
    """

    group: AccountingLedgerGroup
    ledgers: int
    budget_lines: int


def list_groups(
    db: Session, account_id: uuid.UUID, only: uuid.UUID | None = None
) -> list[GroupRow]:
    """Lists the groups of the club.

    :param db: Database session.
    :param account_id: The account.
    :param only: Id of the one wanted.
    :return: Groups for income, then those for expenses, each in their order.
    """
    model = AccountingLedgerGroup
    counts = [
        select(func.count())
        .select_from(user)
        .where(user.ledger_group_id == model.id)
        .correlate(model)
        .scalar_subquery()
        for user in (AccountingLedgerAccount, AccountingBudgetLine)
    ]
    query = select(model, *counts).where(model.account_id == account_id)
    if only is not None:
        query = query.where(model.id == only)
    first = case((model.direction == EntryDirection.IN, 0), else_=1)
    return [
        GroupRow(group, ledgers, lines)
        for group, ledgers, lines in db.execute(query.order_by(first, model.position, model.name))
    ]


def find_group(db: Session, account_id: uuid.UUID, group_id: uuid.UUID) -> GroupRow:
    """Loads a group of the club with its use.

    :param db: Database session.
    :param account_id: The account.
    :param group_id: Its id.
    :return: The group.
    :raises UnknownObjectError: When the club has none with this id.
    """
    rows = list_groups(db, account_id, group_id)
    if not rows:
        raise UnknownObjectError
    return rows[0]


def check_group(
    db: Session, account_id: uuid.UUID, group_id: uuid.UUID | None, kind: LedgerKind
) -> None:
    """Checks the group chosen for a ledger account.

    :param db: Database session.
    :param account_id: The account.
    :param group_id: The group, ``None`` for none.
    :param kind: Kind of the ledger account.
    :raises AccountingError: When the club has no such group or it is for the other side.
    """
    if group_id is None:
        return
    group = db.get(AccountingLedgerGroup, group_id)
    if group is None or group.account_id != account_id:
        raise AccountingError(_("Diese Kontengruppe gibt es nicht."), field="ledger_group_id")
    if group.direction != side_of(kind):
        raise AccountingError(
            _("Diese Kontengruppe passt nicht zur Art des Kontos."), field="ledger_group_id"
        )


def _free_name(
    db: Session,
    account_id: uuid.UUID,
    direction: EntryDirection,
    name: str,
    group_id: uuid.UUID | None = None,
) -> str:
    """Checks the name of a group.

    :param db: Database session.
    :param account_id: The account.
    :param direction: Side of the group.
    :param name: Name as entered.
    :param group_id: The group that keeps its name, ``None`` for a new one.
    :return: The name without blanks around it.
    :raises AccountingError: When it is empty, too long or taken on this side, whatever its case.
    """
    name = clean_name(name, NAME_LENGTH)
    model = AccountingLedgerGroup
    query = select(model.id).where(
        model.account_id == account_id,
        model.direction == direction,
        func.lower(model.name) == name.lower(),
    )
    if group_id is not None:
        query = query.where(model.id != group_id)
    if db.scalar(query.limit(1)) is not None:
        raise AccountingError(
            _("Die Kontengruppe „%(name)s“ gibt es schon.") % {"name": name},
            409,
            "name",
            api_code="already_exists",
        )
    return name


def create_group(
    db: Session, account_id: uuid.UUID, *, name: str, direction: EntryDirection
) -> AccountingLedgerGroup:
    """Adds a group as the last one of its side.

    :param db: Database session.
    :param account_id: The account.
    :param name: Name, unique on its side.
    :param direction: For income or for expenses.
    :return: The new group, flushed.
    :raises AccountingError: For a bad or taken name or a transfer as the side.
    """
    lock_books(db, account_id)
    if direction not in SIDES:
        raise AccountingError(
            _("Eine Kontengruppe ist für Einnahmen oder für Ausgaben."), field="direction"
        )
    name = _free_name(db, account_id, direction, name)
    rows = list_groups(db, account_id)
    if len(rows) >= MAX_GROUPS:
        raise AccountingError(
            _("Mehr als %(num)s Kontengruppen sind nicht möglich.") % {"num": MAX_GROUPS},
            409,
            api_code="limit_reached",
        )
    last = max((row.group.position for row in rows if row.group.direction == direction), default=0)
    group = AccountingLedgerGroup(
        account_id=account_id, name=name, direction=direction, position=last + 1
    )
    db.add(group)
    db.flush()
    return group


def update_group(
    db: Session, account_id: uuid.UUID, group_id: uuid.UUID, changes: Mapping[str, Any]
) -> AccountingLedgerGroup:
    """Renames a group or moves it to another place.

    :param db: Database session.
    :param account_id: The account.
    :param group_id: Its id.
    :param changes: ``name`` and ``position`` (from 1, beyond the last means the last); what is
        left out stays. The side of a group is fixed.
    :return: The changed group, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad or taken name.
    """
    lock_books(db, account_id)
    group = find_group(db, account_id, group_id).group
    if "name" in changes:
        group.name = _free_name(db, account_id, group.direction, changes["name"], group.id)
    if "position" in changes:
        others = [
            row.group
            for row in list_groups(db, account_id)
            if row.group.direction == group.direction and row.group.id != group.id
        ]
        others.insert(max(0, changes["position"] - 1), group)
        for place, row in enumerate(others, start=1):
            row.position = place
    db.flush()
    return group


def delete_group(db: Session, account_id: uuid.UUID, group_id: uuid.UUID) -> None:
    """Deletes a group; its ledger accounts stay without one.

    :param db: Database session.
    :param account_id: The account.
    :param group_id: Its id.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When a budget is planned for it.
    """
    lock_books(db, account_id)
    row = find_group(db, account_id, group_id)
    if row.budget_lines:
        raise AccountingError(
            _("Für diese Kontengruppe gibt es Planwerte im Budget. Lösche sie dort zuerst."),
            409,
            api_code="in_use",
        )
    # Through the session, so every account gets its change number for the app
    for ledger in db.scalars(
        select(AccountingLedgerAccount).where(AccountingLedgerAccount.ledger_group_id == group_id)
    ):
        ledger.ledger_group_id = None
    db.flush()
    db.delete(row.group)
    db.flush()


def groups_for_chart(
    db: Session, account_id: uuid.UUID, wanted: tuple[ChartGroup, ...]
) -> tuple[dict[tuple[EntryDirection, str], uuid.UUID], bool]:
    """Finds the groups of a shipped chart in the books, and creates them in books without any.

    A club that has groups already has made its own order: nothing is added to it.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param wanted: Groups of the chart in their order.
    :return: Id by side and name, and whether the groups were created now.
    """
    present = [row.group for row in list_groups(db, account_id)]
    created = not present
    if created:
        places = dict.fromkeys(SIDES, 0)
        for group in wanted:
            places[group.direction] += 1
            present.append(
                AccountingLedgerGroup(
                    account_id=account_id,
                    name=group.name,
                    direction=group.direction,
                    position=places[group.direction],
                )
            )
        db.add_all(present)
        db.flush()
    return {(group.direction, group.name): group.id for group in present}, created
