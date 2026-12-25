# SPDX-License-Identifier: AGPL-3.0-or-later
"""The dated consents of a person (#715): photo on the website, photo in Tutti, passing on to the
association, birthday in lists.

A consent is a row of ``register_consents`` with the state, when it was last changed and by whom;
a missing row means "not given". The member sets them on their own sheet, the keeper may set them
on a paper consent in his own name (``set_consents`` records who). Every change writes an event to
the history of the person (``history.py``) with the name of the consent and the old and new state.
A change by the member itself also leaves a notice for the keeper (``changes.py``).

Other code asks ``allows`` (one person) or ``granted_ids`` (a page of a list, one query), never the
table itself: the member list shows a birthday only with the consent ``BIRTHDAY``. The consent
``ASSOCIATION`` is only stored for now; the association export of #723 asks ``allows`` before it
passes a person on. Nothing here commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.history.service import record_event
from tutti.i18n import _l
from tutti.models import ChangeGroup, ConsentKind, RegisterConsent, RegisterPerson, User
from tutti.models.base import utc_now
from tutti.modules.mitglieder.changes import note_change
from tutti.modules.mitglieder.history import PERSON_KIND

# Names of the consents as pages and the API show them, in display order
CONSENT_LABELS = {
    ConsentKind.PHOTO_WEB: _l("Foto auf der Website"),
    ConsentKind.PHOTO_TUTTI: _l("Foto in Tutti"),
    ConsentKind.ASSOCIATION: _l("Weitergabe an Verband"),
    ConsentKind.BIRTHDAY: _l("Geburtstag in Listen"),
}


@dataclass(frozen=True)
class ConsentRow:
    """One consent of a person as the pages show it.

    :param kind: Which consent.
    :param granted: Whether it is given now.
    :param changed_at: When it was last changed, ``None`` while it was never set.
    :param changed_by_id: Who changed it last, ``None`` while never set or after the user left.
    :param changed_by_name: Name of that user, empty without one.
    """

    kind: ConsentKind
    granted: bool
    changed_at: datetime | None
    changed_by_id: uuid.UUID | None
    changed_by_name: str


def consent_rows(db: Session, person: RegisterPerson) -> list[ConsentRow]:
    """Lists all four consents of a person, also those never set.

    :param db: Database session.
    :param person: The person.
    :return: One row per ``ConsentKind`` in display order.
    """
    return consent_rows_of(db, [person.id])[person.id]


def consent_rows_of(
    db: Session, person_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[ConsentRow]]:
    """Lists the consents of several people like ``consent_rows``, with two queries.

    :param db: Database session.
    :param person_ids: The people.
    :return: Per person one row per ``ConsentKind`` in display order.
    """
    stored = {
        (row.person_id, row.kind): row
        for row in db.scalars(
            select(RegisterConsent).where(RegisterConsent.person_id.in_(person_ids))
        )
    }
    ids = {row.changed_by_id for row in stored.values() if row.changed_by_id}
    names = (
        dict(db.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all())
        if ids
        else {}
    )

    def shown(kind: ConsentKind, row: RegisterConsent | None) -> ConsentRow:
        """Describes one consent.

        :param kind: What is consented to.
        :param row: The stored answer, ``None`` when nobody has set one.
        :return: The row.
        """
        if row is None:
            return ConsentRow(kind, False, None, None, "")
        name = names.get(row.changed_by_id, "")
        return ConsentRow(kind, bool(row.granted), row.changed_at, row.changed_by_id, name)

    return {
        person_id: [shown(kind, stored.get((person_id, kind))) for kind in CONSENT_LABELS]
        for person_id in person_ids
    }


def allows(db: Session, person: RegisterPerson, kind: ConsentKind) -> bool:
    """Tells whether a person has given a consent. The question other code asks.

    :param db: Database session.
    :param person: The person.
    :param kind: The consent.
    :return: ``True`` only for a row that is granted; no row means no.
    """
    return bool(
        db.scalar(
            select(RegisterConsent.granted).where(
                RegisterConsent.person_id == person.id, RegisterConsent.kind == kind
            )
        )
    )


def granted_ids(
    db: Session, person_ids: Collection[uuid.UUID], kind: ConsentKind
) -> set[uuid.UUID]:
    """Finds the people of a list who gave a consent, with one query.

    :param db: Database session.
    :param person_ids: People of the page.
    :param kind: The consent.
    :return: The ids among ``person_ids`` that granted it.
    """
    if not person_ids:
        return set()
    return set(
        db.scalars(
            select(RegisterConsent.person_id).where(
                RegisterConsent.person_id.in_(person_ids),
                RegisterConsent.kind == kind,
                RegisterConsent.granted.is_(True),
            )
        )
    )


def _insert_consent(db: Session, person: RegisterPerson, kind: ConsentKind) -> RegisterConsent:
    """Creates the row of a consent, or returns the one a concurrent request created first.

    The insert runs in a savepoint: when the unique key (person, kind) rejects it, the row of the
    other request is loaded and updated by the caller instead of failing the whole request.

    :param db: Database session; flushed, not committed.
    :param person: The person.
    :param kind: The consent.
    :return: The new row (not yet granted) or the existing one.
    """
    try:
        with db.begin_nested():
            row = RegisterConsent(person_id=person.id, kind=kind, granted=False)
            db.add(row)
            db.flush()
        return row
    except IntegrityError:
        return db.scalars(
            select(RegisterConsent).where(
                RegisterConsent.person_id == person.id, RegisterConsent.kind == kind
            )
        ).one()


def set_consents(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    changes: Mapping[ConsentKind, bool],
    *,
    by_member: bool,
) -> list[ConsentKind]:
    """Sets consents of a person; a state that is already so changes nothing.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request (its user is recorded, its group owns the event).
    :param person: The person.
    :param changes: The new state per consent; consents left out stay.
    :param by_member: ``True`` when the person changes their own consents: the keeper gets a
        notice then. A keeper entering a paper consent passes ``False``.
    :return: The consents that really changed, in display order.
    """
    stored = {
        row.kind: row
        for row in db.scalars(select(RegisterConsent).where(RegisterConsent.person_id == person.id))
    }
    changed: dict[str, list[bool]] = {}
    done: list[ConsentKind] = []
    now = utc_now()
    for kind in CONSENT_LABELS:
        if kind not in changes:
            continue
        wanted = bool(changes[kind])
        row = stored.get(kind)
        before = bool(row and row.granted)
        if row is not None and before == wanted:
            continue
        if row is None and not wanted:
            # Never set and still "no": nothing to record
            continue
        if row is None:
            row = _insert_consent(db, person, kind)
        row.granted = wanted
        row.changed_at = now
        row.changed_by_id = ctx.user.id
        changed[f"consent_{kind.value}"] = [before, wanted]
        done.append(kind)
    if done:
        db.flush()
        record_event(
            db,
            group_id=ctx.group.id,
            kind=PERSON_KIND,
            object_id=person.id,
            event="updated",
            data=changed,
        )
        if by_member:
            note_change(db, person, ChangeGroup.CONSENT, ctx.user.id)
        db.flush()
    return done
