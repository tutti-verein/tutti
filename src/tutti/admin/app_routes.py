# SPDX-License-Identifier: AGPL-3.0-or-later
"""App administration below ``/admin`` for app admins (U4).

Covers what belongs to the whole app: the general page (installation, version, changelog, source
code and licence), every group of the instance, creating a group and the global instrument list
with renaming and deleting. All routes depend on ``AdminUser``. No route here names a group; the
groups themselves are run below ``/g/{slug}``, where the app admin holds every right (one
instance per club, see ``access.load_group_context``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from tutti.access import AdminUser
from tutti.admin import instruments
from tutti.build_info import build_info
from tutti.config import Settings
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.accounts import accounts_visible, default_account, list_accounts
from tutti.groups.roles import create_standard_roles
from tutti.groups.routes import not_found, redirect_to
from tutti.groups.service import slugify, visible_groups
from tutti.models import Account, Group, Membership, QuotaMetric, Role
from tutti.modules import default_enabled_modules
from tutti.quotas.usage import QuotaExceededError, ensure_room
from tutti.templating import templates

router = APIRouter(prefix="/admin")

SLUG_UNAVAILABLE = "Dieser Kurzname ist nicht verfügbar."


# Names of the login providers (OIDC_PROVIDER) for the general page
PROVIDER_LABELS = {
    "pocketid": "PocketID",
    "authentik": "Authentik",
    "authelia": "Authelia",
    "entra": "Microsoft Entra ID",
    "generic": "OIDC",
}


@router.get("")
def admin_entry(user: AdminUser) -> Response:
    """Sends the app admin to the entry section, the general page.

    :param user: Logged-in app admin.
    :return: Redirect to the general page.
    """
    return redirect_to("/admin/general")


@router.get("/general", response_class=HTMLResponse)
def general_page(request: Request, user: AdminUser) -> HTMLResponse:
    """Shows the installation at a glance: version, changelog, login, source code and licence.

    The page is the place for whatever concerns the whole installation and has no section of
    its own yet. It reads no group, so the tenant separation is not touched.

    :param request: Current request.
    :param user: Logged-in app admin.
    :return: Rendered general page.
    """
    settings: Settings = request.app.state.settings
    return templates.TemplateResponse(
        request,
        "admin/general.html",
        {
            "user": user,
            "info": build_info(),
            "instance_name": settings.instance_name,
            "base_url": settings.base_url,
            "provider_label": PROVIDER_LABELS.get(settings.oidc_provider, settings.oidc_provider),
            "source_url": settings.source_url,
        },
    )


@router.get("/groups", response_class=HTMLResponse)
def groups_page(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Lists every group of the instance.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered group list.
    """
    return templates.TemplateResponse(
        request, "admin/groups.html", {"user": user, "groups": visible_groups(db, user)}
    )


def render_new_group(
    request: Request,
    user: AdminUser,
    db: DbSession,
    error: str | None = None,
    name: str = "",
    slug: str = "",
) -> HTMLResponse:
    """Renders the form for a new group, with status 400 when an error is shown.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request, lists the accounts to choose from.
    :param error: Message shown above the form.
    :param name: Name to keep in the form.
    :param slug: Short name to keep in the form.
    :return: Rendered form.
    """
    return templates.TemplateResponse(
        request,
        "admin/group_new.html",
        {
            "user": user,
            "error": error,
            "name": name,
            "slug": slug,
            "accounts": list_accounts(db) if accounts_visible(db) else [],
        },
        status_code=status.HTTP_400_BAD_REQUEST if error else status.HTTP_200_OK,
    )


@router.get("/groups/new", response_class=HTMLResponse)
def new_group_form(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Shows the form for a new group with the OIDC groups to create at the IdP.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered form.
    """
    return render_new_group(request, user, db)


@router.post("/groups", response_model=None)
def create_group(
    request: Request,
    user: AdminUser,
    db: DbSession,
    name: Annotated[str, Form()],
    slug: Annotated[str, Form()] = "",
    account: Annotated[uuid.UUID | None, Form()] = None,
) -> Response:
    """Creates a group and makes the creating admin its first member.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param name: Display name.
    :param slug: Desired slug, derived from the name when empty.
    :param account: Account of the new group, the default account when left out.
    :return: Redirect to the member page of the new group, or the form with an error.
    """
    group_slug = slugify(slug or name)
    slug_taken = db.scalar(select(Group.id).where(Group.slug == group_slug)) is not None
    error = None
    if not group_slug or slug_taken:
        error = SLUG_UNAVAILABLE
    chosen = db.get(Account, account) if account else default_account(db)
    if chosen is None:
        error = "Das Konto gibt es nicht."
    else:
        try:
            ensure_room(db, request.app.state.settings, chosen.id, QuotaMetric.GROUPS)
        except QuotaExceededError as quota_error:
            error = quota_error.message
    if error:
        return render_new_group(request, user, db, error, name, slug)

    group = Group(
        name=name.strip(),
        slug=group_slug,
        enabled_modules=default_enabled_modules(),
        account_id=chosen.id,
    )
    db.add(group)
    db.flush()
    # The app admin opens every group anyway; the membership makes them a member of the new
    # group, listed with the others
    roles = create_standard_roles(db, group)
    db.add(Membership(user_id=user.id, group_id=group.id, roles=[roles[Role.EDITOR]]))
    db.commit()
    # Taking the members in is the next step for the admin
    flash(request, "Gruppe angelegt.")
    return redirect_to(f"/g/{group_slug}/admin/members")


@router.get("/instruments", response_class=HTMLResponse)
def instruments_page(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Shows the shared instrument list with everything an app admin may change.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered instrument page.
    """
    return templates.TemplateResponse(
        request,
        "admin/instruments.html",
        {
            "user": user,
            "instruments": instruments.list_instruments(db),
            "base": "/admin/instruments",
            "account_id": None,
            "can_add": True,
            "can_manage": True,
        },
    )


@router.post("/instruments")
def add_instrument(
    request: Request, user: AdminUser, db: DbSession, name: Annotated[str, Form(min_length=1)]
) -> Response:
    """Adds an instrument at the end of the list.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param name: Name of the instrument.
    :return: Redirect to the instrument page.
    """
    instruments.add_instrument(db, name)
    flash(request, "Instrument hinzugefügt.")
    return redirect_to("/admin/instruments")


@router.post("/instruments/{instrument_id}/synonyms")
def add_synonym(
    request: Request,
    user: AdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    synonym: Annotated[str, Form(min_length=1)],
) -> Response:
    """Adds a synonym to an instrument.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param synonym: New spelling.
    :return: Redirect to the instrument page.
    """
    instruments.add_synonym(db, instrument, synonym, None)
    flash(request, "Schreibweise hinzugefügt.")
    return redirect_to("/admin/instruments")


@router.post("/instruments/{instrument_id}/rename")
def rename_instrument(
    request: Request,
    user: AdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    name: Annotated[str, Form(min_length=1)],
) -> Response:
    """Renames an instrument for all groups.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param name: New name.
    :return: Redirect to the instrument page.
    """
    instruments.rename_instrument(db, instrument, name)
    flash(request, "Instrument umbenannt.")
    return redirect_to("/admin/instruments")


@router.post("/instruments/{instrument_id}/delete")
def delete_instrument(
    request: Request, user: AdminUser, instrument: instruments.InstrumentByPath, db: DbSession
) -> Response:
    """Deletes an instrument that no file or member uses.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: Redirect to the instrument page.
    """
    instruments.delete_instrument(db, instrument)
    flash(request, "Instrument gelöscht.")
    return redirect_to("/admin/instruments")


@router.post("/instruments/{instrument_id}/synonyms/{synonym_id}/delete")
def delete_synonym(
    request: Request, user: AdminUser, synonym: instruments.SynonymByPath, db: DbSession
) -> Response:
    """Deletes a synonym.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param synonym: Synonym from the path.
    :param db: Database session of the request.
    :return: Redirect to the instrument page.
    """
    if synonym.account_id is not None:
        # Synonyms of an account belong to its owners, the operator manages the standard ones
        raise not_found()
    instruments.delete_synonym(db, synonym)
    flash(request, "Schreibweise entfernt.")
    return redirect_to("/admin/instruments")
