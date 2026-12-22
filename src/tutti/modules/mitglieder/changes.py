# SPDX-License-Identifier: AGPL-3.0-or-later
"""Notices about changes members made to their own sheet (#715): "Geänderte Daten".

A member changes address, contacts, the sharing level of a contact or a consent themselves
(``own.py``, ``consents.py``). The change goes through at once, and the keeper (``mitglieder.
bearbeiten``) finds a notice in the list "Geänderte Daten": which person, which part, when and by
whom. Privacy rule of the module: a notice holds no values, neither old nor new, only the name of
the part, so the list can be shown and kept without handing out the data. Several changes of the
same part before the keeper looked collapse into one open notice that carries the latest time.
The keeper ticks a notice off ("erledigt"); a ticked notice is kept, a later change opens a new
one. Nothing here commits; the caller owns the transaction.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.i18n import _l
from tutti.models import ChangeGroup, RegisterChangeNotice, RegisterPerson, User
from tutti.models.base import utc_now

# Names of the parts as the list shows them
PART_LABELS = {
    ChangeGroup.ADDRESS: _l("Anschrift"),
    ChangeGroup.CONTACT: _l("Kontakt"),
    ChangeGroup.SHARING: _l("Weitergabe"),
    ChangeGroup.CONSENT: _l("Einwilligung"),
    ChangeGroup.PHOTO: _l("Foto"),
}


class ChangeNoticeError(LookupError):
    """A notice that does not exist in the club (the pages and the API answer 404)."""


@dataclass(frozen=True)
class NoticeRow:
    """An open notice with the data the list shows.

    :param notice: The notice.
    :param person: The person who changed their sheet.
    :param by_name: Name of the user who made the change, empty when unknown.
    """

    notice: RegisterChangeNotice
    person: RegisterPerson
    by_name: str


def note_change(
    db: Session, person: RegisterPerson, part: ChangeGroup, user_id: uuid.UUID | None
) -> RegisterChangeNotice:
    """Opens a notice for a change of a member, or moves the open one of the same part.

    :param db: Database session; flushed, not committed.
    :param person: The person whose sheet changed.
    :param part: Which part changed.
    :param user_id: Who made the change.
    :return: The open notice.
    """
    while True:
        notice = db.scalar(
            select(RegisterChangeNotice).where(
                RegisterChangeNotice.person_id == person.id,
                RegisterChangeNotice.part == part,
                RegisterChangeNotice.done_at.is_(None),
            )
        )
        if notice is not None:
            notice.changed_at = utc_now()
            notice.changed_by_id = user_id
            db.flush()
            return notice
        try:
            # Savepoint: a concurrent request that opened the notice first makes the partial
            # unique index reject this insert; then the loop finds theirs and moves it
            with db.begin_nested():
                notice = RegisterChangeNotice(
                    account_id=person.account_id,
                    person_id=person.id,
                    part=part,
                    changed_at=utc_now(),
                    changed_by_id=user_id,
                )
                db.add(notice)
                db.flush()
            return notice
        except IntegrityError:
            continue


def open_notices(db: Session, account_id: uuid.UUID) -> list[NoticeRow]:
    """Lists the open notices of a club, the oldest first.

    :param db: Database session.
    :param account_id: The club.
    :return: Notices with their people, one query.
    """
    rows = db.execute(
        select(RegisterChangeNotice, RegisterPerson, User.display_name)
        .join(RegisterPerson, RegisterPerson.id == RegisterChangeNotice.person_id)
        .outerjoin(User, User.id == RegisterChangeNotice.changed_by_id)
        .where(
            RegisterChangeNotice.account_id == account_id, RegisterChangeNotice.done_at.is_(None)
        )
        .order_by(RegisterChangeNotice.changed_at, RegisterChangeNotice.id)
    )
    return [NoticeRow(notice, person, name or "") for notice, person, name in rows]


def open_count(db: Session, account_id: uuid.UUID) -> int:
    """Counts the open notices of a club.

    :param db: Database session.
    :param account_id: The club.
    :return: The number, for the badge on the start page.
    """
    return (
        db.scalar(
            select(func.count())
            .select_from(RegisterChangeNotice)
            .where(
                RegisterChangeNotice.account_id == account_id,
                RegisterChangeNotice.done_at.is_(None),
            )
        )
        or 0
    )


def mark_done(
    db: Session, account_id: uuid.UUID, notice_id: uuid.UUID, user_id: uuid.UUID
) -> RegisterChangeNotice:
    """Ticks a notice off. A notice that is done already stays as it is.

    :param db: Database session; flushed, not committed.
    :param account_id: The club; a notice of another club does not exist here.
    :param notice_id: Id of the notice.
    :param user_id: The keeper who ticks it off.
    :return: The notice.
    :raises ChangeNoticeError: when the club has no such notice.
    """
    notice = db.get(RegisterChangeNotice, notice_id)
    if notice is None or notice.account_id != account_id:
        raise ChangeNoticeError(str(notice_id))
    if notice.done_at is None:
        notice.done_at = utc_now()
        notice.done_by_id = user_id
        db.flush()
    return notice
