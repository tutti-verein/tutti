# SPDX-License-Identifier: AGPL-3.0-or-later
"""Way back from the app administration to the group it was opened from (#475).

The app administration lives outside every group. Its sidebar starts with a link back, like the
group administration. The link "App-Verwaltung" in the sidebar of a group passes the group along
(``/admin?from=<slug>``), the session keeps its id, and ``/admin/back`` leads there again. The
route side lives in ``admin/app_routes.py``, the label of the link comes from ``back_label`` (a
template global, see ``templating.py``).
"""

import uuid
from collections.abc import MutableMapping
from typing import Any

from starlette.requests import Request

from tutti.i18n import N_, _

# Session key with the id of the group the app administration was opened from
BACK_KEY = "admin_back_group"

# Marked with N_ and translated in back_label, the texts are module constants
BACK_TO_GROUP = N_("Zurück zur Gruppe")
BACK_TO_START = N_("Zurück zur Startseite")


def remember_group(session: MutableMapping[str, Any], group_id: uuid.UUID | None) -> None:
    """Keeps the group the app administration was opened from, or forgets it.

    :param session: Session of the request.
    :param group_id: Id of the group, ``None`` when the administration was opened outside a group.
    """
    if group_id is None:
        session.pop(BACK_KEY, None)
    else:
        session[BACK_KEY] = str(group_id)


def remembered_group_id(session: MutableMapping[str, Any]) -> uuid.UUID | None:
    """Reads the group the app administration was opened from.

    :param session: Session of the request.
    :return: Id of the group, ``None`` when none is kept or the value is broken.
    """
    try:
        return uuid.UUID(session.get(BACK_KEY, ""))
    except (TypeError, ValueError):
        return None


def back_label(request: Request) -> str:
    """Names the way back at the top of the sidebar of the app administration.

    :param request: Current request with the session.
    :return: "Zurück zur Gruppe" when a group is kept, else "Zurück zur Startseite".
    """
    return _(BACK_TO_GROUP) if remembered_group_id(request.session) else _(BACK_TO_START)
