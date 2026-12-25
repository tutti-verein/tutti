# SPDX-License-Identifier: AGPL-3.0-or-later
"""Accounts: the customer above the groups.

An account (usually a club) owns one or more groups. The app admin creates accounts, hangs groups
on them, names their owners and sets their state; owners see and export their own account. An
installation with a single account behaves as before, the interface hides accounts then
(``accounts_visible``). The functions flush but never commit, the caller does.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from tutti.db import read_again
from tutti.error_codes import coded
from tutti.groups.account_lock import GROUP_MOVED, has_moved, lock_for_move
from tutti.i18n import _
from tutti.models import (
    Account,
    AccountModuleGroup,
    AccountState,
    Group,
    GroupRole,
    ImportJob,
    Loan,
    ObjectEvent,
    Piece,
    PlanningCashRegister,
    PlanningPerson,
    RegisterFeeRun,
    RegisterPerson,
    RegisterValue,
    ScoreSet,
    User,
    account_owners,
)
from tutti.pieces import copy_piece

MAX_NAME_LENGTH = 80


class AccountError(Exception):
    """A change to an account that the rules forbid; the message is German and for people."""

    def __init__(self, message: str, field: str | None = None) -> None:
        """Stores the message and the field.

        :param message: Text for the user, translated.
        :param field: Field of the request it is about, ``None`` for the account of the path.
        """
        super().__init__(message)
        self.field = field


def default_account(db: Session) -> Account:
    """Returns the account new groups join when nothing else is chosen: the oldest one.

    :param db: Database session.
    :return: The oldest account.
    :raises LookupError: when the installation has no account (the migration creates "Standard").
    """
    account = db.scalar(select(Account).order_by(Account.created_at, Account.id).limit(1))
    if account is None:
        raise LookupError("no account exists")
    return account


def list_accounts(db: Session) -> Sequence[Account]:
    """Lists all accounts by name.

    :param db: Database session.
    :return: Accounts in German sort order.
    """
    return db.scalars(select(Account).order_by(Account.name.collate("german"))).all()


def accounts_visible(db: Session) -> bool:
    """Tells whether the interface shows accounts at all: only with more than one.

    :param db: Database session.
    :return: ``True`` when the installation has two or more accounts.
    """
    return (db.scalar(select(func.count()).select_from(Account)) or 0) > 1


def clean_name(name: str) -> str:
    """Trims an account name and checks its length.

    :param name: Name as entered.
    :return: The trimmed name.
    :raises AccountError: when empty or too long.
    """
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME_LENGTH:
        raise AccountError(_("Der Name des Kontos fehlt oder ist zu lang."), "name")
    return name


def create_account(db: Session, name: str, owners: Sequence[User]) -> Account:
    """Creates an account with at least one owner.

    :param db: Database session, the caller commits.
    :param name: Name of the account.
    :param owners: Its owners, at least one.
    :return: The new account.
    :raises AccountError: for a bad name or no owner.
    """
    if not owners:
        raise AccountError(_("Ein Konto braucht mindestens einen Besitzer."), "owner_email")
    account = Account(name=clean_name(name), owners=list(owners))
    db.add(account)
    db.flush()
    return account


def rename_account(db: Session, account: Account, name: str) -> None:
    """Renames an account.

    :param db: Database session, the caller commits.
    :param account: Account to rename.
    :param name: New name.
    :raises AccountError: for a bad name.
    """
    account.name = clean_name(name)
    db.flush()


def set_state(db: Session, account: Account, state: AccountState) -> None:
    """Sets the lifecycle state of an account.

    :param db: Database session, the caller commits.
    :param account: Account to change.
    :param state: New state.
    """
    account.state = state
    db.flush()


def move_group(db: Session, group: Group, account: Account) -> None:
    """Hangs a group on another account, taking its pieces along.

    The score sets of the group get copies of their pieces in the target account (one copy per
    piece, reference pieces stay shared), so neither account sees the other's catalog afterwards.
    Pieces of the old account that no score set uses any more are removed. Import jobs of the
    group that suggest a piece of the old account suggest its copy, or nothing when it has none
    (#359); a suggestion of another group's job does not keep a removed piece alive. A module the
    group leads for its account (#691, the bookkeeping) is switched off and its data stays with the
    old account, which also keeps the entries of the purchases of the group. The member records stay
    there as well (#1041): that module goes off too and the members it brought in stay by hand.
    The history of both hangs on the group and is handed to another group of the old account.

    :param db: Database session, the caller commits.
    :param group: Group to move.
    :param account: Target account.
    :raises AccountError: when the old account keeps member records, books or their history and
        has no other group, when somebody else has just moved the group, or when a module holds it
        back, e.g. for an item issued through a grant (#1189); the caller rolls back.
    """
    # Imported here: the module registry imports the groups package
    from tutti.accounting_sources.service import bookkeeping
    from tutti.modules import ModuleNeededError
    from tutti.modules.leading import (
        account_history_kinds,
        check_leaving,
        leave_account,
        release,
    )

    old_account_id = group.account_id
    if old_account_id != account.id:
        # Before any row, see there: whoever changes the card index is done or waits
        lock_for_move(db, old_account_id)
        if has_moved(db, group, old_account_id):
            raise coded(AccountError(_(GROUP_MOVED), "group_id"), "conflict")
        _keep_reachable(db, group)
        _lock_moved(db, group)
        try:
            check_leaving(db, group)
        except ModuleNeededError as error:
            raise coded(AccountError(str(error), "group_id"), error.api_code) from error
        # Before the group is gone: the books of the old account keep copies of its receipts (#697)
        if (books := bookkeeping()) is not None:
            books[1].leave(db, old_account_id, group.id)
        # After the books: the change numbers of the card index lock the account, which comes last
        leave_account(db, group)
        release(db, group)
        _hand_over_history(db, group, account_history_kinds())
    group.account_id = account.id
    copies: dict[uuid.UUID, Piece] = {}
    score_sets = db.scalars(
        select(ScoreSet).where(ScoreSet.group_id == group.id).options(selectinload(ScoreSet.piece))
    ).all()
    for score_set in score_sets:
        piece = score_set.piece
        if piece.account_id is None or piece.account_id == account.id:
            continue
        if piece.id not in copies:
            copies[piece.id] = copy_piece(piece, account.id)
        score_set.piece = copies[piece.id]
    db.flush()
    _move_suggestions(db, group, old_account_id, copies)
    for old_id in copies:
        if db.scalar(select(ScoreSet.id).where(ScoreSet.piece_id == old_id).limit(1)) is None:
            old = db.get(Piece, old_id)
            if old is not None and old.account_id == old_account_id:
                db.delete(old)
    db.flush()


def remaining_group(
    db: Session, account_id: uuid.UUID, leaving_id: uuid.UUID | None, module_key: str = ""
) -> uuid.UUID | None:
    """Finds the group of an account that takes over from one that leaves it.

    :param db: Database session.
    :param account_id: The account.
    :param leaving_id: Id of the group that leaves or has left, ``None`` when it is long gone.
    :param module_key: A group that has this module on comes first.
    :return: Id of the group, ``None`` when there is no other.
    """
    query = select(Group.id).where(Group.account_id == account_id)
    if leaving_id is not None:
        query = query.where(Group.id != leaving_id)
    return db.scalar(
        query.order_by(Group.enabled_modules.any(module_key).desc(), Group.name, Group.id).limit(1)
    )


def _last_group_error() -> AccountError:
    """Builds the refusal for the last group of an account that keeps data.

    :return: The error, naming the way out.
    """
    return coded(
        AccountError(
            _(
                "Mitgliederkartei und Buchhaltung bleiben beim alten Konto. Dort ist das "
                "die einzige Gruppe, lege zuerst eine weitere an."
            ),
            "group_id",
        ),
        "in_use",
    )


def _keep_reachable(db: Session, group: Group) -> None:
    """Refuses to leave the data of a module in an account without any group (#1100).

    Also without a history: books that are set up but still empty, or imported people.

    :param db: Database session.
    :param group: The group, still in the old account.
    :raises AccountError: when it is the only group and a module keeps data in the account.
    """
    # Imported here: the module registry imports the groups package
    from tutti.modules import MODULES

    if remaining_group(db, group.account_id, group.id) is None and any(
        module.keeps_account_data is not None and module.keeps_account_data(db, group.account_id)
        for module in MODULES
    ):
        raise _last_group_error()


def _hand_over_history(db: Session, group: Group, kinds: Mapping[str, Collection[str]]) -> None:
    """Hands the history of what belongs to the old account to another group of it (#1041).

    The events tell names, addresses and amounts of the old club. Moving along they would be in
    the export of the new one, and the old club would no longer read them. A group that has the
    module on comes first, there the same people read them as before.

    :param db: Database session.
    :param group: The group, still in the old account.
    :param kinds: Kinds of objects that belong to the account, by module key.
    :raises AccountError: when there are such events and the account has no other group.
    """
    for key, of_module in kinds.items():
        events = (ObjectEvent.group_id == group.id, ObjectEvent.kind.in_(of_module))
        if db.scalar(select(ObjectEvent.id).where(*events).limit(1)) is None:
            continue
        heir = remaining_group(db, group.account_id, group.id, key)
        if heir is None:
            raise _last_group_error()
        db.execute(update(ObjectEvent).where(*events).values(group_id=heir))


def _lock_moved(db: Session, group: Group) -> None:
    """Locks what a move changes besides the books, which always come last.

    Otherwise somebody who deletes a score set or an import job, or changes a value of the card
    index, would wait for the storage counter or the account that the books hold, while the move
    waits for their row. The order is the one of the whole app (``change_seq.py``). The other
    groups of the account are locked with the group, so nobody hands out something between two of
    them while the move ends their grants (#1189). A fee run stays with the club and
    gets another group: whoever closes one or takes it back holds the run and then asks for the
    group, so it comes before the groups (#720).

    :param db: Database session, the locks hold until the commit.
    :param group: Group to move.
    """
    for query in (
        # First, as when a group saves its modules: that holds the entry and then takes the group
        select(AccountModuleGroup.module_key)
        .where(AccountModuleGroup.group_id == group.id)
        .order_by(AccountModuleGroup.module_key),
        select(ImportJob.id)
        .where(
            ImportJob.suggested_piece_id.in_(
                select(Piece.id).where(Piece.account_id == group.account_id)
            )
        )
        .order_by(ImportJob.id),
        select(RegisterFeeRun.id)
        .where(RegisterFeeRun.group_id == group.id)
        .order_by(RegisterFeeRun.id),
        select(Loan.id)
        .where(Loan.group_id == group.id, Loan.recipient_register_person_id.is_not(None))
        .order_by(Loan.id),
        # With the other groups of the account: an item issued through a grant locks only the group
        # that owns it, whichever of the two moves (#1189)
        select(Group.id).where(Group.account_id == group.account_id).order_by(Group.id),
        select(PlanningPerson.id)
        .where(
            PlanningPerson.group_id == group.id,
            or_(
                PlanningPerson.register_person_id.is_not(None),
                PlanningPerson.former_register_person_id.is_not(None),
            ),
        )
        .order_by(PlanningPerson.id),
        select(PlanningCashRegister.id)
        .where(PlanningCashRegister.group_id == group.id)
        .order_by(PlanningCashRegister.id),
        select(ScoreSet.id).where(ScoreSet.group_id == group.id).order_by(ScoreSet.id),
        # The card index after the groups: who changes a membership holds them already (#1213).
        # Everybody with a period of a value below gets a new change number
        select(RegisterPerson.id)
        .where(RegisterPerson.account_id == group.account_id)
        .order_by(RegisterPerson.id),
        select(RegisterValue.id)
        .where(
            or_(
                RegisterValue.group_id == group.id,
                RegisterValue.role_id.in_(
                    select(GroupRole.id).where(GroupRole.group_id == group.id)
                ),
            )
        )
        .order_by(RegisterValue.id),
    ):
        db.execute(query.with_for_update(key_share=True))


def _move_suggestions(
    db: Session, group: Group, old_account_id: uuid.UUID, copies: dict[uuid.UUID, Piece]
) -> None:
    """Points the import suggestions of a moved group at pieces of its new account.

    :param db: Database session.
    :param group: The moved group.
    :param old_account_id: Account the group came from.
    :param copies: Piece of the old account to its copy in the new one.
    """
    jobs = db.scalars(
        select(ImportJob)
        .join(Piece, Piece.id == ImportJob.suggested_piece_id)
        .where(ImportJob.group_id == group.id, Piece.account_id == old_account_id)
    ).all()
    for job in jobs:
        copy = copies.get(job.suggested_piece_id) if job.suggested_piece_id else None
        job.suggested_piece_id = copy.id if copy is not None else None


def user_by_email(db: Session, email: str) -> User | None:
    """Finds a user by their email address, ignoring case.

    :param db: Database session.
    :param email: Address as entered.
    :return: The user, ``None`` when nobody has this address.
    """
    return db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))


def add_owner(db: Session, account: Account, user: User) -> None:
    """Makes a user an owner of the account.

    :param db: Database session, the caller commits.
    :param account: Account to change.
    :param user: New owner.
    """
    if user not in account.owners:
        account.owners.append(user)
        db.flush()


def remove_owner(db: Session, account: Account, user: User) -> None:
    """Takes an owner away; the last one stays.

    :param db: Database session, the caller commits.
    :param account: Account to change.
    :param user: Owner to remove.
    :raises AccountError: when the user is the only owner.
    """
    # Two admins at the same time could otherwise each take one of the last two away (#1044)
    db.execute(select(Account.id).where(Account.id == account.id).with_for_update(key_share=True))
    read_again(db, account)
    if user in account.owners:
        if len(account.owners) == 1:
            raise coded(
                AccountError(_("Das Konto braucht mindestens einen Besitzer.")), "last_owner"
            )
        account.owners.remove(user)
        db.flush()


def owned_accounts(db: Session, user: User) -> Sequence[Account]:
    """Lists the accounts a user owns.

    :param db: Database session.
    :param user: The user.
    :return: Accounts by name.
    """
    return db.scalars(
        select(Account)
        .join(account_owners, account_owners.c.account_id == Account.id)
        .where(account_owners.c.user_id == user.id)
        .order_by(Account.name.collate("german"))
    ).all()


def owned_account(db: Session, user: User, account_id: uuid.UUID) -> Account | None:
    """Loads an account the user owns.

    :param db: Database session.
    :param user: The user who asks.
    :param account_id: Id of the account.
    :return: The account, ``None`` when it does not exist or the user is no owner.
    """
    return next((a for a in owned_accounts(db, user) if a.id == account_id), None)


def groups_of(db: Session, account: Account) -> Sequence[Group]:
    """Lists the groups of an account by name.

    :param db: Database session.
    :param account: The account.
    :return: Groups in German sort order.
    """
    return db.scalars(
        select(Group).where(Group.account_id == account.id).order_by(Group.name.collate("german"))
    ).all()
