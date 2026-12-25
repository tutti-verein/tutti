# SPDX-License-Identifier: AGPL-3.0-or-later
"""Relations between the people of the card index (#716): kinds, adding, removing, external people.

A relation is stored once as "A is <name> of B" (``RegisterRelation``); the kinds are a value list
of the club (``ValueKind.RELATION``) whose values carry the name and the name from the other side.
Every sheet shows the relations of its person with the label that fits that side: the sheet of B
shows "<name>: A", the sheet of A "<reverse name>: B". A kind with an empty reverse name reads the
same from both sides (spouse, siblings). A kind flagged ``guardian`` makes A the guardian of B,
see ``access.maintainable_people``.

Someone outside the club (a parent of a child who plays, an account holder) is entered as a person
with the status "Extern" (``create_external``). The relation and the person are kept apart on
purpose: removing the relation leaves the person in the card index. Adding or removing a relation
writes an event to the history of both people (only the fact, ``history.py``). Nothing here
commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import lock_row
from tutti.error_codes import coded
from tutti.groups.account_lock import stay_in_account
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    RegisterPerson,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.people import (
    RegisterPersonError,
    create_person,
    display_name,
    find_person,
)
from tutti.modules.mitglieder.register import running_on

# Name of the status for people outside the club when a club has none yet
EXTERNAL_NAME = "Extern"

# Which name of a kind a sheet shows for the other person: the name (the other person is A) or
# the reverse name (the other person is B)
Side = Literal["name", "reverse"]
SIDES: tuple[Side, ...] = ("name", "reverse")
# Most relations of one person; a guard against runaway scripts, far above any family
MAX_RELATIONS = 100


class RelationError(ValueError):
    """A change of a relation that is refused; the message is meant for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown person, relation or kind), ``409`` (relation exists) or
            ``422`` (wrong input).
        :param field: Field of the request the message belongs to, ``None`` when it is about none.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class RelationOption:
    """One entry of the choice "who is the other person to this one".

    :param kind_id: The relation kind.
    :param side: ``name`` or ``reverse``: which name of the kind the sheet shows for the other.
    :param label: The text to choose.
    """

    kind_id: uuid.UUID
    side: Side
    label: str

    @property
    def key(self) -> str:
        """Builds the form value of the option.

        :return: ``<kind id>:<side>``.
        """
        return f"{self.kind_id}:{self.side}"


@dataclass(frozen=True)
class RelationRow:
    """A relation as the sheet of one person shows it.

    :param id: Id of the stored relation.
    :param kind_id: The relation kind.
    :param label: What the other person is to the person of the sheet ("Elternteil").
    :param other_id: The other person.
    :param other_name: Name of the other person.
    :param other_number: Member number of the other person.
    :param other_external: Whether the other person has the status "Extern".
    :param guardian: Whether the other person is guardian of the person of the sheet.
    """

    id: uuid.UUID
    kind_id: uuid.UUID
    label: str
    other_id: uuid.UUID
    other_name: str
    other_number: str
    other_external: bool
    guardian: bool


def relation_options(db: Session, account_id: uuid.UUID) -> list[RelationOption]:
    """Lists what can be chosen when adding a relation: both names of every kind not archived.

    :param db: Database session.
    :param account_id: The club.
    :return: Options in the order of the list; a kind without a reverse name appears once.
    """
    options: list[RelationOption] = []
    kinds = db.scalars(
        select(RegisterValue)
        .where(
            RegisterValue.account_id == account_id,
            RegisterValue.kind == ValueKind.RELATION,
            RegisterValue.archived.is_(False),
        )
        .order_by(RegisterValue.position, RegisterValue.name)
    )
    for kind in kinds:
        options.append(RelationOption(kind.id, "name", kind.name))
        if kind.reverse_name and kind.reverse_name != kind.name:
            options.append(RelationOption(kind.id, "reverse", kind.reverse_name))
    return options


def _external_ids(db: Session, person_ids: Iterable[uuid.UUID], on: date) -> set[uuid.UUID]:
    """Finds the people whose running statuses are all "Extern".

    :param db: Database session.
    :param person_ids: People to look at.
    :param on: The day.
    :return: Ids of the external ones.
    """
    ids = list(person_ids)
    if not ids:
        return set()
    rows = db.execute(
        select(RegisterStatusPeriod.person_id, RegisterValue.meaning)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(RegisterStatusPeriod.person_id.in_(ids), running_on(RegisterStatusPeriod, on))
    )
    seen: dict[uuid.UUID, list[bool]] = {}
    for person_id, meaning in rows:
        seen.setdefault(person_id, []).append(meaning == StatusMeaning.EXTERNAL)
    return {person_id for person_id, flags in seen.items() if all(flags)}


def list_relations(db: Session, person: RegisterPerson) -> list[RelationRow]:
    """Lists the relations of a person with the label that fits their side.

    One query for the relations with the kind and the other person, one for the status of the
    other people.

    :param db: Database session.
    :param person: The person of the sheet.
    :return: Rows ordered by kind position, then by the name of the other person.
    """
    rows = db.execute(
        select(RegisterRelation, RegisterValue, RegisterPerson)
        .join(RegisterValue, RegisterValue.id == RegisterRelation.kind_value_id)
        .join(
            RegisterPerson,
            or_(
                and_(
                    RegisterRelation.person_a_id == person.id,
                    RegisterPerson.id == RegisterRelation.person_b_id,
                ),
                and_(
                    RegisterRelation.person_b_id == person.id,
                    RegisterPerson.id == RegisterRelation.person_a_id,
                ),
            ),
        )
        .where(
            or_(
                RegisterRelation.person_a_id == person.id, RegisterRelation.person_b_id == person.id
            )
        )
        .order_by(RegisterValue.position, RegisterPerson.last_name, RegisterPerson.first_name)
    ).all()
    external = _external_ids(db, (other.id for _rel, _kind, other in rows), today())
    result = []
    for relation, kind, other in rows:
        # This person is B: the other is A and is called by the name of the kind
        other_is_a = relation.person_b_id == person.id
        label = kind.name if other_is_a else (kind.reverse_name or kind.name)
        result.append(
            RelationRow(
                id=relation.id,
                kind_id=kind.id,
                label=label,
                other_id=other.id,
                other_name=display_name(other) or other.member_number,
                other_number=other.member_number,
                other_external=other.id in external,
                guardian=kind.guardian and other_is_a,
            )
        )
    return result


def _kind(db: Session, account_id: uuid.UUID, kind_id: uuid.UUID) -> RegisterValue:
    """Loads a relation kind of the club that may still be chosen.

    :param db: Database session.
    :param account_id: The club.
    :param kind_id: Id of the kind.
    :return: The kind.
    :raises RelationError: 404 for a value of another club or of another list, 422 for an
        archived kind.
    """
    kind = db.get(RegisterValue, kind_id)
    if kind is None or kind.account_id != account_id or kind.kind != ValueKind.RELATION:
        raise RelationError("", 404)
    if kind.archived:
        raise coded(
            RelationError(_("Diese Beziehungsart ist archiviert."), 422, field="kind_id"),
            "archived",
        )
    return kind


def add_relation(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    other: RegisterPerson,
    kind_id: uuid.UUID,
    side: Side = "name",
) -> RegisterRelation:
    """Adds a relation between the person of the sheet and another one.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person of the sheet.
    :param other: The other person, of the same club.
    :param kind_id: The relation kind.
    :param side: ``name``: the other person is called by the name of the kind on this sheet (the
        other is person A); ``reverse``: by the reverse name (this person is A).
    :return: The stored relation.
    :raises RelationError: 422 for the same person twice, an unknown side or an archived kind or
        too many relations, 404 for another club's person or kind, 409 when the relation exists.
    """
    if side not in SIDES:
        raise RelationError(_("Unbekannte Seite der Beziehung."), 422, field="label")
    if other.account_id != person.account_id:
        raise RelationError("", 404)
    if other.id == person.id:
        raise RelationError(
            _("Eine Person kann nicht mit sich selbst verbunden werden."), 422, field="other_id"
        )
    kind = _kind(db, person.account_id, kind_id)
    if side == "reverse" and not kind.reverse_name:
        # A kind that reads the same from both sides has only one way to be entered
        side = "name"
    person_a, person_b = (other, person) if side == "name" else (person, other)
    twin = [(person_a.id, person_b.id)]
    if not kind.reverse_name or kind.reverse_name == kind.name:
        # Symmetric: "A and B are siblings" is the same as "B and A are siblings"
        twin.append((person_b.id, person_a.id))
    taken = db.scalar(
        select(RegisterRelation.id).where(
            RegisterRelation.kind_value_id == kind.id,
            or_(
                *(
                    and_(RegisterRelation.person_a_id == a, RegisterRelation.person_b_id == b)
                    for a, b in twin
                )
            ),
        )
    )
    if taken is not None:
        raise RelationError(
            _("Diese Beziehung gibt es schon."), 409, field="other_id", api_code="already_exists"
        )
    count = len(list_relations(db, person))
    if count >= MAX_RELATIONS:
        raise coded(
            RelationError(
                _("Höchstens %(max)d Beziehungen je Person.") % {"max": MAX_RELATIONS}, 422
            ),
            "limit_reached",
        )
    relation = RegisterRelation(
        account_id=person.account_id,
        person_a_id=person_a.id,
        kind_value_id=kind.id,
        person_b_id=person_b.id,
        created_by_id=ctx.user.id,
    )
    try:
        with db.begin_nested():
            db.add(relation)
    except IntegrityError as error:
        raise RelationError(
            _("Diese Beziehung gibt es schon."), 409, field="other_id", api_code="already_exists"
        ) from error
    _record(db, ctx, person, other)
    return relation


def remove_relation(
    db: Session, ctx: GroupContext, person: RegisterPerson, relation_id: uuid.UUID
) -> None:
    """Removes a relation of a person; the other person stays in the card index.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person of the sheet.
    :param relation_id: Id of the relation.
    :raises RelationError: 404 for an unknown relation or one that does not involve the person.
    """
    relation = db.get(RegisterRelation, relation_id)
    if relation is None or person.id not in (relation.person_a_id, relation.person_b_id):
        raise RelationError("", 404)
    other_id = relation.person_b_id if relation.person_a_id == person.id else relation.person_a_id
    other = db.get(RegisterPerson, other_id)
    db.delete(relation)
    db.flush()
    if other is not None:
        _record(db, ctx, person, other)


def _record(db: Session, ctx: GroupContext, person: RegisterPerson, other: RegisterPerson) -> None:
    """Writes the history event of a changed relation to both people (the fact only).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person of the sheet.
    :param other: The other person.
    """
    for each in (person, other):
        record_event(
            db,
            group_id=ctx.group.id,
            kind=PERSON_KIND,
            object_id=each.id,
            event="updated",
            data={"relations": [None, None]},
        )


def ensure_external_status(db: Session, account_id: uuid.UUID) -> RegisterValue:
    """Finds the status of the club for people who are no members, adding one when it is missing.

    Only the meaning counts (#1066): a status that is called "Extern" but means something else
    would make a parent a member. Then the new one gets a free name such as "Extern (2)".

    :param db: Database session; flushed when a value is added.
    :param account_id: The club.
    :return: The value (also an archived one is returned: what the club made of it stays).
    """
    statuses = list(
        db.scalars(
            select(RegisterValue)
            .where(RegisterValue.account_id == account_id, RegisterValue.kind == ValueKind.STATUS)
            .order_by(RegisterValue.archived, RegisterValue.position)
        )
    )
    for status in statuses:
        if status.meaning == StatusMeaning.EXTERNAL:
            return status
    taken = {status.name.lower() for status in statuses}
    name = EXTERNAL_NAME
    number = 2
    while name.lower() in taken:
        name = f"{EXTERNAL_NAME} ({number})"
        number += 1
    value = RegisterValue(
        account_id=account_id,
        kind=ValueKind.STATUS,
        name=name,
        meaning=StatusMeaning.EXTERNAL,
        position=max((status.position + 1 for status in statuses), default=0),
    )
    db.add(value)
    db.flush()
    return value


# What ``create_external`` calls the fields of ``create_person``; a refused status is nothing the
# caller has chosen
EXTERNAL_FIELDS = {
    "first_name": "first_name",
    "last_name": "last_name",
    "contacts.0.kind": "contact_kind",
    "contacts.0.value": "contact_value",
}


def create_external(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    first_name: str,
    last_name: str,
    *,
    contact_kind: str = "",
    contact_value: str = "",
) -> RegisterPerson:
    """Creates a person outside the club with the status "Extern", for a relation of a person.

    The person gets no membership and counts in no figure of members (``register.member_count``).
    The status period starts today without counting for the honours.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person the new one is related to. Locked first: the relation refers to them
        once the new person has the account (#1247).
    :param first_name: First name.
    :param last_name: Last name; one of the two names is needed.
    :param contact_kind: ``phone``, ``mobile``, ``fax`` or ``email`` of the one contact, empty for
        none.
    :param contact_value: The number or address, empty for none.
    :return: The new person.
    :raises RegisterPersonError: 422 for a missing name or a bad contact, its field is the name of
        the parameter.
    :raises ObjectDeletedError: when somebody deleted the person meanwhile.
    """
    stay_in_account(db, person.account_id)
    lock_row(db, person)
    status = ensure_external_status(db, account_scope(ctx))
    contacts = []
    if contact_value.strip():
        contacts.append({"kind": contact_kind or "phone", "value": contact_value})
    try:
        return create_person(
            db,
            ctx,
            {"first_name": first_name, "last_name": last_name},
            contacts=contacts,
            initial_status_id=status.id,
            confirm_duplicate=True,
        )
    except RegisterPersonError as error:
        error.field = EXTERNAL_FIELDS.get(error.field or "")
        raise


def find_other(db: Session, ctx: GroupContext, other_id: uuid.UUID) -> RegisterPerson:
    """Loads the other person of a relation from the club of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param other_id: Id of the person.
    :return: The person.
    :raises RelationError: 404 for an unknown person or one of another club.
    """
    try:
        return find_person(db, account_scope(ctx), other_id)
    except RegisterPersonError as error:
        raise RelationError("", 404) from error


def search_people(
    db: Session, account_id: uuid.UUID, text: str, exclude_id: uuid.UUID, limit: int = 20
) -> list[RegisterPerson]:
    """Finds people of the club by name or member number, for the choice in the modal.

    Somebody whose data were erased is not offered (#1152).

    :param db: Database session.
    :param account_id: The club.
    :param text: Words that must all appear in a name or the number.
    :param exclude_id: The person of the sheet, never offered.
    :param limit: Most hits.
    :return: People ordered by last and first name; none for an empty text.
    """
    words = text.split()
    if not words:
        return []
    query = select(RegisterPerson).where(
        RegisterPerson.account_id == account_id,
        RegisterPerson.id != exclude_id,
        RegisterPerson.erased_on.is_(None),
    )
    for word in words:
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.where(
            or_(
                RegisterPerson.first_name.ilike(pattern, escape="\\"),
                RegisterPerson.last_name.ilike(pattern, escape="\\"),
                RegisterPerson.member_number.ilike(pattern, escape="\\"),
            )
        )
    return list(
        db.scalars(query.order_by(RegisterPerson.last_name, RegisterPerson.first_name).limit(limit))
    )
