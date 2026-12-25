# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group endpoints of the core API: roles, permissions, settings and the roles of members.

Roles need the permission ``gruppe.rollen`` (an owner of the group), the rules are the ones of the
web administration, they live in ``tutti.groups.role_admin``. The settings of the group (name,
print design, modules, logo, heading font, short name, #918) need the group admin and live in
``tutti.groups.settings``. Objects named in
the path are loaded restricted to the group, so a foreign id answers 404.
"""

import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tutti.access import (
    ApiGroupAccessAlsoReadOnly,
    ApiGroupAdminAccess,
    ApiRolesAdminAccess,
    RequirePermission,
    context_again,
    refuse_assistant,
)
from tutti.api.errors import ApiError, refusal, refused_field
from tutti.api.paging import Paging
from tutti.api.schemas import (
    DayValue,
    GroupModulesIn,
    GroupModuleSwitchOut,
    GroupSettingsIn,
    GroupSettingsOut,
    GroupSlugIn,
    LeaveOut,
    MemberAddInput,
    MemberCandidateOut,
    MemberOut,
    MemberRolesInput,
    ModuleFigureOut,
    ModuleInfo,
    ModuleOrderIn,
    ModuleOrderOut,
    ModuleStatsOut,
    OpenLoansOut,
    PermissionOut,
    RoleInput,
    RoleLogEntry,
    RoleLogPage,
    RoleOut,
    StatsOut,
    TopScoreSetOut,
    UsageOut,
)
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.groups.account_lock import GroupMovedError
from tutti.groups.design import PRINT_FONTS
from tutti.groups.membership import (
    MAX_EMAIL,
    MemberAddError,
    RemovalForbiddenError,
    check_removal,
    find_newcomer,
    leave_group,
    take_in,
    users_without_membership,
)
from tutti.groups.membership import remove_member as remove_member_from_group
from tutti.groups.module_order import ModuleOrderError, reset_module_order, save_module_order
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    RoleProblem,
    add_role_member,
    count_log,
    create_role,
    delete_role,
    german_log_detail,
    list_roles,
    lock_leaving,
    member_counts,
    recent_log,
    register_roles_of,
    remove_role_member,
    role_in_group,
    set_member_roles,
    update_role,
)
from tutti.groups.service import SLUG_UNAVAILABLE, SlugError, rename_group_slug, slugify
from tutti.groups.settings import (
    GroupSettingsError,
    remove_heading_font,
    remove_logo,
    replace_heading_font,
    replace_logo,
    save_group_settings,
    save_modules,
)
from tutti.i18n import _
from tutti.input_limits import check_count
from tutti.loans.service import OpenLoansSummary, own_open_loans, removal_summary
from tutti.models import GroupRole, Membership, User
from tutti.modules import (
    MODULES,
    ApiGroupStatsAccess,
    ModuleNeededError,
    ordered_modules,
    permission_sections,
    stats_module_keys,
)
from tutti.modules.leading import ModuleTakenError, any_unled, led_elsewhere
from tutti.permissions import GROUP_ADMIN, ROLES_ADMIN
from tutti.quotas.entitlements import entitlements_for
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError, usage_of
from tutti.stats.read import ModuleFigures, StatsData, group_stats, restrict_stats
from tutti.storage import RejectedUploadError

router = APIRouter(prefix="/api/v1/g/{slug}", tags=["groups"])


def refused(error: RoleError) -> HTTPException:
    """Turns a refused change into the matching HTTP error.

    :param error: The refusal of the role rules.
    :return: Exception to raise, its detail is the German message.
    """
    unknown = error.problem == RoleProblem.UNKNOWN_ROLE
    return refusal(404 if unknown else 422, error)


def role_out(role: GroupRole, counts: dict[uuid.UUID, int]) -> RoleOut:
    """Builds the response model of a role.

    :param role: Role with its permissions loaded.
    :param counts: Number of holders by role id.
    :return: The model.
    """
    return RoleOut(
        id=role.id,
        name=role.name,
        standard=role.key is not None,
        permissions=sorted(role.permission_keys),
        member_count=counts.get(role.id, 0),
    )


def member_out(membership: Membership, register_role_ids: set[uuid.UUID]) -> MemberOut:
    """Builds the response model of a member.

    :param membership: Membership with user and roles loaded.
    :param register_role_ids: Roles the member holds because of a function (#714).
    :return: The model.
    """
    return MemberOut(
        id=membership.id,
        display_name=membership.user.display_name,
        email=membership.user.email,
        role_ids=sorted(role.id for role in membership.roles),
        register_role_ids=sorted(register_role_ids),
    )


def get_role(role_id: uuid.UUID, ctx: ApiRolesAdminAccess, db: DbSession) -> GroupRole:
    """Loads the role of the path, restricted to the group.

    :param role_id: Id from the path.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The role.
    :raises HTTPException: 404 when it belongs to another group.
    """
    role = role_in_group(db, ctx.group, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return role


GroupRoleByPath = Annotated[GroupRole, Depends(get_role)]


def get_member(membership_id: uuid.UUID, ctx: ApiRolesAdminAccess, db: DbSession) -> Membership:
    """Loads the membership of the path, restricted to the group.

    :param membership_id: Id from the path.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The membership.
    :raises HTTPException: 404 when it belongs to another group.
    """
    member = db.scalar(
        select(Membership)
        .where(Membership.id == membership_id, Membership.group_id == ctx.group.id)
        .options(selectinload(Membership.roles), selectinload(Membership.user))
    )
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return member


MemberByPath = Annotated[Membership, Depends(get_member)]


@router.get("/permissions")
def list_permissions(ctx: ApiRolesAdminAccess) -> list[PermissionOut]:
    """Lists the permissions a role of this group can grant.

    :param ctx: Group context of an owner.
    :return: Core permissions and those of the modules the group has switched on.
    """
    module_keys = {shown(module.label): module.key for module in MODULES}
    return [
        PermissionOut(key=p.key, label=str(p.label), module=module_keys.get(label))
        for label, permissions in permission_sections(ctx.group)
        for p in permissions
    ]


@router.get("/roles")
def get_roles(ctx: ApiRolesAdminAccess, db: DbSession) -> list[RoleOut]:
    """Lists the roles of the group, standard roles first.

    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The roles with their permissions and number of holders.
    """
    counts = member_counts(db, ctx.group)
    return [role_out(role, counts) for role in list_roles(db, ctx.group)]


def module_order_out(ctx: ApiGroupAdminAccess) -> ModuleOrderOut:
    """Builds the answer of the module order routes.

    :param ctx: Group context of a group admin.
    :return: The enabled modules in display order.
    """
    return ModuleOrderOut(
        modules=[ModuleInfo(key=m.key, label=shown(m.label)) for m in ordered_modules(ctx.group)]
    )


@router.put("/modules/order")
def set_module_order(
    body: ModuleOrderIn, ctx: ApiGroupAdminAccess, db: DbSession
) -> ModuleOrderOut:
    """Sets the order of the modules of the group, as in the web administration (#738).

    :param body: Module keys, first to last.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The switched-on modules in the resulting display order.
    :raises HTTPException: 422 for an unknown or repeated key or a list that is too long.
    """
    try:
        save_module_order(ctx.group, body.modules)
    except ModuleOrderError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return module_order_out(ctx)


@router.delete("/modules/order")
def reset_modules_order(ctx: ApiGroupAdminAccess, db: DbSession) -> ModuleOrderOut:
    """Returns the order of the modules of the group to the default (#738).

    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The switched-on modules in the default order.
    """
    reset_module_order(ctx.group)
    db.commit()
    return module_order_out(ctx)


def settings_out(request: Request, ctx: ApiGroupAdminAccess, db: DbSession) -> GroupSettingsOut:
    """Builds the answer of the settings routes from the stored group.

    :param request: Current request, its settings decide which modules the account includes.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: All settings of the group.
    """
    group = ctx.group
    elsewhere = led_elsewhere(db, group)
    included = entitlements_for(request.app.state.settings).limits_for(db, group.account_id).modules
    return GroupSettingsOut(
        name=group.name,
        slug=group.slug,
        print_primary_color=group.print_primary_color,
        print_accent_color=group.print_accent_color,
        print_font=group.print_font,
        print_fonts=list(PRINT_FONTS),
        modules=[
            GroupModuleSwitchOut(
                key=module.key,
                label=shown(module.label),
                enabled=module.key in group.enabled_modules,
                available=included is None or module.key in included,
                leading_group=elsewhere[module.key].name if module.key in elsewhere else None,
            )
            for module in MODULES
        ],
        logo_name=group.logo_original_name,
        has_logo=group.logo_path is not None,
        logo_uploaded_at=group.logo_uploaded_at,
        heading_font_name=group.print_heading_font_name,
    )


@router.get("/settings")
def get_group_settings(
    request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> GroupSettingsOut:
    """Reads the settings of the group, as shown under Administration → General (#918).

    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: Name, short name, print design, every module with its state, logo and heading font.
    """
    return settings_out(request, ctx, db)


@router.put("/settings")
def put_group_settings(
    body: GroupSettingsIn, request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> GroupSettingsOut:
    """Saves name and print design of the group (#918).

    :param body: Name, colors and print font.
    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The settings after the change.
    :raises HTTPException: 422 for an empty name, a color that is no `#rrggbb` or an unknown font.
    """
    try:
        save_group_settings(
            ctx.group,
            body.name,
            body.print_primary_color,
            body.print_accent_color,
            body.print_font,
        )
    except GroupSettingsError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return settings_out(request, ctx, db)


@router.put("/settings/slug")
def put_group_slug(
    body: GroupSlugIn, request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> GroupSettingsOut:
    """Changes the short name of the group; the old address keeps redirecting (#830, #918).

    The paths of this group change with it: later requests use the new `slug` of the answer.

    :param body: The new short name as entered, normalised like at creation.
    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The settings with the new `slug`.
    :raises HTTPException: 422 when nothing usable is left, 409 when another group has the name.
    """
    if not slugify(body.slug):
        raise refused_field(
            "slug", _("Bitte einen Kurznamen mit Buchstaben oder Ziffern eingeben.")
        )
    try:
        rename_group_slug(db, ctx.group, body.slug)
        db.commit()
    except SlugError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    except IntegrityError as error:
        db.rollback()
        message = _(SLUG_UNAVAILABLE)
        raise ApiError(
            status.HTTP_409_CONFLICT, "already_exists", message, fields=[("slug", message)]
        ) from error
    return settings_out(request, ctx, db)


@router.put("/settings/modules")
def put_group_modules(
    body: GroupModulesIn, request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> GroupSettingsOut:
    """Switches the modules of the group on or off (#918).

    Only the visibility changes, the data of a module that is off stays. The order is set with
    `PUT /modules/order`.

    :param body: Keys of the modules that are on afterwards.
    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The settings after the change.
    :raises HTTPException: 422 for an unknown key, 403 for a module the account does not include
        and, through the MCP server, for one no group of the account leads yet (#1078), 409 for
        one that another group of the account leads (#691) or a group that has just moved to
        another account and, as `already_lent`, for the inventory while a partner group has issued
        shared items (#1110).
    """
    if ctx.assistant and any_unled(db, ctx.group, body.modules):
        refuse_assistant(
            ctx, _("Das erste Einschalten eines Moduls, das nur eine Gruppe des Vereins führt,")
        )
    try:
        refused = save_modules(request.app.state.settings, db, ctx.group, body.modules, strict=True)
    except GroupSettingsError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except (ModuleTakenError, ModuleNeededError, GroupMovedError) as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from error
    if refused:
        db.rollback()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            _("Das Konto enthält diese Module nicht: %(modules)s")
            % {"modules": ", ".join(refused)},
        )
    db.commit()
    return settings_out(request, ctx, db)


@router.put("/settings/logo")
def put_group_logo(
    request: Request,
    ctx: ApiGroupAdminAccess,
    db: DbSession,
    file: Annotated[UploadFile, File(description="Logo as PNG, JPEG, WebP or SVG, at most 2 MB")],
) -> GroupSettingsOut:
    """Replaces the logo of the group (#918).

    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :param file: The image; the check is the one of the web administration.
    :return: The settings after the change.
    :raises HTTPException: 422 for a file that is too large or no supported image, 409 when the
        storage of the account is full.
    """
    try:
        replace_logo(db, request.app.state.settings, ctx.group, ctx.user, file.file, file.filename)
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except RejectedUploadError as error:
        db.rollback()
        raise refused_field("file", error.message) from error
    db.commit()
    return settings_out(request, ctx, db)


@router.delete("/settings/logo")
def delete_group_logo(
    request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> GroupSettingsOut:
    """Removes the logo of the group (#918).

    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The settings after the change; without a logo nothing changes.
    """
    remove_logo(db, request.app.state.settings, ctx.group)
    db.commit()
    return settings_out(request, ctx, db)


@router.put("/settings/heading-font")
def put_group_heading_font(
    request: Request,
    ctx: ApiGroupAdminAccess,
    db: DbSession,
    file: Annotated[UploadFile, File(description="Font as WOFF2, WOFF, TTF or OTF, at most 2 MB")],
) -> GroupSettingsOut:
    """Replaces the heading font of the print design (#918).

    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :param file: The font; it is stored anew as WOFF2.
    :return: The settings after the change.
    :raises HTTPException: 422 when the file is no usable font, 409 when the storage of the
        account is full.
    """
    try:
        replace_heading_font(db, request.app.state.settings, ctx.group, file.file, file.filename)
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except RejectedUploadError as error:
        db.rollback()
        raise refused_field("file", error.message) from error
    db.commit()
    return settings_out(request, ctx, db)


@router.delete("/settings/heading-font")
def delete_group_heading_font(
    request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> GroupSettingsOut:
    """Removes the heading font, printouts use the print font again (#918).

    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The settings after the change.
    """
    remove_heading_font(db, request.app.state.settings, ctx.group)
    db.commit()
    return settings_out(request, ctx, db)


@router.get("/usage")
def get_usage(request: Request, ctx: ApiGroupAdminAccess, db: DbSession) -> list[UsageOut]:
    """Lists the counters of the account of the group with their limits.

    :param request: Current request, its settings decide about the limits.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: One entry per counter; the whole account counts, not only this group.
    """
    return [
        UsageOut(
            metric=line.metric,
            used=line.used,
            limit=line.limit,
            percent=line.percent,
            level=line.level,
        )
        for line in usage_of(db, request.app.state.settings, ctx.group.account_id)
    ]


def module_stats_out(sections: Sequence[ModuleFigures]) -> list[ModuleStatsOut]:
    """Builds the response models of the figures the modules announce.

    :param sections: One section per module, from the statistics of a group or of the accounts.
    :return: The models in the order of the sections.
    """
    return [
        ModuleStatsOut(
            module=section.key,
            label=section.label,
            figures=[
                ModuleFigureOut(
                    key=f.key,
                    label=f.label,
                    value=f.value,
                    kind="last_30_days" if f.additive else "snapshot",
                )
                for f in section.figures
            ],
        )
        for section in sections
    ]


def stats_out(data: StatsData) -> StatsOut:
    """Builds the response model of the statistics of a group.

    :param data: Figures read from the daily table.
    :return: The model.
    """
    return StatsOut(
        snapshot_day=data.snapshot_day,
        current=data.current,
        last_30_days=data.last_30_days,
        downloads_per_day=[DayValue(day=day, value=value) for day, value in data.downloads_per_day],
        top_score_sets=[TopScoreSetOut(title=t, downloads=c) for t, c in data.top_score_sets],
        import_unchanged_percent=data.import_unchanged_percent,
        import_average_wait_seconds=data.import_average_wait_seconds,
        import_average_run_seconds=data.import_average_run_seconds,
        modules=module_stats_out(data.modules),
    )


@router.get("/stats")
def get_stats(ctx: ApiGroupStatsAccess, db: DbSession) -> StatsOut:
    """Returns the statistics of the group: stock, use, downloads and imports.

    :param ctx: Group context of a member who may write in a module or runs the group (#666).
    :param db: Database session of the request.
    :return: The figures; they come from the nightly table, so they are at most a day old. Who
        does not run the group gets only the figures of the modules they write in.
    """
    return stats_out(restrict_stats(group_stats(db, ctx.group), stats_module_keys(ctx)))


@router.get("/roles/log")
def get_role_log(ctx: ApiRolesAdminAccess, db: DbSession, paging: Paging) -> RoleLogPage:
    """Lists the latest changes of roles and assignments.

    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :param paging: The page.
    :return: Entries, newest first.
    """
    return RoleLogPage(
        **paging.of(
            recent_log(db, ctx.group, paging.per_page, paging.offset),
            count_log(db, ctx.group),
            lambda entry: RoleLogEntry(
                at=entry.at,
                actor=entry.actor_name,
                action=entry.action,
                subject=entry.subject,
                detail=german_log_detail(entry) or None,
            ),
        )
    )


@router.post("/roles", status_code=status.HTTP_201_CREATED)
def post_role(data: RoleInput, ctx: ApiRolesAdminAccess, db: DbSession) -> RoleOut:
    """Creates an own role.

    :param data: Name and permissions.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The new role.
    :raises HTTPException: 403 for a call through the MCP server, 422 or 409
        when the rules refuse it.
    """
    refuse_assistant(ctx, _("Das Ändern von Rollen und Berechtigungen"))
    try:
        role = create_role(db, ctx.group, data.name, data.permissions, Actor.of(ctx.user))
    except RoleError as error:
        raise refused(error) from error
    db.commit()
    return role_out(role, {})


@router.put("/roles/{role_id}")
def put_role(
    data: RoleInput, ctx: ApiRolesAdminAccess, role: GroupRoleByPath, db: DbSession
) -> RoleOut:
    """Renames an own role and replaces its permissions.

    :param data: New name and permissions.
    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param db: Database session of the request.
    :return: The changed role.
    :raises HTTPException: 403 for a call through the MCP server, 422 or 409
        when the rules refuse it.
    """
    refuse_assistant(ctx, _("Das Ändern von Rollen und Berechtigungen"))
    try:
        update_role(db, ctx.group, role, data.name, data.permissions, Actor.of(ctx.user))
    except RoleError as error:
        raise refused(error) from error
    db.commit()
    return role_out(role, member_counts(db, ctx.group))


@router.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_role(ctx: ApiRolesAdminAccess, role: GroupRoleByPath, db: DbSession) -> Response:
    """Deletes an own role nobody holds.

    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 403 for a call through the MCP server, 409 for standard roles and roles
        still assigned.
    """
    refuse_assistant(ctx, _("Das Ändern von Rollen und Berechtigungen"))
    try:
        delete_role(db, ctx.group, role, Actor.of(ctx.user))
    except RoleError as error:
        raise refused(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/members")
def get_members(ctx: ApiRolesAdminAccess, db: DbSession) -> list[MemberOut]:
    """Lists the members of the group with their roles.

    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: Members sorted by name.
    """
    members = db.scalars(
        select(Membership)
        .join(User)
        .where(Membership.group_id == ctx.group.id)
        .options(selectinload(Membership.roles), selectinload(Membership.user))
        .order_by(User.display_name.collate("german"))
    ).all()
    from_register = register_roles_of(db, [member.id for member in members])
    return [member_out(member, from_register.get(member.id, set())) for member in members]


def get_group_member(
    membership_id: uuid.UUID, ctx: ApiGroupAdminAccess, db: DbSession
) -> Membership:
    """Loads the membership of the path for a group admin, restricted to the group.

    :param membership_id: Id from the path.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The membership.
    :raises HTTPException: 404 when it belongs to another group.
    """
    member = db.scalar(
        select(Membership)
        .where(Membership.id == membership_id, Membership.group_id == ctx.group.id)
        .options(selectinload(Membership.roles), selectinload(Membership.user))
    )
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return member


GroupMemberByPath = Annotated[Membership, Depends(get_group_member)]


def open_loans_out(summary: OpenLoansSummary) -> OpenLoansOut:
    """Builds the answer with what a member still has of the group.

    :param summary: Open loans by kind.
    :return: The number and the sentence part.
    """
    return OpenLoansOut(total=summary.total, phrase=summary.phrase)


@router.get("/members/candidates")
def get_member_candidates(
    ctx: ApiGroupAdminAccess,
    db: DbSession,
    email: Annotated[
        str, Query(max_length=MAX_EMAIL, description="Only users with exactly this address")
    ] = "",
) -> list[MemberCandidateOut]:
    """Lists the signed-in users the group may take in (#919).

    With more than one account in the installation, users who wait without a group are only listed
    when `email` names their exact address, or for an app admin (#1125).

    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :param email: Only users with exactly this address.
    :return: Users without a group and members of other groups of the same account, by name.
    :raises HTTPException: 403 for a call through the MCP server.
    """
    refuse_assistant(ctx, _("Das Aufnehmen von Mitgliedern"))
    return [
        MemberCandidateOut(id=user.id, display_name=user.display_name, email=user.email)
        for user in users_without_membership(db, ctx.group, email=email, sees_all=ctx.user.is_admin)
    ]


@router.post("/members", status_code=status.HTTP_201_CREATED)
def post_member(
    body: MemberAddInput, request: Request, ctx: ApiGroupAdminAccess, db: DbSession
) -> MemberOut:
    """Takes a signed-in user into the group, as the board does in the web (#919).

    :param body: The user and optionally the roles.
    :param request: Current request, its settings decide about the member limit.
    :param ctx: Group context of a group admin.
    :param db: Database session of the request.
    :return: The new member; without roles they start as `Mitglied`.
    :raises HTTPException: 403 for a call through the MCP server or for roles from a caller
        without `gruppe.rollen`, 404 for an unknown user (also one the group may not take in) or
        role, 409 for a member already in the group or a full member limit, 403 in a read-only
        account.
    """
    refuse_assistant(ctx, _("Das Aufnehmen von Mitgliedern"))
    owner = ctx.can(ROLES_ADMIN)
    if body.role_ids and not owner:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _("Rollen vergibt nur ein Besitzer."))
    # Only users of `GET /members/candidates` (or a member already, which is a 409 below): users
    # of other accounts and service users stay as unknown as an invented id
    user = find_newcomer(
        db, ctx.group, body.user_id, email=body.email or "", sees_all=ctx.user.is_admin
    )
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    check_count("role_ids", len(body.role_ids))
    roles = [role_in_group(db, ctx.group, role_id) for role_id in dict.fromkeys(body.role_ids)]
    if None in roles:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        member = take_in(
            db,
            ctx.group,
            user,
            [role for role in roles if role is not None],
            may_choose_roles=owner,
            actor=Actor.of(ctx.user),
            settings=request.app.state.settings,
        )
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except MemberAddError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return member_out(member, register_roles_of(db, [member.id]).get(member.id, set()))


@router.delete("/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_member(
    request: Request,
    ctx: ApiGroupAdminAccess,
    member: GroupMemberByPath,
    db: DbSession,
    confirm: Annotated[
        bool, Query(description="Remove although the member still has open loans")
    ] = False,
) -> Response:
    """Removes a member from the group, as the board does in the web (#919).

    Their loans stay open with the name of the member.

    :param request: Current request.
    :param ctx: Group context of a group admin.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :param confirm: Remove although the member still has open loans.
    :return: Empty answer.
    :raises HTTPException: 403 for a call through the MCP server or when a group admin without
        `gruppe.rollen` removes an owner, 409 for the last owner and with `open_loans`
        when the member still has loans and `confirm` is not set.
    """
    refuse_assistant(ctx, _("Das Entfernen von Mitgliedern"))
    # The rights of the caller count as they are after the wait as well (#1241)
    lock_leaving(db, ctx.group, member)
    ctx = RequirePermission(GROUP_ADMIN)(context_again(request, db, ctx))
    try:
        check_removal(db, ctx.group, member, may_remove_owner=ctx.can(ROLES_ADMIN))
    except RemovalForbiddenError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN) from error
    except RoleError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    summary = removal_summary(db, ctx, member)
    if summary.total and not confirm:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "open_loans",
            _("Das Mitglied hat noch %(what)s.") % {"what": summary.phrase},
            more={"total": summary.total, "phrase": summary.phrase},
        )
    remove_member_from_group(db, ctx.group, member, Actor.of(ctx.user))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/roles/{role_id}/members/{membership_id}")
def put_role_member(
    ctx: ApiRolesAdminAccess, role: GroupRoleByPath, member: MemberByPath, db: DbSession
) -> MemberOut:
    """Gives a member of the group one more role (#919).

    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :return: The member with their roles; unchanged when they held the role already.
    :raises HTTPException: 403 for a call through the MCP server, 404 for a foreign role or
        member.
    """
    refuse_assistant(ctx, _("Das Ändern der Rollen eines Mitglieds"))
    try:
        add_role_member(db, ctx.group, role, member, Actor.of(ctx.user))
    except RoleError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    return member_out(member, register_roles_of(db, [member.id]).get(member.id, set()))


@router.delete("/roles/{role_id}/members/{membership_id}")
def delete_role_member(
    ctx: ApiRolesAdminAccess, role: GroupRoleByPath, member: MemberByPath, db: DbSession
) -> MemberOut:
    """Takes a role away from a member (#919).

    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :return: The member with their remaining roles; unchanged when they did not hold the role.
    :raises HTTPException: 403 for a call through the MCP server, 404 for a foreign role or
        member, 422 for the last role of the member, 409 for the last owner.
    """
    refuse_assistant(ctx, _("Das Ändern der Rollen eines Mitglieds"))
    try:
        remove_role_member(db, ctx.group, role, member, Actor.of(ctx.user))
    except RoleError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    return member_out(member, register_roles_of(db, [member.id]).get(member.id, set()))


@router.post("/leave")
def post_leave(ctx: ApiGroupAccessAlsoReadOnly, db: DbSession) -> LeaveOut:
    """Lets the member leave the group (#919). Open loans do not stop it.

    Works in a read-only account too, like on the web.

    :param ctx: Group context of the member.
    :param db: Database session of the request.
    :return: What the member still has to give back.
    :raises HTTPException: 403 for a call through the MCP server, 404 for an app admin without
        membership, 409 for the last owner.
    """
    refuse_assistant(ctx, _("Das Verlassen der Gruppe"))
    if not ctx.is_member:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    still_open = own_open_loans(db, ctx)
    try:
        leave_group(db, ctx.group, ctx.membership)
    except RoleError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    return LeaveOut(open_loans=open_loans_out(still_open))


@router.put("/members/{membership_id}/roles")
def put_member_roles(
    data: MemberRolesInput, ctx: ApiRolesAdminAccess, member: MemberByPath, db: DbSession
) -> MemberOut:
    """Sets the roles of a member.

    :param data: Ids of the roles the member holds from now on.
    :param ctx: Group context of an owner.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :return: The member with their new roles.
    :raises HTTPException: 403 for a call through the MCP server, 422, 404 or 409 when the rules
        refuse it (409 also for a role that comes from a function of the card index).
    """
    refuse_assistant(ctx, _("Das Ändern der Rollen eines Mitglieds"))
    try:
        set_member_roles(db, ctx.group, member, data.role_ids, Actor.of(ctx.user))
    except RoleError as error:
        raise refused(error) from error
    db.commit()
    return member_out(member, register_roles_of(db, [member.id]).get(member.id, set()))
