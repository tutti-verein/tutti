# SPDX-License-Identifier: AGPL-3.0-or-later
"""Account endpoints of the API for owners: accounts, leading groups and the export of all data.

Only owners see an account; for everybody else it answers 404. App admins may also move a module to
another group (#691), as on the web page of the account. The export runs in the background,
the app polls the job and downloads the ZIP when it is done.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import Response

from tutti.access import ApiUser, is_assistant_call, refuse_assistant_call
from tutti.api.answers import ZIP, file_answer
from tutti.api.errors import refusal
from tutti.api.groups import stats_out
from tutti.api.paging import Paging
from tutti.api.schemas import (
    AccountGroupOut,
    AccountOut,
    AccountStatsOut,
    DayValue,
    ExportOut,
    ExportPage,
    GroupStatsOut,
    LeadingGroupIn,
    LeadingGroupOut,
    UsageOut,
)
from tutti.config import Settings
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.filestore import file_store
from tutti.groups.account_export import (
    ExportRunningError,
    create_export,
    export_file,
    export_in_account,
    list_exports,
    start_export,
)
from tutti.groups.accounts import groups_of, owned_account, owned_accounts
from tutti.i18n import _
from tutti.models import Account, AccountExport
from tutti.modules.leading import LeadingGroupError, leading_groups, set_leading_group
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
        leading_groups=leading_groups_out(db, account),
    )


def leading_groups_out(db: DbSession, account: Account) -> list[LeadingGroupOut]:
    """Builds the list of the modules that run in one group of an account only (#691).

    :param db: Database session.
    :param account: The account.
    :return: One entry per module, in registry order.
    """
    return [
        LeadingGroupOut(
            key=module.key,
            label=shown(module.label),
            group=AccountGroupOut(slug=group.slug, name=group.name) if group else None,
            enabled=group is not None and module.key in group.enabled_modules,
        )
        for module, group in leading_groups(db, account)
    ]


def export_out(export: AccountExport) -> ExportOut:
    """Builds the response model of an export.

    :param export: Export record.
    :return: The model.
    """
    return ExportOut(
        id=export.id,
        status=export.current_state,
        created_at=export.created_at,
        finished_at=export.finished_at,
        expires_at=export.expires_at,
        size_bytes=export.size_bytes,
        error=export.current_error,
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


def get_managed_account(account_id: uuid.UUID, user: ApiUser, db: DbSession) -> Account:
    """Loads an account the user owns, or any account for an app admin, as the web page does.

    :param account_id: Id from the path.
    :param user: User of the token.
    :param db: Database session of the request.
    :return: The account.
    :raises HTTPException: 404 when it does not exist or the user may not manage it.
    """
    account = db.get(Account, account_id) if user.is_admin else owned_account(db, user, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return account


ManagedAccount = Annotated[Account, Depends(get_managed_account)]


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


@router.put("/{account_id}/modules/{key}/group")
def put_leading_group(
    request: Request,
    body: LeadingGroupIn,
    account: ManagedAccount,
    db: DbSession,
    key: str,
    assistant: Annotated[bool, Depends(is_assistant_call)],
) -> list[LeadingGroupOut]:
    """Moves a module that runs in one group only to another group of the account (#691).

    The module goes off in the old group and on in the new one, the data stays. For owners of
    the account and app admins, never for an AI assistant: it decides who sees the data.

    :param request: Current request, its settings decide which modules the account includes.
    :param body: The group that leads the module from now on.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param key: Key of the module.
    :param assistant: Whether the call comes through the MCP server.
    :return: The leading groups after the change.
    :raises HTTPException: 403 for an assistant, 404 for a module without a leading group or an
        unknown group, 409 for a locked account, a module it does not include or a group that has
        just moved to another account.
    """
    refuse_assistant_call(assistant, _("Das Ändern der führenden Gruppe"))
    group = next((each for each in groups_of(db, account) if each.slug == body.group), None)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        set_leading_group(db, request.app.state.settings, account, key, group)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    except LeadingGroupError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return leading_groups_out(db, account)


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
def get_exports(account: OwnAccount, db: DbSession, paging: Paging) -> ExportPage:
    """Lists the exports of an account, newest first.

    :param account: Account from the path.
    :param db: Database session of the request.
    :param paging: The page.
    :return: The export jobs.
    """
    return ExportPage(**paging.cut(list_exports(db, account), export_out))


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
    try:
        export = start_export(
            db,
            settings,
            background,
            request.app.state.session_factory,
            lambda: create_export(db, account, user),
        )
    except ExportRunningError as error:
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    return export_out(export)


@router.get(
    "/{account_id}/exports/{export_id}/download",
    response_class=Response,
    responses=file_answer(ZIP, ranges=True),
)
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
