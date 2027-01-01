# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data of a person of the card index in other modules, when theirs are erased (#1152).

Deleting a person and erasing the data of one who is due go the same way: ``look`` tells what the
other modules hold, for the dialog, the API and the assistant, ``hold_references`` locks everything
and ``release_person`` refuses while something is open and clears the rest. The modules do the work
themselves (``tutti.erasure``); this file knows none of them.
"""

import uuid
from collections.abc import Callable, Collection

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.change_seq import lock_groups_needed
from tutti.db import lock_row
from tutti.disclosure import Subject
from tutti.erasure import Finding, clear_in_modules, counts_of, find_in_modules, removable_keys
from tutti.groups.account_lock import stay_in_account
from tutti.i18n import _
from tutti.models import Group, Loan, RegisterPerson, RegisterRelation
from tutti.modules.mitglieder.access import account_group_ids
from tutti.modules.mitglieder.membership_sync import loans_of_people
from tutti.modules.mitglieder.moving import lock_people_found


class ElsewhereError(Exception):
    """The data of a person cannot go yet; ``str()`` is the message for the user.

    :param status: ``409`` (something is still open) or ``422`` (an unknown choice).
    :param field: Parameter of the request the message belongs to, ``None`` for none.
    """

    def __init__(self, message: str, status: int, field: str | None = None) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: Translated text.
        :param status: The status.
        :param field: The refused parameter, in a list with its place.
        """
        super().__init__(message)
        self.status = status
        self.field = field


def subject_of(group: Group, person: RegisterPerson, can: Callable[[str], bool]) -> Subject:
    """Describes a person for the other modules.

    :param group: The group of the member who asks.
    :param person: The person.
    :param can: What that member may do in the group.
    :return: The person as the modules know them.
    """
    return Subject(
        group=group,
        person_id=person.id,
        user_id=person.user_id,
        name=f"{person.first_name} {person.last_name}".strip(),
        birth_date=person.birth_date,
        can=can,
    )


def look(db: Session, ctx: GroupContext, person: RegisterPerson) -> list[Finding]:
    """Tells what the other modules hold about a person and what would happen to it.

    :param db: Database session.
    :param ctx: Group context of the request; entries are only named for who may see them there.
    :param person: The person.
    :return: The findings.
    """
    return find_in_modules(db, subject_of(ctx.group, person, ctx.can))


def hold_references(db: Session, person: RegisterPerson) -> set[uuid.UUID]:
    """Locks a person and what points at the person, before the person or their data go (#1213).

    The order is the one of ``change_seq.py``: the account for a move, the loans, the groups, the
    person together with everybody they have a relation with: the relations go, and who loses a
    guardian gets a new change number (#1425). All loans of the person and of their memberships,
    their references go. All groups of the club, because whoever lends something, adds a helper or
    a birthday or changes a membership holds the group: nothing new can point at the person until
    the commit (#1152).

    :param db: Database session, the locks hold until the commit.
    :param person: The person, read again once locked.
    :return: The locked groups, for the sync of the memberships.
    :raises ObjectDeletedError: when somebody else deleted the person during the wait.
    """
    person_id, account_id = person.id, person.account_id
    stay_in_account(db, account_id)
    myself = select(RegisterPerson.id).where(RegisterPerson.id == person_id)
    loans = select(Loan.id).where(Loan.recipient_register_person_id == person_id)
    held = lock_groups_needed(
        db,
        lambda: set(account_group_ids(db, account_id)),
        lambda: loans_of_people(db, myself, all_of=account_id) | set(db.scalars(loans)),
    )

    def related() -> set[uuid.UUID]:
        """Finds the person and the people at the other end of the relations.

        :return: Their ids.
        """
        ends = select(RegisterRelation.person_a_id, RegisterRelation.person_b_id).where(
            or_(
                RegisterRelation.person_a_id == person_id, RegisterRelation.person_b_id == person_id
            )
        )
        return {person_id, *(end for row in db.execute(ends) for end in row)}

    db.flush()
    lock_people_found(db, related, deleting=True)
    lock_row(db, person)
    return held


def check_removal(remove: Collection[str]) -> None:
    """Refuses keys no module knows, before anything else about the person is said.

    :param remove: Keys of findings whose entries are to be deleted altogether.
    :raises ElsewhereError: 422 for an unknown key.
    """
    unknown = sorted(set(remove) - removable_keys())
    if unknown:
        raise ElsewhereError(
            _("„%(key)s“ lässt sich hier nicht löschen.") % {"key": unknown[0]},
            422,
            f"remove.{list(remove).index(unknown[0])}",
        )


def release_person(
    db: Session, ctx: GroupContext, person: RegisterPerson, remove: Collection[str]
) -> dict[str, int]:
    """Clears what other modules hold about a person whose data are about to go.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person, locked with ``hold_references`` and not changed yet.
    :param remove: Keys of findings whose entries are deleted altogether (``Found.removal``),
        checked with ``check_removal``.
    :return: How much was found by module and kind, for the history.
    :raises ElsewhereError: 409 as long as something is open.
    """
    # Taken now: the login, the name and the day of birth go with the person
    subject = subject_of(ctx.group, person, ctx.can)
    findings = find_in_modules(db, subject)
    open_ones = [each for each in findings if each.found.blocks]
    if open_ones:
        what = ", ".join(f"{each.label} ({each.module_name})" for each in open_ones)
        # Two modules that lend say the same
        todo = " ".join(dict.fromkeys(each.found.effect for each in open_ones))
        raise ElsewhereError(
            _("Die Person kann nicht gelöscht werden: %(what)s.") % {"what": what} + f" {todo}",
            409,
        )
    clear_in_modules(db, subject, remove)
    return counts_of(findings)
