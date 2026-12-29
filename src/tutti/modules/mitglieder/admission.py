# SPDX-License-Identifier: AGPL-3.0-or-later
"""Taking somebody who has signed in into a group whose members the card index keeps (#1375).

Where the module is on, a membership follows from the card index: a person with a running area of
the group and a linked login. Taking in one person with a role used to be four steps on two pages.
``admit`` does them in one transaction: it picks or creates the person, starts the area and
on request a function, links the login and gives further roles of the group. Either all of it is
done or, when one part is refused, nothing (the caller rolls back).

It gives nobody more rights than the single steps: the rules of ``people.py``, ``periods.py``,
``user_link.py`` and ``groups/role_admin.py`` hold. Who may be taken in follows the same rule as in
a group without the module (``groups/membership.py``, #1125). Nobody is linked by name or address:
the keeper always names the person. The member page of the group shows the dialog
(``admission_routes.py``), the API has routes of its own (``admission_api.py``).
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext, refuse_assistant
from tutti.clock import today
from tutti.config import Settings
from tutti.db import lock_row
from tutti.groups.membership import find_newcomer, users_without_membership
from tutti.groups.role_admin import Actor, RoleError, role_in_group, set_member_roles
from tutti.i18n import _
from tutti.models import (
    GroupRole,
    Membership,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    User,
    ValueKind,
)
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.membership_sync import lock_groups_of_people, sync_person
from tutti.modules.mitglieder.people import RegisterPersonError, create_person, find_person
from tutti.modules.mitglieder.periods import add_period
from tutti.modules.mitglieder.register import LEFT, running_on
from tutti.modules.mitglieder.user_link import (
    UserLinkError,
    attach_user,
    check_own_login,
    check_roles,
)
from tutti.permissions import ROLES_ADMIN

# Fields of a new person carry this prefix in a refusal, as in the body of the API
NEW_PERSON = "person."


@dataclass(frozen=True)
class NewPerson:
    """What ``people.create_person`` needs for a person who is not in the card index yet.

    :param values: Master data.
    :param more: Its further arguments (member number, contacts, first status).
    :param confirm_duplicate: Create although somebody of the same name is there.
    """

    values: dict[str, Any]
    more: dict[str, Any] = field(default_factory=dict)
    confirm_duplicate: bool = False


@dataclass(frozen=True)
class Admission:
    """Whom to take in and as what.

    :param user_id: The login.
    :param email: Address the login was found by, see ``users_without_membership``.
    :param person_id: The person of the card index the login belongs to.
    :param new_person: A person to create instead.
    :param area_id: Area of the group, its first one when ``None``.
    :param function_id: Function that starts today, ``None`` for none.
    :param role_ids: Roles of the group besides "Mitglied" and the one of the function.
    """

    user_id: uuid.UUID
    email: str = ""
    person_id: uuid.UUID | None = None
    new_person: NewPerson | None = None
    area_id: uuid.UUID | None = None
    function_id: uuid.UUID | None = None
    role_ids: Collection[uuid.UUID] = ()


@dataclass(frozen=True)
class Newcomer:
    """Somebody the group may take in, with the person their login has already."""

    user: User
    person: RegisterPerson | None


def newcomers(db: Session, ctx: GroupContext, email: str = "") -> list[Newcomer]:
    """Lists the signed-in users the group may take in.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param email: Only users with exactly this address, see ``users_without_membership``.
    :return: The users by name.
    """
    users = users_without_membership(db, ctx.group, email=email, sees_all=ctx.user.is_admin)
    people = people_of_users(db, ctx, [user.id for user in users])
    return [Newcomer(user, people.get(user.id)) for user in users]


def people_of_users(
    db: Session, ctx: GroupContext, user_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, RegisterPerson]:
    """Finds the people of the club some logins are linked to.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param user_ids: The logins.
    :return: The people by id of the login.
    """
    people = db.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == account_scope(ctx), RegisterPerson.user_id.in_(user_ids)
        )
    )
    return {person.user_id: person for person in people if person.user_id is not None}


def people_without_login(db: Session, ctx: GroupContext) -> Sequence[RegisterPerson]:
    """Lists the people a newcomer may be, without those who left or died.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The people by last name.
    """
    left = select(RegisterValue.id).where(
        RegisterValue.kind == ValueKind.STATUS, RegisterValue.meaning.in_(LEFT)
    )
    return db.scalars(
        select(RegisterPerson)
        .where(
            RegisterPerson.account_id == account_scope(ctx),
            RegisterPerson.user_id.is_(None),
            ~exists().where(
                RegisterStatusPeriod.person_id == RegisterPerson.id,
                running_on(RegisterStatusPeriod, today()),
                RegisterStatusPeriod.value_id.in_(left),
            ),
        )
        .order_by(
            RegisterPerson.last_name.collate("german"),
            RegisterPerson.first_name.collate("german"),
            RegisterPerson.member_number,
        )
    ).all()


def areas_of_group(db: Session, ctx: GroupContext) -> Sequence[RegisterValue]:
    """Lists the areas whose people belong to the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The areas in the order of the list, without archived ones.
    """
    return db.scalars(
        select(RegisterValue)
        .where(
            RegisterValue.account_id == account_scope(ctx),
            RegisterValue.kind == ValueKind.AREA,
            RegisterValue.group_id == ctx.group.id,
            RegisterValue.archived.is_(False),
        )
        .order_by(RegisterValue.position, RegisterValue.name)
    ).all()


def _wrong(message: str, name: str) -> RegisterPersonError:
    """Refuses a field of the request.

    :param message: Text for the user.
    :param name: The field.
    :return: The 422 to raise.
    """
    return RegisterPersonError(message, 422, field=name)


def _check_choice(admission: Admission, linked: RegisterPerson | None) -> None:
    """Checks that the request names one person, and the right one.

    :param admission: The request.
    :param linked: The person the login has already.
    :raises RegisterPersonError: 422 for no person or two, 409 when the login has another one.
    """
    if linked is not None:
        if admission.new_person is None and admission.person_id in (None, linked.id):
            return
        raise RegisterPersonError(
            _("Dieses Konto ist schon mit einer anderen Person verknüpft."),
            409,
            field="person_id",
            api_code="already_exists",
        )
    if admission.person_id is None and admission.new_person is None:
        raise _wrong(_("Wähle eine Person der Kartei oder lege eine neue an."), "person_id")
    if admission.person_id is not None and admission.new_person is not None:
        raise _wrong(
            _("Wähle entweder eine Person der Kartei oder lege eine neue an."), "person_id"
        )


def _chosen_roles(
    db: Session, ctx: GroupContext, role_ids: Collection[uuid.UUID]
) -> list[GroupRole]:
    """Loads the roles to give and checks that the user may give them.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param role_ids: Ids of the roles.
    :return: The roles.
    :raises RegisterPersonError: 403 without ``gruppe.rollen``, 404 for a role of another group.
    """
    if not role_ids:
        return []
    if not ctx.can(ROLES_ADMIN):
        raise RegisterPersonError(_("Rollen vergibt nur ein Besitzer."), 403, field="role_ids")
    roles = [role_in_group(db, ctx.group, role_id) for role_id in dict.fromkeys(role_ids)]
    found = [role for role in roles if role is not None]
    if len(found) != len(roles):
        raise RegisterPersonError("", 404)
    return found


def _create(db: Session, ctx: GroupContext, new: NewPerson) -> RegisterPerson:
    """Creates the person, unless somebody of that name may be them.

    Without a birth date ``create_person`` asks nobody, but here the person is often in the card
    index already, and a second record for them would be the mistake that is easiest to make.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param new: The person.
    :return: The new person.
    :raises RegisterPersonError: like ``create_person``, fields with ``NEW_PERSON`` in front.
    """
    first, last, born = (new.values.get(name) for name in ("first_name", "last_name", "birth_date"))
    try:
        if not new.confirm_duplicate and (first or last):
            query = select(RegisterPerson).where(
                RegisterPerson.account_id == account_scope(ctx),
                func.lower(RegisterPerson.first_name) == (first or "").strip().lower(),
                func.lower(RegisterPerson.last_name) == (last or "").strip().lower(),
            )
            if born is not None:
                birth_date = RegisterPerson.birth_date
                query = query.where(or_(birth_date.is_(None), birth_date == born))
            if same := db.scalars(query.order_by(RegisterPerson.member_number)).all():
                raise RegisterPersonError(
                    _("Es gibt schon eine Person mit diesem Namen."),
                    409,
                    list(same),
                    field="confirm_duplicate",
                    api_code="possible_duplicate",
                )
        return create_person(db, ctx, new.values, confirm_duplicate=True, **new.more)
    except RegisterPersonError as error:
        if error.field:
            error.field = NEW_PERSON + error.field
        raise


def _start(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    kind: str,
    value_id: uuid.UUID,
    held: set[uuid.UUID],
) -> None:
    """Starts an area or a function today, unless it runs already.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param kind: ``areas`` or ``functions``.
    :param value_id: The area or function.
    :param held: The groups locked already.
    :raises RegisterPersonError: like ``add_period``, at the field of the request.
    """
    model = RegisterAreaPeriod if kind == "areas" else RegisterFunctionPeriod
    runs = select(model.id).where(
        model.person_id == person.id, model.value_id == value_id, running_on(model, today())
    )
    if db.scalar(runs.limit(1)) is not None:
        return
    try:
        add_period(db, ctx, person, kind, ref_id=value_id, valid_from=today(), held=held)
    except RegisterPersonError as error:
        if error.field:
            error.field = "area_id" if kind == "areas" else "function_id"
        raise


def admit(
    db: Session, ctx: GroupContext, admission: Admission, settings: Settings | None = None
) -> tuple[RegisterPerson, Membership]:
    """Takes a signed-in user into the group: person, area, function, login and roles in one go.

    :param db: Database session; flushed, not committed. After an error the caller rolls back.
    :param ctx: Group context of a group admin who may change people of the card index.
    :param admission: Whom to take in and as what.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: The person and the new membership.
    :raises RegisterPersonError: 403 for a role or a function with a role the user may not give,
        404 for an unknown user, person, area, function or role or one of another club, 409 for a
        member of the group, a taken person or member number or a possible duplicate, 422 for bad
        input or an area that does not lead into the group.
    :raises UserLinkError: 403 for the own login and a person with bank data the user may not see,
        409 when the person has another login or the account is at its member limit.
    :raises ObjectDeletedError: when somebody else deleted the person during the wait.
    :raises HTTPException: 403 for a call through the MCP server.
    """
    refuse_assistant(ctx, _("Das Aufnehmen von Mitgliedern"))

    def newcomer() -> User:
        """Loads the login, again once the locks are there.

        :return: The user.
        :raises RegisterPersonError: 404 for a user the group is not offered, 409 for a member.
        """
        user = find_newcomer(
            db,
            ctx.group,
            admission.user_id,
            email=admission.email,
            sees_all=ctx.user.is_admin,
        )
        if user is None:
            raise RegisterPersonError("", 404)
        if _membership(db, ctx, user) is not None:
            raise RegisterPersonError(
                _("{name} ist schon Mitglied.").format(name=user.display_name),
                409,
                field="user_id",
                api_code="already_exists",
            )
        return user

    user = newcomer()
    linked = people_of_users(db, ctx, [user.id]).get(user.id)
    _check_choice(admission, linked)
    if linked is None and admission.person_id is not None:
        linked = find_person(db, account_scope(ctx), admission.person_id)
    roles = _chosen_roles(db, ctx, admission.role_ids)
    area_id = admission.area_id
    if area_id is None:
        areas = areas_of_group(db, ctx)
        if not areas:
            raise _wrong(
                _("Für diese Gruppe gibt es noch keinen Bereich in der Kartei."), "area_id"
            )
        area_id = areas[0].id
    values = [area_id, *([admission.function_id] if admission.function_id else [])]
    # The groups before the people, all at once (``change_seq.py``)
    held = lock_groups_of_people(
        db,
        account_scope(ctx),
        [linked.id] if linked is not None else [],
        value_ids=values,
        user_ids=[user.id],
        all_groups=True,
    )
    newcomer()
    if linked is None:
        assert admission.new_person is not None
        person = _create(db, ctx, admission.new_person)
    else:
        person = linked
        lock_row(db, person)
    if person.user_id != user.id:
        check_roles(db, person, ctx.user)
        if user.id == ctx.user.id:
            check_own_login(db, person, user)
    _start(db, ctx, person, "areas", area_id, held)
    actor = Actor.of(ctx.user)
    if person.user_id == user.id:
        # The periods have run the sync already, this one tells about the member limit
        if sync_person(db, person, actor=actor, settings=settings, held=held).skipped:
            raise UserLinkError(
                _("Das Konto hat die Höchstzahl an Mitgliedern erreicht."),
                409,
                api_code="limit_reached",
            )
    else:
        attach_user(db, person, user, actor, ctx.group, settings, held)
    membership = _membership(db, ctx, user)
    if membership is None:
        raise _wrong(_("Dieser Bereich gehört nicht zu dieser Gruppe."), "area_id")
    if roles:
        wanted = {role.id for role in [*membership.roles, *roles]}
        try:
            set_member_roles(db, ctx.group, membership, wanted, actor)
        except RoleError as error:
            # Somebody deleted a role during the wait for the lock
            raise _wrong(error.message, "role_ids") from error
    # After the roles given by hand: one the function brings too stays when the function ends
    if admission.function_id is not None:
        _start(db, ctx, person, "functions", admission.function_id, held)
    return person, membership


def _membership(db: Session, ctx: GroupContext, user: User) -> Membership | None:
    """Loads the membership of a user in the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param user: The user.
    :return: The membership, ``None`` for a non-member.
    """
    return db.scalar(
        select(Membership).where(Membership.group_id == ctx.group.id, Membership.user_id == user.id)
    )
