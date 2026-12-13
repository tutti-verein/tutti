# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds the module that answers for projects and for the minutes of a request (#772).

The one rule for "which module may be asked": the group has the module on, it announces the
interface and the member holds its permission. Both directions ask it, so they never drift apart.
A module that is off or a missing permission gives ``None`` and the caller shows nothing, never an
error.
"""

import uuid

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.modules import enabled_modules
from tutti.project_links.kinds import (
    ProjectDiscussion,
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
