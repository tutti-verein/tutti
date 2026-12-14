# SPDX-License-Identifier: AGPL-3.0-or-later
"""Group endpoints of the core API: roles, permissions and the roles of members.

Everything here needs the permission ``gruppe.rollen`` (an owner of the group). The rules are the
ones of the web administration, they live in ``tutti.groups.role_admin``. Objects named in
the path are loaded restricted to the group, so a foreign id answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from tutti.access import ApiGroupAdminAccess, ApiRolesAdminAccess, refuse_assistant
from tutti.api.schemas import (
    DayValue,
    MemberOut,
    MemberRolesInput,
    ModuleFigureOut,
    ModuleInfo,
    ModuleOrderIn,
    ModuleOrderOut,
    ModuleStatsOut,
    PermissionOut,
    RoleInput,
    RoleLogEntry,
    RoleOut,
    StatsOut,
    TopScoreSetOut,
    UsageOut,
)
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.groups.module_order import ModuleOrderError, reset_module_order, save_module_order
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    RoleProblem,
    create_role,
    delete_role,
    german_log_detail,
    list_roles,
    member_counts,
    recent_log,
    role_in_group,
    set_member_roles,
    update_role,
)
from tutti.i18n import _
from tutti.models import GroupRole, Membership, User
from tutti.modules import (
    MODULES,
    ApiGroupStatsAccess,
    ordered_modules,
    permission_sections,
    stats_module_keys,
)
from tutti.quotas.usage import usage_of
from tutti.stats.read import StatsData, group_stats, restrict_stats

router = APIRouter(prefix="/api/v1/g/{slug}", tags=["groups"])

PROBLEM_STATUS = {
    RoleProblem.NAME_EMPTY: status.HTTP_400_BAD_REQUEST,
    RoleProblem.NAME_TAKEN: status.HTTP_409_CONFLICT,
    RoleProblem.UNKNOWN_PERMISSION: status.HTTP_400_BAD_REQUEST,
    RoleProblem.STANDARD_ROLE: status.HTTP_409_CONFLICT,
    RoleProblem.ROLE_IN_USE: status.HTTP_409_CONFLICT,
    RoleProblem.LAST_OWNER: status.HTTP_409_CONFLICT,
    RoleProblem.NO_ROLE: status.HTTP_400_BAD_REQUEST,
    RoleProblem.UNKNOWN_ROLE: status.HTTP_404_NOT_FOUND,
}


def refused(error: RoleError) -> HTTPException:
    """Turns a refused change into the matching HTTP error.

    :param error: The refusal of the role rules.
    :return: Exception to raise, its detail is the German message.
    """
    return HTTPException(PROBLEM_STATUS[error.problem], error.message)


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


def member_out(membership: Membership) -> MemberOut:
    """Builds the response model of a member.

    :param membership: Membership with user and roles loaded.
    :return: The model.
    """
    return MemberOut(
        id=membership.id,
        display_name=membership.user.display_name,
        email=membership.user.email,
        from_oidc=False,
        role_ids=sorted(role.id for role in membership.roles),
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
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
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
        modules=[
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
            for section in data.modules
        ],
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
def get_role_log(
    ctx: ApiRolesAdminAccess, db: DbSession, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[RoleLogEntry]:
    """Lists the latest changes of roles and assignments.

    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :param limit: Maximum number of entries, 1 to 500.
    :return: Entries, newest first.
    """
    return [
        RoleLogEntry(
            at=entry.at,
            actor=entry.actor_name,
            action=entry.action,
            subject=entry.subject,
            detail=german_log_detail(entry) or None,
        )
        for entry in recent_log(db, ctx.group, limit)
    ]


@router.post("/roles", status_code=status.HTTP_201_CREATED)
def post_role(data: RoleInput, ctx: ApiRolesAdminAccess, db: DbSession) -> RoleOut:
    """Creates an own role.

    :param data: Name and permissions.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The new role.
    :raises HTTPException: 403 for a call through the MCP server, 400 or 409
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
    :raises HTTPException: 403 for a call through the MCP server, 400 or 409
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
    return [member_out(member) for member in members]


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
    :raises HTTPException: 403 for a call through the MCP server, 400, 404 or 409 when the rules
        refuse it.
    """
    refuse_assistant(ctx, _("Das Ändern der Rollen eines Mitglieds"))
    try:
        set_member_roles(db, ctx.group, member, data.role_ids, Actor.of(ctx.user))
    except RoleError as error:
        raise refused(error) from error
    db.commit()
    return member_out(member)
