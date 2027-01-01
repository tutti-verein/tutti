# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds the module that answers for projects and for the minutes of a request (#772).

The one rule for "which module may be asked": the group has the module on, it announces the
interface and the member holds its permission. Both directions ask it, so they never drift apart.
A module that is off or a missing permission gives ``None`` and the caller shows nothing, never an
error.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.access import GroupContext, may_in_group
from tutti.models import Group
from tutti.modules import MODULES, enabled_modules, module_enabled
from tutti.modules.leading import leading_group
from tutti.project_links.kinds import (
    ProjectCosts,
    ProjectDiscussion,
    ProjectLetter,
    ProjectLinkProvider,
)


def project_provider(ctx: GroupContext) -> ProjectLinkProvider | None:
    """Finds the provider of projects the member may use in the group of the request.

    :param ctx: Group, user and permissions of the request.
    :return: The provider of the first enabled module that announces one, ``None`` when there is
        none or the member lacks its permission.
    """
    for module in enabled_modules(ctx.group):
        provider = module.project_links
        if provider is not None and ctx.can(provider.permission):
            return provider
    return None


def projects_announced(ctx: GroupContext) -> bool:
    """Tells whether a module of the group announces projects at all, whoever asks.

    :param ctx: Group of the request.
    :return: ``True`` when an enabled module has a provider; the caller tells "no right" from
        "module off" with it.
    """
    return any(module.project_links is not None for module in enabled_modules(ctx.group))


def discussions(db: Session, ctx: GroupContext, project_id: uuid.UUID) -> list[ProjectDiscussion]:
    """Lists where the minutes of the group dealt with a project.

    :param db: Database session.
    :param ctx: Group, user and permissions of the request.
    :param project_id: The project, of the group.
    :return: The places, the newest meeting first; empty while the committee is off or the member
        may not read it.
    """
    found: list[ProjectDiscussion] = []
    for module in enabled_modules(ctx.group):
        source = module.project_discussions
        if source is not None and ctx.can(source.permission):
            found.extend(source.discussed(db, ctx, project_id))
    return sorted(found, key=lambda entry: entry.day, reverse=True)


def discussions_visible(ctx: GroupContext) -> bool:
    """Tells whether the member may see where the minutes dealt with a project.

    :param ctx: Group context of the request.
    :return: ``True`` when an enabled module announces a source and the member holds its
        permission; the page of a project leaves its section out otherwise.
    """
    return any(
        module.project_discussions is not None and ctx.can(module.project_discussions.permission)
        for module in enabled_modules(ctx.group)
    )


def letters_of(db: Session, ctx: GroupContext, project_id: uuid.UUID) -> list[ProjectLetter] | None:
    """Lists the letters of the committee that belong to a project (#1433).

    :param db: Database session.
    :param ctx: Group, user and permissions of the request.
    :param project_id: The project, of the group.
    :return: The letters, drafts first; ``None`` while the committee is off or the member may not
        read it.
    """
    for module in enabled_modules(ctx.group):
        source = module.project_letters
        if source is not None and ctx.can(source.permission):
            return source.letters(db, ctx, project_id)
    return None


def _books(db: Session, group: Group) -> tuple[ProjectCosts, Group] | None:
    """Finds the bookkeeping of the club of a group and who leads it.

    :param db: Database session.
    :param group: Any group of the club.
    :return: Interface of the module and the leading group, ``None`` while no group of the club
        has it on.
    """
    for module in MODULES:
        if module.project_costs is None:
            continue
        # A group stays the leading one while it has the module off
        leader = leading_group(db, group, module.key)
        if leader is not None and module_enabled(leader, module.key):
            return module.project_costs, leader
    return None


def project_costs(db: Session, group: Group) -> ProjectCosts | None:
    """Finds the bookkeeping the projects of a group can be a cost center of.

    :param db: Database session.
    :param group: Group of the project.
    :return: The interface of the module, ``None`` while no group of the club has it on.
    """
    books = _books(db, group)
    return books[0] if books is not None else None


@dataclass(frozen=True)
class BudgetAccess:
    """What a member may do with the budgets of the projects of their group (#701).

    :param costs: The interface of the bookkeeping.
    :param plan_url: Page to plan them on, empty for who may only look.
    """

    costs: ProjectCosts
    plan_url: str


def budget_access(db: Session, ctx: GroupContext) -> BudgetAccess | None:
    """Tells whether a member may see what the projects of the group were planned to cost.

    The right is asked in the group that leads the books, which may be another one.

    :param db: Database session.
    :param ctx: Group, user and permissions of the request.
    :return: The access, ``None`` without the right or while no group of the club has the
        bookkeeping on.
    """
    books = _books(db, ctx.group)
    if books is None:
        return None
    costs, leader = books

    def may(permission: str) -> bool:
        """Asks for a permission in the leading group.

        :param permission: Its key.
        :return: Whether the member holds it; ``False`` for somebody who is no member there.
        """
        if leader.id == ctx.group.id:
            return ctx.can(permission)
        return may_in_group(db, ctx.user, leader, permission, assistant=ctx.assistant)

    if not any(may(permission) for permission in costs.budget_permissions):
        return None
    plan = may(costs.plan_permission)
    return BudgetAccess(costs, f"/g/{leader.slug}{costs.plan_path}" if plan else "")
