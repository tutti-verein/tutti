# SPDX-License-Identifier: AGPL-3.0-or-later
"""The legal entities a club charges fees for, with their creditor data and mandates (#1391).

The card index is common to the account, but the club and its friends' association each collect
their own fees: with a creditor identifier and a bank account of their own, and only from who gave
that very association a mandate. An entity is a set of books (``AccountingBooks``), whether or not
anybody keeps them: the books of the club itself carry the id of the account.

What belongs to the club itself stays where it was before there were several: the mandate in
``RegisterBankAccount``, the creditor in ``RegisterSettings``. A further entity has rows of
``RegisterMandate`` and ``RegisterCreditor``. Here is the one place that knows the difference.
"""

import uuid
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.models import (
    Account,
    AccountingBooks,
    CreditorFields,
    MandateFields,
    RegisterBankAccount,
    RegisterCreditor,
    RegisterMandate,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
)


@dataclass(frozen=True)
class Entity:
    """A legal entity of the account.

    :param id: Id of its books, for the club itself that of the account.
    :param name: Its name.
    :param main: Whether it is the club itself.
    """

    id: uuid.UUID
    name: str
    main: bool

    @property
    def stored_id(self) -> uuid.UUID | None:
        """The value of ``accounting_books_id``: empty for the club itself."""
        return None if self.main else self.id


def entities(db: Session, account_id: uuid.UUID) -> list[Entity]:
    """Lists the legal entities of an account.

    :param db: Database session.
    :param account_id: The club.
    :return: The club first, the others by name.
    """
    books = AccountingBooks
    club = db.get_one(Account, account_id).name
    further = db.execute(
        select(books.id, books.name)
        .where(books.account_id == account_id, books.id != account_id)
        .order_by(books.name, books.id)
    ).tuples()
    return [Entity(account_id, club, True), *(Entity(key, name, False) for key, name in further)]


def entity_names(db: Session, account_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Names the legal entities by their books.

    :param db: Database session.
    :param account_id: The club.
    :return: Name by id of the books.
    """
    return {each.id: each.name for each in entities(db, account_id)}


def entity_name(db: Session, account_id: uuid.UUID, books_id: uuid.UUID) -> str:
    """Names one legal entity; the rows come from the session when they are known already.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Its books.
    :return: The name.
    """
    if books_id == account_id:
        return db.get_one(Account, account_id).name
    return db.get_one(AccountingBooks, books_id).name


def shown_names(db: Session, account_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Names the legal entities for a page, which says nothing about them while there is only one.

    :param db: Database session.
    :param account_id: The club.
    :return: Name by id of the books, the club first; empty while the club is the only one.
    """
    names = entity_names(db, account_id)
    return names if len(names) > 1 else {}


def find_entity(db: Session, account_id: uuid.UUID, books_id: object) -> Entity | None:
    """Finds a legal entity somebody named and keeps it from being deleted until the commit.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Id of its books, as text or as an id; empty means the club itself.
    :return: The entity, ``None`` for books of another account or no id at all.
    """
    text = str(books_id or "").strip()
    try:
        wanted = uuid.UUID(text) if text else account_id
    except ValueError:
        return None
    if wanted == account_id:
        return Entity(account_id, db.get_one(Account, account_id).name, True)
    books = AccountingBooks
    name = db.scalar(
        select(books.name)
        .where(books.id == wanted, books.account_id == account_id)
        .with_for_update(read=True, key_share=True)
    )
    return None if name is None else Entity(wanted, name, False)


def creditor_of(
    db: Session, account_id: uuid.UUID, books_id: uuid.UUID, *, lock: bool = False
) -> CreditorFields | None:
    """Reads what a legal entity collects its fees with.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Books of the entity.
    :param lock: Lock the row and read it anew, for who writes its values into a file.
    :return: The row, ``None`` when nobody entered anything.
    """
    model = RegisterSettings if books_id == account_id else RegisterCreditor
    key = RegisterSettings.account_id if books_id == account_id else RegisterCreditor.books_id
    query = select(model).where(key == books_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


def creditor_for(db: Session, account_id: uuid.UUID, entity: Entity) -> CreditorFields:
    """Reads the creditor data of a legal entity to change them, made when there are none.

    :param db: Database session.
    :param account_id: The club.
    :param entity: The entity.
    :return: The row, added to the session when it is new.
    """
    row = creditor_of(db, account_id, entity.id)
    if row is None:
        row = (
            RegisterSettings(account_id=account_id)
            if entity.main
            else RegisterCreditor(books_id=entity.id, account_id=account_id)
        )
        db.add(row)
    return row


def creditor_name(db: Session, account_id: uuid.UUID, books_id: uuid.UUID) -> str:
    """Names the holder of the account the debits of a legal entity are credited to.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Books of the entity.
    :return: What its creditor data say, else its own name.
    """
    row = creditor_of(db, account_id, books_id)
    if row is not None and row.account_holder:
        return row.account_holder
    return entity_name(db, account_id, books_id)


def honorary_exempt(db: Session, account_id: uuid.UUID, books_id: uuid.UUID) -> bool:
    """Tells whether honorary members pay a legal entity no fee (#1409).

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Books of the entity.
    :return: Its setting, ``False`` when nobody entered anything.
    """
    row = creditor_of(db, account_id, books_id)
    return row is not None and row.honorary_exempt


def honorary_people(db: Session, person_ids: Collection[uuid.UUID], on: date) -> set[uuid.UUID]:
    """Finds the honorary members among some people.

    :param db: Database session.
    :param person_ids: The people.
    :param on: The day.
    :return: Who has a status that means so on the day, whatever other status runs beside it.
    """
    period = RegisterStatusPeriod
    return set(
        db.scalars(
            select(period.person_id)
            .join(RegisterValue, RegisterValue.id == period.value_id)
            .where(
                period.person_id.in_(person_ids),
                RegisterValue.meaning == StatusMeaning.HONORARY,
                or_(period.valid_from.is_(None), period.valid_from <= on),
                or_(period.valid_to.is_(None), period.valid_to >= on),
            )
        )
    )


def mandates_for(
    db: Session, account_id: uuid.UUID, books_id: uuid.UUID, *, fresh: bool = False
) -> dict[uuid.UUID, MandateFields]:
    """Reads who gave a legal entity a mandate.

    :param db: Database session.
    :param account_id: The club.
    :param books_id: Books of the entity.
    :param fresh: Read the rows anew, after waiting for a lock.
    :return: Mandate by person; for the club itself the bank data, also those without a mandate.
    """
    model = RegisterBankAccount if books_id == account_id else RegisterMandate
    query = select(model).where(model.account_id == account_id)
    if model is RegisterMandate:
        query = query.where(RegisterMandate.books_id == books_id)
    rows = db.scalars(query, execution_options={"populate_existing": fresh})
    return {row.person_id: row for row in rows}


def mandate_of(
    db: Session, person_id: uuid.UUID | None, account_id: uuid.UUID, books_id: uuid.UUID
) -> MandateFields | None:
    """Reads the mandate a person gave to a legal entity.

    :param db: Database session.
    :param person_id: The person, ``None`` when they are gone.
    :param account_id: The club.
    :param books_id: Books of the entity.
    :return: The mandate, ``None`` without one; for the club itself the bank data.
    """
    if person_id is None:
        return None
    if books_id == account_id:
        return db.get(RegisterBankAccount, person_id)
    return db.get(RegisterMandate, (person_id, books_id))


def further_mandates(
    db: Session, person_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[uuid.UUID, RegisterMandate]]:
    """Reads the mandates people gave to further legal entities.

    :param db: Database session.
    :param person_ids: The people.
    :return: By person, there by books.
    """
    found: dict[uuid.UUID, dict[uuid.UUID, RegisterMandate]] = defaultdict(dict)
    for row in db.scalars(select(RegisterMandate).where(RegisterMandate.person_id.in_(person_ids))):
        found[row.person_id][row.books_id] = row
    return found
