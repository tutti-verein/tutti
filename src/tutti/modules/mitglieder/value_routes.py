# SPDX-License-Identifier: AGPL-3.0-or-later
"""Admin page "Wertelisten" of the member records (#710), below ``/g/{slug}/register/values``.

One page with a tab per list (status, area, function, relation): the values in their order with
the number of periods that use them, and for whoever may set the module up
(``mitglieder.einrichten``, 403 without) forms to add, rename, link, move, archive and delete.
The lists belong to the club, so every group of the account with the module on sees the same ones;
a value of another account answers 404. The forms are modals, a refused entry comes back as a red
toast and opens the modal again (``modal-retry.js``). The rules live in ``values.py``; the page is
part of the administration (``admin_nav`` of the module).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import Group, GroupRole, RegisterValue, ValueKind
from tutti.modules.mitglieder import values as service
from tutti.modules.mitglieder.access import RegisterSetupAccess, account_scope, can_link_role
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/values", tags=["register"])

# The lists this page maintains, in the order of the tabs
KINDS = (
    ValueKind.STATUS,
    ValueKind.AREA,
    ValueKind.FUNCTION,
    ValueKind.QUALIFICATION,
    ValueKind.RELATION,
)


def base_path(ctx: RegisterSetupAccess) -> str:
    """Builds the path of the page.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/values``.
    """
    return f"/g/{ctx.group.slug}/register/values"


def list_path(ctx: RegisterSetupAccess, kind: ValueKind) -> str:
    """Builds the path of the page with one tab open.

    :param ctx: Group context.
    :param kind: The list to show.
    :return: ``/g/<slug>/register/values?kind=<kind>``.
    """
    return f"{base_path(ctx)}?kind={kind.value}"


def get_value(value_id: uuid.UUID, ctx: RegisterSetupAccess, db: DbSession) -> RegisterValue:
    """Loads the value of the path from the account of the group.

    :param value_id: Id from the path.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The value.
    :raises HTTPException: 404 for a value of another account.
    """
    try:
        return service.find_value(db, account_scope(ctx), value_id)
    except service.RegisterValueError as error:
        raise not_found() from error


ValueByPath = Annotated[RegisterValue, Depends(get_value)]


def optional_id(raw: str) -> uuid.UUID | None:
    """Reads the id of a select that may be left empty.

    :param raw: Text of the form field.
    :return: The id, ``None`` for an empty field.
    :raises RegisterValueError: 422 for text that is no id.
    """
    if not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError as error:
        raise service.RegisterValueError(
            _("Bitte wähle einen Eintrag aus der Liste."), 422
        ) from error


def refuse(
    request: Request, error: service.RegisterValueError, target: str, field: str | None
) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path of the page, with the tab.
    :param field: Form field the message belongs to, so the modal shows it there.
    :return: Redirect with 303; an empty message (unknown group or role) gets a generic text.
    """
    message = str(error) or _("Diese Auswahl gibt es nicht.")
    flash(request, message, "danger", field=field)
    return redirect_to(target)


def link_changes(kind: ValueKind, group_id: str, role_id: str) -> dict[str, uuid.UUID | None]:
    """Collects the link a form sets, by the kind of the value.

    :param kind: The list of the value.
    :param group_id: Chosen group, empty for none; used for areas.
    :param role_id: Chosen role, empty for none; used for functions.
    :return: ``group_id`` for an area, ``role_id`` for a function, nothing for the other lists.
    :raises RegisterValueError: 422 for a choice that is no id.
    """
    if kind == ValueKind.AREA:
        return {"group_id": optional_id(group_id)}
    if kind == ValueKind.FUNCTION:
        return {"role_id": optional_id(role_id)}
    return {}


@router.get("", response_class=HTMLResponse)
def list_values_page(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    kind: Annotated[ValueKind, Query()] = ValueKind.STATUS,
) -> HTMLResponse:
    """Shows one list with the usage of its values.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param kind: The list of the tab.
    :return: The page.
    :raises HTTPException: 404 for a list this page does not maintain.
    """
    if kind not in KINDS:
        raise not_found()
    account_id = account_scope(ctx)
    rows = service.list_values(db, account_id, kind)
    groups = list(
        db.scalars(select(Group).where(Group.account_id == account_id).order_by(Group.name))
    )
    roles = list(
        db.scalars(
            select(GroupRole)
            .where(GroupRole.group_id.in_([group.id for group in groups]))
            .order_by(GroupRole.name)
        )
    )
    group_names = {group.id: group.name for group in groups}
    role_choices = [
        (group, [role for role in roles if role.group_id == group.id]) for group in groups
    ]
    role_labels = {role.id: f"{group_names[role.group_id]}: {role.name}" for role in roles}
    return templates.TemplateResponse(
        request,
        "mitglieder/values.html",
        {
            "ctx": ctx,
            "kind": kind,
            "kinds": KINDS,
            "rows": rows,
            "base": base_path(ctx),
            "groups": groups,
            "group_names": group_names,
            "role_choices": [(group, own) for group, own in role_choices if own],
            "linkable_role_ids": {role.id for role in roles if can_link_role(db, ctx, role)},
            "role_labels": role_labels,
        },
    )


@router.post("", response_model=None)
def create_value_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    kind: Annotated[ValueKind, Form()],
    name: Annotated[str, Form()] = "",
    group_id: Annotated[str, Form()] = "",
    role_id: Annotated[str, Form()] = "",
    reverse_name: Annotated[str, Form()] = "",
    guardian: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Adds a value at the end of a list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param kind: The list.
    :param name: Name as entered.
    :param group_id: Group of an area, empty for none.
    :param role_id: Role of a function, empty for none.
    :param reverse_name: Name from the other side of a relation kind, empty for the same name.
    :param guardian: ``1`` when person A of a relation kind is guardian of B.
    :return: Redirect to the list, with a toast.
    :raises HTTPException: 404 for a list this page does not maintain.
    """
    if kind not in KINDS:
        raise not_found()
    target = list_path(ctx, kind)
    try:
        links = link_changes(kind, group_id, role_id)
        value = service.create_value(
            db,
            account_scope(ctx),
            kind,
            name,
            ctx=ctx,
            reverse_name=reverse_name,
            guardian=guardian == "1",
            **links,
        )
    except service.RegisterValueError as error:
        db.rollback()
        return refuse(request, error, target, "name")
    db.commit()
    flash(request, _("„%(name)s“ angelegt.") % {"name": value.name})
    return redirect_to(f"{target}#value-{value.id}")


@router.post("/{value_id}", response_model=None)
def update_value_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    value: ValueByPath,
    name: Annotated[str, Form()] = "",
    group_id: Annotated[str, Form()] = "",
    role_id: Annotated[str, Form()] = "",
    reverse_name: Annotated[str, Form()] = "",
    guardian: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Renames a value and sets its group or role or, for a relation kind, its second name.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param value: Value from the path.
    :param name: New name as entered.
    :param group_id: Group of an area, empty for none.
    :param role_id: Role of a function, empty for none.
    :param reverse_name: Name from the other side of a relation kind, empty for the same name.
    :param guardian: ``1`` when person A of a relation kind is guardian of B.
    :return: Redirect to the list, with a toast.
    """
    target = list_path(ctx, value.kind)
    try:
        changes: dict = {"name": name, **link_changes(value.kind, group_id, role_id)}
        if value.kind == ValueKind.RELATION:
            changes.update(reverse_name=reverse_name, guardian=guardian == "1")
        service.update_value(db, value, changes, ctx)
    except service.RegisterValueError as error:
        db.rollback()
        return refuse(request, error, target, "name")
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{target}#value-{value.id}")


@router.post("/{value_id}/archive", response_model=None)
def archive_value_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    value: ValueByPath,
    archived: Annotated[str, Form()] = "1",
) -> RedirectResponse:
    """Archives a value or brings it back.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param value: Value from the path.
    :param archived: ``1`` to archive, ``0`` to restore.
    :return: Redirect to the list, with a toast.
    """
    hide = archived != "0"
    service.update_value(db, value, {"archived": hide})
    db.commit()
    text = _("„%(name)s“ archiviert.") if hide else _("„%(name)s“ wiederhergestellt.")
    flash(request, text % {"name": value.name})
    return redirect_to(f"{list_path(ctx, value.kind)}#value-{value.id}")


@router.post("/{value_id}/move", response_model=None)
def move_value_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    value: ValueByPath,
    direction: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Moves a value one place up or down in its list.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param value: Value from the path.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the list.
    """
    target = list_path(ctx, value.kind)
    ids = [row.value.id for row in service.list_values(db, value.account_id, value.kind)]
    index = ids.index(value.id)
    other = index - 1 if direction == "up" else index + 1
    if direction not in ("up", "down") or not 0 <= other < len(ids):
        flash(request, _("Dort geht es nicht weiter."), "danger", refused=False)
        return redirect_to(target)
    ids[index], ids[other] = ids[other], ids[index]
    service.reorder_values(db, value.account_id, value.kind, ids)
    db.commit()
    return redirect_to(f"{target}#value-{value.id}")


@router.post("/{value_id}/delete", response_model=None)
def delete_value_route(
    request: Request, ctx: RegisterSetupAccess, db: DbSession, value: ValueByPath
) -> RedirectResponse:
    """Deletes a value that no period uses.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param value: Value from the path.
    :return: Redirect to the list, with a toast; the refusal names the number of uses.
    """
    target = list_path(ctx, value.kind)
    name = value.name
    try:
        service.delete_value(db, value)
    except service.RegisterValueError as error:
        db.rollback()
        flash(request, str(error), "danger", refused=False)
        return redirect_to(target)
    db.commit()
    flash(request, _("„%(name)s“ gelöscht.") % {"name": name})
    return redirect_to(target)
