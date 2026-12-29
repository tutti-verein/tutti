# SPDX-License-Identifier: AGPL-3.0-or-later
"""The leading group of a module whose data belongs to a whole club (#691).

A club keeps one set of books, whichever of its groups looks after them. A module with
``ModuleSpec.single_group`` therefore runs in exactly one of the groups that share their books
(``Group.books_id``), the leading one, and the roles of that group decide who may work in it. Most
accounts have one set of books, then it is one group of the account; a friends' association with
books of its own has a leading group of its own (#1389). The first group that switches the module
on becomes the leading one (``claim``, called by ``switch_modules``) and stays it, also while the
module is off, so no other group gets at the data by being quicker. Moving the module to another
group (``set_leading_group``) is up to an owner of the account or the app admin (decision of
22.12.2026); the data stays where it is.

The core only knows the flag, not which module uses it. The functions flush but never commit.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.config import Settings
from tutti.display_text import shown
from tutti.error_codes import coded
from tutti.groups.account_lock import has_moved, stay_in_account
from tutti.i18n import N_, _
from tutti.models import Account, AccountModuleGroup, AccountState, Group
from tutti.modules import MODULES, ModuleSpec, module_of, switch_modules
from tutti.quotas.entitlements import entitlements_for

ACCOUNT_LOCKED = N_("Das Konto ist nur lesbar oder zur Löschung vorgemerkt.")
NOT_INCLUDED = N_("Das Konto enthält dieses Modul nicht.")
NOT_IN_ACCOUNT = N_("Diese Gruppe gehört nicht zum Konto.")


class ModuleTakenError(Exception):
    """Another group of the account leads the module; ``str()`` is the message for the user."""

    api_code = "in_use"
    field = "modules"

    def __init__(self, module: ModuleSpec, group: Group) -> None:
        """Builds the message that names the leading group.

        :param module: Module that was to be switched on.
        :param group: Group that leads it.
        """
        super().__init__(
            _(
                "„%(module)s“ führt im Verein die Gruppe „%(group)s“. Ein Besitzer des Kontos kann "
                "das Modul in eine andere Gruppe verlegen."
            )
            % {"module": shown(module.label), "group": group.name}
        )
        self.module = module
        self.group = group


class LeadingGroupError(ValueError):
    """A change of the leading group was refused; ``str()`` is the message for the user."""

    def __init__(self, message: str, field: str | None = None) -> None:
        """Stores the message and the field.

        :param message: Text for the user, translated.
        :param field: Field of the request it is about, ``None`` for the account or module.
        """
        super().__init__(message)
        self.field = field


def single_group_modules() -> tuple[ModuleSpec, ...]:
    """Lists the modules that run in one group per set of books only.

    :return: Specs in registry order.
    """
    return tuple(module for module in MODULES if module.single_group)


def leading_groups(db: Session, account: Account) -> list[tuple[ModuleSpec, Group | None]]:
    """Lists the leading groups of the main books of an account, for its page.

    :param db: Database session.
    :param account: The account.
    :return: Module and its leading group, ``None`` while no group has switched it on yet.
    """
    rows = db.execute(
        select(AccountModuleGroup.module_key, Group)
        .join(Group, Group.id == AccountModuleGroup.group_id)
        .where(AccountModuleGroup.books_id == account.id)
    )
    found = {key: group for key, group in rows}
    return [(module, found.get(module.key)) for module in single_group_modules()]


def leading_group(db: Session, group: Group, key: str) -> Group | None:
    """Finds the group that leads a module for a group.

    :param db: Database session.
    :param group: Any group that shares its books.
    :param key: Key of the module.
    :return: The leading group, ``None`` while there is none.
    """
    return leader_of_books(db, group.books_id, key)


def leader_of_books(db: Session, books_id: uuid.UUID, key: str) -> Group | None:
    """Finds the group that leads a module for a set of books.

    :param db: Database session.
    :param books_id: The books.
    :param key: Key of the module.
    :return: The leading group, ``None`` while there is none.
    """
    return db.scalar(
        select(Group)
        .join(AccountModuleGroup, AccountModuleGroup.group_id == Group.id)
        .where(AccountModuleGroup.books_id == books_id, AccountModuleGroup.module_key == key)
    )


def any_unled(db: Session, group: Group, keys: Collection[str]) -> bool:
    """Tells whether switching modules on would decide which group leads one of them.

    The first group that switches such a module on keeps it, so an assistant does not take that
    step (#1078).

    :param db: Database session.
    :param group: Group that is to have the modules.
    :param keys: Keys of the modules asked for.
    :return: True when a module with ``single_group`` among them has no leading group yet.
    """
    return any(
        module.key in keys and leading_group(db, group, module.key) is None
        for module in single_group_modules()
    )


def led_elsewhere(db: Session, group: Group) -> dict[str, Group]:
    """Names the modules a group cannot switch on because another group leads them.

    :param db: Database session.
    :param group: Group whose settings are shown.
    :return: Leading group by module key, without the modules the group itself leads.
    """
    rows = db.execute(
        select(AccountModuleGroup.module_key, Group)
        .join(Group, Group.id == AccountModuleGroup.group_id)
        .where(
            AccountModuleGroup.books_id == group.books_id,
            AccountModuleGroup.group_id != group.id,
        )
    )
    return {key: leader for key, leader in rows}


def _locked_entry(db: Session, group: Group, key: str) -> AccountModuleGroup:
    """Reads who leads a module and locks that row until the end of the transaction.

    While no group leads the module, the given one does from now on; the primary key decides
    between two groups that try at the same moment. The row is locked on its own, not in a join
    with the groups: after waiting for a change, Postgres would check the join against the old
    group and find nothing.

    :param db: Database session.
    :param group: Group that gets the module when it is free, flushed.
    :param key: Key of a module with ``single_group``.
    :return: The entry as it is in the database now.
    :raises RuntimeError: when the entry disappears again and again, i.e. never in practice.
    """
    # The entry may be released between the two statements, then the module is free again
    for _attempt in range(3):
        db.execute(
            insert(AccountModuleGroup)
            .values(books_id=group.books_id, module_key=key, group_id=group.id)
            .on_conflict_do_nothing()
        )
        entry = db.scalar(
            select(AccountModuleGroup)
            .where(
                AccountModuleGroup.books_id == group.books_id,
                AccountModuleGroup.module_key == key,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if entry is not None:
            return entry
    raise RuntimeError(f"No leading group for module {key}")


def claim(db: Session, group: Group, module: ModuleSpec) -> None:
    """Makes a group the leading one of a module, or confirms that it is.

    The entry stays locked until the transaction ends, so the module cannot move to another group
    while this one saves its modules.

    :param db: Database session.
    :param group: Group that switches the module on, flushed.
    :param module: A module with ``single_group``.
    :raises ModuleTakenError: when another group with the same books leads the module.
    """
    entry = _locked_entry(db, group, module.key)
    if entry.group_id != group.id:
        raise ModuleTakenError(module, db.get_one(Group, entry.group_id))


def claim_free(db: Session, group: Group, keys: Collection[str]) -> list[str]:
    """Claims the single-group modules among some keys and drops those led elsewhere.

    For code that sets the modules of a new group itself (import of an account, seeds) and
    wants no error.

    :param db: Database session.
    :param group: The new group, flushed.
    :param keys: Keys of the modules the group is to have.
    :return: The keys the group may switch on, in the given order.
    """
    dropped = set()
    for module in single_group_modules():
        if module.key in keys:
            try:
                claim(db, group, module)
            except ModuleTakenError:
                dropped.add(module.key)
    return [key for key in keys if key not in dropped]


def set_leading_group(
    db: Session, settings: Settings, account: Account, key: str, group: Group
) -> None:
    """Moves a module to another group: off in the one that led its books, on in the new one.

    :param db: Database session, the caller commits.
    :param settings: Settings of the app, they decide which modules the account includes.
    :param account: Account the caller may manage; the route checks that.
    :param key: Key of a module with ``single_group``.
    :param group: Group that leads the module from now on.
    :raises LookupError: when no such module exists.
    :raises LeadingGroupError: for a group of another account, an account that is not active, or a
        module its quota profile does not include.
    """
    module = module_of(key)
    if module is None or not module.single_group:
        raise LookupError(key)
    if group.account_id != account.id:
        raise LeadingGroupError(_(NOT_IN_ACCOUNT), "group")
    if account.state != AccountState.ACTIVE:
        raise coded(LeadingGroupError(_(ACCOUNT_LOCKED)), "closed")
    included = entitlements_for(settings).limits_for(db, account.id).modules
    if included is not None and key not in included:
        raise coded(LeadingGroupError(_(NOT_INCLUDED)), "conflict")
    # Before the entry, which a move gives free (#1100)
    stay_in_account(db, account.id)
    if has_moved(db, group, account.id):
        raise coded(LeadingGroupError(_(NOT_IN_ACCOUNT), "group"), "conflict")
    # Somebody may just have assigned the group to other books, whose entry counts then
    db.refresh(group, ["accounting_books_id"])
    entry = _locked_entry(db, group, key)
    if entry.group_id != group.id:
        # Both in one go and in the order of their ids, like whoever changes several groups
        lock_groups(db, [entry.group_id, group.id])
        # Read again under the lock: a save of the settings may have finished just before
        former = db.get_one(Group, entry.group_id, populate_existing=True)
        switch_modules(db, former, [each for each in former.enabled_modules if each != key])
        entry.group_id = group.id
        db.flush()
    db.refresh(group)
    switch_modules(db, group, [*group.enabled_modules, key])


def account_history_kinds() -> dict[str, list[str]]:
    """Names the kinds of objects whose history belongs to the account, not to a group (#1041).

    :return: Keys of the kinds by module key, only modules with such a kind.
    """
    found = {
        module.key: [kind.key for kind in module.history_kinds if kind.of_account]
        for module in MODULES
    }
    return {key: kinds for key, kinds in found.items() if kinds}


def check_leaving(db: Session, group: Group) -> None:
    """Asks the modules whether the group may move to another account now (#1189).

    :param db: Database session, the group is locked.
    :param group: Group that is about to move to another account.
    :raises ModuleNeededError: when one of them holds it back.
    """
    for module in MODULES:
        if module.check_leave_account is not None:
            module.check_leave_account(db, group)


def leave_account(db: Session, group: Group) -> None:
    """Switches off the modules whose data stays with the account and cuts their links (#1041).

    Without it the card index of the old account would lose sight of the members it had brought
    into the group, and the next sync would throw them out.

    :param db: Database session.
    :param group: Group that is about to move to another account.
    """
    staying = [module for module in MODULES if module.on_leave_account is not None]
    keys = {module.key for module in staying}
    switch_modules(db, group, [key for key in group.enabled_modules if key not in keys])
    for module in staying:
        module.on_leave_account(db, group)


def release(db: Session, group: Group) -> None:
    """Switches the modules a group leads off and gives them free, before it leaves its account.

    The data belongs to the account and stays there; another group can take the module on.

    :param db: Database session.
    :param group: Group that is about to move to another account.
    """
    led = {module.key for module in single_group_modules()}
    switch_modules(db, group, [key for key in group.enabled_modules if key not in led])
    db.execute(delete(AccountModuleGroup).where(AccountModuleGroup.group_id == group.id))
