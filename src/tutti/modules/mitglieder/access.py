# SPDX-License-Identifier: AGPL-3.0-or-later
"""Permissions and the scope of the card index of the module "Mitgliederverwaltung" (#708).

Reading is the read permission of the module (checked for every route by the registry). The
card index belongs to the club, not to a group: all data carries the ``account_id`` of the
account (milestone "Modul: Mitgliederverwaltung", #709). The module is switched on per group,
and every group of the account with the module on shows the same card index. Decision of
14.12.2026: whoever holds ``mitglieder.lesen`` in any group of the account that has the module
on sees the whole card index. Ending the module in a group only hides it there and deletes
nothing.

So a page or route of the module is opened the usual way (module on in the group of the path,
permission in that group), and ``account_scope`` names the card index it works on. Code that has
no group of its own (another module that links a person to a record, a job) asks
``can_read_register`` instead, which looks at all groups of the account.

The rights: ``mitglieder.lesen`` (list and master sheets without bank data and notes),
``.bearbeiten`` (create and change, links to log in), ``.beitraege`` (fees, bank data, SEPA
mandates, direct debits), ``.einrichten`` (value lists, catalogue, custom fields, import) and
``.selbst`` (a member's own master sheet, contact data and sharing; the only right the role
"Mitglied" holds, without ``.lesen``).
"""

import uuid
from typing import Annotated

from fastapi import Depends
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from tutti.access import (
    GroupContext,
    RequireApiPermission,
    RequirePermission,
    permissions_of,
)
from tutti.clock import today
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    RegisterPerson,
    RegisterRelation,
    RegisterValue,
    RolePermission,
    User,
)
from tutti.models.group import membership_roles
from tutti.modules.mitglieder.register import adult_cutoff
from tutti.permissions import ROLES_ADMIN

MODULE_KEY = "mitglieder"
# Seeing the list and the master sheets, without bank data and notes
READ = "mitglieder.lesen"
# Creating and changing members, their histories and honours, creating login links
WRITE = "mitglieder.bearbeiten"
# Fees, bank data, SEPA mandates and direct debits
FEES = "mitglieder.beitraege"
# Value lists, catalogue of honours, custom fields, fee kinds and the import in the administration
SETUP = "mitglieder.einrichten"
# Who looked at bank data (the log of the access, #724)
PROTOCOL = "mitglieder.protokoll"
# A member's own master sheet: contact data and sharing, also without the read permission
OWN = "mitglieder.selbst"

# Own master sheet: a personal router, the registry checks the module switch only, so every route
# of it names its permission
RegisterOwnAccess = Annotated[GroupContext, Depends(RequirePermission(OWN))]
ApiRegisterOwnAccess = Annotated[GroupContext, Depends(RequireApiPermission(OWN))]
# Creating and changing people in the web (the registry has checked the read permission)
RegisterWriteAccess = Annotated[GroupContext, Depends(RequirePermission(WRITE))]
# Creating and changing people through the API
ApiRegisterWriteAccess = Annotated[GroupContext, Depends(RequireApiPermission(WRITE))]
# Setting up the module in the web (value lists, ...): the registry has checked the read permission
RegisterSetupAccess = Annotated[GroupContext, Depends(RequirePermission(SETUP))]
# Setting up the module (value lists, ...): the registry has checked the read permission already
ApiRegisterSetupAccess = Annotated[GroupContext, Depends(RequireApiPermission(SETUP))]
# Who looked at bank data (the log of the access, #724) through the API
ApiRegisterProtocolAccess = Annotated[GroupContext, Depends(RequireApiPermission(PROTOCOL))]
# Fees and bank data in the web and through the API (#719): only with the fees right
RegisterFeesAccess = Annotated[GroupContext, Depends(RequirePermission(FEES))]
ApiRegisterFeesAccess = Annotated[GroupContext, Depends(RequireApiPermission(FEES))]


def account_scope(ctx: GroupContext) -> uuid.UUID:
    """Names the card index a request works on: the one of the account of the group.

    Every query of the module filters by this id, never by the group of the path, so two groups
    of one club show the same people.

    :param ctx: Group context of the request.
    :return: Id of the account the group belongs to.
    """
    return ctx.group.account_id


def register_groups(db: Session, account_id: uuid.UUID) -> list[Group]:
    """Lists the groups of an account that have the module switched on.

    :param db: Database session.
    :param account_id: Account whose card index is meant.
    :return: Its groups with the module on, ordered by name.
    """
    return list(
        db.scalars(
            select(Group)
            .where(Group.account_id == account_id, Group.enabled_modules.any(MODULE_KEY))
            .order_by(Group.name)
        )
    )


def account_group_ids(db: Session, account_id: uuid.UUID) -> list[uuid.UUID]:
    """Lists the ids of all groups of an account, with the module on or not.

    The history of a person shows the events of all of them: switching the module off in a group
    only hides it, what was recorded there stays part of the person's history.

    :param db: Database session.
    :param account_id: Account whose card index is meant.
    :return: Ids of its groups.
    """
    return list(db.scalars(select(Group.id).where(Group.account_id == account_id)))


def can_read_register(db: Session, user: User, account_id: uuid.UUID) -> bool:
    """Tells whether a user sees the whole card index of an account.

    True for whoever holds ``mitglieder.lesen`` through a role in any group of the account that
    has the module on (decision of 14.12.2026), and for the app admin, who holds every right.
    Meant for code without a group context of its own; pages and routes of the module are
    guarded by the registry and the ``Require…Access`` types above.

    :param db: Database session.
    :param user: The user asking.
    :param account_id: Account whose card index is meant.
    :return: ``True`` when the user may read the card index.
    """
    if user.is_admin:
        # The app admin holds every right in every group (one instance per club, see
        # docs/rollen-und-rechte.md): they read wherever the module is on, membership or not.
        return bool(
            db.scalar(
                select(
                    exists().where(
                        Group.account_id == account_id, Group.enabled_modules.any(MODULE_KEY)
                    )
                )
            )
        )
    return bool(
        db.scalar(
            select(
                exists().where(
                    Group.account_id == account_id,
                    Group.enabled_modules.any(MODULE_KEY),
                    Membership.group_id == Group.id,
                    Membership.user_id == user.id,
                    membership_roles.c.membership_id == Membership.id,
                    RolePermission.role_id == membership_roles.c.role_id,
                    RolePermission.permission == READ,
                )
            )
        )
    )


def maintainable_people(db: Session, user: User, account_id: uuid.UUID) -> list[RegisterPerson]:
    """Lists the records a user may keep up to date themselves ("Meine Daten", #715, #716).

    The one place that decides whose entries a member maintains: the own entry (the record linked
    to the login of the user, #713) and the entries of the children of whom the own entry is
    guardian, in a relation kind flagged ``guardian`` (``RegisterRelation``). A child counts only
    while it is a minor today (``clock.today()``, computed from the birth date, never stored) and
    has no login of its own (``user_id`` is empty), so the access ends by itself at 18 or when
    the child logs in. The pages and routes of "Meine Daten" ask only this function. The right
    ``mitglieder.selbst`` is checked by the caller; this function only answers "which records".

    :param db: Database session.
    :param user: The user asking.
    :param account_id: The club.
    :return: The records, the own one first and then the children by name; empty without a
        linked record.
    """
    own = list(
        db.scalars(
            select(RegisterPerson).where(
                RegisterPerson.account_id == account_id, RegisterPerson.user_id == user.id
            )
        )
    )
    if not own:
        return []
    children = db.scalars(
        select(RegisterPerson)
        .join(RegisterRelation, RegisterRelation.person_b_id == RegisterPerson.id)
        .join(RegisterValue, RegisterValue.id == RegisterRelation.kind_value_id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterPerson.user_id.is_(None),
            RegisterPerson.birth_date > adult_cutoff(today()),
            RegisterRelation.person_a_id.in_([person.id for person in own]),
            RegisterValue.guardian.is_(True),
        )
        .distinct()
        .order_by(RegisterPerson.last_name, RegisterPerson.first_name, RegisterPerson.id)
    )
    return [*own, *children]


def can_link_role(db: Session, ctx: GroupContext, role: GroupRole) -> bool:
    """Tells whether the user may let a function point at a role (decision of #710).

    A function gives its holder the role while it runs, so linking one is handing out its rights.
    Whoever sets the module up may therefore link only roles of groups in which they hold
    ``gruppe.rollen`` themselves; otherwise a keeper of the card index could give anybody the
    board's rights. The app admin holds every right, as everywhere (see docs/rollen-und-rechte.md).
    Removing a link needs no such right.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param role: The role to link.
    :return: ``True`` when the user holds ``gruppe.rollen`` in the group of the role.
    """
    if role.group_id == ctx.group.id:
        return ctx.can(ROLES_ADMIN)
    group = db.get(Group, role.group_id)
    if group is None:
        return False
    if ctx.user.is_admin:
        return True
    membership = db.scalar(
        select(Membership).where(Membership.user_id == ctx.user.id, Membership.group_id == group.id)
    )
    if membership is None:
        return False
    return ROLES_ADMIN in permissions_of(db, group, membership, None)
