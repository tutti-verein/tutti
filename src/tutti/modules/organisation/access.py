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
"""

from typing import Annotated

from fastapi import Depends

from tutti.access import GroupContext, RequireApiPermission, RequirePermission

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
