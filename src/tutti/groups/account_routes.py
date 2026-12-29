# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of an account for its owners: groups, leading groups, state and the export of all data.

Owners see only their own accounts; for everybody else an account does not exist (404). App
admins may open every account here too, they manage them under ``/admin/accounts``. The export
runs in the background, its ZIP is downloaded from the finished job.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.auth.session import CurrentUser
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.account_export import (
    ExportRunningError,
    create_export,
    csv_bytes,
    export_file,
    export_in_account,
    list_exports,
    start_export,
)
from tutti.groups.accounts import groups_of, owned_account
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.models import Account
from tutti.modules import account_pages
from tutti.modules.leading import LeadingGroupError, leading_groups, set_leading_group
from tutti.quotas.usage import usage_of
from tutti.stats.labels import LABELS, label_for
from tutti.stats.read import export_rows, group_stats, quota_history
from tutti.templating import templates

router = APIRouter(prefix="/accounts")


def get_own_account(account_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Account:
    """Loads an account the user owns, or any account for an app admin.

    :param account_id: Id from the path.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :return: The account.
    :raises HTTPException: 404 when it does not exist or the user is no owner.
    """
    account = db.get(Account, account_id) if user.is_admin else owned_account(db, user, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return account


OwnAccount = Annotated[Account, Depends(get_own_account)]


@router.get("/{account_id}", response_class=HTMLResponse)
def account_page(
    request: Request, user: CurrentUser, account: OwnAccount, db: DbSession
) -> HTMLResponse:
    """Shows the account with its groups, its state and the exports.

    :param request: Current request.
    :param user: Logged-in owner.
    :param account: Account from the path.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "account.html",
        {
            "user": user,
            "account": account,
            "groups": groups_of(db, account),
            "exports": list_exports(db, account),
            "leading": leading_groups(db, account),
            "account_pages": account_pages(db, request.app.state.settings, account.id),
            "lines": usage_of(db, request.app.state.settings, account.id),
            "group_stats": [
                (group, group_stats(db, group, charts=True)) for group in groups_of(db, account)
            ],
            "history": quota_history(db, account.id),
            "LABELS": LABELS,
            "export_base": f"/accounts/{account.id}",
        },
    )


@router.post("/{account_id}/modules/{key}/group")
def change_leading_group(
    request: Request,
    user: CurrentUser,
    account: OwnAccount,
    db: DbSession,
    key: str,
    group: Annotated[str, Form()],
    from_admin: Annotated[bool, Form()] = False,
) -> Response:
    """Moves a module that runs in one group only to another group of the account (#691).

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in owner or app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param key: Key of the module.
    :param group: Slug of the group that leads the module from now on.
    :param from_admin: The form stood in the app administration; the redirect leads back there.
    :return: Redirect back to the page of the account.
    :raises HTTPException: 404 for a module without a leading group or an unknown group.
    """
    page = f"/admin/accounts/{account.id}" if from_admin and user.is_admin else ""
    page = page or f"/accounts/{account.id}"
    target = next((each for each in groups_of(db, account) if each.slug == group), None)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        set_leading_group(db, request.app.state.settings, account, key, target)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    except LeadingGroupError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(page)
    db.commit()
    flash(request, _("Das Modul läuft jetzt in der Gruppe „%(group)s“.") % {"group": target.name})
    return redirect_to(page)


@router.get("/{account_id}/stats.csv")
def stats_csv(account: OwnAccount, db: DbSession) -> Response:
    """Exports the figures of all groups of the account as CSV (UTF-8 with BOM, semicolon).

    :param account: Account from the path.
    :param db: Database session of the request.
    :return: The CSV file.
    """
    groups = {group.id: group.name for group in groups_of(db, account)}
    rows = [
        [
            groups.get(group_id, "Konto"),
            day.isoformat(),
            label_for(metric),
            value,
        ]
        for group_id, day, metric, value in export_rows(db, list(groups), account.id)
    ]
    return Response(
        csv_bytes(rows, ["Gruppe", "Tag", "Kennzahl", "Wert"]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="statistik-konto.csv"'},
    )


@router.post("/{account_id}/exports")
def post_export(
    request: Request,
    background: BackgroundTasks,
    user: CurrentUser,
    account: OwnAccount,
    db: DbSession,
) -> Response:
    """Starts the export of the account in the background.

    :param request: Current request, the message is queued in its session.
    :param background: Runs the job after the response.
    :param user: Logged-in owner.
    :param account: Account from the path.
    :param db: Database session of the request.
    :return: Redirect back to the account.
    """
    settings = request.app.state.settings
    try:
        start_export(
            db,
            settings,
            background,
            request.app.state.session_factory,
            lambda: create_export(db, account, user),
        )
    except ExportRunningError as error:
        flash(request, str(error), "warning")
        return redirect_to(f"/accounts/{account.id}")
    flash(request, _("Der Export läuft. Lade die Seite neu, bis er fertig ist."), "info")
    return redirect_to(f"/accounts/{account.id}")


@router.get("/{account_id}/exports/{export_id}/download")
def download_export(
    request: Request, account: OwnAccount, db: DbSession, export_id: uuid.UUID
) -> Response:
    """Downloads a finished export.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param export_id: Export from the path.
    :return: The ZIP file.
    :raises HTTPException: 404 for another account's export, an unfinished or expired one.
    """
    export = export_in_account(db, account, export_id)
    settings = request.app.state.settings
    key = export_file(settings, export) if export else None
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        return file_store(settings).response(
            request,
            key,
            "application/zip",
            {"Cache-Control": "no-store"},
            filename=f"tutti-{key.removesuffix('.zip')[-8:]}.zip",
        )
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
