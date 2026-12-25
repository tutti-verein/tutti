# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page "Shops & Händler" of the group administration: ``/g/{slug}/admin/shops`` (#490).

The shop of purchase data (inventory items and score sets) is chosen from one list of the group,
which this page maintains like chips: each shop with a hidden field ``opt_shop`` and a button ×
(``remove_shop``), a text field ``new_shop`` with the button "Hinzufügen" (``add_shop``), so it
works without JavaScript too. The page is shared by the modules and opens for whoever may write
in one of the modules the group has on that record purchases (``modules.may_manage_shops``);
anyone else in the group gets 403, outsiders 404. Removing a shop changes no object: they keep
their shop until someone changes it.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.modules import may_manage_shops
from tutti.templating import templates
from tutti.value_lists import MAX_LENGTH, SHOP, ValueListError, read_list, sent_values, set_list

router = APIRouter(prefix="/g/{slug}/admin/shops", tags=["groups"])


def shops_path(ctx: GroupContext) -> str | None:
    """Builds the path of the page for a user who may open it.

    :param ctx: Group context of the request.
    :return: ``/g/{slug}/admin/shops``, ``None`` for a user who may not maintain the list.
    """
    return f"/g/{ctx.group.slug}/admin/shops" if may_manage_shops(ctx) else None


def get_shops_context(ctx: GroupAccess) -> GroupContext:
    """Lets through whoever may maintain the shop list.

    :param ctx: Group context of the request.
    :return: The same context.
    :raises HTTPException: 403 for a member who may not.
    """
    if not may_manage_shops(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return ctx


ShopsAccess = Annotated[GroupContext, Depends(get_shops_context)]


class ShopsForm(BaseModel):
    """The form of the page: the chips, the new values and the pressed button."""

    opt_shop: list[str] = Field(default_factory=list, max_length=500)
    new_shop: str = Field("", max_length=5000)
    add_shop: str = Field("", max_length=10)
    remove_shop: str = Field("", max_length=400)


def render_page(
    request: Request,
    ctx: GroupContext,
    shops: list[str],
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page, with status 400 when the list was refused.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param shops: The values to show.
    :param errors: Messages by field (``errors_at``).
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "admin/shops.html",
        {
            "ctx": ctx,
            "shops": shops,
            "errors": errors,
            "action": f"/g/{ctx.group.slug}/admin/shops",
            "max_length": MAX_LENGTH,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def shops_page(request: Request, ctx: ShopsAccess, db: DbSession) -> HTMLResponse:
    """Shows the shop list of the group.

    :param request: Current request.
    :param ctx: Group context of a member who may maintain the list.
    :param db: Database session of the request.
    :return: The page.
    """
    return render_page(request, ctx, read_list(db, ctx.group.id, SHOP))


@router.post("", response_model=None)
def save_shops(
    request: Request, ctx: ShopsAccess, db: DbSession, form: Annotated[ShopsForm, Form()]
) -> Response:
    """Saves the shop list; an empty list deletes it.

    :param request: Current request.
    :param ctx: Group context of a member who may maintain the list.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, or the page with the message when a value is refused.
    """
    wanted = sent_values(form.opt_shop, form.new_shop, form.remove_shop)
    try:
        set_list(db, ctx.group.id, SHOP, "", wanted, "new_shop")
    except ValueListError as error:
        db.rollback()
        return render_page(request, ctx, wanted, errors_at(error))
    db.commit()
    if not (form.add_shop or form.remove_shop):
        flash(request, _("Shops gespeichert."))
    return redirect_to(f"/g/{ctx.group.slug}/admin/shops")
