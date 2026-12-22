# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the app administration for app admins (#921, #970).

Accounts, creating a group, quota profiles and the shared catalog of reference pieces. The pages
that only read have a route too (#970): all groups, one account with usage and quota history, the
figures of all accounts and the general data of the installation. Every route
calls the same functions as the pages below ``/admin`` (``groups.accounts``, ``groups.creation``,
``quotas.profiles``, ``modules.noten.catalog.reference``). The caller must be an app admin
(``OIDC_ADMIN_GROUPS``), everybody else gets 403 like on the pages.

Two things stay with the web interface on purpose: deleting an account for good (it removes all
data of the account and cannot be undone; the admin does it on the page after typing the name) and
the factory reset.

The MCP gateway only reaches routes below a group, so none of these routes has a tool.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from tutti.access import ApiAdminUser
from tutti.api.accounts import export_out, usage_out
from tutti.api.groups import module_stats_out
from tutti.api.schemas import (
    AccountGroupOut,
    DayValue,
    ExportOut,
    ModuleStatsOut,
    UsageOut,
)
from tutti.build_info import build_info, changelog_url, license_url
from tutti.db import DbSession
from tutti.groups.account_export import list_exports
from tutti.groups.account_import import AccountImportError, import_upload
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
from tutti.groups.creation import GroupCreateError, create_group_as_admin
from tutti.groups.service import visible_groups
from tutti.i18n import N_, _
from tutti.mail import mail_status
from tutti.models import Account, AccountState, Group, Piece, QuotaMetric, QuotaProfile, User
from tutti.modules.noten.catalog import reference
from tutti.quotas import profiles
from tutti.quotas.entitlements import PROFILE_FIELDS
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError, usage_of
from tutti.stats.read import overview, quota_history

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

# Marked with N_ and translated where shown, the text is a module constant
NO_SUCH_USER = N_(
    "Es gibt keinen Benutzer mit dieser E-Mail-Adresse. Er muss sich schon einmal angemeldet haben."
)
# The catalog list shows at most this many pieces, a search narrows it down
CATALOG_LIMIT = 200


class AccountOwnerOut(BaseModel):
    """An owner of an account (#921)."""

    id: uuid.UUID = Field(description="Id of the user, `user_id` of the owner routes")
    display_name: str
    email: str | None


class AdminAccountOut(BaseModel):
    """An account as the app admin sees it (#921)."""

    id: uuid.UUID
    name: str
    state: AccountState
    owners: list[AccountOwnerOut]
    groups: list[AccountGroupOut]
    quota_profile_id: uuid.UUID | None = Field(description="Quota profile, `null` for none")
    quota_overrides: dict[QuotaMetric, int] = Field(
        description="Limits of the account that win over its profile (bytes for `storage`)"
    )


class AccountCreateIn(BaseModel):
    """A new account with its first owner (#921)."""

    name: str = Field(min_length=1, description="Name of the account")
    owner_email: str = Field(
        min_length=1, description="Email address of the first owner, who has logged in before"
    )


class AccountUpdateIn(BaseModel):
    """Changes to an account; a field left out stays as it is (#921)."""

    name: str | None = Field(default=None, min_length=1, description="New name")
    state: AccountState | None = Field(
        default=None, description="New state: `active`, `read_only` or `deletion`"
    )

    @model_validator(mode="after")
    def at_least_one(self) -> "AccountUpdateIn":
        """Refuses a body without any change.

        :return: The model.
        :raises ValueError: when neither name nor state is given.
        """
        if self.name is None and self.state is None:
            raise ValueError("name or state is required")
        return self


class AccountGroupMoveIn(BaseModel):
    """A group to hang on the account (#921)."""

    group_id: uuid.UUID = Field(description="Group to move, with its pieces, into the account")


class AccountOwnerIn(BaseModel):
    """A user to make an owner of the account (#921)."""

    email: str = Field(min_length=1, description="Email address of a user who has logged in before")


class AccountImportOut(BaseModel):
    """Result of importing an account export (#921)."""

    account: AdminAccountOut
    notes: list[str] = Field(description="What could not be taken over, in German, often empty")


class GroupCreateIn(BaseModel):
    """A new group (#921)."""

    name: str = Field(min_length=1, description="Display name of the group")
    slug: str = Field(default="", description="Short name for the address, derived from the name")
    account_id: uuid.UUID | None = Field(
        default=None, description="Account of the group, the oldest account when left out"
    )


class AdminGroupOut(BaseModel):
    """A group created by the app admin (#921)."""

    id: uuid.UUID
    slug: str
    name: str
    account_id: uuid.UUID


class QuotaProfileIn(BaseModel):
    """Name, limits and modules of a quota profile (#921).

    A limit that is `null` or left out means unlimited.
    """

    name: str = Field(min_length=1, description="Name, unique among the profiles")
    max_storage_bytes: int | None = Field(default=None, description="Storage in bytes")
    max_members: int | None = None
    max_groups: int | None = None
    max_import_pages_month: int | None = Field(default=None, description="Import pages a month")
    max_vision_pages_month: int | None = Field(
        default=None, description="Pages of the image analysis a month"
    )
    modules: list[str] = Field(
        default_factory=list, description="Keys of the included modules, empty for all modules"
    )


class QuotaProfileOut(QuotaProfileIn):
    """A quota profile (#921)."""

    id: uuid.UUID


class AccountQuotaIn(BaseModel):
    """Profile and own limits of an account (#921)."""

    profile_id: uuid.UUID | None = Field(
        default=None, description="Quota profile of the account, `null` for none"
    )
    overrides: dict[QuotaMetric, int] = Field(
        default_factory=dict,
        description="Limits of the account that win over the profile (bytes for `storage`)",
    )


class CatalogPieceIn(BaseModel):
    """A reference piece of the shared catalog (#921)."""

    title: str = Field(min_length=1, description="Title of the piece")
    composer: str | None = None
    arranger: str | None = None
    publisher: str | None = None
    genre: str | None = None
    gema_work_number: str | None = Field(default=None, description="GEMA work number")


class CatalogPieceOut(CatalogPieceIn):
    """A reference piece of the shared catalog (#921)."""

    id: uuid.UUID


class CatalogListOut(BaseModel):
    """Reference pieces of the shared catalog (#921)."""

    pieces: list[CatalogPieceOut] = Field(description="At most 200 pieces by title")
    total: int = Field(description="Number of all reference pieces, not only the matches")


class AdminAccountDetailOut(AdminAccountOut):
    """One account with usage, quota history and exports, as its page shows it (#970)."""

    usage: list[UsageOut] = Field(description="All counters of the account with their limits")
    quota_history: dict[str, list[DayValue]] = Field(
        description=(
            "Per figure (`quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages`) "
            "the values of the last 90 days"
        )
    )
    exports: list[ExportOut] = Field(description="Exports of the account, newest first")


class AdminAccountStatsOut(BaseModel):
    """The figures of one account in the overview of the app admin (#970), no title or person."""

    id: uuid.UUID | None = Field(description="Id of the account, `admin/accounts/{id}` shows it")
    name: str
    groups: int = Field(description="Number of groups of the account")
    figures: dict[str, int] = Field(
        description=(
            "Newest snapshot figures summed over the groups: `sets_complete`, `sets_incomplete`, "
            "`sets_missing`, `parts`, `storage_bytes`, `setlists`, `members`, `active_7`, "
            "`active_30`"
        )
    )
    quota: dict[str, int] = Field(
        description="Newest quota figures of the account by name (`quota_storage` and so on)"
    )
    modules: list[ModuleStatsOut] = Field(
        description="Snapshot figures of the modules at least one group has switched on"
    )


class AdminChangeOut(BaseModel):
    """One commit of the changelog of the running build (#970)."""

    subject: str
    commit: str = Field(description="Short hash, empty in the public image")
    category: str | None = Field(
        description="Key of the release-notes category, `null` for builds without categories"
    )


class AdminBuildOut(BaseModel):
    """What the running build knows about itself (#970)."""

    version: str | None = Field(description="Version `YYYY.MM.N`, `null` for a development build")
    revision: str | None = Field(description="Full commit hash, `null` when unknown")
    created: str | None = Field(description="Build time as ISO 8601 text, `null` when unknown")
    previous_tag: str | None = Field(description="Release the changes count from, `null` for none")
    changes: list[AdminChangeOut] = Field(description="Commits since `previous_tag`, newest first")


class AdminMailOut(BaseModel):
    """The email relay of the installation, without its password (#970)."""

    enabled: bool = Field(description="`false` without `SMTP_HOST` and `SMTP_FROM_ADDRESS`")
    host: str
    port: int
    security: str = Field(description="`starttls`, `ssl` or `none`")
    login: bool = Field(description="Whether a user name is set")
    sender: str = Field(description="Sender address, empty while sending is off")
    verify_tls: bool
    plain_login: bool = Field(description="`true` when the password goes over the net unencrypted")


class AdminGeneralOut(BaseModel):
    """The general data of the installation, as the page *Allgemein* shows them (#970)."""

    instance_name: str
    base_url: str
    oidc_provider: str = Field(
        description="`pocketid`, `authentik`, `authelia`, `entra` or `generic`"
    )
    build: AdminBuildOut
    changelog_url: str | None = Field(
        description="Release page or list of releases, `null` without `SOURCE_URL`"
    )
    source_url: str | None = Field(
        description="`SOURCE_URL` of the installation, `null` when unset"
    )
    license: str = Field(description="SPDX identifier of the licence of Tutti")
    license_url: str | None = Field(
        description="Licence text in the source repository, `null` without `SOURCE_URL`"
    )
    mail: AdminMailOut


def admin_account_out(db: DbSession, account: Account) -> AdminAccountOut:
    """Builds the response model of an account.

    :param db: Database session of the request.
    :param account: The account.
    :return: The model.
    """
    return AdminAccountOut(
        id=account.id,
        name=account.name,
        state=account.state,
        owners=[
            AccountOwnerOut(id=owner.id, display_name=owner.display_name, email=owner.email)
            for owner in account.owners
        ],
        groups=[AccountGroupOut(slug=g.slug, name=g.name) for g in groups_of(db, account)],
        quota_profile_id=account.quota_profile_id,
        quota_overrides={
            QuotaMetric(key): value
            for key, value in (account.quota_overrides or {}).items()
            if key in QuotaMetric._value2member_map_
        },
    )


def account_or_404(db: DbSession, account_id: uuid.UUID) -> Account:
    """Loads an account of the path.

    :param db: Database session of the request.
    :param account_id: Id from the path.
    :return: The account.
    :raises HTTPException: 404 for an unknown id.
    """
    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return account


def owner_by_email(db: DbSession, email: str) -> User:
    """Finds the user an owner route names.

    :param db: Database session of the request.
    :param email: Email address as sent.
    :return: The user.
    :raises HTTPException: 400 with the German text when nobody has this address.
    """
    owner = user_by_email(db, email)
    if owner is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(NO_SUCH_USER))
    return owner


@router.get("/accounts", response_model=list[AdminAccountOut])
def list_admin_accounts(admin: ApiAdminUser, db: DbSession) -> list[AdminAccountOut]:
    """Lists all accounts of the installation by name.

    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The accounts with owners, groups and quota.
    """
    return [admin_account_out(db, account) for account in list_accounts(db)]


@router.get("/accounts/{account_id}", response_model=AdminAccountDetailOut)
def get_admin_account(
    request: Request, account_id: uuid.UUID, admin: ApiAdminUser, db: DbSession
) -> AdminAccountDetailOut:
    """Reads one account with usage, quota history and exports (#970).

    :param request: Current request, its settings decide about the limits.
    :param account_id: Id from the path.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The account with owners, groups, quota and the figures of its page.
    :raises HTTPException: 404 for an unknown id.
    """
    account = account_or_404(db, account_id)
    return AdminAccountDetailOut(
        **admin_account_out(db, account).model_dump(),
        usage=[usage_out(line) for line in usage_of(db, request.app.state.settings, account.id)],
        quota_history={
            metric: [DayValue(day=day, value=value) for day, value in values]
            for metric, values in quota_history(db, account.id).items()
        },
        exports=[export_out(export) for export in list_exports(db, account)],
    )


@router.post("/accounts", status_code=status.HTTP_201_CREATED, response_model=AdminAccountOut)
def add_account(body: AccountCreateIn, admin: ApiAdminUser, db: DbSession) -> AdminAccountOut:
    """Creates an account with its first owner.

    :param body: Name and the email address of the owner.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The new account.
    :raises HTTPException: 400 for a bad name or an owner nobody has the address of.
    """
    owner = owner_by_email(db, body.owner_email)
    try:
        account = create_account(db, body.name, [owner])
    except AccountError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return admin_account_out(db, account)


@router.post("/accounts/import", status_code=status.HTTP_201_CREATED)
def import_account(
    request: Request,
    admin: ApiAdminUser,
    db: DbSession,
    file: Annotated[UploadFile, File(description="The ZIP written by an account export")],
    owner_email: Annotated[str, Form(description="Owner, empty for the caller")] = "",
) -> AccountImportOut:
    """Creates a new account from an uploaded account export (multipart).

    :param request: Current request.
    :param admin: The app admin, owner of the new account unless another is named.
    :param db: Database session of the request.
    :param file: The ZIP of an account export.
    :param owner_email: Email address of the owner, empty for the caller.
    :return: The new account and what could not be taken over.
    :raises HTTPException: 400 for an unusable archive or an owner nobody has the address of.
    """
    owner = owner_by_email(db, owner_email) if owner_email.strip() else admin
    try:
        account, notes = import_upload(db, request.app.state.settings, file.file, [owner])
    except AccountImportError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return AccountImportOut(account=admin_account_out(db, account), notes=notes)


@router.patch("/accounts/{account_id}", response_model=AdminAccountOut)
def update_account(
    account_id: uuid.UUID, body: AccountUpdateIn, admin: ApiAdminUser, db: DbSession
) -> AdminAccountOut:
    """Renames an account and or sets its state.

    :param account_id: Account from the path.
    :param body: New name and or state.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The changed account.
    :raises HTTPException: 404 for an unknown account, 400 for a bad name.
    """
    account = account_or_404(db, account_id)
    try:
        if body.name is not None:
            rename_account(db, account, body.name)
    except AccountError as error:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    if body.state is not None:
        set_state(db, account, body.state)
    db.commit()
    return admin_account_out(db, account)


@router.post("/accounts/{account_id}/groups", response_model=AdminAccountOut)
def add_group_to_account(
    account_id: uuid.UUID, body: AccountGroupMoveIn, admin: ApiAdminUser, db: DbSession
) -> AdminAccountOut:
    """Moves a group, with its pieces, into the account.

    :param account_id: Target account from the path.
    :param body: The group to move.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The target account.
    :raises HTTPException: 404 for an unknown account or group.
    """
    account = account_or_404(db, account_id)
    group = db.get(Group, body.group_id)
    if group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    move_group(db, group, account)
    db.commit()
    return admin_account_out(db, account)


@router.post(
    "/accounts/{account_id}/owners",
    status_code=status.HTTP_201_CREATED,
    response_model=AdminAccountOut,
)
def add_account_owner(
    account_id: uuid.UUID, body: AccountOwnerIn, admin: ApiAdminUser, db: DbSession
) -> AdminAccountOut:
    """Makes a user an owner of the account.

    :param account_id: Account from the path.
    :param body: Email address of the new owner.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The account.
    :raises HTTPException: 404 for an unknown account, 400 when nobody has the address.
    """
    account = account_or_404(db, account_id)
    add_owner(db, account, owner_by_email(db, body.email))
    db.commit()
    return admin_account_out(db, account)


@router.delete("/accounts/{account_id}/owners/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_account_owner(
    account_id: uuid.UUID, user_id: uuid.UUID, admin: ApiAdminUser, db: DbSession
) -> Response:
    """Takes an owner away; the last one stays.

    :param account_id: Account from the path.
    :param user_id: Owner to remove.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown account or a user who is no owner, 400 for the last
        owner.
    """
    account = account_or_404(db, account_id)
    owner = next((o for o in account.owners if o.id == user_id), None)
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        remove_owner(db, account, owner)
    except AccountError as error:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/accounts/{account_id}/quota", response_model=AdminAccountOut)
def set_account_quota(
    account_id: uuid.UUID, body: AccountQuotaIn, admin: ApiAdminUser, db: DbSession
) -> AdminAccountOut:
    """Assigns a quota profile to an account and sets its own limits.

    :param account_id: Account from the path.
    :param body: Profile and the limits that win over it.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The account.
    :raises HTTPException: 404 for an unknown account or profile, 400 for a limit that is not
        allowed.
    """
    account = account_or_404(db, account_id)
    profile = None
    if body.profile_id is not None:
        profile = db.get(QuotaProfile, body.profile_id)
        if profile is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        profiles.set_account_quota(db, account, profile, body.overrides)
    except profiles.InvalidLimitError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return admin_account_out(db, account)


@router.get("/groups", response_model=list[AdminGroupOut])
def list_admin_groups(admin: ApiAdminUser, db: DbSession) -> list[AdminGroupOut]:
    """Lists every group of the installation by name, not those of accounts to be deleted (#970).

    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The groups with the account each one belongs to.
    """
    return [
        AdminGroupOut(id=group.id, slug=group.slug, name=group.name, account_id=group.account_id)
        for group in visible_groups(db, admin)
    ]


@router.get("/stats", response_model=list[AdminAccountStatsOut])
def get_admin_stats(admin: ApiAdminUser, db: DbSession) -> list[AdminAccountStatsOut]:
    """Gives the figures of all accounts, without titles or names of people (#970).

    :param admin: The app admin.
    :param db: Database session of the request.
    :return: One entry per account by name, from the nightly table, so at most a day old.
    """
    return [
        AdminAccountStatsOut(
            id=row.account_id,
            name=row.name,
            groups=row.groups,
            figures=row.figures,
            quota=row.quota,
            modules=module_stats_out(row.modules),
        )
        for row in overview(db)
    ]


@router.get("/general", response_model=AdminGeneralOut)
def get_admin_general(request: Request, admin: ApiAdminUser) -> AdminGeneralOut:
    """Gives version, changelog, provider, email relay and licence of the installation (#970).

    :param request: Current request, its settings are read.
    :param admin: The app admin.
    :return: The data of the page *Allgemein*; secrets such as the SMTP password are not in it.
    """
    settings = request.app.state.settings
    info = build_info()
    mail = mail_status(settings)
    return AdminGeneralOut(
        instance_name=settings.instance_name,
        base_url=settings.base_url,
        oidc_provider=settings.oidc_provider,
        build=AdminBuildOut(
            version=info.version or None,
            revision=info.revision or None,
            created=info.created or None,
            previous_tag=info.previous_tag or None,
            changes=[
                AdminChangeOut(subject=each.subject, commit=each.commit, category=each.category)
                for each in info.changes
            ],
        ),
        changelog_url=changelog_url(settings.source_url, info),
        source_url=settings.source_url or None,
        license="AGPL-3.0-or-later",
        license_url=license_url(settings.source_url),
        mail=AdminMailOut(
            enabled=mail.enabled,
            host=mail.host,
            port=mail.port,
            security=settings.smtp_security,
            login=mail.login,
            sender=mail.sender,
            verify_tls=mail.verify_tls,
            plain_login=mail.plain_login,
        ),
    )


@router.post("/groups", status_code=status.HTTP_201_CREATED, response_model=AdminGroupOut)
def create_group(
    request: Request, body: GroupCreateIn, admin: ApiAdminUser, db: DbSession
) -> AdminGroupOut:
    """Creates a group; the caller becomes its first member with the editor role.

    :param request: Current request.
    :param body: Name, optional slug and account.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The new group.
    :raises HTTPException: 400 for a slug that is empty or taken or an unknown account, 409 with
        the code of the quota when the account may not have another group.
    """
    try:
        group = create_group_as_admin(
            db, request.app.state.settings, admin, body.name, body.slug, body.account_id
        )
    except GroupCreateError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    except QuotaExceededError as error:
        raise api_error(error) from error
    db.commit()
    return AdminGroupOut(id=group.id, slug=group.slug, name=group.name, account_id=group.account_id)


def profile_out(profile: QuotaProfile) -> QuotaProfileOut:
    """Builds the response model of a quota profile.

    :param profile: The profile.
    :return: The model.
    """
    limits = {field: getattr(profile, field) for field in PROFILE_FIELDS.values()}
    return QuotaProfileOut(
        id=profile.id, name=profile.name, modules=list(profile.modules or []), **limits
    )


def limits_of(body: QuotaProfileIn) -> dict[QuotaMetric, int | None]:
    """Reads the limits of a profile body.

    :param body: Body of a profile route.
    :return: Limit per counter, ``None`` for unlimited.
    """
    return {metric: getattr(body, field) for metric, field in PROFILE_FIELDS.items()}


def profile_or_404(db: DbSession, profile_id: uuid.UUID) -> QuotaProfile:
    """Loads a quota profile of the path.

    :param db: Database session of the request.
    :param profile_id: Id from the path.
    :return: The profile.
    :raises HTTPException: 404 for an unknown id.
    """
    profile = db.get(QuotaProfile, profile_id)
    if profile is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return profile


@router.get("/quota-profiles", response_model=list[QuotaProfileOut])
def list_quota_profiles(admin: ApiAdminUser, db: DbSession) -> list[QuotaProfileOut]:
    """Lists the quota profiles by name.

    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The profiles.
    """
    rows = db.scalars(select(QuotaProfile).order_by(QuotaProfile.name))
    return [profile_out(profile) for profile in rows]


@router.post("/quota-profiles", status_code=status.HTTP_201_CREATED, response_model=QuotaProfileOut)
def add_quota_profile(body: QuotaProfileIn, admin: ApiAdminUser, db: DbSession) -> QuotaProfileOut:
    """Creates a quota profile.

    :param body: Name, limits and modules.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The new profile.
    :raises HTTPException: 400 for an empty or taken name or a limit that is not allowed.
    """
    profile = QuotaProfile(name="")
    try:
        profiles.save_profile(db, profile, body.name, limits_of(body), body.modules)
    except (profiles.InvalidLimitError, profiles.QuotaProfileError) as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return profile_out(profile)


@router.put("/quota-profiles/{profile_id}", response_model=QuotaProfileOut)
def save_quota_profile(
    profile_id: uuid.UUID, body: QuotaProfileIn, admin: ApiAdminUser, db: DbSession
) -> QuotaProfileOut:
    """Replaces a quota profile; accounts that use it get the new limits at once.

    :param profile_id: Profile from the path.
    :param body: Name, limits and modules.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The saved profile.
    :raises HTTPException: 404 for an unknown profile, 400 for an empty or taken name or a limit
        that is not allowed.
    """
    profile = profile_or_404(db, profile_id)
    try:
        profiles.save_profile(db, profile, body.name, limits_of(body), body.modules)
    except (profiles.InvalidLimitError, profiles.QuotaProfileError) as error:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return profile_out(profile)


@router.delete("/quota-profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_quota_profile(profile_id: uuid.UUID, admin: ApiAdminUser, db: DbSession) -> Response:
    """Deletes a quota profile; accounts that used it are unlimited afterwards.

    :param profile_id: Profile from the path.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown profile.
    """
    profiles.delete_profile(db, profile_or_404(db, profile_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def piece_out(piece: Piece) -> CatalogPieceOut:
    """Builds the response model of a reference piece.

    :param piece: The piece.
    :return: The model.
    """
    return CatalogPieceOut(
        id=piece.id,
        title=piece.title,
        composer=piece.composer,
        arranger=piece.arranger,
        publisher=piece.publisher,
        genre=piece.genre,
        gema_work_number=piece.gema_work_number,
    )


def reference_piece_or_404(db: DbSession, piece_id: uuid.UUID) -> Piece:
    """Loads a reference piece of the path.

    :param db: Database session of the request.
    :param piece_id: Id from the path.
    :return: The piece.
    :raises HTTPException: 404 for an unknown id or a piece that belongs to an account.
    """
    piece = reference.get_reference_piece(db, piece_id)
    if piece is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return piece


@router.get("/catalog", response_model=CatalogListOut)
def list_catalog(
    admin: ApiAdminUser, db: DbSession, q: Annotated[str, Query(description="Search text")] = ""
) -> CatalogListOut:
    """Lists the reference pieces of the shared catalog.

    :param admin: The app admin.
    :param db: Database session of the request.
    :param q: Search text, empty for all.
    :return: At most 200 pieces and the number of all.
    """
    pieces, total = reference.list_reference_pieces(db, q, CATALOG_LIMIT)
    return CatalogListOut(pieces=[piece_out(piece) for piece in pieces], total=total)


@router.post("/catalog", status_code=status.HTTP_201_CREATED, response_model=CatalogPieceOut)
def add_catalog_piece(body: CatalogPieceIn, admin: ApiAdminUser, db: DbSession) -> CatalogPieceOut:
    """Adds a reference piece.

    :param body: Title and the further fields.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The new piece.
    :raises HTTPException: 400 for a title that is only blanks.
    """
    try:
        piece = reference.save_reference_piece(db, None, body.title, body.model_dump())
    except reference.ReferencePieceError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return piece_out(piece)


@router.put("/catalog/{piece_id}", response_model=CatalogPieceOut)
def save_catalog_piece(
    piece_id: uuid.UUID, body: CatalogPieceIn, admin: ApiAdminUser, db: DbSession
) -> CatalogPieceOut:
    """Replaces a reference piece; copies already made for accounts stay as they are.

    :param piece_id: Piece from the path.
    :param body: Title and the further fields, a field left out is emptied.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: The saved piece.
    :raises HTTPException: 404 for an unknown piece, 400 for a title that is only blanks.
    """
    piece = reference_piece_or_404(db, piece_id)
    try:
        reference.save_reference_piece(db, piece, body.title, body.model_dump())
    except reference.ReferencePieceError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return piece_out(piece)


@router.delete("/catalog/{piece_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_catalog_piece(piece_id: uuid.UUID, admin: ApiAdminUser, db: DbSession) -> Response:
    """Deletes a reference piece that no score set uses.

    :param piece_id: Piece from the path.
    :param admin: The app admin.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 for an unknown piece, 400 when a score set still uses it.
    """
    piece = reference_piece_or_404(db, piece_id)
    try:
        reference.delete_reference_piece(db, piece)
    except reference.ReferencePieceError as error:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
