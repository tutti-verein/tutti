# SPDX-License-Identifier: AGPL-3.0-or-later
"""Account administration below ``/admin/accounts`` for app admins.

The app admin creates accounts, renames them, moves groups between them, names their owners and
sets their state. Every route depends on ``AdminUser`` and never carries a group in the path.
"""

import logging
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import func, select

from tutti.access import AdminUser
from tutti.admin.quota_routes import METRIC_LABELS, display_limit
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.account_deletion import AccountGoneError, delete_account
from tutti.groups.account_export import list_exports
from tutti.groups.account_import import AccountImportError, import_archive
from tutti.groups.accounts import (
    AccountError,
    add_owner,
    create_account,
    groups_of,
    list_accounts,
    move_group,
    remove_owner,
    rename_account,
    set_state,
    user_by_email,
)
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import N_, _, _l, ngettext
from tutti.models import Account, AccountState, Group, QuotaProfile
from tutti.quotas.entitlements import PROFILE_FIELDS
from tutti.quotas.usage import usage_of
from tutti.stats.page import build_account_views
from tutti.stats.read import overview
from tutti.templating import templates

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/accounts")
# The overview of all accounts sits next to the account pages but below /admin itself
stats_router = APIRouter(prefix="/admin")

STATE_LABELS = {
    AccountState.ACTIVE: _l("aktiv"),
    AccountState.READ_ONLY: _l("nur lesen"),
    AccountState.DELETION: _l("zur Löschung"),
}
# Marked with N_ and translated where shown, the text is a module constant
NO_SUCH_USER = N_(
    "Es gibt keinen Benutzer mit dieser E-Mail-Adresse. Er muss sich schon einmal angemeldet haben."
)


def get_account(account_id: uuid.UUID, user: AdminUser, db: DbSession) -> Account:
    """Loads the account of the path.

    :param account_id: Id from the path.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: The account.
    :raises HTTPException: 404 for an unknown id.
    """
    account = db.get(Account, account_id)
    if account is None:
        raise not_found()
    return account


AccountByPath = Annotated[Account, Depends(get_account)]


def render_list(
    request: Request, user: AdminUser, db: DbSession, error: str | None = None
) -> HTMLResponse:
    """Renders the account list with the form for a new account.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param error: Message shown above the form, the status is then 400.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "admin/accounts.html",
        {"user": user, "accounts": list_accounts(db), "STATE_LABELS": STATE_LABELS, "error": error},
        status_code=400 if error else 200,
    )


def render_account(
    request: Request, user: AdminUser, db: DbSession, account: Account, error: str | None = None
) -> HTMLResponse:
    """Renders the page of one account.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param account: Account to show.
    :param error: Message shown above the forms, the status is then 400.
    :return: Rendered page.
    """
    other_groups = db.scalars(
        select(Group).where(Group.account_id != account.id).order_by(Group.name.collate("german"))
    ).all()
    return templates.TemplateResponse(
        request,
        "admin/account_edit.html",
        {
            "user": user,
            "account": account,
            "groups": groups_of(db, account),
            "other_groups": other_groups,
            "exports": list_exports(db, account),
            "STATES": list(AccountState),
            "STATE_LABELS": STATE_LABELS,
            "export_base": f"/accounts/{account.id}",
            "lines": usage_of(db, request.app.state.settings, account.id),
            "profiles": db.scalars(select(QuotaProfile).order_by(QuotaProfile.name)).all(),
            "METRIC_LABELS": METRIC_LABELS,
            "PROFILE_FIELDS": PROFILE_FIELDS,
            "display_limit": display_limit,
            # The form to delete for good only shows where the deletion would be allowed (#356)
            "deletable": account.state == AccountState.DELETION
            and db.scalar(select(func.count()).select_from(Account)) > 1,
            "error": error,
        },
        status_code=400 if error else 200,
    )


@router.get("", response_class=HTMLResponse)
def accounts_page(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Lists all accounts.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered list.
    """
    return render_list(request, user, db)


@router.post("")
def add_account(
    request: Request,
    user: AdminUser,
    db: DbSession,
    name: Annotated[str, Form()],
    owner_email: Annotated[str, Form()],
) -> Response:
    """Creates an account with its first owner.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param name: Name of the account.
    :param owner_email: Email address of the first owner, who must have logged in before.
    :return: Redirect to the new account, or the list with an error.
    """
    owner = user_by_email(db, owner_email)
    if owner is None:
        return render_list(request, user, db, _(NO_SUCH_USER))
    try:
        account = create_account(db, name, [owner])
    except AccountError as error:
        return render_list(request, user, db, str(error))
    db.commit()
    flash(request, _("Konto angelegt."))
    return redirect_to(f"/admin/accounts/{account.id}")


def render_import(
    request: Request,
    user: AdminUser,
    error: str | None = None,
    notes: list[str] | None = None,
) -> HTMLResponse:
    """Renders the import form.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param error: Message shown above the form, the status is then 400.
    :param notes: What an earlier import could not take over.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "admin/account_import.html",
        {"user": user, "error": error, "notes": notes or []},
        status_code=400 if error else 200,
    )


@stats_router.get("/stats", response_class=HTMLResponse)
def stats_overview(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Shows the figures of all accounts, without titles or names of people.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered overview.
    """
    return templates.TemplateResponse(
        request,
        "admin/stats_overview.html",
        {"user": user, "accounts": build_account_views(overview(db))},
    )


@router.get("/import", response_class=HTMLResponse)
def import_page(request: Request, user: AdminUser) -> HTMLResponse:
    """Shows the form to import an account export.

    :param request: Current request.
    :param user: Logged-in app admin.
    :return: Rendered form.
    """
    return render_import(request, user)


@router.post("/import")
def import_account(
    request: Request,
    user: AdminUser,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    owner_email: Annotated[str, Form()] = "",
) -> Response:
    """Creates a new account from an uploaded export.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin, owner of the new account unless another is named.
    :param db: Database session of the request.
    :param file: The ZIP written by an account export.
    :param owner_email: Address of the owner, empty for the admin themself.
    :return: Redirect to the new account, or the form with the reason.
    """
    owner = user_by_email(db, owner_email) if owner_email.strip() else user
    if owner is None:
        return render_import(request, user, _(NO_SUCH_USER))
    with tempfile.NamedTemporaryFile(suffix=".zip") as upload:
        shutil.copyfileobj(file.file, upload)
        upload.flush()
        try:
            account, notes = import_archive(
                db, request.app.state.settings, Path(upload.name), [owner]
            )
        except AccountImportError as error:
            db.rollback()
            return render_import(request, user, str(error))
        except Exception:
            db.rollback()
            logger.exception("Account import failed")
            return render_import(request, user, _("Der Import ist fehlgeschlagen."))
    db.commit()
    if notes:
        return render_import(request, user, None, notes)
    flash(request, _("Konto importiert."))
    return redirect_to(f"/admin/accounts/{account.id}")


@router.get("/{account_id}", response_class=HTMLResponse)
def account_page(
    request: Request, user: AdminUser, account: AccountByPath, db: DbSession
) -> HTMLResponse:
    """Shows one account with groups, owners, state and exports.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    return render_account(request, user, db, account)


@router.post("/{account_id}/rename")
def rename(
    request: Request,
    user: AdminUser,
    account: AccountByPath,
    db: DbSession,
    name: Annotated[str, Form()],
) -> Response:
    """Renames an account.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param name: New name.
    :return: Redirect to the account, or its page with an error.
    """
    try:
        rename_account(db, account, name)
    except AccountError as error:
        return render_account(request, user, db, account, str(error))
    db.commit()
    flash(request, _("Konto umbenannt."))
    return redirect_to(f"/admin/accounts/{account.id}")


@router.post("/{account_id}/state")
def change_state(
    request: Request,
    user: AdminUser,
    account: AccountByPath,
    db: DbSession,
    state: Annotated[AccountState, Form()],
) -> Response:
    """Sets the state of an account.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param state: New state.
    :return: Redirect to the account.
    """
    set_state(db, account, state)
    db.commit()
    flash(request, _("Zustand geändert: {state}.").format(state=STATE_LABELS[state]))
    return redirect_to(f"/admin/accounts/{account.id}")


@router.post("/{account_id}/delete")
def delete_for_good(
    request: Request,
    user: AdminUser,
    account: AccountByPath,
    db: DbSession,
    confirm_name: Annotated[str, Form()] = "",
) -> Response:
    """Deletes an account marked for deletion with all its groups, rows and files (#356).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param confirm_name: Name of the account typed by the admin as confirmation.
    :return: Redirect to the list of accounts, or the account page with the reason (400).
    """
    try:
        deleted = delete_account(db, request.app.state.settings, account, confirm_name)
    except AccountGoneError:
        # A second click or another admin was faster; the result is what was asked for
        db.rollback()
        flash(request, _("Das Konto ist bereits gelöscht."))
        return redirect_to("/admin/accounts")
    except AccountError as error:
        db.rollback()
        return render_account(request, user, db, account, str(error))
    groups = ngettext("einer Gruppe", "{num} Gruppen", deleted.groups).format(num=deleted.groups)
    flash(
        request,
        _("Konto „{name}“ mit {groups} endgültig gelöscht.").format(
            name=deleted.name, groups=groups
        ),
    )
    return redirect_to("/admin/accounts")


@router.post("/{account_id}/groups")
def add_group(
    request: Request,
    user: AdminUser,
    account: AccountByPath,
    db: DbSession,
    group_id: Annotated[uuid.UUID, Form()],
) -> Response:
    """Moves a group to this account.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param account: Target account from the path.
    :param db: Database session of the request.
    :param group_id: Group to move.
    :return: Redirect to the account.
    :raises HTTPException: 404 for an unknown group.
    """
    group = db.get(Group, group_id)
    if group is None:
        raise not_found()
    move_group(db, group, account)
    db.commit()
    flash(request, _("Gruppe zugeordnet."))
    return redirect_to(f"/admin/accounts/{account.id}")


@router.post("/{account_id}/owners")
def add_account_owner(
    request: Request,
    user: AdminUser,
    account: AccountByPath,
    db: DbSession,
    email: Annotated[str, Form()],
) -> Response:
    """Makes a user an owner of the account.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param email: Email address of the new owner, who must have logged in before.
    :return: Redirect to the account, or its page with an error.
    """
    owner = user_by_email(db, email)
    if owner is None:
        return render_account(request, user, db, account, _(NO_SUCH_USER))
    add_owner(db, account, owner)
    db.commit()
    flash(request, _("Besitzer hinzugefügt."))
    return redirect_to(f"/admin/accounts/{account.id}")


@router.post("/{account_id}/owners/{user_id}/remove")
def remove_account_owner(
    request: Request,
    user: AdminUser,
    account: AccountByPath,
    db: DbSession,
    user_id: uuid.UUID,
) -> Response:
    """Takes an owner away; the last one stays.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param user_id: Owner to remove.
    :return: Redirect to the account, or its page with an error.
    :raises HTTPException: 404 when the user is not an owner of this account.
    """
    owner = next((o for o in account.owners if o.id == user_id), None)
    if owner is None:
        raise not_found()
    try:
        remove_owner(db, account, owner)
    except AccountError as error:
        return render_account(request, user, db, account, str(error))
    db.commit()
    flash(request, _("Besitzer entfernt."))
    return redirect_to(f"/admin/accounts/{account.id}")
