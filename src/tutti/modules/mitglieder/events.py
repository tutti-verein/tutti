# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that number every change of a person for the offline sync of the app (#726).

A new or changed person gets the next change number of its account in ``change_seq``
(``accounts.register_change_seq``, the card index belongs to the account, not to a group). The
sync delivers a person as a whole sheet, so a change of what the sheet shows renumbers the person:

- its contacts, status, area and function periods, instruments, consents and custom field values
  (insert, update and delete of such a row);
- a value of the lists "Status", "Bereiche" and "Funktionen" that is renamed renumbers every
  person that holds a period of it.

The sheet shows more, which it only computes from these rows on delivery (age, minor, main status,
active years) or reads from another table (the name of a linked login or an instrument). Those
change on delivery, not with a number: an app that wants a new age asks for a full sync, or the
person is renumbered by the next change. The name of a login and the name of an instrument are
not followed.

Deleting a person through the session leaves a ``RegisterSyncDeletion`` with a number of its own;
its rows go with the database cascade and fire no event of their own, which the check for a missing
person in ``mark_person`` covers. Rows must be written through the session (the services); bulk
``update()`` and ``delete()`` statements fire no events. Importing this module registers them.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import Connection, event, select, update
from sqlalchemy.orm import Session

from tutti.change_seq import has_changes
from tutti.models import (
    Account,
    RegisterAreaPeriod,
    RegisterConsent,
    RegisterContact,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterSyncDeletion,
    RegisterValue,
)
from tutti.models.base import utc_now

# Tables that hang at a person and appear on its sheet
SHEET_PARTS = (
    RegisterContact,
    RegisterStatusPeriod,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterConsent,
    RegisterFieldValue,
)
# Tables of the value lists whose name the sheet shows; the instruments are a table of the core
VALUE_PERIODS = (RegisterStatusPeriod, RegisterAreaPeriod, RegisterFunctionPeriod)


def next_change(connection: Connection, account_id: uuid.UUID) -> int | None:
    """Hands out the next change number of the card index of an account and locks its row.

    :param connection: Connection of the flush.
    :param account_id: The account.
    :return: The number, ``None`` when the account is gone.
    """
    return connection.execute(
        update(Account)
        .where(Account.id == account_id)
        .values(register_change_seq=Account.register_change_seq + 1)
        .returning(Account.register_change_seq)
    ).scalar()


def lock_people(
    session: Session, person_ids: Collection[uuid.UUID], *, deleting: bool = False
) -> None:
    """Locks people until commit, before the first of them or the account is written (#1227).

    Whoever changes several people one after the other holds the account from the first one on and
    then waits for the second, while somebody else has that one and waits for the account.

    :param session: Session of the transaction; nothing is flushed.
    :param person_ids: The people; ids of nobody are skipped, none is fine.
    :param deleting: Some of them are about to be deleted, which takes a stronger lock.
    """
    if person_ids:
        session.connection().execute(
            select(RegisterPerson.id)
            .where(RegisterPerson.id.in_(person_ids))
            .order_by(RegisterPerson.id)
            .with_for_update(key_share=not deleting)
        ).all()


def holders(connection: Connection, target: RegisterValue | RegisterField) -> set[uuid.UUID]:
    """Finds the people whose sheet shows a value or a field.

    :param connection: Connection of the flush.
    :param target: The value or the field.
    :return: Their ids.
    """
    if isinstance(target, RegisterField):
        query = select(RegisterFieldValue.person_id).where(RegisterFieldValue.field_id == target.id)
        return set(connection.execute(query).scalars())
    found: set[uuid.UUID] = set()
    for table in VALUE_PERIODS:
        query = select(table.person_id).where(table.value_id == target.id)
        found.update(connection.execute(query).scalars())
    return found


def mark_person(connection: Connection, person_id: uuid.UUID) -> None:
    """Gives a person the next change number of its account.

    The person is locked already, see ``moving.hold_groups``.

    :param connection: Connection of the flush.
    :param person_id: Id of the person; one that is gone (deleted in the same flush) is skipped.
    """
    account_id = connection.execute(
        select(RegisterPerson.account_id).where(RegisterPerson.id == person_id)
    ).scalar()
    if account_id is None:
        return
    seq = next_change(connection, account_id)
    connection.execute(
        update(RegisterPerson).where(RegisterPerson.id == person_id).values(change_seq=seq)
    )


def _person_inserted(mapper, connection, target: RegisterPerson) -> None:  # noqa: ANN001
    """Numbers a new person.

    :param mapper: Mapper of ``RegisterPerson``.
    :param connection: Connection of the flush.
    :param target: The new person.
    """
    mark_person(connection, target.id)


def _person_updated(mapper, connection, target: RegisterPerson) -> None:  # noqa: ANN001
    """Numbers a changed person, not one only touched through a relationship.

    :param mapper: Mapper of ``RegisterPerson``.
    :param connection: Connection of the flush.
    :param target: The changed person.
    """
    if has_changes(target):
        mark_person(connection, target.id)


def _person_deleted(mapper, connection, target: RegisterPerson) -> None:  # noqa: ANN001
    """Leaves a deletion record with the next number of the account.

    :param mapper: Mapper of ``RegisterPerson``.
    :param connection: Connection of the flush.
    :param target: The deleted person.
    """
    seq = next_change(connection, target.account_id)
    if seq is None:
        return
    connection.execute(
        RegisterSyncDeletion.__table__.insert().values(
            id=uuid.uuid4(),
            account_id=target.account_id,
            person_id=target.id,
            change_seq=seq,
            deleted_at=utc_now(),
        )
    )


def _part_changed(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the person a row of its sheet belongs to.

    :param mapper: Mapper of the row's class.
    :param connection: Connection of the flush.
    :param target: The new, changed or deleted row.
    """
    mark_person(connection, target.person_id)


def _part_updated(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the person of a row that really changed, not one only touched.

    :param mapper: Mapper of the row's class.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    if has_changes(target):
        mark_person(connection, target.person_id)


def _value_renamed(mapper, connection, target: RegisterValue) -> None:  # noqa: ANN001
    """Numbers every person that holds a period of a value whose name changed.

    :param mapper: Mapper of ``RegisterValue``.
    :param connection: Connection of the flush.
    :param target: The changed value.
    """
    if not has_changes(target):
        return
    for person_id in sorted(holders(connection, target)):
        mark_person(connection, person_id)


def _field_changed(mapper, connection, target: RegisterField) -> None:  # noqa: ANN001
    """Numbers every person with a value of a field whose definition changed or that is removed.

    A field set to "only administrators" must vanish from the apps of plain readers, so the
    people holding a value get a new number even though their own rows did not change.

    :param mapper: Mapper of ``RegisterField``.
    :param connection: Connection of the flush.
    :param target: The changed or removed field.
    """
    for person_id in sorted(holders(connection, target)):
        mark_person(connection, person_id)


def _field_updated(mapper, connection, target: RegisterField) -> None:  # noqa: ANN001
    """Numbers the people of a field only when the field really changed.

    :param mapper: Mapper of ``RegisterField``.
    :param connection: Connection of the flush.
    :param target: The updated field.
    """
    if has_changes(target):
        _field_changed(mapper, connection, target)


event.listen(RegisterPerson, "after_insert", _person_inserted)
event.listen(RegisterPerson, "after_update", _person_updated)
event.listen(RegisterPerson, "after_delete", _person_deleted)
for _table in SHEET_PARTS:
    event.listen(_table, "after_insert", _part_changed)
    event.listen(_table, "after_update", _part_updated)
    event.listen(_table, "after_delete", _part_changed)
event.listen(RegisterValue, "after_update", _value_renamed)
event.listen(RegisterField, "after_update", _field_updated)
event.listen(RegisterField, "before_delete", _field_changed)
