# SPDX-License-Identifier: AGPL-3.0-or-later
"""Role administration below ``/g/{slug}/admin/roles`` for the owners of a group.

Owners create roles with freely chosen permissions, assign them to members and read the log of
all changes. Roles are assigned in two directions (#469): on the page of a member, grouped into
base roles, module roles and own roles, and on the page of a role, which lists its members. Every
route depends on ``RolesAdminAccess``; roles and memberships named in the path or the form are
loaded restricted to the group, so a foreign id fails with 404. The rules live in
``tutti.groups.role_admin`` and are shared with the API.
"""

import uuid
from collections.abc import Collection
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from tutti.access import GroupContext, RolesAdminAccess
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.membership import membership_of_group
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    add_role_member,
    create_role,
    delete_role,
    list_roles,
    member_counts,
    recent_log,
    register_roles_of,
    remove_role_member,
    role_in_group,
    role_members,
    set_member_roles,
    update_role,
)
from tutti.groups.role_choices import role_groups
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import GroupRole, Membership, User
from tutti.modules import member_sheet_links, permission_sections
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin")


def roles_path(ctx: GroupContext, suffix: str = "") -> str:
    """Builds a path in the role administration.

    :param ctx: Group context of the request.
    :param suffix: Part after ``/roles``, starting with a slash, or empty.
    :return: Path below ``/g/{slug}/admin/roles``.
    """
    return f"/g/{ctx.group.slug}/admin/roles{suffix}"


def get_role(role_id: uuid.UUID, ctx: RolesAdminAccess, db: DbSession) -> GroupRole:
    """Loads the role of the path, restricted to the group.

    :param role_id: Id from the path.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The role.
    :raises HTTPException: 404 when it belongs to another group.
    """
    role = role_in_group(db, ctx.group, role_id)
    if role is None:
        raise not_found()
    return role


RoleByPath = Annotated[GroupRole, Depends(get_role)]


def get_member(membership_id: uuid.UUID, ctx: RolesAdminAccess, db: DbSession) -> Membership:
    """Loads the membership of the path, restricted to the group.

    :param membership_id: Id from the path.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: The membership.
    :raises HTTPException: 404 when it belongs to another group.
    """
    member = membership_of_group(db, ctx.group.id, membership_id, with_roles=True)
    if member is None:
        raise not_found()
    return member


MemberByPath = Annotated[Membership, Depends(get_member)]


def render_list(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    errors: dict[str, str] | None = None,
    *,
    name: str = "",
    granted: Collection[str] = (),
) -> HTMLResponse:
    """Renders the role list with the form for a new role.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :param errors: Messages by field (``errors_at``), the status is then 400.
    :param name: Name a refused form had.
    :param granted: Permissions ticked in a refused form.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "admin/roles.html",
        {
            "ctx": ctx,
            "roles": list_roles(db, ctx.group),
            "counts": member_counts(db, ctx.group),
            "sections": permission_sections(ctx.group),
            "name": name,
            "granted": granted,
            "errors": errors,
        },
        status_code=400 if errors else 200,
    )


def render_edit(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    role: GroupRole,
    errors: dict[str, str] | None = None,
    *,
    name: str | None = None,
    granted: Collection[str] | None = None,
    chosen: uuid.UUID | None = None,
) -> HTMLResponse:
    """Renders the page of one role with its members.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :param role: Role to show.
    :param errors: Messages by field (``errors_at``), the status is then 400.
    :param name: Name to show in the form, e.g. the refused one; else the stored one.
    :param granted: Permissions to show as ticked, e.g. the refused choice; else the stored ones.
    :param chosen: Membership to show as chosen in the form that gives the role to somebody.
    :return: Rendered page.
    """
    holders = role_members(db, ctx.group, role)
    held_by = {member.id for member in holders}
    from_function = {
        membership_id
        for membership_id, role_ids in register_roles_of(db, held_by).items()
        if role.id in role_ids
    }
    others = db.scalars(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == ctx.group.id)
        .options(selectinload(Membership.user))
        .order_by(User.display_name.collate("german"))
    ).all()
    return templates.TemplateResponse(
        request,
        "admin/role_edit.html",
        {
            "ctx": ctx,
            "role": role,
            "name": role.name if name is None else name,
            "sections": permission_sections(ctx.group),
            "granted": role.permission_keys if granted is None else granted,
            "members": holders,
            "candidates": [member for member in others if member.id not in held_by],
            "chosen": chosen,
            # Holders whose role comes from a function (#714) cannot be removed here. Their person
            # sheet (person id by membership id) is linked only when the viewer reads the card index
            "register_member_ids": from_function,
            "register_sheet_links": member_sheet_links(db, ctx, from_function),
            "errors": errors,
        },
        status_code=400 if errors else 200,
    )


def render_member_roles(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    member: Membership,
    errors: dict[str, str] | None = None,
    checked: set[uuid.UUID] | None = None,
) -> HTMLResponse:
    """Renders the roles of one member, grouped by kind with a line about each.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :param member: Membership whose roles are shown.
    :param errors: Messages by field (``errors_at``), the status is then 400.
    :param checked: Role ids to show as ticked, e.g. the refused choice; else the stored roles.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "admin/member_roles.html",
        {
            "ctx": ctx,
            "member": member,
            "held": checked if checked is not None else {role.id for role in member.roles},
            # Roles a function gave (#714): shown as fixed, the form cannot take them away
            "register_role_ids": register_roles_of(db, [member.id]).get(member.id, set()),
            "groups": role_groups(ctx.group, list_roles(db, ctx.group)),
            "errors": errors,
        },
        status_code=400 if errors else 200,
    )


@router.get("/roles", response_class=HTMLResponse)
def roles_page(request: Request, ctx: RolesAdminAccess, db: DbSession) -> HTMLResponse:
    """Lists the roles with what they allow and how many members hold them.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: Rendered role list.
    """
    return render_list(request, ctx, db)


@router.post("/roles")
def add_role(
    request: Request,
    ctx: RolesAdminAccess,
    db: DbSession,
    name: Annotated[str, Form()],
    permission: Annotated[list[str] | None, Form()] = None,
) -> Response:
    """Creates a role.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :param name: Name of the role.
    :param permission: Keys of the checked permissions.
    :return: Redirect to the new role, or the list with an error.
    """
    try:
        role = create_role(db, ctx.group, name, permission or [], Actor.of(ctx.user))
    except RoleError as error:
        return render_list(request, ctx, db, errors_at(error), name=name, granted=permission or [])
    db.commit()
    flash(request, _("Rolle angelegt."))
    return redirect_to(roles_path(ctx, f"/{role.id}"))


@router.get("/roles/log", response_class=HTMLResponse)
def roles_log(request: Request, ctx: RolesAdminAccess, db: DbSession) -> HTMLResponse:
    """Shows who changed which role or assignment when.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param db: Database session of the request.
    :return: Rendered log.
    """
    return templates.TemplateResponse(
        request,
        "admin/role_log.html",
        {"ctx": ctx, "entries": recent_log(db, ctx.group)},
    )


@router.get("/roles/{role_id}", response_class=HTMLResponse)
def role_page(
    request: Request, ctx: RolesAdminAccess, role: RoleByPath, db: DbSession
) -> HTMLResponse:
    """Shows one role with its permissions as checkboxes and the members holding it.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param db: Database session of the request.
    :return: Rendered page, permissions read-only for standard roles.
    """
    return render_edit(request, ctx, db, role)


@router.post("/roles/{role_id}")
def save_role(
    request: Request,
    ctx: RolesAdminAccess,
    role: RoleByPath,
    db: DbSession,
    name: Annotated[str, Form()],
    permission: Annotated[list[str] | None, Form()] = None,
) -> Response:
    """Renames a role and sets its permissions.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param db: Database session of the request.
    :param name: New name.
    :param permission: Keys of the checked permissions.
    :return: Redirect back to the role, or the page with an error.
    """
    try:
        update_role(db, ctx.group, role, name, permission or [], Actor.of(ctx.user))
    except RoleError as error:
        errors = errors_at(error)
        if role.key is not None:
            return render_edit(request, ctx, db, role, errors)
        return render_edit(request, ctx, db, role, errors, name=name, granted=permission or [])
    db.commit()
    flash(request, _("Rolle gespeichert."))
    return redirect_to(roles_path(ctx, f"/{role.id}"))


@router.post("/roles/{role_id}/delete")
def remove_role(
    request: Request, ctx: RolesAdminAccess, role: RoleByPath, db: DbSession
) -> Response:
    """Deletes a role nobody holds.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param db: Database session of the request.
    :return: Redirect to the list, or the role page with an error.
    """
    try:
        delete_role(db, ctx.group, role, Actor.of(ctx.user))
    except RoleError as error:
        return render_edit(request, ctx, db, role, errors_at(error))
    db.commit()
    flash(request, _("Rolle gelöscht."))
    return redirect_to(roles_path(ctx))


@router.post("/roles/{role_id}/members")
def add_member_to_role(
    request: Request,
    ctx: RolesAdminAccess,
    role: RoleByPath,
    db: DbSession,
    membership_id: Annotated[uuid.UUID, Form()],
) -> Response:
    """Gives a member of the group this role, from the page of the role.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param db: Database session of the request.
    :param membership_id: Membership chosen in the form.
    :return: Redirect back to the role, or its page with the reason (400).
    :raises HTTPException: 404 when the membership belongs to another group.
    """
    member = get_member(membership_id, ctx, db)
    try:
        added = add_role_member(db, ctx.group, role, member, Actor.of(ctx.user))
    except RoleError as error:
        db.rollback()
        errors = {"membership_id": error.message}
        return render_edit(request, ctx, db, role, errors, chosen=membership_id)
    db.commit()
    name = member.user.display_name
    flash(
        request,
        (_("{name} hat jetzt die Rolle.") if added else _("{name} hatte die Rolle schon.")).format(
            name=name
        ),
    )
    return redirect_to(roles_path(ctx, f"/{role.id}"))


@router.post("/roles/{role_id}/members/{membership_id}/delete")
def remove_member_from_role(
    request: Request,
    ctx: RolesAdminAccess,
    role: RoleByPath,
    member: MemberByPath,
    db: DbSession,
) -> Response:
    """Takes this role away from a member, from the page of the role.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an owner.
    :param role: Role from the path.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :return: Redirect back to the role; a refused change (last role, last owner) shows its reason.
    """
    try:
        removed = remove_role_member(db, ctx.group, role, member, Actor.of(ctx.user))
    except RoleError as error:
        db.rollback()
        flash(request, error.message, "danger")
        return redirect_to(roles_path(ctx, f"/{role.id}"))
    db.commit()
    name = member.user.display_name
    flash(
        request,
        (_("Rolle bei {name} entfernt.") if removed else _("{name} hatte die Rolle nicht.")).format(
            name=name
        ),
    )
    return redirect_to(roles_path(ctx, f"/{role.id}"))


@router.get("/members/{membership_id}/roles", response_class=HTMLResponse)
def member_roles_page(
    request: Request, ctx: RolesAdminAccess, member: MemberByPath, db: DbSession
) -> HTMLResponse:
    """Shows the roles of one member as checkboxes, grouped into base, module and own roles.

    :param request: Current request.
    :param ctx: Group context of an owner.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    return render_member_roles(request, ctx, db, member)


@router.post("/members/{membership_id}/roles")
def assign_roles(
    request: Request,
    ctx: RolesAdminAccess,
    member: MemberByPath,
    db: DbSession,
    role: Annotated[list[uuid.UUID] | None, Form()] = None,
) -> Response:
    """Sets the roles of a member from the role page of the member.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of an owner.
    :param member: Membership from the path.
    :param db: Database session of the request.
    :param role: Ids of the checked roles.
    :return: Redirect to the member list, or the page again with the reason of a refused change.
    """
    # A disabled checkbox is not sent: the roles a function gave stay in the choice (#714)
    chosen = set(role or []) | register_roles_of(db, [member.id]).get(member.id, set())
    try:
        set_member_roles(db, ctx.group, member, chosen, Actor.of(ctx.user))
    except RoleError as error:
        # The checks run before anything changes, the choice is shown again with the reason
        return render_member_roles(request, ctx, db, member, errors_at(error), chosen)
    db.commit()
    flash(request, _("Rollen von {name} gespeichert.").format(name=member.user.display_name))
    return redirect_to(f"/g/{ctx.group.slug}/admin/members")
