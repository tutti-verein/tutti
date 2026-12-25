# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permissions and entrances for the routes of the organisation module.

Reading is the read permission of the module (checked for every route by the registry). Writing
projects, work packages, tasks, milestones and checklists and maintaining templates (#448) need
their own permission. "Meine Aufgaben" (#444) has a permission of its own that works without the
read permission: a member sees and ticks off the tasks assigned to them, not the whole plan.
Decisions of 05.12.2026 (#441): the role "Mitglied" holds both reading and the own tasks, the
module role is called "Organisation", and every right applies to the whole group (no project
teams yet). Notes and documents (#449) follow reading and writing; phone, email and note of the
contacts and maintaining the contacts need ``organisation.helfer`` (decision of 05.12.2026, like
the card index of helpers #542), linking a contact to a project ``organisation.schreiben``.
The shift plan (#541) is read with the read permission (names only); setting it up and assigning
people needs ``organisation.schichten``, independent of writing the rest of the project
(decision of 05.12.2026). Whoever assigns without ``organisation.helfer`` sees names, no phone
numbers or notes.
Feedback of an event (#620, decisions of 08.12.2026): everybody who may read the plans or works in
the project (lead, responsible for a task, package or checklist item, assigned to a shift) notes
entries and sees and changes their own; evaluating all entries of a project (status, merging,
export, turning one into a change of the template) needs ``organisation.feedback`` or the lead of
that project. Confirming the change of the template needs ``organisation.vorlagen``. The routes
of the feedback are personal routes: ``RequireFeedbackAccess`` lets through the read permission or
the own tasks (``organisation.eigene``), the rules per project live in ``feedback.py``
(``may_capture``, ``may_evaluate``).
The cash registers of an event (#698) hold amounts, which plain members never see: setting them up,
seeing all of them and opening a closed one again need ``organisation.kasse``. Whoever is
responsible for a register or counted it records counts and expenses there and confirms it with the
own tasks alone; the rule per register is ``cash.may_see``.
The slips of the list to bring (#608) are printed with ``organisation.helfer`` like the pledges
are kept; their templates in the setup need ``organisation.vorlagen``.
"""

from typing import Annotated

from fastapi import Depends, HTTPException, status

from tutti.access import (
    ApiGroupAccess,
    GroupAccess,
    GroupContext,
    RequireAnyPermission,
    RequireApiPermission,
    RequirePermission,
)

READ = "organisation.lesen"
WRITE = "organisation.schreiben"
# Maintaining the templates for recurring events (#448)
TEMPLATES = "organisation.vorlagen"
# Seeing and ticking off the tasks assigned to oneself (#444), also without the read permission
OWN = "organisation.eigene"
# Personal data of third parties (#449): phone, email and note of the contacts and maintaining
# them; the card index of helpers and their requests (#542) use it as well
HELPERS = "organisation.helfer"
# Setting up the shift plan and assigning people to shifts (#541), without the right to write
SHIFTS = "organisation.schichten"
# Evaluating the feedback of all projects (#620); the lead of a project may do so in it anyway
FEEDBACK = "organisation.feedback"
# Setting up the cash registers of events and seeing all of them (#698); who is responsible for a
# register or counted it sees that one with the own tasks
CASH = "organisation.kasse"

OrganisationWriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiOrganisationWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
OrganisationTemplatesAccess = Annotated[GroupContext, Depends(RequirePermission(TEMPLATES))]
ApiOrganisationTemplatesAccess = Annotated[GroupContext, Depends(RequireApiPermission(TEMPLATES))]
OrganisationOwnAccess = Annotated[GroupContext, Depends(RequirePermission(OWN))]
ApiOrganisationOwnAccess = Annotated[GroupContext, Depends(RequireApiPermission(OWN))]
OrganisationHelpersAccess = Annotated[GroupContext, Depends(RequirePermission(HELPERS))]
ApiOrganisationHelpersAccess = Annotated[GroupContext, Depends(RequireApiPermission(HELPERS))]
OrganisationShiftsAccess = Annotated[GroupContext, Depends(RequirePermission(SHIFTS))]
ApiOrganisationShiftsAccess = Annotated[GroupContext, Depends(RequireApiPermission(SHIFTS))]


class RequireFeedbackAccess(RequirePermission):
    """Lets through members who may note feedback in some project (#620).

    Reading the plans (``organisation.lesen``) allows it in every project; the own tasks
    (``organisation.eigene``) in the projects one works in, which the route checks with
    ``feedback.may_capture`` once it has loaded the project.
    """

    def __init__(self) -> None:
        """Names the read permission; the own tasks count as well."""
        super().__init__(READ)

    def __call__(self, context: GroupAccess) -> GroupContext:
        """Checks the permissions of the group context.

        :param context: Group context of the request.
        :return: The same context with the read permission or the own tasks.
        :raises HTTPException: 403 with neither.
        """
        if not (context.can(READ) or context.can(OWN)):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireApiFeedbackAccess(RequireApiPermission):
    """Like ``RequireFeedbackAccess`` for API routes, the group context comes from the token."""

    def __init__(self) -> None:
        """Names the read permission; the own tasks count as well."""
        super().__init__(READ)

    def __call__(self, context: ApiGroupAccess) -> GroupContext:  # type: ignore[override]
        """Checks the permissions of the group context.

        :param context: Group context of the API request.
        :return: The same context with the read permission or the own tasks.
        :raises HTTPException: 403 with neither.
        """
        if not (context.can(READ) or context.can(OWN)):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireCashAccess(RequirePermission):
    """Lets through members who may see some cash register (#698).

    ``organisation.kasse`` shows all of them; the own tasks (``organisation.eigene``) only those one
    works at, which the route checks with ``cash.may_see`` once it has loaded the register.
    """

    def __init__(self) -> None:
        """Names the permission for the registers; the own tasks count as well."""
        super().__init__(CASH)

    def __call__(self, context: GroupAccess) -> GroupContext:
        """Checks the permissions of the group context.

        :param context: Group context of the request.
        :return: The same context with the right for the registers or the own tasks.
        :raises HTTPException: 403 with neither.
        """
        if not (context.can(CASH) or context.can(OWN)):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


class RequireApiCashAccess(RequireApiPermission):
    """Like ``RequireCashAccess`` for API routes, the group context comes from the token."""

    def __init__(self) -> None:
        """Names the permission for the registers; the own tasks count as well."""
        super().__init__(CASH)

    def __call__(self, context: ApiGroupAccess) -> GroupContext:  # type: ignore[override]
        """Checks the permissions of the group context.

        :param context: Group context of the API request.
        :return: The same context with the right for the registers or the own tasks.
        :raises HTTPException: 403 with neither.
        """
        if not (context.can(CASH) or context.can(OWN)):
            raise HTTPException(status.HTTP_403_FORBIDDEN)
        return context


OrganisationCashAccess = Annotated[GroupContext, Depends(RequireCashAccess())]
ApiOrganisationCashAccess = Annotated[GroupContext, Depends(RequireApiCashAccess())]
OrganisationCashSetupAccess = Annotated[GroupContext, Depends(RequirePermission(CASH))]
ApiOrganisationCashSetupAccess = Annotated[GroupContext, Depends(RequireApiPermission(CASH))]
OrganisationFeedbackAccess = Annotated[GroupContext, Depends(RequireFeedbackAccess())]
ApiOrganisationFeedbackAccess = Annotated[GroupContext, Depends(RequireApiFeedbackAccess())]


# The page "Druckvorlagen" (#607, #608): texts of the info sheets need ``SHIFTS``, the slip
# templates of the list to bring ``TEMPLATES``; the page shows each section to its holders
OrganisationPrintTemplatesAccess = Annotated[
    GroupContext, Depends(RequireAnyPermission(SHIFTS, TEMPLATES))
]
