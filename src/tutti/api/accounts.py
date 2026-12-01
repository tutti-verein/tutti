# SPDX-License-Identifier: AGPL-3.0-or-later
"""Account endpoints of the API for owners: their accounts and the export of all data.

Only owners see an account; for everybody else it answers 404. The export runs in the background,
the app polls the job and downloads the ZIP when it is done.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import Response

from tutti.access import ApiUser
from tutti.api.groups import stats_out
from tutti.api.schemas import (
    AccountGroupOut,
    AccountOut,
    AccountStatsOut,
    DayValue,
    ExportOut,
    GroupStatsOut,
    UsageOut,
)
from tutti.config import Settings
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.groups.account_export import (
    ExportRunningError,
    create_export,
    export_file,
    export_in_account,
    list_exports,
    purge_expired,
    run_export,
)
from tutti.groups.accounts import groups_of, owned_account, owned_accounts
from tutti.models import Account, AccountExport
from tutti.quotas.usage import UsageLine, usage_of
from tutti.stats.read import group_stats, quota_history

router = APIRouter(prefix="/api/v1/accounts", tags=["accounts"])


def usage_out(line: UsageLine) -> UsageOut:
    """Builds the response model of a counter.

    :param line: Counter with its limit.
    :return: The model.
    """
    return UsageOut(
        metric=line.metric,
        used=line.used,
        limit=line.limit,
        percent=line.percent,
        level=line.level,
    )


def account_out(db: DbSession, account: Account, settings: Settings) -> AccountOut:
    """Builds the response model of an account.

    :param db: Database session.
    :param account: Account to describe.
    :param settings: App settings, the limits only count with ``QUOTAS_ENABLED``.
    :return: The model.
    """
    return AccountOut(
        usage=[usage_out(line) for line in usage_of(db, settings, account.id)],
        id=account.id,
        name=account.name,
        state=account.state,
        groups=[AccountGroupOut(slug=g.slug, name=g.name) for g in groups_of(db, account)],
    )


def export_out(export: AccountExport) -> ExportOut:
    """Builds the response model of an export.

    :param export: Export record.
    :return: The model.
    """
    return ExportOut(
        id=export.id,
        state=export.state,
        created_at=export.created_at,
        finished_at=export.finished_at,
        expires_at=export.expires_at,
        size_bytes=export.size_bytes,
        error=export.error,
    )


def get_own_account(account_id: uuid.UUID, user: ApiUser, db: DbSession) -> Account:
    """Loads an account the user owns.

    :param account_id: Id from the path.
    :param user: User of the token.
    :param db: Database session of the request.
    :return: The account.
    :raises HTTPException: 404 when it does not exist or the user is no owner.
    """
    account = owned_account(db, user, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return account


OwnAccount = Annotated[Account, Depends(get_own_account)]


@router.get("")
def get_accounts(request: Request, user: ApiUser, db: DbSession) -> list[AccountOut]:
    """Lists the accounts the user owns.

    :param request: Current request, its settings decide about the limits.
    :param user: User of the token.
    :param db: Database session of the request.
    :return: Accounts with their groups and usage, by name.
    """
    settings = request.app.state.settings
    return [account_out(db, account, settings) for account in owned_accounts(db, user)]


@router.get("/{account_id}/stats")
def get_account_stats(account: OwnAccount, db: DbSession) -> AccountStatsOut:
    """Returns the statistics of all groups of an account and its history against the quota.

    :param account: Account from the path.
    :param db: Database session of the request.
    :return: Statistics per group and the quota history of the last 90 days.
    """
    return AccountStatsOut(
        groups=[
            GroupStatsOut(slug=group.slug, name=group.name, stats=stats_out(group_stats(db, group)))
            for group in groups_of(db, account)
        ],
        quota_history={
            metric: [DayValue(day=day, value=value) for day, value in values]
            for metric, values in quota_history(db, account.id).items()
        },
    )


@router.get("/{account_id}/exports")
def get_exports(account: OwnAccount, db: DbSession) -> list[ExportOut]:
    """Lists the exports of an account, newest first.

    :param account: Account from the path.
    :param db: Database session of the request.
    :return: The export jobs.
    """
    return [export_out(export) for export in list_exports(db, account)]


@router.post("/{account_id}/exports", status_code=status.HTTP_202_ACCEPTED)
def post_export(
    request: Request,
    background: BackgroundTasks,
    user: ApiUser,
    account: OwnAccount,
    db: DbSession,
) -> ExportOut:
    """Starts the export of an account in the background.

    :param request: Current request.
    :param background: Runs the job after the response.
    :param user: User of the token.
    :param account: Account from the path.
    :param db: Database session of the request.
    :return: The queued job, to be polled with the list.
    """
    settings = request.app.state.settings
    purge_expired(db, settings)
    try:
        export = create_export(db, account, user)
    except ExportRunningError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    db.commit()
    background.add_task(run_export, request.app.state.session_factory, settings, export.id)
    return export_out(export)


@router.get("/{account_id}/exports/{export_id}/download")
def download(
    request: Request, account: OwnAccount, db: DbSession, export_id: uuid.UUID
) -> Response:
    """Downloads a finished export.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param export_id: Export from the path.
    :return: The ZIP file.
    :raises HTTPException: 404 for another account's export, an unfinished or an expired one.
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
