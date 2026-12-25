# SPDX-License-Identifier: AGPL-3.0-or-later
"""What happens to the helper card of a person whose data the card index erases (#1152).

Phone, email and note go, the name stays, so shift plans and requests of past events still read.
Whoever erases can have the whole card deleted instead; then requests and shifts stay without the
person, as when the card is deleted in the card index of the helpers. Cards of all groups of the
club are meant: those linked to the person, those of a member with their login and those of a
membership that was theirs (``former_register_person_id``). ``cards_of`` selects them for the
information file as well.
"""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import ColumnElement, Connection, and_, false, or_, select, update
from sqlalchemy.orm import Session

from tutti.disclosure import Subject
from tutti.erasure import ErasureSource, Found, on_lost_tie, shown_details
from tutti.i18n import _, ngettext
from tutti.models import Group, Membership, PlanningPerson
from tutti.models.base import utc_now
from tutti.modules.organisation.access import HELPERS
from tutti.modules.organisation.helpers import delete_person
from tutti.modules.organisation.register_link import MAX_PERSON_NAME, register_data

CARDS = "helpers"


def cards_of(subject: Subject) -> ColumnElement[bool]:
    """Selects the helper cards of a person of the card index in the groups of the club.

    :param subject: The person.
    :return: Condition on ``PlanningPerson``.
    """
    memberships = select(Membership.id).where(Membership.user_id == subject.user_id)
    return and_(
        PlanningPerson.group_id.in_(select(Group.id).where(Group.account_id == subject.account_id)),
        or_(
            PlanningPerson.register_person_id == subject.person_id,
            PlanningPerson.former_register_person_id == subject.person_id,
            PlanningPerson.membership_id.in_(memberships)
            if subject.user_id is not None
            else false(),
        ),
    )


def _cards(db: Session, subject: Subject) -> list[PlanningPerson]:
    """Reads the helper cards of a person as they are now.

    :param db: Database session.
    :param subject: The person.
    :return: The cards of all groups of the club, in a fixed order.
    """
    return list(
        db.scalars(
            select(PlanningPerson)
            .where(cards_of(subject))
            .order_by(PlanningPerson.group_id, PlanningPerson.id)
            .execution_options(populate_existing=True)
        )
    )


def _filled(card: PlanningPerson) -> str:
    """Names a card with what is stored on it, not the values themselves.

    :param card: The card.
    :return: ``Bea Beispiel: Telefon, Notiz``.
    """
    name = " ".join(part for part in (card.first_name, card.last_name) if part)
    fields = ((_("Telefon"), card.phone), (_("E-Mail"), card.email), (_("Notiz"), card.note))
    filled = ", ".join(label for label, value in fields if value)
    return f"{name}: {filled}" if filled else name


def _find(db: Session, subject: Subject) -> Sequence[Found]:
    """Looks for the helper cards of a person.

    :param db: Database session.
    :param subject: The person.
    :return: The cards, named only for who may see the card index of the group.
    """
    cards = _cards(db, subject)
    mine = [card for card in cards if card.group_id == subject.group.id and subject.can(HELPERS)]
    return [
        Found(
            CARDS,
            len(cards),
            _(
                "Telefon, E-Mail und Notiz werden geleert. Name und Zuordnung bleiben, ebenso "
                "Notiz und Wünsche an Anfragen."
            ),
            removal=ngettext("Helferkarte ganz löschen", "Helferkarten ganz löschen", len(cards)),
            details=shown_details([_filled(card) for card in mine], len(cards)),
        )
    ]


def _clear(db: Session, subject: Subject, remove: Collection[str]) -> None:
    """Empties the helper cards of a person, or deletes them.

    :param db: Database session, the groups are locked.
    :param subject: The person.
    :param remove: With ``helpers`` the cards go altogether.
    """
    for card in _cards(db, subject):
        if CARDS in remove:
            delete_person(db, card)
            continue
        if card.register_person_id == subject.person_id:
            # The name came from the card index and stays; what is stored may be an older one
            group = db.get_one(Group, card.group_id)
            shown = register_data(db, group, [subject.person_id]).get(subject.person_id)
            if shown is not None:
                card.first_name = (shown.first_name or "")[:MAX_PERSON_NAME] or None
                card.last_name = shown.last_name[:MAX_PERSON_NAME] or card.last_name
        card.phone = card.email = card.note = None
        card.former_register_person_id = None
        # Numbers the card for the sync also when only what it showed of the card index goes
        card.updated_at = utc_now()
    db.flush()


def _counted(key: str, count: int) -> str:
    """Names a number of helper cards.

    :param key: ``helpers``.
    :param count: The number.
    :return: Text in the language of the request.
    """
    return ngettext("%(count)s Helferkarte", "%(count)s Helferkarten", count) % {"count": count}


ERASURE = ErasureSource(_find, _clear, _counted, removable=frozenset({CARDS}))


def _keep_person(
    connection: Connection, person_id: uuid.UUID | None, membership_ids: Collection[uuid.UUID]
) -> None:
    """Notes on the cards of a member which person of the card index they are.

    It does not become a link to the card index: the card goes on showing what is stored on it. No
    app gets to see the note, so the cards keep their change number.

    :param connection: Connection of the flush.
    :param person_id: The person, ``None`` empties the note.
    :param membership_ids: Memberships of the login.
    """
    connection.execute(
        update(PlanningPerson)
        .where(
            PlanningPerson.membership_id.in_(membership_ids),
            PlanningPerson.former_register_person_id.is_distinct_from(person_id),
        )
        # ``updated_at`` stays as well, nobody changed the card
        .values(former_register_person_id=person_id, updated_at=PlanningPerson.updated_at)
    )


on_lost_tie(_keep_person)
