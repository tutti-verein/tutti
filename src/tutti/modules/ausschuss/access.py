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

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

# refuse_assistant moved to tutti.access (core must not import module code); re-exported here
from tutti.access import (
    ApiGroupAccess,
    GroupAccess,
    GroupContext,
    RequireAnyApiPermission,
    RequireApiPermission,
    RequireApiRight,
    RequirePermission,
    RequireRight,
    context_again,
)
from tutti.access import refuse_assistant as refuse_assistant  # noqa: PLC0414  (re-export)
from tutti.change_seq import lock_groups
from tutti.db import DbSession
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

# Methods of requests that only read
READING_METHODS = ("GET", "HEAD")


def _lock_for_change(request: Request, db: Session, ctx: GroupContext) -> None:
    """Locks the group before a request that changes something loads the objects it is about.

    Every change of the committee locks the group before it writes (``events``). Taking the lock
    here already means that the loaders (``loading``) read the objects as the request a moment
    earlier left them: one deleted or made confidential in between is not found, exactly as if the
    two had come one after the other (#1200).

    :param request: Current request; one that only reads locks nothing.
    :param db: Database session of the request.
    :param ctx: Group context of the request.
    """
    if request.method not in READING_METHODS:
        lock_groups(db, [ctx.group.id])


class RequireToChange(RequirePermission):
    """Like ``RequirePermission``, and locks the group for a request that changes something.

    It has to come before the objects of the path in the parameters of a route.
    """

    def __call__(  # type: ignore[override]
        self, request: Request, db: DbSession, context: GroupAccess
    ) -> GroupContext:
        """Checks the permission, then locks the group.

        :param request: Current request.
        :param db: Database session of the request.
        :param context: Group context of the request.
        :return: The same context when the permission is granted.
        :raises HTTPException: 403 when it is not.
        """
        super().__call__(context)
        _lock_for_change(request, db, context)
        return context


class RequireApiToChange(RequireApiPermission):
    """Like ``RequireToChange`` for API routes, the group context comes from the token."""

    def __call__(  # type: ignore[override]
        self, request: Request, db: DbSession, context: ApiGroupAccess
    ) -> GroupContext:
        """Checks the permission, then locks the group.

        :param request: Current request.
        :param db: Database session of the request.
        :param context: Group context of the API request.
        :return: The same context when the permission is granted.
        :raises HTTPException: 403 when it is not.
        """
        super().__call__(context)
        _lock_for_change(request, db, context)
        return context


class RequireAnyApiToChange(RequireAnyApiPermission):
    """Like ``RequireApiToChange``, but any of several permissions opens the route (#1449).

    The route checks itself which permission a field needs.
    """

    def __call__(  # type: ignore[override]
        self, request: Request, db: DbSession, context: ApiGroupAccess
    ) -> GroupContext:
        """Checks the permissions, then locks the group.

        :param request: Current request.
        :param db: Database session of the request.
        :param context: Group context of the API request.
        :return: The same context when one of the permissions is granted.
        :raises HTTPException: 403 when none is.
        """
        super().__call__(context)
        _lock_for_change(request, db, context)
        return context


def hold_after_upload(request: Request, db: Session, ctx: GroupContext) -> GroupContext:
    """Locks the group once the files of an upload are ready, and checks the right once more.

    Reading the files may have taken a while. A right taken away meanwhile counts, like in a
    request that comes a moment later (#1227).

    :param request: Current request.
    :param db: Database session of the request; the stored files go again when it does not commit.
    :param ctx: Group context from the beginning of the request.
    :return: The context as it is now, for every further right the upload needs.
    :raises HTTPException: 403 without the right to write or in a read-only account, 404 when the
        user is no longer a member.
    """
    _lock_for_change(request, db, ctx)
    return RequirePermission(WRITE)(context_again(request, db, ctx))


def require_confidential(ctx: GroupContext, confidential: bool) -> None:
    """Checks that only a caller with the right marks the original confidential.

    :param ctx: Group context of the request.
    :param confidential: The flag as sent.
    :raises HTTPException: 403 when it is set without ``ausschuss.vertraulich``.
    """
    if confidential and not ctx.can(CONFIDENTIAL):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Für vertrauliche Dokumente fehlt das Recht.")
        )


CommitteeWriteAccess = Annotated[GroupContext, Depends(RequireToChange(WRITE))]
ApiCommitteeWriteAccess = Annotated[GroupContext, Depends(RequireApiToChange(WRITE))]
CommitteeReleaseAccess = Annotated[GroupContext, Depends(RequireToChange(RELEASE))]
ApiCommitteeReleaseAccess = Annotated[GroupContext, Depends(RequireApiToChange(RELEASE))]
# Sending the agenda or the minutes: without the lock, the mail server may take its time and
# nobody else of the group could save anything until it is done
CommitteeSendAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiCommitteeSendAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
# Uploading: without the lock as well, reading a file and drawing its preview takes a while. The
# routes lock when the files are ready (``hold_after_upload``) and load what they belong to once
# more (#1227)
CommitteeUploadAccess = CommitteeSendAccess
ApiCommitteeUploadAccess = ApiCommitteeSendAccess
# Setup pages and routes (templates, rubrics, line-up): reading is ``READ`` of the registry,
# writing needs ``TEMPLATES``
CommitteeTemplatesAccess = Annotated[GroupContext, Depends(RequireToChange(TEMPLATES))]
ApiCommitteeTemplatesAccess = Annotated[GroupContext, Depends(RequireApiToChange(TEMPLATES))]
# Changing a meeting: its rules of procedure need ``TEMPLATES`` like the rules of a template, every
# other field ``WRITE`` (decision of 30.12.2026, #1449)
ApiCommitteeMeetingAccess = Annotated[
    GroupContext, Depends(RequireAnyApiToChange(WRITE, TEMPLATES))
]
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
