# SPDX-License-Identifier: AGPL-3.0-or-later
"""What other modules hold about a person whose data the card index erases (Art. 17 GDPR, #1152).

The card index owns the person and decides when the data go. Other modules hold copies: the name on
a loan, the phone number on a helper card, a birthday the committee looks after. Each of them says
through ``ModuleSpec.erasure`` what it found, what happens to it and whether something has to be
settled first, and clears it on request, so the card index imports none of them. It is the
counterpart of ``tutti.disclosure`` and works with the same ``Subject``.

A module is asked whether or not a group has it switched on: switching off keeps the data. It looks
at every group of the club, other than for the disclosure: the data have to go wherever they are.
What the member who erases may not see in the app stays a bare number (``Found.details``).

Whoever clears has locked the loans of the person and all groups of the club before
(``mitglieder/people.py``), so nothing can be added between looking and clearing.

What a member has or is in a group hangs on the membership, and the card index only knows the
login. The membership usually ends long before the data are erased, and the login may be cut from
the person. ``on_lost_tie`` tells a module at that moment whose the things are, so that it can note
the person.
"""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, event, inspect, select
from sqlalchemy.orm import Session

from tutti.disclosure import Subject
from tutti.i18n import _
from tutti.models import Group, Membership, RegisterPerson

# Most entries a finding names, the rest is only counted
MAX_DETAILS = 10


@dataclass(frozen=True)
class Found:
    """One kind of data a module holds about the person.

    :param key: Stable key within the module, e.g. ``loans_open``.
    :param count: How many there are in all groups of the club.
    :param effect: What happens to them, or what has to be done first, translated.
    :param blocks: Whether the person cannot be erased as long as they are there.
    :param stays: A mere hint: nobody can tell for sure that they belong to the person, nothing
        is changed.
    :param removal: Label of the choice to delete the entries instead of clearing them, translated;
        empty when there is no choice.
    :param details: The entries themselves (``shown_details``), empty for a member who may not see
        them in the app.
    """

    key: str
    count: int
    effect: str
    blocks: bool = False
    stays: bool = False
    removal: str = ""
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class ErasureSource:
    """The hook of a module, see ``ModuleSpec.erasure``.

    :param find: Looks for data about the person; changes nothing.
    :param clear: Clears them. The third argument names the keys whose entries are to be deleted
        altogether. Never called while something blocks. Rows are changed through the session, so
        the offline sync numbers them; nothing commits.
    :param counted: Names a number of entries (``2 offene Ausleihen``) by key, for the pages and for
        the history, which only keeps the numbers.
    :param removable: The keys ``clear`` can delete altogether.
    """

    find: Callable[[Session, Subject], Sequence[Found]]
    clear: Callable[[Session, Subject, Collection[str]], None]
    counted: Callable[[str, int], str]
    removable: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Finding:
    """What a module found, with the module.

    :param module: Key of the module.
    :param module_name: Its name, translated.
    :param label: Number and kind of the entries, translated.
    :param found: What it found.
    """

    module: str
    module_name: str
    label: str
    found: Found


def shown_details(shown: Sequence[str], count: int) -> tuple[str, ...]:
    """Cuts a long list and says how many entries it does not name.

    :param shown: The entries the member may see.
    :param count: All entries, those of other groups included.
    :return: The texts for ``Found.details``, empty when the member may see none.
    """
    if not shown:
        return ()
    names = tuple(shown[:MAX_DETAILS])
    rest = count - len(names)
    return (*names, _("und %(count)s weitere") % {"count": rest}) if rest else names


def _sources() -> dict[str, tuple[str, ErasureSource]]:
    """Reads the hooks of the modules.

    :return: Name of the module and its hook by module key, in registry order.
    """
    # Imported here: the registry imports this file
    from tutti.modules import MODULES

    return {
        module.key: (str(module.label), module.erasure)
        for module in MODULES
        if module.erasure is not None
    }


def find_in_modules(db: Session, subject: Subject) -> list[Finding]:
    """Asks all modules what they hold about a person.

    :param db: Database session.
    :param subject: The person.
    :return: What there is, in registry order; nothing with a count of 0.
    """
    return [
        Finding(key, name, source.counted(found.key, found.count), found)
        for key, (name, source) in _sources().items()
        for found in source.find(db, subject)
        if found.count
    ]


def clear_in_modules(db: Session, subject: Subject, remove: Collection[str]) -> None:
    """Has all modules clear what they hold about a person.

    :param db: Database session; flushed, not committed.
    :param subject: The person as they were before their data go.
    :param remove: Keys whose entries are deleted altogether.
    """
    for _name, source in _sources().values():
        source.clear(db, subject, remove)
    db.flush()


def removable_keys() -> frozenset[str]:
    """Lists what can be deleted instead of being cleared.

    :return: The keys of all modules.
    """
    return frozenset().union(*(source.removable for _name, source in _sources().values()))


def counts_of(findings: Sequence[Finding]) -> dict[str, int]:
    """Reduces findings to what the history of the person may keep.

    :param findings: What was found.
    :return: The number by ``<module>.<key>``, no names; without what stays as it is.
    """
    return {
        f"{each.module}.{each.found.key}": each.found.count
        for each in findings
        if not each.found.stays
    }


def counts_text(counts: Mapping[str, int]) -> str:
    """Names the numbers the history kept.

    :param counts: From ``counts_of``.
    :return: ``Inventar: 2 zurückgegebene Ausleihen, …``; a module that is gone is left out.
    """
    sources = _sources()
    parts = []
    for full, count in counts.items():
        module, _dot, key = full.partition(".")
        if module in sources:
            name, source = sources[module]
            parts.append(f"{name}: {source.counted(key, count)}")
    return ", ".join(parts)


# Gets the connection of the flush, the person and memberships of their login, see ``on_lost_tie``
TieKeeper = Callable[[Connection, uuid.UUID | None, Collection[uuid.UUID]], None]

_KEEPERS: list[TieKeeper] = []


def on_lost_tie(note: TieKeeper) -> None:
    """Has a module told when nothing but itself will know any more whose a membership was.

    Called with the person when a membership of theirs is about to go or their login is cut from
    the card index, and with ``None`` when a login gets a person, new or old: from then on its
    memberships tell whose they are, whatever was noted for somebody it was linked to before.
    Listening to the models covers every way that leads there. Nobody deletes a login; if that ever
    comes, it has to cut it from the person first.

    :param note: Writes or empties the note on the rows of the memberships; only the connection is
        there. The loans are locked already, before the groups (``user_link.hold_link`` and
        ``loans.erasure.lock_noted_loans``).
    """
    _KEEPERS.append(note)


def _tell(
    connection: Connection,
    person_id: uuid.UUID | None,
    account_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> None:
    """Tells the modules whose the memberships of a login in the groups of a club are.

    :param connection: Connection of the transaction.
    :param person_id: The person to note, ``None`` empties the notes.
    :param account_id: The club.
    :param user_id: The login, ``None`` does nothing.
    """
    if user_id is None:
        return
    ids = (
        connection.execute(
            select(Membership.id)
            .join(Group, Group.id == Membership.group_id)
            .where(Membership.user_id == user_id, Group.account_id == account_id)
        )
        .scalars()
        .all()
    )
    if ids:
        for note in _KEEPERS:
            note(connection, person_id, ids)


def forget_tie(db: Session, account_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Empties the notes on the things of a login that was linked to the wrong person.

    :param db: Database session, the cut of the login is flushed.
    :param account_id: The club.
    :param user_id: The login.
    """
    _tell(db.connection(), None, account_id, user_id)


@event.listens_for(Membership, "before_delete")
def _membership_goes(mapper, connection: Connection, target: Membership) -> None:  # noqa: ANN001
    """Names the person of a membership that is about to go.

    :param mapper: Mapper of ``Membership``.
    :param connection: Connection of the flush.
    :param target: The membership.
    """
    person_id = connection.execute(
        select(RegisterPerson.id)
        .join(Group, Group.account_id == RegisterPerson.account_id)
        .where(Group.id == target.group_id, RegisterPerson.user_id == target.user_id)
    ).scalar()
    if person_id is not None:
        for note in _KEEPERS:
            note(connection, person_id, [target.id])


@event.listens_for(RegisterPerson, "before_insert")
def _person_comes(mapper, connection: Connection, target: RegisterPerson) -> None:  # noqa: ANN001
    """Forgets for whom the things of a login were noted when it gets a new person.

    :param mapper: Mapper of ``RegisterPerson``.
    :param connection: Connection of the flush.
    :param target: The person.
    """
    _tell(connection, None, target.account_id, target.user_id)


@event.listens_for(RegisterPerson, "before_update")
def _login_changes(mapper, connection: Connection, target: RegisterPerson) -> None:  # noqa: ANN001
    """Names the person of all memberships of a login that is cut, or forgets it for a new one.

    :param mapper: Mapper of ``RegisterPerson``.
    :param connection: Connection of the flush.
    :param target: The person.
    """
    if not inspect(target).attrs.user_id.history.has_changes():
        return
    # Read from the database: the object need not know the login it had
    before = connection.execute(
        select(RegisterPerson.user_id).where(RegisterPerson.id == target.id)
    ).scalar()
    _tell(connection, target.id, target.account_id, before)
    _tell(connection, None, target.account_id, target.user_id)
