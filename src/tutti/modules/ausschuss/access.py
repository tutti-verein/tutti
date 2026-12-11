# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permission keys of the committee module ("Ausschuss", #590).

Reading is the read permission of the module (checked for every route by the registry). The
other rights are named here so later routes of the module (#590 and the issues of the milestone
"Ausschuss") import them from one place. Decisions of 11.12.2026: no right except
``ausschuss.eigene`` goes to the role "Mitglied", because the minutes are for the committee only;
the standard role "Ausschuss" (key ``committee``, #658) holds every right of the module,
confidential items and releasing the minutes included (a module role of the same name is
not possible, role names are unique per group); the board and the app admin see everything
anyway (decision of 26.11.2026, "Der Vorstand darf alles").
"""

from typing import Annotated

from fastapi import Depends

from tutti.access import GroupContext, RequireApiPermission, RequirePermission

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
# Seeing and ticking off one's own tasks from meetings, also without the read permission
OWN = "ausschuss.eigene"

CommitteeWriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
ApiCommitteeWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
CommitteeReleaseAccess = Annotated[GroupContext, Depends(RequirePermission(RELEASE))]
ApiCommitteeReleaseAccess = Annotated[GroupContext, Depends(RequireApiPermission(RELEASE))]
