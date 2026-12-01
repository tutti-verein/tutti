# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entrances for routes of the module "Noten" that change something.

They name the permission of the module; which roles hold it is the business of the group.
"""

from typing import Annotated

from fastapi import Depends

from tutti.access import GroupContext, RequireApiPermission, RequirePermission

WRITE = "noten.schreiben"

WriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
