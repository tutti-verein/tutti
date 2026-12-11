# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the inventory below ``/g/{slug}/inventory``.

The start page with current figures and the page where the group shares its inventory with other
groups of the account (#227). The lists and pages of the items live in ``item_routes.py``, the
categories in ``category_routes.py``; this router comes first, so ``/shares`` is not taken for an
area by ``/{type_path}``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import InventoryShare, ShareLevel
from tutti.modules.inventar.access import InventoryShareAccess
from tutti.modules.inventar.attention import attention_blocks
from tutti.modules.inventar.service import InventoryConflict, InventoryError, categories
from tutti.modules.inventar.sharing import (
    LEVEL_LABELS,
    given_grants,
    grant_in_group,
    partner_groups,
    received_grants,
    revoke_grant,
    set_grant,
    visible_items,
)
from tutti.modules.inventar.stats import area_counts, area_figures, overview_figures
from tutti.modules.inventar.types import TYPES_BY_KEY
from tutti.stats.overview import may_see, overview_charts, visible_figures
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])


@router.get("", response_class=HTMLResponse)
def inventory_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of the inventory: figures, charts and what needs attention (#736).

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :return: Rendered page; the number of items per object type is a figure, figures about
        condition and money and the attention blocks only for those with the right.
    """
    # Figures and blocks share one load of the items, and figures the member may not see are not
    # counted at all: the page was the slowest of the load test (#376)
    everything = visible_items(db, ctx.group, include_retired=True)
    may = may_see(ctx)
    figures = overview_figures(db, ctx.group, items=everything, may=may)
    counts = area_counts(everything)
    return templates.TemplateResponse(
        request,
        "inventory/index.html",
        {
            "ctx": ctx,
            "has_items": any(counts.values()),
            "figures": [*area_figures(counts), *visible_figures(figures, may)],
            "charts": overview_charts(db, ctx, "inventar"),
            "blocks": attention_blocks(db, ctx, everything, may),
        },
    )


def shares_path(ctx: GroupContext) -> str:
    """Builds the path of the sharing page.

    :param ctx: Group context of the request.
    :return: Path ``/g/{slug}/inventory/shares``.
    """
    return f"/g/{ctx.group.slug}/inventory/shares"


def get_share(share_id: uuid.UUID, ctx: InventoryShareAccess, db: DbSession) -> InventoryShare:
    """Loads the grant of the path, restricted to the grants the group gave.

    :param share_id: Id from the path.
    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :return: The grant.
    :raises HTTPException: 404 for a grant of another group.
    """
    try:
        return grant_in_group(db, ctx.group, share_id)
    except LookupError:
        raise not_found() from None


ShareByPath = Annotated[InventoryShare, Depends(get_share)]


def render_shares(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    error: str | None = None,
    form: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the sharing page: grants given, the form for a new one and grants received.

    :param request: Current request.
    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :param error: Message shown at the form, the status is then 400.
    :param form: Values sent with a refused form (``recipient_id``, ``category_id``, ``level``),
        so the selects keep them.
    :return: Rendered page.
    """
    partners = partner_groups(db, ctx.group)
    return templates.TemplateResponse(
        request,
        "inventory/shares.html",
        {
            "ctx": ctx,
            "given": given_grants(db, ctx.group),
            "received": received_grants(db, ctx.group),
            "partners": partners,
            # Names of the groups on both sides, all of the same account
            "group_names": {group.id: group.name for group in partners},
            "categories": categories(db, ctx.group),
            "types_by_key": TYPES_BY_KEY,
            "levels": LEVEL_LABELS,
            "error": error,
            "form": form or {},
        },
        status_code=400 if error else 200,
    )


@router.get("/shares", response_class=HTMLResponse)
def inventory_shares(request: Request, ctx: InventoryShareAccess, db: DbSession) -> HTMLResponse:
    """Shows which groups of the account see the inventory of this group, and which share theirs.

    :param request: Current request.
    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    return render_shares(request, ctx, db)


@router.post("/shares")
def save_share(
    request: Request,
    ctx: InventoryShareAccess,
    db: DbSession,
    recipient_id: Annotated[str, Form()] = "",
    level: Annotated[str, Form()] = "",
    category_id: Annotated[str, Form()] = "",
) -> Response:
    """Grants another group access to the inventory or one category, or changes the level.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of a member who may share.
    :param db: Database session of the request.
    :param recipient_id: Id of the receiving group.
    :param level: Level of the grant (``read``, ``issue``, ``write``).
    :param category_id: Id of one category, or ``all`` for the whole inventory.
    :return: Redirect back to the page, or the page with an error.
    """
    form = {"recipient_id": recipient_id, "category_id": category_id, "level": level}

    def refused(message: str) -> HTMLResponse:
        """Shows the page again with the message and the values sent.

        :param message: German message at the form.
        :return: Rendered page with status 400.
        """
        return render_shares(request, ctx, db, message, form)

    try:
        recipient = uuid.UUID(recipient_id)
    except ValueError:
        return refused(_("Bitte eine Gruppe wählen."))
    try:
        share_level = ShareLevel(level)
    except ValueError:
        return refused(_("Bitte eine Stufe wählen."))
    if not category_id:
        return refused(_("Bitte einen Umfang wählen."))
    try:
        category = None if category_id == "all" else uuid.UUID(category_id)
        set_grant(db, ctx.group, recipient, share_level, category)
    except InventoryError as error:
        return refused(str(error))
    except (ValueError, LookupError):
        # A malformed or foreign category: the scope has to be chosen again, so a resubmit
        # never shares the whole inventory instead
        form["category_id"] = ""
        return refused(_("Diese Kategorie gibt es nicht."))
    db.commit()
    flash(request, _("Freigabe gespeichert."))
    return redirect_to(shares_path(ctx))


@router.post("/shares/{share_id}/delete")
def delete_share(
    request: Request, ctx: InventoryShareAccess, share: ShareByPath, db: DbSession
) -> Response:
    """Takes a grant back.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of a member who may share.
    :param share: Grant from the path.
    :param db: Database session of the request.
    :return: Redirect back to the page; the reason as message while the receiving group has items
        of the grant issued.
    """
    try:
        revoke_grant(db, share)
    except InventoryConflict as error:
        flash(request, str(error))
        return redirect_to(shares_path(ctx))
    db.commit()
    flash(request, _("Freigabe widerrufen."))
    return redirect_to(shares_path(ctx))
