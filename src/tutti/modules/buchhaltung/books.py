# SPDX-License-Identifier: AGPL-3.0-or-later
"""The books and the account they belong to (#1388).

Everything in this module belongs to a set of books (``AccountingBooks``), one per legal entity,
and is found by ``books_id``. ``access.books_scope`` names the books of a request and
``Group.books_id`` those of a group. A few things stay with the account: storage and quotas, the
paths of files, the member register, the lock and the counter of the offline sync. Whoever needs
one of them asks here.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from tutti.models import Account, AccountingBooks, Group


def account_of(db: Session, books_id: uuid.UUID) -> uuid.UUID:
    """Names the account that some books belong to.

    :param db: Database session.
    :param books_id: The books, they never change their account.
    :return: Id of the account.
    :raises NoResultFound: When the books are gone.
    """
    return db.get_one(AccountingBooks, books_id).account_id


def books_of(db: Session, account_id: uuid.UUID) -> Sequence[AccountingBooks]:
    """Lists the books of an account.

    :param db: Database session.
    :param account_id: The account.
    :return: The main books first, the others by name.
    """
    books = AccountingBooks
    return db.scalars(
        select(books)
        .where(books.account_id == account_id)
        .order_by(books.id != account_id, books.name, books.id)
    ).all()


def legal_name(db: Session, books_id: uuid.UUID) -> str:
    """Names the legal entity the books are about.

    :param db: Database session.
    :param books_id: The books.
    :return: Name of the books, that of the account for the main ones.
    :raises NoResultFound: When the books are gone.
    """
    books = db.get_one(AccountingBooks, books_id)
    return books.name or db.get_one(Account, books.account_id).name


def entity_note(db: Session, group: Group) -> str | None:
    """Names the legal entity of a group's books where the account keeps those of several (#1390).

    Pages show it, so nobody books for the club what belongs to its friends' association.

    :param db: Database session.
    :param group: The group.
    :return: The legal entity, ``None`` while the account has one set of books only.
    """
    books = AccountingBooks
    names = {
        row_id: name
        for row_id, name in db.execute(
            select(books.id, books.name).where(books.account_id == group.account_id)
        )
    }
    if len(names) < 2:
        return None
    return names.get(group.books_id) or group.account.name


def report_name(group: Group) -> str:
    """Names whose books a report shows: the legal entity, or the group while there is only one.

    :param group: The leading group.
    :return: Name for the head of the report.
    """
    db = object_session(group)
    return (entity_note(db, group) if db is not None else None) or group.name
