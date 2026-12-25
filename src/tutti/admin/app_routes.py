# SPDX-License-Identifier: AGPL-3.0-or-later
"""App administration below ``/admin`` for app admins (U4).

Covers what belongs to the whole app: the general page (installation, version, changelog, source
code and licence, the email relay with a test email, #547), every group of the instance,
creating a group, the global instrument list with renaming and deleting, and the factory reset of
the instance (#531). All routes depend on ``AdminUser``. No route here names a group; the groups
themselves are run below ``/g/{slug}``, where the app admin holds every right (one instance per
club, see ``access.load_group_context``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from tutti.access import AdminUser
from tutti.admin import instruments
from tutti.admin.back_link import remember_group, remembered_group_id
from tutti.admin.factory_reset import (
    ResetError,
    ResetVariant,
    check_confirmation,
    reset_content,
    reset_everything,
)
from tutti.build_info import build_info
from tutti.config import Settings
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.accounts import accounts_visible, list_accounts
from tutti.groups.creation import GroupCreateError, create_group_as_admin
from tutti.groups.retention import refusals
from tutti.groups.routes import not_found, redirect_to
from tutti.groups.service import visible_groups
from tutti.i18n import _
from tutti.input_limits import InputLimitError
from tutti.mail import MailError, mail_status, send_test_mail
from tutti.models import Group, InstrumentSection
from tutti.modules import APP_ADMIN_ENTRIES
from tutti.quotas.usage import QuotaExceededError
from tutti.templating import templates

router = APIRouter(prefix="/admin")


# Names of the login providers (OIDC_PROVIDER) for the general page
PROVIDER_LABELS = {
    "pocketid": "PocketID",
    "authentik": "Authentik",
    "authelia": "Authelia",
    "entra": "Microsoft Entra ID",
    "generic": "OIDC",
}


@router.get("")
def admin_entry(
    request: Request,
    user: AdminUser,
    db: DbSession,
    from_group: Annotated[str | None, Query(alias="from", max_length=100)] = None,
    section: Annotated[str | None, Query(alias="next", max_length=40)] = None,
) -> Response:
    """Sends the app admin to a section and remembers the group they came from.

    Links from inside a group come here with ``?from=<slug>`` (the sidebar, the hint on the
    instruments page with ``&next=instruments``). The session keeps the id of that group, so
    "Zurück zur Gruppe" at the top of the sidebar leads there again (``admin_back``). Coming from
    outside a group, or naming a group that does not exist, forgets it, and the way back leads to
    the start page. ``next`` only names a section of ``APP_ADMIN_ENTRIES``, anything else opens
    the general page, so the parameter never redirects elsewhere.

    :param request: Current request, its session keeps the group.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param from_group: Short name of the group the admin came from.
    :param section: Key of the section to open, the general page when missing or unknown.
    :return: Redirect to the section.
    """
    group = db.scalar(select(Group).where(Group.slug == from_group)) if from_group else None
    remember_group(request.session, group.id if group is not None else None)
    target = next((entry for entry in APP_ADMIN_ENTRIES if entry.key == section), None)
    return redirect_to(f"/admin{target.path if target is not None else '/general'}")


@router.get("/back")
def admin_back(request: Request, user: AdminUser, db: DbSession) -> Response:
    """Leads from the app administration back to the group it was opened from.

    :param request: Current request, its session names the group (``admin_entry``).
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Redirect to the group, or to the start page when none is remembered or it is gone.
    """
    group_id = remembered_group_id(request.session)
    group = db.get(Group, group_id) if group_id is not None else None
    if group is None:
        # A group deleted meanwhile: forget it, so the label says where the link leads now
        remember_group(request.session, None)
        return redirect_to("/")
    return redirect_to(f"/g/{group.slug}")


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
            "mail": mail_status(settings),
        },
    )


@router.post("/general/test-mail")
def general_test_mail(
    request: Request, user: AdminUser, address: Annotated[str, Form(max_length=320)] = ""
) -> Response:
    """Sends a test email over the configured SMTP relay (#547).

    The result comes back as a message on the general page; a failure names what to check but
    no secret. Without SMTP_HOST the page shows that email is switched off.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param address: Recipient; empty takes the address of the admin.
    :return: Redirect to the general page.
    """
    settings: Settings = request.app.state.settings
    recipient = address.strip() or (user.email or "")
    try:
        send_test_mail(settings, recipient)
    except MailError as error:
        flash(request, str(error), "danger", refused=False)
    else:
        flash(request, _("Test-E-Mail an {recipient} verschickt.").format(recipient=recipient))
    return redirect_to("/admin/general")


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
    errors: dict[str, str] | None = None,
    name: str = "",
    slug: str = "",
    account: uuid.UUID | None = None,
) -> HTMLResponse:
    """Renders the form for a new group, with status 400 when an error is shown.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request, lists the accounts to choose from.
    :param errors: Messages by field (``errors_at``).
    :param name: Name to keep in the form.
    :param slug: Short name to keep in the form.
    :param account: Account to keep in the form.
    :return: Rendered form.
    """
    return templates.TemplateResponse(
        request,
        "admin/group_new.html",
        {
            "user": user,
            "errors": errors,
            "name": name,
            "slug": slug,
            "chosen": account,
            "accounts": list_accounts(db) if accounts_visible(db) else [],
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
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
    try:
        group = create_group_as_admin(db, request.app.state.settings, user, name, slug, account)
    except (GroupCreateError, InputLimitError) as error:
        return render_new_group(request, user, db, errors_at(error), name, slug, account)
    except QuotaExceededError as quota_error:
        return render_new_group(request, user, db, errors_at(quota_error), name, slug, account)
    db.commit()
    # Taking the members in is the next step for the admin
    flash(request, _("Gruppe angelegt."))
    return redirect_to(f"/g/{group.slug}/admin/members")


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


@router.post("/instruments/order")
def order_instruments(
    request: Request,
    user: AdminUser,
    db: DbSession,
    ids: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> Response:
    """Saves the order of the instrument list, as the drag and drop of the page sends it.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param ids: Instrument ids in the new order; a missing field counts as empty.
    :return: Redirect to the instrument page.
    """
    instruments.reorder_instruments(db, ids or [])
    flash(request, _("Reihenfolge gespeichert."))
    return redirect_to("/admin/instruments")


@router.post("/instruments/{instrument_id}/move")
def move_instrument(
    request: Request,
    user: AdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    direction: Annotated[str, Form()],
) -> Response:
    """Moves an instrument one place up or down (the way without JavaScript).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the instrument page.
    """
    instruments.move_instrument(db, instrument, direction)
    flash(request, _("Reihenfolge gespeichert."))
    return redirect_to(f"/admin/instruments#instrument-{instrument.id}")


@router.post("/instruments/{instrument_id}/edit")
def edit_instrument(
    request: Request,
    user: AdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
    section: Annotated[InstrumentSection, Form()],
) -> Response:
    """Changes the register section of an instrument.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :param section: New register section.
    :return: Redirect to the instrument page.
    """
    instruments.update_instrument(db, instrument, section)
    flash(request, _("Instrument gespeichert."))
    return redirect_to(f"/admin/instruments#instrument-{instrument.id}")


@router.post("/instruments")
def add_instrument(
    request: Request,
    user: AdminUser,
    db: DbSession,
    name: Annotated[str, Form(min_length=1)],
    section: Annotated[InstrumentSection, Form()] = InstrumentSection.SONSTIGES,
    after: Annotated[str, Form()] = "",
) -> Response:
    """Adds an instrument at a place of the list (#904).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param name: Name of the instrument.
    :param section: Register section.
    :param after: Id of the instrument it follows, ``start`` or empty, see
        ``instruments.add_instrument``.
    :return: Redirect to the instrument page.
    """
    instruments.add_instrument(db, name, section, after)
    flash(request, _("Instrument hinzugefügt."))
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
    flash(request, _("Schreibweise hinzugefügt."))
    return redirect_to(f"/admin/instruments#instrument-{instrument.id}")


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
    flash(request, _("Instrument umbenannt."))
    return redirect_to(f"/admin/instruments#instrument-{instrument.id}")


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
    flash(request, _("Instrument gelöscht."))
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
    instrument_id = synonym.instrument_id
    instruments.delete_synonym(db, synonym)
    flash(request, _("Schreibweise entfernt."))
    return redirect_to(f"/admin/instruments#instrument-{instrument_id}")


def ensure_reset_reachable(request: Request) -> None:
    """Lets the factory reset through only on the website itself, never in the demo.

    Decision of 05.12.2026 (#531): no reset through the API, the native apps or the MCP server.
    The routes already need the cookie session of the website (``AdminUser``), Bearer tokens
    never open it, and ``/api/v1`` and the MCP tools have no such route. A request that carries
    a Bearer token anyway is turned away as well, so no client of the API reaches the reset even
    beside a cookie. As a dependency of both routes it runs before the login check, so a token
    without a cookie gets 404 instead of the redirect to the login (POST meets the CSRF check of
    the app first, 403). The native apps show no web pages (native interface, login
    in the system browser), so there is no web view to recognise.

    :param request: Current request.
    :raises HTTPException: 404 in the demo (its nightly reset needs the marker of its schema)
        and for requests with a Bearer token; other schemes, such as Basic auth of a proxy in
        front of the website, pass.
    """
    settings: Settings = request.app.state.settings
    scheme = request.headers.get("authorization", "").split(" ", 1)[0]
    if settings.demo_mode or scheme.lower() == "bearer":
        raise not_found()


def render_reset(
    request: Request,
    user: AdminUser,
    db: DbSession,
    errors: dict[str, str] | None = None,
    variant: ResetVariant = ResetVariant.CONTENT,
) -> HTMLResponse:
    """Renders the page of the factory reset, with status 400 when an error is shown.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request, lists the accounts to export first.
    :param errors: Messages by field (``errors_at``).
    :param variant: Variant to show as chosen, after an error the one of the form.
    :return: Rendered page.
    :raises HTTPException: 404 where the reset is not offered (``ensure_reset_reachable``).
    """
    ensure_reset_reachable(request)
    settings: Settings = request.app.state.settings
    return templates.TemplateResponse(
        request,
        "admin/reset.html",
        {
            "user": user,
            "errors": errors,
            "instance_name": settings.instance_name,
            "accounts": list_accounts(db),
            "kept": refusals(db),
            "variants": ResetVariant,
            "chosen": variant,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/reset", response_class=HTMLResponse, dependencies=[Depends(ensure_reset_reachable)])
def reset_page(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Shows the factory reset: the export of every account first, then variant and confirmation.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered page; 404 in the demo.
    """
    return render_reset(request, user, db)


@router.post("/reset", response_model=None, dependencies=[Depends(ensure_reset_reachable)])
def factory_reset(
    request: Request,
    user: AdminUser,
    db: DbSession,
    variant: Annotated[ResetVariant, Form()],
    confirmation: Annotated[str, Form()] = "",
) -> Response:
    """Resets the whole instance and ends every session, the own one included (#531).

    :param request: Current request; its session is cleared after the reset.
    :param user: Logged-in app admin.
    :param db: Database session of the request; closed before the variant ``everything`` drops
        the schema, a transaction of it would block that.
    :param variant: ``content`` keeps users and the setup of the instance, ``everything`` keeps
        nothing.
    :param confirmation: Name of the instance typed by the admin.
    :return: The page after the reset without a session, or the form with the reason (400).
    :raises HTTPException: 404 where the reset is not offered (``ensure_reset_reachable``).
    """
    ensure_reset_reachable(request)
    settings: Settings = request.app.state.settings
    try:
        if variant is ResetVariant.CONTENT:
            reset_content(db, settings, user, confirmation)
        else:
            # Checked before the session closes, so a typo only shows the form again
            check_confirmation(settings, confirmation)
            user_id, subject = user.id, user.oidc_subject
            db.close()
            reset_everything(request.app.state.engine, settings, user_id, subject, confirmation)
    except ResetError as error:
        db.rollback()
        return render_reset(request, user, db, errors_at(error), variant)
    request.session.clear()
    return templates.TemplateResponse(request, "admin/reset_done.html", {"variant": variant})
