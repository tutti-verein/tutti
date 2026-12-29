# SPDX-License-Identifier: AGPL-3.0-or-later
"""The dialog "Aufnehmen" on the member page of a group whose members the card index keeps (#1375).

The page belongs to the core (``admin/group_routes.py``). It asks the module through
``ModuleSpec.member_admission`` for the dialog, which ``admission_dialog`` fills, and shows a button
per signed-in user. ``POST /g/{slug}/register/admissions`` takes one of them in through the same
``admission.admit`` as the API. A refused entry leads back to the member page, where the dialog
opens again with the typed values (``modal-retry.js``).
"""

import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import read_optional_day
from tutti.groups.membership import MAX_EMAIL
from tutti.groups.role_admin import list_roles
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import Group, GroupRole, RegisterPerson, RegisterValue, Role, User, ValueKind
from tutti.modules import AdmissionButton, MemberAdmission
from tutti.modules.mitglieder import admission as service
from tutti.modules.mitglieder.access import (
    RegisterAdmissionAccess,
    account_scope,
    can_link_role,
    may_admit,
)
from tutti.modules.mitglieder.membership_sync import ensure_adoption_status, split_name
from tutti.modules.mitglieder.people import RegisterPersonError, display_name
from tutti.modules.mitglieder.people_routes import parse_id
from tutti.modules.mitglieder.register import LEFT
from tutti.modules.mitglieder.user_link import UserLinkError
from tutti.permissions import ROLES_ADMIN

router = APIRouter(prefix="/g/{slug}/register/admissions", tags=["register"])

# Value of the choice "Neue Person anlegen" (register-admission.js knows it too)
NEW = "new"
# Names of the form for the fields ``admit`` refuses, where they differ
FORM_NAMES = {
    "person.first_name": "first_name",
    "person.last_name": "last_name",
    "person.birth_date": "birth_date",
    "person.initial_status_id": "status_id",
    "person.confirm_duplicate": "confirm_duplicate",
}


def _named(person: RegisterPerson) -> str:
    """Names a person so that two of the same name can be told apart.

    :param person: The person.
    :return: Name and member number.
    """
    return _("{name} (Nr. {number})").format(name=display_name(person), number=person.member_number)


def _values(db: Session, ctx: GroupContext, kind: ValueKind) -> list[RegisterValue]:
    """Lists the entries of a value list a new period may use.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: The list.
    :return: The entries in their order, without archived ones.
    """
    return list(
        db.scalars(
            select(RegisterValue)
            .where(
                RegisterValue.account_id == account_scope(ctx),
                RegisterValue.kind == kind,
                RegisterValue.archived.is_(False),
            )
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    )


def _functions(
    db: Session, ctx: GroupContext
) -> list[tuple[RegisterValue, GroupRole | None, Group | None]]:
    """Lists the functions the user may give, each with the role it brings.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Function, its role and the group of the role when that is another one. A function
        whose role the user may not give is left out, ``add_period`` would refuse it.
    """
    offered = []
    for value in _values(db, ctx, ValueKind.FUNCTION):
        role = db.get(GroupRole, value.role_id) if value.role_id else None
        if role is None:
            offered.append((value, None, None))
        elif can_link_role(db, ctx, role):
            other = db.get(Group, role.group_id) if role.group_id != ctx.group.id else None
            offered.append((value, role, other))
    return offered


def admission_dialog(
    db: Session, ctx: GroupContext, users: Sequence[User]
) -> MemberAdmission | None:
    """Fills the dialog "Aufnehmen" of the member page.

    :param db: Database session of the request.
    :param ctx: Group context of the viewer.
    :param users: The signed-in users the page offers.
    :return: The dialog, ``None`` for a viewer who may not change people of the card index.
    """
    if not may_admit(ctx):
        return None
    linked = service.people_of_users(db, ctx, [user.id for user in users])
    buttons = {}
    for user in users:
        first, last = split_name(user.display_name)
        person = linked.get(user.id)
        buttons[user.id] = AdmissionButton(
            values={"user_id": str(user.id), "first_name": first, "last_name": last},
            texts={
                "login": " · ".join(part for part in (user.display_name, user.email) if part),
                "person": _named(person) if person else "",
            },
            parts="linked" if person else "choose",
            note=_("In der Kartei: {person}").format(person=_named(person)) if person else "",
        )
    context: dict[str, Any] = {
        "action": f"/g/{ctx.group.slug}/register/admissions",
        "areas": service.areas_of_group(db, ctx),
    }
    if users and context["areas"]:
        active = ensure_adoption_status(db, account_scope(ctx))
        context |= {
            "people": [(p.id, _named(p)) for p in service.people_without_login(db, ctx)],
            "statuses": [v for v in _values(db, ctx, ValueKind.STATUS) if v.meaning not in LEFT],
            "default_status": active.id if active else None,
            "functions": _functions(db, ctx),
            # Everybody is "Mitglied" anyway
            "roles": [r for r in list_roles(db, ctx.group) if r.key != Role.MEMBER]
            if ctx.can(ROLES_ADMIN)
            else [],
            "today": today(),
        }
    return MemberAdmission(
        template="mitglieder/_admission_dialog.html",
        scripts=("js/dialog-fill.js", "js/register-admission.js"),
        context=context,
        buttons=buttons if context["areas"] else {},
    )


def _choice(raw: str, name: str) -> uuid.UUID | None:
    """Reads the id of a select.

    :param raw: Text of the form.
    :param name: The field.
    :return: The id, ``None`` for the empty choice.
    :raises RegisterPersonError: 404 for text that is no id.
    """
    value = parse_id(raw)
    if value is None and raw.strip():
        raise RegisterPersonError("", 404, field=name)
    return value


def _message(error: RegisterPersonError | UserLinkError) -> str:
    """Words a refusal for the dialog.

    :param error: What the service refused.
    :return: The text; possible duplicates are named, so the user can pick one of them instead.
    """
    same = getattr(error, "duplicates", None)
    if same:
        return _(
            "In der Kartei gibt es schon: {people}. Wähle die Person oben aus oder setze den "
            "Haken, wenn es eine andere ist."
        ).format(people=", ".join(_named(person) for person in same))
    return str(error) or _("Diese Auswahl gibt es nicht.")


@router.post("", response_model=None)
def admit_route(
    request: Request,
    ctx: RegisterAdmissionAccess,
    db: DbSession,
    user_id: Annotated[uuid.UUID, Form()],
    email: Annotated[str, Form(max_length=MAX_EMAIL)] = "",
    person_id: Annotated[str, Form(max_length=40)] = "",
    first_name: Annotated[str, Form(max_length=2000)] = "",
    last_name: Annotated[str, Form(max_length=2000)] = "",
    birth_date: Annotated[str, Form(max_length=20)] = "",
    status_id: Annotated[str, Form(max_length=40)] = "",
    confirm_duplicate: Annotated[str, Form(max_length=10)] = "",
    area_id: Annotated[str, Form(max_length=40)] = "",
    function_id: Annotated[str, Form(max_length=40)] = "",
    role_ids: Annotated[list[uuid.UUID] | None, Form()] = None,
    query: Annotated[str, Form(max_length=2000)] = "",
) -> RedirectResponse:
    """Takes a signed-in user into the group from the dialog on the member page.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context with ``gruppe.verwalten`` and ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param user_id: The login.
    :param email: Address the page found the login by (#1125).
    :param person_id: Id of the person, ``new`` for a new one, empty when the login has one.
    :param first_name: First name of a new person.
    :param last_name: Last name of a new person.
    :param birth_date: Birth date of a new person (ISO), may be empty.
    :param status_id: Status a new person starts with, empty for none.
    :param confirm_duplicate: Not empty to create although somebody has the same name.
    :param area_id: Area of the group, its first one when empty.
    :param function_id: Function that starts today, empty for none.
    :param role_ids: Further roles of the group.
    :param query: Search and filter of the member page the dialog was opened on.
    :return: Redirect to the member page.
    :raises HTTPException: 404 for a user the page does not offer.
    """
    base = f"/g/{ctx.group.slug}/admin/members"
    try:
        new = None
        if person_id == NEW:
            wrong = RegisterPersonError(
                _("Bitte ein gültiges Datum eingeben."), 422, field="birth_date"
            )
            new = service.NewPerson(
                {
                    "first_name": first_name,
                    "last_name": last_name,
                    "birth_date": read_optional_day(birth_date, wrong),
                },
                {"initial_status_id": _choice(status_id, "status_id")},
                bool(confirm_duplicate),
            )
        wanted = service.Admission(
            user_id=user_id,
            email=email,
            person_id=None if new else _choice(person_id, "person_id"),
            new_person=new,
            area_id=_choice(area_id, "area_id"),
            function_id=_choice(function_id, "function_id"),
            role_ids=role_ids or (),
        )
        person, _member = service.admit(db, ctx, wanted, request.app.state.settings)
    except (RegisterPersonError, UserLinkError) as error:
        message = _message(error)
        db.rollback()
        if error.status == 404 and not error.field and not str(error):
            raise not_found() from error
        flash(request, message, "danger", field=FORM_NAMES.get(error.field, error.field))
        # Exactly the page the dialog was opened on, or modal-retry.js drops the typed values
        return redirect_to(f"{base}?{query}" if query else base)
    name = display_name(person)
    db.commit()
    flash(request, _("{name} aufgenommen.").format(name=name))
    return redirect_to(base)
