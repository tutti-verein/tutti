# SPDX-License-Identifier: AGPL-3.0-or-later
"""Opens a record whose personal data were erased when it gets new ones (#1067).

``erasure.erase_person`` keeps name, number, honours and periods as the chronicle and notes the day
in ``erased_on``. Such a person is never due again, and other modules do not offer them. That is
right only while nothing new is stored. New personal data reach a record in many ways (the sheet,
the API, the own page of the member, a consent, a fee), so a ``before_flush`` listener watches the
session instead of every one of them: it clears ``erased_on`` as soon as personal data or a
status that is no leaving are added. A function, an area or an instrument alone does not: those
periods are part of the chronicle and may be corrected. From then on the retention period counts
again.
"""

import uuid
from collections.abc import Iterator

from sqlalchemy import event, or_, select, update
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import (
    RegisterAccessLink,
    RegisterBankAccount,
    RegisterConsent,
    RegisterContact,
    RegisterFieldValue,
    RegisterMandate,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
)
from tutti.modules.mitglieder.register import LEFT, meaning_not_in

# Columns of the person that an erasure empties; name, number and the chronicle stay
ERASED_TEXT_FIELDS = (
    "salutation",
    "birth_name",
    "birth_place",
    "marital_status",
    "occupation",
    "street",
    "postal_code",
    "city",
    "district",
    "country",
    "remark",
    "memo",
)
ERASED_DATE_FIELDS = ("birth_date", "wedding_date")
# Rows about a person that an erasure deletes and that hold personal data
PERSONAL_ROWS = (
    RegisterContact,
    RegisterBankAccount,
    RegisterMandate,
    RegisterPersonFee,
    RegisterConsent,
    RegisterFieldValue,
    RegisterPersonQualification,
    RegisterTeacher,
    RegisterAccessLink,
)


def has_personal_data(person: RegisterPerson) -> bool:
    """Tells whether the record itself holds something an erasure would empty.

    :param person: The person.
    :return: ``True`` with any such column filled, a photo or a login.
    """
    names = (*ERASED_TEXT_FIELDS, *ERASED_DATE_FIELDS, "photo_key", "user_id")
    return any(getattr(person, name) for name in names)


def reopen_account(db: Session, account_id: uuid.UUID) -> None:
    """Does what the listener does for people written past the session, as an import writes them.

    Whoever holds personal data or a status that is no leaving is no longer erased; everybody else
    stays it with the day of the erasure.

    :param db: Database session with all rows of the people written.
    :param account_id: The club.
    """
    person = RegisterPerson
    running = (
        select(RegisterStatusPeriod.id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterStatusPeriod.person_id == person.id,
            or_(RegisterStatusPeriod.valid_to.is_(None), RegisterStatusPeriod.valid_to >= today()),
            meaning_not_in(LEFT),
        )
    )
    related = select(RegisterRelation.id).where(
        person.id.in_([RegisterRelation.person_a_id, RegisterRelation.person_b_id])
    )
    db.execute(
        update(person)
        .where(
            person.account_id == account_id,
            person.erased_on.is_not(None),
            or_(
                *(getattr(person, name) != "" for name in ERASED_TEXT_FIELDS),
                *(getattr(person, name).is_not(None) for name in ERASED_DATE_FIELDS),
                person.photo_key.is_not(None),
                person.user_id.is_not(None),
                *(
                    select(row.person_id).where(row.person_id == person.id).exists()
                    for row in PERSONAL_ROWS
                ),
                related.exists(),
                running.exists(),
            ),
        )
        .values(erased_on=None)
        .execution_options(synchronize_session=False)
    )


def _touched(session: Session) -> Iterator[uuid.UUID]:
    """Finds the people that get personal data or a new status in this flush.

    :param session: Session being flushed.
    :return: Ids of the people, some more than once.
    """
    for row in (*session.new, *session.dirty):
        if isinstance(row, PERSONAL_ROWS):
            yield row.person_id
        elif isinstance(row, RegisterRelation):
            yield row.person_a_id
            yield row.person_b_id
        elif isinstance(row, RegisterStatusPeriod):
            if row.valid_to is not None and row.valid_to < today():
                # A correction of the past belongs to the chronicle
                continue
            value = session.get(RegisterValue, row.value_id)
            if value is not None and value.meaning not in LEFT:
                yield row.person_id
        elif isinstance(row, RegisterPerson) and row.erased_on and has_personal_data(row):
            yield row.id


@event.listens_for(Session, "before_flush")
def reopen(session: Session, flush_context: object, instances: object) -> None:
    """Clears the day of the erasure for people who get new personal data.

    :param session: Session being flushed.
    :param flush_context: Unused.
    :param instances: Unused.
    """
    with session.no_autoflush:
        for person_id in set(_touched(session)):
            person = session.get(RegisterPerson, person_id)
            if person is not None and person.erased_on is not None:
                person.erased_on = None
