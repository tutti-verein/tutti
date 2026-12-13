# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permission keys of the committee module ("Ausschuss", #590).

Reading is the read permission of the module (checked for every route by the registry). The
other rights are named here so later routes of the module (#590 and the issues of the milestone
"Ausschuss") import them from one place. Decisions of 11.12.2026: no right except
``ausschuss.eigene`` and ``ausschuss.satzung`` (#752, the regulations are for every member)
goes to the role "Mitglied", because the minutes are for the committee only;
the standard role "Ausschuss" (key ``committee``, #658) holds every right of the module,
confidential items and releasing the minutes included (a module role of the same name is
not possible, role names are unique per group); the board and the app admin see everything
anyway (decision of 26.11.2026, "Der Vorstand darf alles").
"""

from typing import Annotated

from fastapi import Depends, HTTPException, status

from tutti.access import (
    GroupContext,
    RequireApiPermission,
    RequireApiRight,
    RequirePermission,
    RequireRight,
)
from tutti.i18n import _

# Seeing meetings, agendas, minutes, decisions and tasks; the read permission of the module
READ = "ausschuss.lesen"
# Planning meetings, submitting topics, keeping the minutes
WRITE = "ausschuss.schreiben"
# Closing and reopening the minutes, deleting meetings
RELEASE = "ausschuss.freigeben"
# Seeing and writing confidential items (staff, minors, finances of single persons)
CONFIDENTIAL = "ausschuss.vertraulich"
# Maintaining templates, rubrics and the line-up in the administration
TEMPLATES = "ausschuss.vorlagen"
# Reading the regulations of the club (statute etc., #752): the versions in force and the earlier
# ones; for every member, the rest of the module stays closed to them
SATZUNG = "ausschuss.satzung"
# Seeing and ticking off one's own tasks from meetings, also without the read permission
OWN = "ausschuss.eigene"

CommitteeWriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiCommitteeWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
CommitteeReleaseAccess = Annotated[GroupContext, Depends(RequirePermission(RELEASE))]
ApiCommitteeReleaseAccess = Annotated[GroupContext, Depends(RequireApiPermission(RELEASE))]
# Setup pages and routes (templates, rubrics, line-up): reading is ``READ`` of the registry,
# writing needs ``TEMPLATES``
CommitteeTemplatesAccess = Annotated[GroupContext, Depends(RequirePermission(TEMPLATES))]
ApiCommitteeTemplatesAccess = Annotated[GroupContext, Depends(RequireApiPermission(TEMPLATES))]
# Own tasks (#597): a personal router, the registry checks the module switch only, so every route
# of it names its permission
CommitteeOwnAccess = Annotated[GroupContext, Depends(RequirePermission(OWN))]
ApiCommitteeOwnAccess = Annotated[GroupContext, Depends(RequireApiPermission(OWN))]


def can_read_bylaws(ctx: GroupContext) -> bool:
    """Tells whether the caller reads the regulations in force (#752).

    Whoever reads the module (``ausschuss.lesen``) reads them as well, and so does whoever
    maintains them (``ausschuss.vorlagen``).

    :param ctx: Group context of the request.
    :return: ``True`` with ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen``.
    """
    return ctx.can(SATZUNG) or ctx.can(READ) or ctx.can(TEMPLATES)


def can_maintain_bylaws(ctx: GroupContext) -> bool:
    """Tells whether the caller maintains the regulations and sees drafts (#752).

    :param ctx: Group context of the request.
    :return: ``True`` with ``ausschuss.vorlagen``.
    """
    return ctx.can(TEMPLATES)


# Reading pages of the regulations (#752, part 3): the same rule for the web, 403 without
BylawReadAccess = Annotated[GroupContext, Depends(RequireRight(SATZUNG, can_read_bylaws))]
# Reading the regulations: any of three rights (``can_read_bylaws``); ``ausschuss.satzung`` names
# the route, the registry checks the module switch only
ApiBylawReadAccess = Annotated[GroupContext, Depends(RequireApiRight(SATZUNG, can_read_bylaws))]
# Maintaining the regulations (write routes, drafts): ``ausschuss.vorlagen``
ApiBylawWriteAccess = ApiCommitteeTemplatesAccess


def own_confidential_visible(ctx: GroupContext) -> bool:
    """Tells whether the member's own tasks of confidential items may leave (#602).

    The member sees them as the one responsible, also without ``ausschuss.vertraulich``; an AI
    assistant acting for them never does, so its answers hold nothing confidential.

    :param ctx: Group context of the request.
    :return: ``False`` for a call through the MCP server.
    """
    return not ctx.assistant


def refuse_assistant(ctx: GroupContext, action: str) -> None:
    """Refuses what an AI assistant never does: closing minutes and sending mail (#602).

    Decision of the issue: closing, signing and reopening minutes and sending the agenda or the
    minutes to the committee stay with the member in Tutti itself, so what an assistant prepared is
    read by a person before it becomes final or leaves the house. The check sits in the API, so it
    holds for the tools of the MCP server and for ``call_api`` alike.

    :param ctx: Group context of the request.
    :param action: What was asked, as the message names it (``Das Abschließen des Protokolls``).
    :raises HTTPException: 403 with a message for a call through the MCP server.
    """
    if not ctx.assistant:
        return
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        _(
            "{action} ist über einen KI-Assistenten nicht möglich. Bitte direkt in Tutti erledigen."
        ).format(action=action),
    )
