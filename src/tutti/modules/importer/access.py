# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entrances for the routes of the import assistant.

Every route of the module needs the permission to use it; there is no read-only part.
"""

from typing import Annotated

from fastapi import Depends

from tutti.access import GroupContext, RequireApiPermission, RequirePermission

USE = "import.verwenden"

ImportAccess = Annotated[GroupContext, Depends(RequirePermission(USE))]
ApiImportAccess = Annotated[GroupContext, Depends(RequireApiPermission(USE))]
