# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permissions and entrances for the routes of the inventory.

Reading is the read permission of the module (checked for every route by the registry). Writing,
issuing items and sharing the inventory with other groups (#227) need their own permission. On a
shared item the grant limits these further (``sharing.allowed_permissions``). "Meine Ausrüstung"
(#210) has a permission of its own that works without the read permission: a member sees what
was issued to them, not the stock.
"""

from typing import Annotated

from fastapi import Depends

from tutti.access import GroupContext, RequireApiPermission, RequirePermission

READ = "inventar.lesen"
WRITE = "inventar.schreiben"
ISSUE = "inventar.ausgeben"
# Granting other groups of the account access to the inventory (#227)
SHARE = "inventar.freigeben"
# Seeing the items issued to oneself (#210); not for members by default, a club whose members
# use the app grants it to the role "Mitglied" itself
OWN = "inventar.eigene"

InventoryWriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiInventoryWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
# Issuing and taking back several items by scan (#219)
InventoryIssueAccess = Annotated[GroupContext, Depends(RequirePermission(ISSUE))]
ApiInventoryIssueAccess = Annotated[GroupContext, Depends(RequireApiPermission(ISSUE))]
InventoryShareAccess = Annotated[GroupContext, Depends(RequirePermission(SHARE))]
ApiInventoryShareAccess = Annotated[GroupContext, Depends(RequireApiPermission(SHARE))]
InventoryOwnAccess = Annotated[GroupContext, Depends(RequirePermission(OWN))]
ApiInventoryOwnAccess = Annotated[GroupContext, Depends(RequireApiPermission(OWN))]
