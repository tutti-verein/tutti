# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers of the tests for the cash registers of an event (#698): a festival with members, and
registers that are counted, split and closed in one call."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_user
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.models import (
    CashCountKind,
    Group,
    GroupRole,
    Membership,
    PlanningCashRegister,
    PlanningProject,
    Role,
    RolePermission,
)
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import CASH, OWN, READ
from tutti.modules.organisation.service import Person

# The festival and the evening its registers are counted
FEST = date(2026, 5, 2)
EVENING = datetime(2026, 5, 2, 21, 30, tzinfo=UTC)


@dataclass
class Festival:
    """A project with one member who manages registers and two who only have their own tasks."""

    db: Session
    settings: Settings
    group: Group
    project: PlanningProject
    manager: Membership
    counter: Membership
    helper: Membership

    def context(self, membership: Membership, *, assistant: bool = False) -> GroupContext:
        """Builds the group context of one of the members.

        :param membership: The member.
        :param assistant: Whether an assistant asks for them.
        :return: The context.
        """
        rights = {each.permission for role in membership.roles for each in role.permissions}
        return GroupContext(
            self.group, membership.user, membership, frozenset(rights), assistant=assistant
        )

    def register(
        self,
        name: str = "Kasse Essen",
        *lines: cash.LineValues,
        people: tuple[Membership, ...] | None = None,
        **values: object,
    ) -> PlanningCashRegister:
        """Adds a register.

        :param name: Its name.
        :param lines: Kinds of income, none for one with the name of the register.
        :param people: Who is responsible, the counting member unless told otherwise.
        :param values: Further values of ``RegisterValues``.
        :return: The register, committed.
        """
        chosen = [Person(each.id) for each in ((self.counter,) if people is None else people)]
        register = cash.create_register(
            self.db,
            self.group,
            self.project,
            cash.RegisterValues(name, lines=lines, people=chosen, **values),  # type: ignore[arg-type]
        )
        self.db.commit()
        return register

    def count(
        self,
        register: PlanningCashRegister,
        kind: CashCountKind = CashCountKind.FINAL,
        pieces: Mapping[int, int] | None = None,
        count_id: uuid.UUID | None = None,
        **values: object,
    ) -> None:
        """Records a count of the counting member and commits.

        :param register: The register.
        :param kind: Change, taken out or end.
        :param pieces: How many of each note and coin; 10 × 50 € when left out.
        :param count_id: Count to correct, ``None`` for a new one.
        :param values: Further values of ``CountValues``.
        """
        values.setdefault("people", [Person(self.counter.id)])
        values.setdefault("counted_at", EVENING)
        cash.save_count(
            self.db,
            self.context(self.counter),
            register,
            cash.CountValues(kind, {5000: 10} if pieces is None else pieces, **values),  # type: ignore[arg-type]
            count_id,
        )
        self.db.commit()

    def confirm(self, register: PlanningCashRegister, *members: Membership) -> bool:
        """Confirms a register and commits.

        :param register: The register.
        :param members: Who confirms, the counting member and the manager when left out.
        :return: Whether it is closed afterwards.
        """
        closed = False
        for member in members or (self.counter, self.manager):
            closed = cash.confirm(
                self.db, self.context(member), self.settings, register, register.version
            )
            self.db.commit()
        return closed


def member_with(db: Session, group: Group, name: str, *permissions: str) -> Membership:
    """Adds a member whose only role holds exactly the given permissions.

    :param db: Database session, committed.
    :param group: The group.
    :param name: Display name.
    :param permissions: Permission keys.
    :return: The membership.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    membership = add_member(db, group, make_user(db, name), Role.MEMBER, extra_roles=())
    membership.roles = [role]
    db.commit()
    return membership


def make_festival(db: Session, settings: Settings, group: Group | None = None) -> Festival:
    """Creates a project with members around its registers.

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :param group: The group, a new one when left out.
    :return: The festival.
    """
    db.info[SETTINGS] = settings
    group = group or make_group(db, "beispiel", "Stadtkapelle Beispielstadt")
    if "organisation" not in group.enabled_modules:
        group.enabled_modules = [*group.enabled_modules, "organisation"]
    project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
    return Festival(
        db,
        settings,
        group,
        project,
        member_with(db, group, "Klara Kasse", READ, CASH, OWN),
        member_with(db, group, "Zacharias Zähler", OWN),
        member_with(db, group, "Hanna Helferin", OWN),
    )


def money(value: str) -> Decimal:
    """Reads an amount.

    :param value: The amount as text.
    :return: The amount.
    """
    return Decimal(value)
