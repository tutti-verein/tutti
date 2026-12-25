# SPDX-License-Identifier: AGPL-3.0-or-later
"""Link between the helper card index and the member register (#721).

A helper of the card index (``PlanningPerson``) can point to a person of the register of the
club (``register_people``, module "Mitgliederverwaltung"). The link is only active while the
group has that module switched on. Then the name, phone number and email address of the helper
come from the register, never from the copy stored with the helper:

- Phone and email only appear when the register entry allows passing them on to the club
  (``Sharing.CLUB`` or ``Sharing.ASSOCIATION``); contacts that are for the board only stay out.
- With the module off the helper shows the values stored with it, the link stays in the data.

Seeing who is in the register and choosing somebody from it needs ``mitglieder.lesen`` besides
``organisation.helfer`` (#1113), the callers ask ``may_choose``; removing a link and reading a
linked helper does not. People who left, died or whose data was erased are never offered.

The module reads the register through its models only, it does not call the logic of the
module. Register people are scoped by the account of the group, so a person of another club is
never found: such an id raises ``PlanningError`` like any unknown value.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.error_codes import coded
from tutti.i18n import N_, _
from tutti.models import (
    ContactKind,
    Group,
    PlanningPerson,
    RegisterContact,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Sharing,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.organisation.duplicates import refuse_duplicate
from tutti.modules.organisation.service import PlanningError

# Key of the register module in ``Group.enabled_modules``
REGISTER_MODULE = "mitglieder"
# Right to read the register, needed besides ``organisation.helfer`` to choose somebody from it
REGISTER_READ = "mitglieder.lesen"
# Meaning of the running statuses after which nobody is offered as a helper, whatever else runs
LEFT = (StatusMeaning.LEFT, StatusMeaning.DECEASED)
# Contacts a helper may show: the club may see them
SHAREABLE = (Sharing.CLUB, Sharing.ASSOCIATION)
PHONE_KINDS = (ContactKind.MOBILE, ContactKind.PHONE)
MAX_PERSON_NAME = 100
UNKNOWN_PERSON = N_("Diese Person steht nicht in der Mitgliederkartei oder ist ausgetreten.")


@dataclass(frozen=True)
class RegisterData:
    """What the register says about a linked helper.

    :param first_name: First name, ``None`` when empty.
    :param last_name: Last name.
    :param phone: Phone number the club may see, ``None`` when none is shared.
    :param email: Email address the club may see, ``None`` when none is shared.
    """

    first_name: str | None
    last_name: str
    phone: str | None
    email: str | None

    @property
    def name(self) -> str:
        """Gives the name as the card index shows it.

        :return: First and last name.
        """
        return " ".join(part for part in (self.first_name, self.last_name) if part)


def active(group: Group) -> bool:
    """Tells whether the link works for a group.

    :param group: The group.
    :return: ``True`` when the module "Mitgliederverwaltung" is on.
    """
    return REGISTER_MODULE in (group.enabled_modules or [])


def may_choose(ctx: GroupContext) -> bool:
    """Tells whether somebody may see the names of the register and choose from them (#1113).

    :param ctx: Group context with ``organisation.helfer``.
    :return: ``True`` with ``mitglieder.lesen``.
    """
    return ctx.can(REGISTER_READ)


def _present(group: Group) -> Select[tuple[RegisterPerson]]:
    """Selects the people of the register who can become a helper.

    :param group: The group, its account is the club.
    :return: Statement without those who left, died or whose data was erased.
    """
    day = today()
    gone = (
        select(RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.meaning.in_(LEFT),
            or_(RegisterStatusPeriod.valid_from.is_(None), RegisterStatusPeriod.valid_from <= day),
            or_(RegisterStatusPeriod.valid_to.is_(None), RegisterStatusPeriod.valid_to >= day),
        )
    )
    return select(RegisterPerson).where(
        RegisterPerson.account_id == group.account_id,
        RegisterPerson.erased_on.is_(None),
        RegisterPerson.id.not_in(gone),
    )


def _contacts(db: Session, register_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, str]]:
    """Reads the contacts the club may see, one phone and one email per person.

    :param db: Database session.
    :param register_ids: Register people.
    :return: ``{"phone": …, "email": …}`` by person; missing keys when nothing is shared.
    """
    rows = db.scalars(
        select(RegisterContact)
        .where(RegisterContact.person_id.in_(register_ids), RegisterContact.sharing.in_(SHAREABLE))
        .order_by(RegisterContact.position, RegisterContact.id)
    )
    found: dict[uuid.UUID, dict[str, str]] = {}
    for contact in rows:
        slot = found.setdefault(contact.person_id, {})
        if contact.kind == ContactKind.EMAIL:
            slot.setdefault("email", contact.value)
        elif contact.kind in PHONE_KINDS and (
            # A mobile number beats a landline, whatever their order
            "phone" not in slot
            or (contact.kind == ContactKind.MOBILE and slot.get("kind") != ContactKind.MOBILE)
        ):
            slot["phone"] = contact.value
            slot["kind"] = contact.kind
    return found


def register_data(
    db: Session, group: Group, register_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, RegisterData]:
    """Reads the register data of linked helpers.

    :param db: Database session.
    :param group: The group; people of other accounts are never returned.
    :param register_ids: Ids of register people.
    :return: Data by register person; empty while the module is off.
    """
    wanted = list(dict.fromkeys(register_ids))
    if not wanted or not active(group):
        return {}
    contacts = _contacts(db, wanted)
    people = db.scalars(
        select(RegisterPerson).where(
            RegisterPerson.id.in_(wanted), RegisterPerson.account_id == group.account_id
        )
    )
    return {
        person.id: RegisterData(
            first_name=person.first_name or None,
            last_name=person.last_name,
            phone=contacts.get(person.id, {}).get("phone"),
            email=contacts.get(person.id, {}).get("email"),
        )
        for person in people
    }


def _linked(db: Session, group: Group) -> set[uuid.UUID]:
    """Lists the register people already in the card index of the group.

    :param db: Database session.
    :param group: The group.
    :return: Their register ids.
    """
    return set(
        db.scalars(
            select(PlanningPerson.register_person_id).where(
                PlanningPerson.group_id == group.id,
                PlanningPerson.register_person_id.is_not(None),
            )
        )
    )


def candidates(db: Session, group: Group) -> list[tuple[uuid.UUID, str]]:
    """Lists the register people not yet in the card index of the group.

    :param db: Database session.
    :param group: The group.
    :return: Register id and name by last name; empty while the module is off.
    """
    if not active(group):
        return []
    linked = _linked(db, group)
    people = db.scalars(
        _present(group).order_by(RegisterPerson.last_name, RegisterPerson.first_name)
    )
    return [(person.id, _name(person)) for person in people if person.id not in linked]


def _name(person: RegisterPerson) -> str:
    """Gives the name of a register person.

    :param person: The person.
    :return: First and last name.
    """
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def _key(first: str | None, last: str | None) -> str:
    """Normalises a name to compare helpers and register people.

    :param first: First name.
    :param last: Last name.
    :return: Lower-case ``first last`` without extra spaces.
    """
    return " ".join(f"{first or ''} {last or ''}".casefold().split())


def suggestions(db: Session, group: Group) -> list[tuple[PlanningPerson, uuid.UUID, str]]:
    """Finds helpers without a link whose name matches a register person.

    :param db: Database session.
    :param group: The group.
    :return: Helper, register id and register name; empty while the module is off. A name that
        matches several register people is not suggested, the choice is not clear.
    """
    if not active(group):
        return []
    taken = _linked(db, group)
    by_name: dict[str, list[RegisterPerson]] = {}
    for person in db.scalars(_present(group)):
        if person.id not in taken:
            by_name.setdefault(_key(person.first_name, person.last_name), []).append(person)
    helpers = db.scalars(
        select(PlanningPerson)
        .where(
            PlanningPerson.group_id == group.id,
            PlanningPerson.membership_id.is_(None),
            PlanningPerson.register_person_id.is_(None),
        )
        .order_by(PlanningPerson.last_name, PlanningPerson.first_name)
    )
    found = []
    for helper in helpers:
        matches = by_name.get(_key(helper.first_name, helper.last_name), [])
        if len(matches) == 1:
            found.append((helper, matches[0].id, _name(matches[0])))
    return found


def _register_person(db: Session, group: Group, register_id: uuid.UUID) -> RegisterPerson:
    """Loads a register person of the account of the group.

    :param db: Database session.
    :param group: The group.
    :param register_id: Id of the register person.
    :return: The person.
    :raises PlanningError: when the module is off, the person is not of this club or has left.
    """
    person = (
        db.scalar(_present(group).where(RegisterPerson.id == register_id))
        if active(group)
        else None
    )
    if person is None:
        raise PlanningError(_(UNKNOWN_PERSON), "register_person_id")
    return person


def link(db: Session, group: Group, helper: PlanningPerson, register_id: uuid.UUID | None) -> None:
    """Links a helper to a register person, or removes the link.

    :param db: Database session, the caller commits.
    :param group: The group of the helper.
    :param helper: The helper.
    :param register_id: Register person, ``None`` removes the link.
    :raises PlanningError: for an unknown person, one already linked to another helper of the
        group, or a helper that is linked to a member already.
    """
    # Before the helper is written, as ``add_people`` does: the other way round both would wait
    lock_groups(db, [group.id])
    if register_id is None:
        helper.register_person_id = None
        return
    if helper.register_person_id == register_id:
        return
    if helper.membership_id is not None:
        raise coded(
            PlanningError(_("Mitglieder der Gruppe sind schon verknüpft."), "register_person_id"),
            "already_exists",
        )
    _register_person(db, group, register_id)
    taken = coded(
        PlanningError(_("Diese Person ist schon als Helfer eingetragen."), "register_person_id"),
        "already_exists",
    )
    if register_id in _linked(db, group):
        raise taken
    with refuse_duplicate(db, taken):
        helper.register_person_id = register_id
        # Whoever links the card decides whose it is, not the membership it had before (#1152)
        helper.former_register_person_id = None


def add_people(
    db: Session,
    group: Group,
    register_ids: Iterable[uuid.UUID],
    circle: str | None,
) -> list[PlanningPerson]:
    """Takes register people into the card index, linked to their record.

    People already in the card index are skipped. Phone and email stay empty, they come from the
    register as long as the module is on.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param register_ids: Register people.
    :param circle: Circle of all of them, already checked by the caller.
    :return: The new helpers, flushed.
    :raises PlanningError: for a person of another club or while the module is off.
    """
    # People added by somebody else at the same moment have to be seen, they are skipped
    lock_groups(db, [group.id])
    taken = _linked(db, group)
    created = []
    for register_id in dict.fromkeys(register_ids):
        person = _register_person(db, group, register_id)
        if register_id in taken:
            continue
        helper = PlanningPerson(
            id=uuid.uuid4(),
            group_id=group.id,
            first_name=(person.first_name or "")[:MAX_PERSON_NAME] or None,
            last_name=(person.last_name or person.first_name or "?")[:MAX_PERSON_NAME],
            circle=circle,
            register_person_id=person.id,
        )
        db.add(helper)
        created.append(helper)
    db.flush()
    return created
