# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permission catalog: what a role of a group can grant.

A permission is a key of the form ``<area>.<action>``. The core owns ``gruppe.verwalten``; every
module announces its own through ``ModuleSpec.permissions`` and the core knows nothing about what
they protect. The standard roles every group starts with are derived from the catalog, see
``tutti.groups.roles``: "Mitglied" holds the permissions marked ``for_members``, "Vorstand" holds
every permission, "Ausschuss" every permission except the core ones (``gruppe.*``), and each module
brings roles for its own work (``ModuleSpec.roles``, usually one with every permission, e.g.
"Notenwart" for the score archive, "Inventarwart" for the inventory, "Organisation" for projects and
events).

``access.py`` is the only place that asks ``GroupContext.can``; routes and templates name the
permission they need and never a role.
"""

from dataclasses import dataclass

from tutti.i18n import _l

GROUP_ADMIN = "gruppe.verwalten"
# Whoever holds it is an owner of the group: they manage roles and who holds them. The group
# must always keep at least one member with it, so nobody can lock the group out.
ROLES_ADMIN = "gruppe.rollen"
# Opens the change log of the whole group (#1458). It replaces no right of a module: an entry shows
# only for who may read the history of its object
LOG_READ = "gruppe.protokoll"


@dataclass(frozen=True)
class Permission:
    """One grantable permission.

    :param key: stable identifier stored in the database, ``<area>.<action>``
    :param label: short text for the role administration
    :param for_members: whether the standard member role holds it: read access, never write, except
        ticking off one's own tasks (``organisation.eigene``, #441)
    :param personal: whether it only concerns the member's own things (seeing the own issued
        equipment, ticking off the own tasks), so it is no right to write in the module (#666)
    :param assistant_blocked: whether an AI assistant never holds it, whatever the member holds:
        calls through the MCP server are made without it (``access.load_group_context``), because
        what the server delivers goes to the provider of the model (#602)
    :param for_committee: whether the standard role "Ausschuss" holds it. Almost every permission
        goes to the committee (#658); a module that keeps part of its rights from it (the member
        records give it reading only, #708) sets ``False``
    :param for_every_role: whether every standard role holds it, not only "Mitglied": a personal
        right that each linked member needs whatever level or module role they hold (the editor
        replaces "Mitglied", so "Notenwart" would lack it otherwise; ``mitglieder.selbst``, #715)
    """

    key: str
    label: str
    for_members: bool = False
    personal: bool = False
    assistant_blocked: bool = False
    for_committee: bool = True
    for_every_role: bool = False


CORE_PERMISSIONS = (
    Permission(GROUP_ADMIN, _l("Gruppe verwalten (Einstellungen, Mitglieder, Verbrauch)")),
    Permission(ROLES_ADMIN, _l("Rollen und Rechte verwalten (Besitzer der Gruppe)")),
    Permission(LOG_READ, _l("Änderungsprotokoll der Gruppe ansehen")),
)
