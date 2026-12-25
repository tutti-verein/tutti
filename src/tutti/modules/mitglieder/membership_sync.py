# SPDX-License-Identifier: AGPL-3.0-or-later
"""Memberships follow the card index (#713): who belongs to a group comes from the area periods.

In a group that has the module "Mitgliederverwaltung" on, nobody is taken in by hand any more. A
person who is linked to a login (``RegisterPerson.user_id``) and has a running area period whose
value points at the group (``RegisterValue.group_id``) is a member of that group with the default
role "Mitglied". When no such period runs any more, the membership ends. The sync only ever
touches memberships with ``source = register``; a membership the board made by hand stays, and so
does everything in groups without the module.

Triggers: every change of the area history (``periods.py``), another group for an area or another
role for a function (``values.py``), linking and unlinking a login (``user_link.py``,
``access_links.py``), switching the module on (``adopt_group_members``), the login of the user
(``sync_login``) and a round of the worker for periods that began or ended by the calendar
(``sync_account_due``). Everything is idempotent: a second run changes nothing.
Time comes from ``clock.today()``; nothing here commits, the caller owns the transaction.

Every group whose memberships may change is locked before the first change, all in one go
(``change_seq.py``, #1213), and before that all of them are kept in their account (#1100).
Whoever changes the card index calls ``lock_groups_of_people`` or ``lock_groups_of_value`` first
and hands the result on as ``held``; the sync then leaves every other group alone, it cannot take
one that late. Without ``held`` (worker, login) the sync finds out itself where something is due
and locks those groups. What the calendar or a change at the very same moment leaves open, the next
round does.

A new membership gets the instruments the person plays as ``MemberInstrument``, so the notes
fit from the first day; the person confirms them in the onboarding. Only new memberships get
them, so instruments a member removed later do not come back. A register membership that would
leave its group without an owner is kept (the rule of ``check_member_removal``) and counted.

Roles from functions (#714): a running function period whose value points at a role
(``RegisterValue.role_id``) gives the linked person that role in the group of the role, while the
function runs. The rows get ``membership_roles.source = register``; the sync adds the missing and
removes the ``register`` rows nobody wants any more, one pass after the memberships. Only the
register memberships of groups with the module are looked at: a member the board took in by hand
keeps exactly the roles the board gave. A role held by hand and by a function stays a manual row
(manual wins, there is nothing to take away later); a manual role taken away by hand while the
function still runs comes back as a ``register`` row at the next sync. The last holder of the
roles right of a group keeps the role although the function ended (``kept_roles`` lists these for
the person sheet). A read-only account only loses roles, it never gets new ones.
"""

import logging
import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from functools import partial

from pydantic import ValidationError
from sqlalchemy import ColumnElement, Select, and_, delete, insert, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.change_seq import loans_of_members, lock_groups_needed
from tutti.clock import today
from tutti.config import Settings, get_settings
from tutti.groups.account_lock import stay_in_account
from tutti.groups.membership import ensure_member_room
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    check_member_removal,
    lock_group,
    log_member_removed,
    log_membership_event,
    would_lose_last_owner,
)
from tutti.groups.roles import standard_role
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountState,
    Group,
    GroupRole,
    MemberInstrument,
    Membership,
    MembershipSource,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    RoleSource,
    StatusMeaning,
    User,
    ValueKind,
    membership_roles,
)
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.modules.mitglieder.access import MODULE_KEY
from tutti.modules.mitglieder.events import lock_people
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.register import (
    OUTSIDE,
    add_numbered_person,
    current_statuses,
    ensure_default_values,
    next_member_number,
    running_on,
)
from tutti.quotas.usage import QuotaExceededError

logger = logging.getLogger(__name__)

# Writes the audit log entries of the sync when no person acts (worker, login, calendar day)
SYSTEM_ACTOR = Actor(None, "Mitgliederverwaltung")
# Name particles that belong to the last name ("Hans von Muster" is Hans / von Muster)
_PARTICLES = frozenset(
    {"von", "van", "vom", "zu", "zum", "zur", "de", "der", "den", "da", "di", "del", "ten", "ter"}
)
_MAX_NAME = 120

# A user with their record of the club, ``None`` for a user without one
Pair = tuple[User, RegisterPerson | None]


@dataclass
class SyncResult:
    """What a run of the sync changed.

    :param added: Memberships made.
    :param ended: Memberships deleted.
    :param kept: Memberships that should end but stay because the member is the last owner.
    :param skipped: Memberships not made because the account reached its member limit.
    :param roles_added: Roles given because a function runs (#714).
    :param roles_removed: Roles taken away because the function ended.
    :param roles_kept: Roles that should go but stay because the member is the last owner.
    """

    added: int = 0
    ended: int = 0
    kept: int = 0
    skipped: int = 0
    roles_added: int = 0
    roles_removed: int = 0
    roles_kept: int = 0

    def __iadd__(self, other: "SyncResult") -> "SyncResult":
        """Adds the counts of another run.

        :param other: Result to add.
        :return: This result.
        """
        self.added += other.added
        self.ended += other.ended
        self.kept += other.kept
        self.skipped += other.skipped
        self.roles_added += other.roles_added
        self.roles_removed += other.roles_removed
        self.roles_kept += other.roles_kept
        return self

    @property
    def changed(self) -> bool:
        """Tells whether any membership or role was made or ended.

        :return: ``True`` when something changed.
        """
        return bool(self.added or self.ended or self.roles_added or self.roles_removed)


@dataclass(frozen=True)
class AdoptResult:
    """What switching the module on did for the members of a group.

    :param people_created: Records made for members who had none.
    :param statuses_added: Status periods "Aktiv" started.
    :param areas_added: Area periods of the group started.
    :param taken_over: Memberships that now belong to the card index (``source = register``).
    """

    people_created: int = 0
    statuses_added: int = 0
    areas_added: int = 0
    taken_over: int = 0


def split_name(display_name: str) -> tuple[str, str]:
    """Splits the display name of a login into first and last name, as sensibly as it goes.

    ``Muster, Max`` is last name, first name; otherwise the last word is the last name, joined by
    particles in front of it (``Hans von Muster``); one word alone is taken as last name.

    :param display_name: Name as the identity provider delivered it.
    :return: ``(first_name, last_name)``, cut to the column length; both empty for no name.
    """
    name = " ".join(display_name.split())
    if "," in name:
        last, _, first = name.partition(",")
        return first.strip()[:_MAX_NAME], last.strip()[:_MAX_NAME]
    words = name.split(" ") if name else []
    if not words:
        return "", ""
    if len(words) == 1:
        return "", words[0][:_MAX_NAME]
    cut = len(words) - 1
    while cut > 1 and words[cut - 1].lower() in _PARTICLES:
        cut -= 1
    return " ".join(words[:cut])[:_MAX_NAME], " ".join(words[cut:])[:_MAX_NAME]


def register_groups_by_id(db: Session, account_id: uuid.UUID) -> dict[uuid.UUID, Group]:
    """Loads the groups of an account that have the module on.

    :param db: Database session.
    :param account_id: The club.
    :return: Groups by id; empty when the module is on nowhere in the club.
    """
    groups = db.scalars(
        select(Group).where(Group.account_id == account_id, Group.enabled_modules.any(MODULE_KEY))
    )
    return {group.id: group for group in groups}


def register_account_ids(db: Session) -> list[uuid.UUID]:
    """Lists the clubs that have at least one group with the module on.

    :param db: Database session.
    :return: Account ids, the clubs the daily round has to look at.
    """
    return list(
        db.scalars(select(Group.account_id).where(Group.enabled_modules.any(MODULE_KEY)).distinct())
    )


def groups_of_people(
    db: Session,
    account_id: uuid.UUID,
    person_ids: Collection[uuid.UUID],
    *,
    value_ids: Collection[uuid.UUID] = (),
    period_id: uuid.UUID | None = None,
    user_ids: Collection[uuid.UUID] = (),
    all_groups: bool = False,
) -> set[uuid.UUID]:
    """Finds the groups whose memberships a change of some people may touch.

    :param db: Database session.
    :param account_id: The club; people and groups of others are ignored.
    :param person_ids: The people. Those without a login touch no group.
    :param value_ids: Values they are about to get, for the group of a new area.
    :param period_id: An area period about to change, also one that does not run today.
    :param user_ids: Logins the people are about to be linked to.
    :param all_groups: Every group the logins are a member of counts as well, however they came in
        and whether or not it has the module on.
    :return: Ids of groups with the module on: those of the areas that run today, of the values
        named and of the register memberships there are.
    """
    people = select(RegisterPerson.id).where(
        RegisterPerson.account_id == account_id, RegisterPerson.id.in_(person_ids)
    )
    linked = people.where(RegisterPerson.user_id.is_not(None))
    users = {*user_ids, *db.scalars(linked.with_only_columns(RegisterPerson.user_id))}
    if not users:
        return set()
    running = select(RegisterAreaPeriod.value_id).where(
        RegisterAreaPeriod.person_id.in_(people if user_ids else linked),
        running_on(RegisterAreaPeriod, today()),
    )
    changed = select(RegisterAreaPeriod.value_id).where(RegisterAreaPeriod.id == period_id)
    areas = select(RegisterValue.group_id).where(
        or_(
            RegisterValue.id.in_(running),
            RegisterValue.id.in_(changed),
            RegisterValue.id.in_(value_ids),
        )
    )
    memberships = select(Membership.group_id).where(
        Membership.user_id.in_(users), Membership.source == MembershipSource.REGISTER
    )
    due = and_(
        Group.enabled_modules.any(MODULE_KEY),
        or_(Group.id.in_(areas), Group.id.in_(memberships)),
    )
    if all_groups:
        joined = select(Membership.group_id).where(Membership.user_id.in_(users))
        due = or_(due, Group.id.in_(joined))
    return set(db.scalars(select(Group.id).where(Group.account_id == account_id, due)))


def loans_of_people(
    db: Session,
    person_ids: Select[tuple[uuid.UUID]],
    user_ids: Collection[uuid.UUID] = (),
    all_of: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """Finds the loans of the memberships the card index made for some people (#1221).

    Such a membership may end with a change of the people, and the loan then no longer names it.

    :param db: Database session.
    :param person_ids: Query for the people.
    :param user_ids: Logins they are about to be linked to.
    :param all_of: A club whose memberships made by hand count as well: a loan notes whose they
        are when the login changes (#1152).
    :return: Ids of the loans.
    """
    users = select(RegisterPerson.user_id).where(RegisterPerson.id.in_(person_ids))
    ends = Membership.source == MembershipSource.REGISTER
    if all_of is not None:
        groups = select(Group.id).where(Group.account_id == all_of)
        ends = or_(ends, Membership.group_id.in_(groups))
    memberships = select(Membership.id).where(
        ends,
        or_(Membership.user_id.in_(users), Membership.user_id.in_(user_ids)),
    )
    return loans_of_members(db, db.scalars(memberships).all())


def lock_groups_of_people(
    db: Session,
    account_id: uuid.UUID,
    person_ids: Collection[uuid.UUID],
    *,
    value_ids: Collection[uuid.UUID] = (),
    period_id: uuid.UUID | None = None,
    user_ids: Collection[uuid.UUID] = (),
    all_groups: bool = False,
) -> set[uuid.UUID]:
    """Locks the groups of ``groups_of_people``, before anything of the card index changes (#1213).

    The loans of these people come before the groups, a membership may end (#1221).

    Another request may have changed the people during the wait. Whoever loaded them before calls
    ``db.expire`` when a group was locked.

    :param db: Database session, the locks hold until the commit.
    :param account_id: The club.
    :param person_ids: The people about to change.
    :param value_ids: Values they are about to get.
    :param period_id: An area period about to change.
    :param user_ids: Logins the people are about to be linked to.
    :param all_groups: See ``groups_of_people``.
    :return: The locked groups, to be handed to the sync as ``held``.
    """
    stay_in_account(db, account_id)
    return lock_groups_needed(
        db,
        lambda: groups_of_people(
            db,
            account_id,
            person_ids,
            value_ids=value_ids,
            period_id=period_id,
            user_ids=user_ids,
            all_groups=all_groups,
        ),
        lambda: loans_of_people(
            db,
            select(RegisterPerson.id).where(RegisterPerson.id.in_(person_ids)),
            user_ids,
            account_id if all_groups else None,
        ),
    )


def lock_groups_of_value(
    db: Session,
    value: RegisterValue,
    *,
    group_id: uuid.UUID | None = None,
    role_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """Locks the groups an area or a function points at, before that changes (#1213, #1071).

    :param db: Database session, the locks hold until the commit.
    :param value: The area or function, not changed yet.
    :param group_id: The new group of an area, ``None`` for no other one.
    :param role_id: The new role of a function, ``None`` for no other one.
    :return: The locked groups, those of today among them, to be handed to ``sync_value_people``
        as ``held``.
    """
    account_id = value.account_id
    current = select(RegisterValue).where(RegisterValue.id == value.id)
    groups = current.with_only_columns(RegisterValue.group_id)
    roles = current.with_only_columns(RegisterValue.role_id)
    of_roles = select(GroupRole.group_id).where(
        or_(GroupRole.id == role_id, GroupRole.id.in_(roles))
    )
    stay_in_account(db, account_id)

    def needed() -> set[uuid.UUID]:
        """Reads the groups of today and the new ones.

        :return: The groups with the module on.
        """
        return set(
            db.scalars(
                select(Group.id).where(
                    Group.account_id == account_id,
                    Group.enabled_modules.any(MODULE_KEY),
                    or_(Group.id == group_id, Group.id.in_(groups), Group.id.in_(of_roles)),
                )
            )
        )

    return lock_groups_needed(db, needed, lambda: loans_of_people(db, _holders(value)))


def wanted_areas(
    db: Session, person_ids: Iterable[uuid.UUID], group_ids: Iterable[uuid.UUID], day: date
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Finds for each person the groups whose area they belong to on a day.

    :param db: Database session.
    :param person_ids: People to look at.
    :param group_ids: Groups with the module on.
    :param day: The day.
    :return: Group ids by person id; people without a running area of a group are missing.
    """
    wanted: dict[uuid.UUID, set[uuid.UUID]] = {}
    people, groups = list(person_ids), list(group_ids)
    if not people or not groups:
        return wanted
    rows = db.execute(
        select(RegisterAreaPeriod.person_id, RegisterValue.group_id)
        .join(RegisterValue, RegisterValue.id == RegisterAreaPeriod.value_id)
        .where(
            RegisterAreaPeriod.person_id.in_(people),
            RegisterValue.kind == ValueKind.AREA,
            RegisterValue.group_id.in_(groups),
            running_on(RegisterAreaPeriod, day),
        )
        .distinct()
    )
    for person_id, group_id in rows:
        wanted.setdefault(person_id, set()).add(group_id)
    return wanted


def _due_groups(
    db: Session, groups: dict[uuid.UUID, Group], pairs: Sequence[Pair], day: date
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Finds the groups in which ``_reconcile`` has something to do, and what it will end.

    :param db: Database session.
    :param groups: Groups with the module on, by id.
    :param pairs: Users with their record of the club.
    :param day: The day the areas and functions are read on.
    :return: Group ids, also those where the last owner or the member limit is in the way, and the
        ids of the memberships that end.
    """
    due: set[uuid.UUID] = set()
    ending: set[uuid.UUID] = set()
    if not groups or not pairs:
        return due, ending
    person_ids = [person.id for _, person in pairs if person is not None]
    areas = wanted_areas(db, person_ids, groups, day)
    functions = _wanted_roles(db, person_ids, list(groups), day)
    held: dict[uuid.UUID, dict[uuid.UUID, tuple[uuid.UUID, MembershipSource]]] = {}
    for membership_id, user_id, group_id, source in db.execute(
        select(Membership.id, Membership.user_id, Membership.group_id, Membership.source).where(
            Membership.user_id.in_([pair[0].id for pair in pairs]),
            Membership.group_id.in_(list(groups)),
        )
    ):
        held.setdefault(user_id, {})[group_id] = (membership_id, source)
    roles = _held_roles(db, [entry[0] for each in held.values() for entry in each.values()])
    for user, person in pairs:
        wanted = areas.get(person.id, set()) if person is not None else set()
        existing = held.get(user.id, {})
        due |= {
            group_id
            for group_id in wanted - existing.keys()
            if groups[group_id].account.state == AccountState.ACTIVE
        }
        for group_id, (membership_id, source) in existing.items():
            if source != MembershipSource.REGISTER:
                continue
            have = roles.get(membership_id, {})
            want = functions.get((person.id, group_id), {}) if person is not None else {}
            from_function = {rid for rid, origin in have.items() if origin == RoleSource.REGISTER}
            if group_id not in wanted:
                ending.add(membership_id)
            if group_id not in wanted or want.keys() - have.keys() or from_function - want.keys():
                due.add(group_id)
    return due, ending


def _sync(
    db: Session,
    clubs: dict[uuid.UUID, Callable[[], Sequence[Pair]]],
    day: date | None,
    actor: Actor | None = None,
    settings: Settings | None = None,
    held: Collection[uuid.UUID] | None = None,
    *,
    look_first: bool = False,
) -> SyncResult:
    """Brings the memberships of some users up to date in the groups that are locked for it.

    :param db: Database session; flushed, not committed.
    :param clubs: By account a function that reads the users to look at with their records.
    :param day: The day the areas are read on, today (``clock.today()``) when left out.
    :param actor: Who is named in the audit log, the system by default.
    :param settings: App settings for the member limit, the process settings when left out.
    :param held: Groups the caller has locked; left out, those with something due are locked here.
    :param look_first: Lock nothing and wait for nobody when nothing is due right now. What a move
        or an import of members under way is about to change is left to the next sync.
    :return: Counts of the changes.
    """
    on = day or today()
    ending: set[uuid.UUID] = set()

    def due() -> set[uuid.UUID]:
        """Reads where something is due in all the clubs, and which memberships end.

        :return: The groups.
        """
        found: set[uuid.UUID] = set()
        for account_id, load in clubs.items():
            groups, over = _due_groups(db, register_groups_by_id(db, account_id), load(), on)
            found |= groups
            ending.update(over)
        return found

    if held is None:
        if look_first and not due():
            return SyncResult()
        # A group that moves away takes its members along by hand. A sync that read the groups
        # before the move and the areas afterwards would throw all of them out (#1100)
        for account_id in sorted(clubs):
            stay_in_account(db, account_id)
        held = lock_groups_needed(db, due, lambda: loans_of_members(db, ending))
    result = SyncResult()
    if not held:
        return result
    for account_id, load in clubs.items():
        groups = {
            group_id: group
            for group_id, group in register_groups_by_id(db, account_id).items()
            if group_id in held
        }
        result += _reconcile(db, groups, load(), on, actor or SYSTEM_ACTOR, settings)
    return result


def _reconcile(
    db: Session,
    groups: dict[uuid.UUID, Group],
    pairs: Sequence[Pair],
    day: date,
    actor: Actor,
    settings: Settings | None = None,
) -> SyncResult:
    """Makes the register memberships of some users match their running areas.

    :param db: Database session.
    :param groups: Groups with the module on, by id, locked; nothing else is looked at.
    :param pairs: Users with their record of the club, ``None`` for a user without one (they
        belong to no group of the card index).
    :param day: The day the areas are read on.
    :param settings: App settings for the member limit, the process settings when left out.
    :param actor: Who is named in the audit log.
    :return: Counts of the changes.
    """
    result = SyncResult()
    if not groups or not pairs:
        return result
    wanted = wanted_areas(db, [p.id for _, p in pairs if p is not None], groups, day)
    user_ids = [user.id for user, _ in pairs]
    held: dict[uuid.UUID, dict[uuid.UUID, Membership]] = {}
    for membership in db.scalars(
        select(Membership).where(
            Membership.user_id.in_(user_ids), Membership.group_id.in_(list(groups))
        )
    ):
        held.setdefault(membership.user_id, {})[membership.group_id] = membership
    for user, person in pairs:
        groups_of_person = wanted.get(person.id, set()) if person is not None else set()
        existing = held.get(user.id, {})
        for group_id in sorted(groups_of_person, key=lambda gid: groups[gid].name):
            if group_id in existing:
                continue
            outcome = _add_register_membership(
                db, groups[group_id], user, person, day, actor, settings
            )
            if outcome is True:
                result.added += 1
            elif outcome is None:
                result.skipped += 1
        for group_id, membership in existing.items():
            if membership.source != MembershipSource.REGISTER or group_id in groups_of_person:
                continue
            if _end_register_membership(db, groups[group_id], membership, actor):
                result.ended += 1
            else:
                result.kept += 1
    result += _sync_roles(db, groups, pairs, day, actor)
    return result


@dataclass(frozen=True)
class KeptRole:
    """A role a function gave that stays although the function ended, because of the last owner.

    :param group_id: Group of the role.
    :param group_name: Its name.
    :param role_id: The role.
    :param role_name: Its name as stored.
    :param functions: Names of the functions that point at the role.
    """

    group_id: uuid.UUID
    group_name: str
    role_id: uuid.UUID
    role_name: str
    functions: tuple[str, ...]

    @property
    def message(self) -> str:
        """Tells the keeper of the card index why the role stays, in the language of the request.

        :return: A sentence naming the role and the group.
        """
        return _(
            "Die Rolle „{role}“ bleibt in {group}, weil sonst niemand mehr Rollen und Rechte "
            "verwalten könnte."
        ).format(role=self.role_name, group=self.group_name)


def _wanted_roles(
    db: Session, person_ids: Sequence[uuid.UUID], group_ids: Sequence[uuid.UUID], day: date
) -> dict[tuple[uuid.UUID, uuid.UUID], dict[uuid.UUID, list[str]]]:
    """Finds the roles the running functions of people give in the groups with the module.

    :param db: Database session.
    :param person_ids: People to look at.
    :param group_ids: Groups with the module on; a role of another group is ignored.
    :param day: The day.
    :return: ``{(person id, group id): {role id: function names}}``; names sorted, people without a
        running function with a role are missing.
    """
    wanted: dict[tuple[uuid.UUID, uuid.UUID], dict[uuid.UUID, list[str]]] = {}
    if not person_ids or not group_ids:
        return wanted
    rows = db.execute(
        select(
            RegisterFunctionPeriod.person_id,
            GroupRole.group_id,
            GroupRole.id,
            RegisterValue.name,
        )
        .join(RegisterValue, RegisterValue.id == RegisterFunctionPeriod.value_id)
        .join(GroupRole, GroupRole.id == RegisterValue.role_id)
        .where(
            RegisterFunctionPeriod.person_id.in_(list(person_ids)),
            RegisterValue.kind == ValueKind.FUNCTION,
            GroupRole.group_id.in_(list(group_ids)),
            running_on(RegisterFunctionPeriod, day),
        )
        .order_by(RegisterValue.name)
    )
    for person_id, group_id, role_id, name in rows:
        names = wanted.setdefault((person_id, group_id), {}).setdefault(role_id, [])
        if name not in names:
            names.append(name)
    return wanted


def _function_names(db: Session, role_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    """Names the functions that point at roles, running or not (for the reason of a removal).

    :param db: Database session.
    :param role_ids: Roles to look up.
    :return: Function names by role id, sorted; roles no function points at are missing.
    """
    ids = list(role_ids)
    names: dict[uuid.UUID, list[str]] = {}
    if not ids:
        return names
    rows = db.execute(
        select(RegisterValue.role_id, RegisterValue.name)
        .where(RegisterValue.kind == ValueKind.FUNCTION, RegisterValue.role_id.in_(ids))
        .order_by(RegisterValue.name)
    )
    for role_id, name in rows:
        names.setdefault(role_id, []).append(name)
    return names


def _held_roles(
    db: Session, membership_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[uuid.UUID, RoleSource]]:
    """Reads the roles of memberships with their source.

    :param db: Database session.
    :param membership_ids: Memberships to read.
    :return: ``{membership id: {role id: source}}``.
    """
    held: dict[uuid.UUID, dict[uuid.UUID, RoleSource]] = {}
    if not membership_ids:
        return held
    rows = db.execute(
        select(
            membership_roles.c.membership_id, membership_roles.c.role_id, membership_roles.c.source
        ).where(membership_roles.c.membership_id.in_(list(membership_ids)))
    )
    for membership_id, role_id, source in rows:
        held.setdefault(membership_id, {})[role_id] = RoleSource(source)
    return held


def _plan_removals(
    db: Session,
    group: Group,
    membership: Membership,
    held: Iterable[uuid.UUID],
    unwanted: Sequence[uuid.UUID],
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Decides which register roles may go: the last owner of the group keeps theirs.

    Roles are tried one after the other against what the member would hold afterwards, so a
    member with two owner roles loses one of them and keeps the other.

    :param db: Database session; the roles of the other members must be current.
    :param group: The group.
    :param membership: The member.
    :param held: Ids of all roles the member holds now.
    :param unwanted: Ids of the register roles that no running function gives any more.
    :return: ``(removable, kept)`` role ids.
    """
    remaining = set(held)
    removable: list[uuid.UUID] = []
    kept: list[uuid.UUID] = []
    for role_id in unwanted:
        if would_lose_last_owner(db, group, member_roles={membership.id: remaining - {role_id}}):
            kept.append(role_id)
        else:
            removable.append(role_id)
            remaining.discard(role_id)
    return removable, kept


def _sync_roles(
    db: Session,
    groups: dict[uuid.UUID, Group],
    pairs: Sequence[Pair],
    day: date,
    actor: Actor,
) -> SyncResult:
    """Makes the register roles of the register memberships match the running functions (#714).

    Adds the roles the functions of a person give, first, then removes the ``register`` rows no
    function wants any more. Every change is written to the audit log with the name of the
    function. A member who would end up without any role gets the standard role "Mitglied".

    :param db: Database session.
    :param groups: Groups with the module on, by id.
    :param pairs: Users with their record of the club, ``None`` for a user without one (nothing is
        wanted for them).
    :param day: The day the functions are read on.
    :param actor: Who is named in the audit log.
    :return: Counts in ``roles_added``, ``roles_removed`` and ``roles_kept``.
    """
    result = SyncResult()
    person_of = {user.id: person for user, person in pairs}
    memberships = list(
        db.scalars(
            select(Membership)
            .where(
                Membership.user_id.in_(list(person_of)),
                Membership.group_id.in_(list(groups)),
                Membership.source == MembershipSource.REGISTER,
            )
            .order_by(Membership.group_id, Membership.id)
        )
    )
    if not memberships:
        return result
    wanted = _wanted_roles(
        db, [p.id for p in person_of.values() if p is not None], list(groups), day
    )
    held = _held_roles(db, [membership.id for membership in memberships])
    roles = {
        role.id: role
        for role in db.scalars(select(GroupRole).where(GroupRole.group_id.in_(list(groups))))
    }
    names_by_role = _function_names(db, roles)
    for membership in memberships:
        group = groups[membership.group_id]
        person = person_of[membership.user_id]
        want = wanted.get((person.id, group.id), {}) if person is not None else {}
        have = held.get(membership.id, {})
        changed = False
        active = group.account.state == AccountState.ACTIVE
        missing = sorted(set(want) - set(have), key=lambda rid: roles[rid].name)
        if active and missing:
            # Like the removal below: the lock keeps a concurrent role change of the group out
            lock_group(db, group)
            for role_id in missing:
                db.execute(
                    insert(membership_roles).values(
                        membership_id=membership.id, role_id=role_id, source=RoleSource.REGISTER
                    )
                )
                have[role_id] = RoleSource.REGISTER
                _log_role(
                    db, group, actor, membership, "member.role_added", roles[role_id], want[role_id]
                )
                result.roles_added += 1
                changed = True
        unwanted = sorted(
            (
                rid
                for rid, source in have.items()
                if source == RoleSource.REGISTER and rid not in want
            ),
            key=lambda rid: roles[rid].name,
        )
        if unwanted:
            lock_group(db, group)
            db.expire(membership, ["roles"])
            removable, kept = _plan_removals(db, group, membership, have, unwanted)
            for role_id in removable:
                db.execute(
                    delete(membership_roles).where(
                        membership_roles.c.membership_id == membership.id,
                        membership_roles.c.role_id == role_id,
                        membership_roles.c.source == RoleSource.REGISTER,
                    )
                )
                del have[role_id]
                _log_role(
                    db,
                    group,
                    actor,
                    membership,
                    "member.role_removed",
                    roles[role_id],
                    names_by_role.get(role_id, []),
                )
                result.roles_removed += 1
                changed = True
            if kept:
                logger.warning(
                    "Register roles in group %s stay: their member is the last owner", group.slug
                )
                result.roles_kept += len(kept)
            # A read-only account never gets a new role, not even the standard one
            if not have and active:
                _restore_member_role(db, group, membership, actor)
        if changed:
            db.expire(membership, ["roles"])
    db.flush()
    return result


def _log_role(
    db: Session,
    group: Group,
    actor: Actor,
    membership: Membership,
    action: str,
    role: GroupRole,
    functions: Sequence[str],
) -> None:
    """Writes the audit log entry of a role the card index gave or took away.

    :param db: Database session.
    :param group: The group.
    :param actor: Who is named.
    :param membership: The member.
    :param action: ``member.role_added`` or ``member.role_removed``.
    :param role: The role.
    :param functions: Names of the functions that were the reason, stored as one text.
    """
    log_membership_event(
        db,
        group,
        actor,
        action,
        membership.user.display_name,
        {"role": role.name, "function": ", ".join(functions)},
    )


def _restore_member_role(db: Session, group: Group, membership: Membership, actor: Actor) -> None:
    """Gives a member who lost their last role the standard role "Mitglied", by hand (manual).

    A membership without a role would hold no right at all, and the role page refuses to leave one
    that way; this happens only when the board took the base role away and a function gave the
    only other one.

    :param db: Database session.
    :param group: The group.
    :param membership: The member without roles.
    :param actor: Who is named in the audit log.
    """
    role = standard_role(db, group.id, Role.MEMBER)
    db.execute(
        insert(membership_roles).values(
            membership_id=membership.id, role_id=role.id, source=RoleSource.MANUAL
        )
    )
    db.expire(membership, ["roles"])
    log_membership_event(
        db, group, actor, "member.roles", membership.user.display_name, {"roles": [role.name]}
    )


def kept_roles(db: Session, person: RegisterPerson, day: date | None = None) -> list[KeptRole]:
    """Lists the roles of a person that stay although their function ended (last-owner rule).

    For the person sheet: the keeper of the card index sees why a role does not go away. Reads
    only; the next sync keeps trying and removes the role as soon as another owner exists.

    :param db: Database session.
    :param person: The person.
    :param day: The day the functions are read on, today (``clock.today()``) when left out.
    :return: One entry per kept role, sorted by group and role name; empty without a login.
    """
    if person.user_id is None:
        return []
    day = day or today()
    groups = register_groups_by_id(db, person.account_id)
    memberships = list(
        db.scalars(
            select(Membership).where(
                Membership.user_id == person.user_id,
                Membership.group_id.in_(list(groups)),
                Membership.source == MembershipSource.REGISTER,
            )
        )
    )
    if not memberships:
        return []
    wanted = _wanted_roles(db, [person.id], list(groups), day)
    held = _held_roles(db, [membership.id for membership in memberships])
    roles = {
        role.id: role
        for role in db.scalars(select(GroupRole).where(GroupRole.group_id.in_(list(groups))))
    }
    names_by_role = _function_names(db, roles)
    found: list[KeptRole] = []
    for membership in memberships:
        group = groups[membership.group_id]
        have = held.get(membership.id, {})
        want = wanted.get((person.id, group.id), {})
        unwanted = [
            rid for rid, source in have.items() if source == RoleSource.REGISTER and rid not in want
        ]
        if not unwanted:
            continue
        _removable, kept = _plan_removals(db, group, membership, have, unwanted)
        found.extend(
            KeptRole(
                group.id,
                group.name,
                role_id,
                roles[role_id].name,
                tuple(names_by_role.get(role_id, [])),
            )
            for role_id in kept
        )
    return sorted(found, key=lambda entry: (entry.group_name, entry.role_name))


def _holders(value: RegisterValue) -> Select[tuple[uuid.UUID]]:
    """Finds who holds or held an area or a function.

    :param value: The area or function.
    :return: Query for the ids of the people.
    """
    model = RegisterAreaPeriod if value.kind == ValueKind.AREA else RegisterFunctionPeriod
    return select(model.person_id).where(model.value_id == value.id)


def sync_value_people(
    db: Session,
    value: RegisterValue,
    day: date | None = None,
    held: Collection[uuid.UUID] | None = None,
) -> SyncResult:
    """Brings everybody up to date who holds or held an area or a function.

    Called when the group an area stands for changes (#1071) or the role a function points at
    (#714): the old membership or role goes away and the new one is given in the same pass.

    :param db: Database session; flushed, not committed.
    :param value: The area or function that changed.
    :param day: The day the periods are read on, today (``clock.today()``) when left out.
    :param held: Groups locked before the change (``lock_groups_of_value``).
    :return: Counts of the changes.
    """
    # All holders in one pass; a value belongs to one account, so one set of groups is enough
    clubs = {value.account_id: lambda: _linked(db, RegisterPerson.id.in_(_holders(value)))}
    return _sync(db, clubs, day, held=held)


def _linked(db: Session, *where: ColumnElement[bool]) -> list[Pair]:
    """Reads people who are linked to a login, as they are by now.

    :param db: Database session; pending changes are flushed.
    :param where: Which people.
    :return: Their logins with them.
    """
    rows = db.execute(
        select(User, RegisterPerson)
        .join(RegisterPerson, RegisterPerson.user_id == User.id)
        .where(*where)
        .execution_options(populate_existing=True)
    )
    return [(user, person) for user, person in rows]


def _process_settings() -> Settings | None:
    """Reads the settings of the process for callers that carry none (login hook, period services).

    :return: The settings, ``None`` when the process has none (no member limit is checked then).
    """
    try:
        return get_settings()
    except ValidationError:
        return None


def _add_register_membership(
    db: Session,
    group: Group,
    user: User,
    person: RegisterPerson | None,
    day: date,
    actor: Actor,
    settings: Settings | None = None,
) -> bool | None:
    """Makes a membership with the default role and copies the instruments of the person.

    A read-only account or one being deleted takes nobody in. An account at its member limit
    (``ensure_member_room``) skips the membership and logs it, so the worker and the login never
    break. A membership another run made a moment ago (the unique key says so) counts as done.

    :param db: Database session.
    :param group: The group.
    :param user: The new member.
    :param person: Their record, the source of the instruments.
    :param day: The day the instruments are read on.
    :param actor: Who is named in the audit log.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: ``True`` when a membership was made, ``None`` when the member limit stopped it,
        ``False`` otherwise.
    """
    if group.account.state != AccountState.ACTIVE:
        return False
    try:
        ensure_member_room(db, settings or _process_settings(), group, user.id)
    except QuotaExceededError:
        logger.warning("Register membership in group %s skipped: member limit reached", group.slug)
        return None
    role = standard_role(db, group.id, Role.MEMBER)
    membership = Membership(
        user_id=user.id, group_id=group.id, roles=[role], source=MembershipSource.REGISTER
    )
    try:
        with db.begin_nested():
            db.add(membership)
            db.flush()
    except IntegrityError:
        return False
    log_membership_event(db, group, actor, "member.add", user.display_name, {"roles": [role.name]})
    if person is not None:
        _copy_instruments(db, membership, person, day)
    db.flush()
    return True


def _copy_instruments(
    db: Session, membership: Membership, person: RegisterPerson, day: date
) -> None:
    """Gives a new membership the instruments the person plays, main instrument first.

    :param db: Database session.
    :param membership: The new membership, flushed, without instruments.
    :param person: The record the instruments come from.
    :param day: The day "plays" is read on.
    """
    seen: set[uuid.UUID] = set()
    rows = db.scalars(
        select(RegisterInstrument)
        .where(RegisterInstrument.person_id == person.id, running_on(RegisterInstrument, day))
        .order_by(RegisterInstrument.rank, RegisterInstrument.id)
    )
    for row in rows:
        if row.instrument_id in seen:
            continue
        seen.add(row.instrument_id)
        db.add(MemberInstrument(membership_id=membership.id, instrument_id=row.instrument_id))


def _end_register_membership(
    db: Session, group: Group, membership: Membership, actor: Actor
) -> bool:
    """Deletes a register membership and writes the audit log entry of the removal.

    Open loans stay with the name of the member, as when the board removes someone.

    :param db: Database session.
    :param group: The group.
    :param membership: The membership with ``source = register``.
    :param actor: Who is named in the audit log.
    :return: ``True`` when it was deleted, ``False`` when the member is the last owner of the
        group and stays.
    """
    try:
        check_member_removal(db, group, membership)
    except RoleError:
        logger.warning(
            "Register membership in group %s stays: its member is the last owner", group.slug
        )
        return False
    log_member_removed(db, group, membership, actor)
    db.delete(membership)
    db.flush()
    return True


def sync_person(
    db: Session,
    person: RegisterPerson,
    day: date | None = None,
    actor: Actor | None = None,
    settings: Settings | None = None,
    held: Collection[uuid.UUID] | None = None,
) -> SyncResult:
    """Brings the register memberships of a linked person up to date.

    A person without a login changes nothing.

    :param db: Database session; flushed, not committed.
    :param person: The person.
    :param day: The day the areas are read on, today (``clock.today()``) when left out.
    :param actor: Who is named in the audit log, the system by default.
    :param settings: App settings for the member limit, the process settings when left out.
    :param held: Groups locked before the change (``lock_groups_of_people``).
    :return: Counts of the changes.
    """
    if person.user_id is None:
        return SyncResult()
    clubs = {person.account_id: lambda: _linked(db, RegisterPerson.id == person.id)}
    return _sync(db, clubs, day, actor, settings, held)


def _with_record(db: Session, account_id: uuid.UUID, user: User) -> list[Pair]:
    """Reads the record a user is linked to in a club.

    :param db: Database session; pending changes are flushed.
    :param account_id: The club.
    :param user: The user.
    :return: One pair, without a person when no record is linked.
    """
    pairs = _linked(db, RegisterPerson.account_id == account_id, RegisterPerson.user_id == user.id)
    return pairs or [(user, None)]


def sync_user(
    db: Session,
    account: Account,
    user: User,
    day: date | None = None,
    actor: Actor | None = None,
    settings: Settings | None = None,
    held: Collection[uuid.UUID] | None = None,
) -> SyncResult:
    """Brings the register memberships of a user in one club up to date.

    Looks up the record linked to the user; a user without one keeps no register membership in
    the groups of the club (a person who was deleted, or whose link was cut by another way).

    :param db: Database session; flushed, not committed.
    :param account: The club.
    :param user: The user, e.g. the one who just logged in.
    :param day: The day the areas are read on, today (``clock.today()``) when left out.
    :param actor: Who is named in the audit log, the system by default.
    :param settings: App settings for the member limit, the process settings when left out.
    :param held: Groups locked before the change (``lock_groups_of_people``).
    :return: Counts of the changes.
    """
    clubs = {account.id: lambda: _with_record(db, account.id, user)}
    return _sync(db, clubs, day, actor, settings, held)


def sync_login(
    db: Session, user: User, day: date | None = None, settings: Settings | None = None
) -> SyncResult:
    """Does what ``sync_user`` does for every club the user has a record or a membership in.

    Meant for the login (``ModuleSpec.on_login``): cheap and enough for instances without a
    worker. A user of no club costs two small queries. The groups of all clubs are locked in one
    go. Nearly always nothing is due, then nobody has to wait until a long import is through.

    :param db: Database session; flushed, not committed.
    :param user: The user who logged in.
    :param day: The day the areas are read on, today (``clock.today()``) when left out.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: Counts of the changes.
    """
    account_ids = set(
        db.scalars(select(RegisterPerson.account_id).where(RegisterPerson.user_id == user.id))
    )
    account_ids |= set(
        db.scalars(
            select(Group.account_id)
            .join(Membership, Membership.group_id == Group.id)
            .where(
                Membership.user_id == user.id,
                Membership.source == MembershipSource.REGISTER,
            )
        )
    )
    clubs = {
        account_id: partial(_with_record, db, account_id, user)
        for account_id in sorted(account_ids)
    }
    return _sync(db, clubs, day, settings=settings, look_first=True)


def sync_account(
    db: Session, account: Account, day: date | None = None, settings: Settings | None = None
) -> SyncResult:
    """Brings the register memberships of the whole club up to date.

    Looks at every linked person and at every register membership of the groups with the module.

    A club being deleted (``deletion``) is skipped. A read-only club still ends the memberships
    whose periods are over but never adds one (``_add_register_membership``), so the round can
    not change what a frozen account shows beyond removing what has expired.

    :param db: Database session; flushed, not committed.
    :param account: The club.
    :param day: The day the areas are read on, today (``clock.today()``) when left out.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: Counts of the changes.
    """
    if account.state == AccountState.DELETION:
        return SyncResult()
    return _sync(db, {account.id: partial(_everybody, db, account.id)}, day, settings=settings)


def _everybody(db: Session, account_id: uuid.UUID) -> list[Pair]:
    """Reads the linked people of a club and the logins with a register membership but no record.

    :param db: Database session; pending changes are flushed.
    :param account_id: The club.
    :return: The logins with their records; empty when the module is on nowhere in the club.
    """
    groups = register_groups_by_id(db, account_id)
    if not groups:
        return []
    pairs = _linked(db, RegisterPerson.account_id == account_id)
    # A register membership whose record is gone belongs to nobody any more and ends
    orphans = (
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(
            Membership.group_id.in_(list(groups)), Membership.source == MembershipSource.REGISTER
        )
    )
    if pairs:
        orphans = orphans.where(User.id.not_in([user.id for user, _ in pairs]))
    pairs.extend((user, None) for user in db.scalars(orphans.distinct()))
    return pairs


def sync_account_due(
    db: Session, day: date | None = None, settings: Settings | None = None
) -> SyncResult:
    """The daily round: every club with the module on, for periods that began or ended by date.

    Changes made by hand are synced at once; this catches what only the calendar changed (an area
    that started today, a last day that has passed).

    :param db: Database session; flushed, not committed (the worker commits per club with
        ``register_account_ids`` and ``sync_account``).
    :param day: The day, today (``clock.today()``) when left out.
    :param settings: App settings for the member limit, the process settings when left out.
    :return: Counts of the changes of all clubs.
    """
    result = SyncResult()
    for account_id in register_account_ids(db):
        account = db.get(Account, account_id)
        if account is not None:
            result += sync_account(db, account, day, settings)
    return result


def ensure_adoption_status(db: Session, account_id: uuid.UUID) -> RegisterValue | None:
    """Finds the status a taken-in person starts with.

    :param db: Database session.
    :param account_id: The club.
    :return: The first status that means an active member, else the first that is a membership,
        archived ones left out; ``None`` for a club without such a status.
    """
    values = list(
        db.scalars(
            select(RegisterValue)
            .where(
                RegisterValue.account_id == account_id,
                RegisterValue.kind == ValueKind.STATUS,
                RegisterValue.archived.is_(False),
            )
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    )
    active = next((v for v in values if v.meaning == StatusMeaning.ACTIVE), None)
    return active or next((v for v in values if v.meaning not in OUTSIDE), None)


def adopt_group_members(db: Session, group: Group, day: date | None = None) -> AdoptResult:
    """Takes the existing members of a group into the card index (module switched on, #713).

    So that nobody loses access when memberships start to follow the card index, every member
    gets what the sync wants: a record (the one already linked to the user in the club, else a new
    one named after the login, ``split_name``), the status "Aktiv" from today if no status runs,
    the area of the group from today if none runs, the link to the login, and the membership
    becomes a register membership. Service users are skipped. Safe to call again: it adds only
    what is missing. A club without an area value for the group keeps the memberships by hand.

    :param db: Database session; flushed, not committed.
    :param group: The group that switched the module on.
    :param day: The day the periods start on, today (``clock.today()``) when left out.
    :return: Counts of what was done.
    """
    ensure_default_values(db, group.account)
    day = day or today()
    area = db.scalar(
        select(RegisterValue)
        .where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == ValueKind.AREA,
            RegisterValue.group_id == group.id,
        )
        .order_by(RegisterValue.position, RegisterValue.name)
        .limit(1)
    )
    status = ensure_adoption_status(db, group.account_id)
    if area is None:
        return AdoptResult()
    members = db.scalars(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.group_id == group.id,
            User.oidc_subject.not_like(f"{SERVICE_SUBJECT_PREFIX}%"),
        )
        .order_by(User.display_name, User.id)
    ).all()
    # All records at once: the first new one holds the account, whoever has a later one waits for it
    records = select(RegisterPerson.id).where(
        RegisterPerson.account_id == group.account_id,
        RegisterPerson.user_id.in_([membership.user_id for membership in members]),
    )
    lock_people(db, db.scalars(records).all())
    counts = {"people": 0, "statuses": 0, "areas": 0, "taken": 0}
    number = int(next_member_number(db, group.account_id))
    for membership in members:
        user = membership.user
        person = db.scalar(
            select(RegisterPerson).where(
                RegisterPerson.account_id == group.account_id, RegisterPerson.user_id == user.id
            )
        )
        if person is None:
            first, last = split_name(user.display_name)
            person = add_numbered_person(
                db,
                group.account_id,
                str(number),
                first_name=first,
                last_name=last,
                user_id=user.id,
            )
            number = int(person.member_number) + 1
            record_event(
                db,
                group_id=group.id,
                kind=PERSON_KIND,
                object_id=person.id,
                event="created",
                data={"member_number": person.member_number},
            )
            counts["people"] += 1
        if status is not None and not current_statuses(db, person, day):
            db.add(RegisterStatusPeriod(person_id=person.id, value_id=status.id, valid_from=day))
            counts["statuses"] += 1
        runs = db.scalar(
            select(RegisterAreaPeriod.id)
            .where(
                RegisterAreaPeriod.person_id == person.id,
                RegisterAreaPeriod.value_id == area.id,
                running_on(RegisterAreaPeriod, day),
            )
            .limit(1)
        )
        if runs is None:
            db.add(RegisterAreaPeriod(person_id=person.id, value_id=area.id, valid_from=day))
            counts["areas"] += 1
        if membership.source != MembershipSource.REGISTER:
            membership.source = MembershipSource.REGISTER
            counts["taken"] += 1
    db.flush()
    return AdoptResult(
        people_created=counts["people"],
        statuses_added=counts["statuses"],
        areas_added=counts["areas"],
        taken_over=counts["taken"],
    )
