# SPDX-License-Identifier: AGPL-3.0-or-later
"""Accounts: the customer above the groups.

An account (usually a club) owns one or more groups. The app admin creates accounts, hangs groups
on them, names their owners and sets their state; owners see and export their own account. An
installation with a single account behaves as before, the interface hides accounts then
(``accounts_visible``). The functions flush but never commit, the caller does.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from tutti.i18n import _
from tutti.models import (
    Account,
    AccountState,
    Group,
    ImportJob,
    Piece,
    ScoreSet,
    User,
    account_owners,
)

MAX_NAME_LENGTH = 80


class AccountError(Exception):
    """A change to an account that the rules forbid; the message is German and for people."""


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
        raise AccountError(_("Der Name des Kontos fehlt oder ist zu lang."))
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
        raise AccountError(_("Ein Konto braucht mindestens einen Besitzer."))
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
    (#359); a suggestion of another group's job does not keep a removed piece alive.

    :param db: Database session, the caller commits.
    :param group: Group to move.
    :param account: Target account.
    """
    # Imported here: the catalog module imports the access module, which imports this package
    from tutti.modules.noten.catalog.service import copy_piece

    old_account_id = group.account_id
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
                # Only a suggestion of an import job may still point at it
                db.execute(
                    update(ImportJob)
                    .where(ImportJob.suggested_piece_id == old_id)
                    .values(suggested_piece_id=None)
                )
                db.delete(old)
    db.flush()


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
    if user in account.owners:
        if len(account.owners) == 1:
            raise AccountError(_("Das Konto braucht mindestens einen Besitzer."))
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
