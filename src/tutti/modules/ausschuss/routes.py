# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the committee module below ``/g/{slug}/committee``.

For now only the empty start page (#590); meetings, minutes, decisions and tasks follow with the
next issues of the milestone "Ausschuss". Reading needs the read permission of the module
(checked by the registry), so a plain member gets 403 and a group with the module off 404.
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


@router.get("", response_class=HTMLResponse)
def committee_index(request: Request, ctx: GroupAccess) -> HTMLResponse:
    """Shows the start page of the committee module.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :return: Rendered page with a short explanation until meetings exist.
    """
    return templates.TemplateResponse(request, "ausschuss/index.html", {"ctx": ctx})
