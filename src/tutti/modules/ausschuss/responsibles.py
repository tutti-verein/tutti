# SPDX-License-Identifier: AGPL-3.0-or-later
"""The members responsible for a rubric or a topic of the committee agenda (#842).

One or more members of the group can be responsible for a rubric and for a topic. The
responsibles of a rubric apply to all topics of that rubric, a topic may add its own, so the
effective responsibles of a topic are those of its rubric plus its own, each member once
(``effective_responsibles``). Both lists are written here and nowhere else: a change is
recorded in the history of the rubric or topic, and the topics concerned get a new change number
(``events.py``), so the offline sync of the app delivers the responsibles with the topic. Reading
many topics costs a fixed number of queries (``effective_responsibles_of``).
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    CommitteeRubric,
    CommitteeRubricResponsible,
    CommitteeTopic,
    CommitteeTopicResponsible,
    Group,
    Membership,
)
from tutti.modules.ausschuss.common import CommitteeError, membership_names
from tutti.modules.ausschuss.history import RUBRIC_KIND, TOPIC_KIND

# Most members one list takes, so a pasted list cannot make hundreds of rows
MAX_RESPONSIBLES = 50


@dataclass(frozen=True)
class Responsible:
    """A member who is responsible, as a list shows them.

    :param membership_id: The member in the group.
    :param name: Display name of the member.
    """

    membership_id: uuid.UUID
    name: str


def _checked(db: Session, group: Group, membership_ids: Iterable[uuid.UUID]) -> list[uuid.UUID]:
    """Checks that every member belongs to the group and drops doubles.

    :param db: Database session.
    :param group: Group of the committee.
    :param membership_ids: Entered members.
    :return: The members once each, in the order entered.
    :raises CommitteeError: when a member is not one of the group or the list is too long.
    """
    wanted = list(dict.fromkeys(membership_ids))
    if len(wanted) > MAX_RESPONSIBLES:
        raise CommitteeError(_("Es sind zu viele Personen eingetragen."), "membership_id")
    if wanted:
        found = set(
            db.scalars(
                select(Membership.id).where(
                    Membership.id.in_(wanted), Membership.group_id == group.id
                )
            )
        )
        if len(found) != len(wanted):
            raise CommitteeError(_("Dieses Mitglied gehört nicht zur Gruppe."), "membership_id")
    return wanted


def _sorted(rows: Iterable[tuple[uuid.UUID, str]]) -> list[Responsible]:
    """Orders members by name, then id, so lists and histories are stable.

    :param rows: Membership id and display name.
    :return: The responsibles.
    """
    return [
        Responsible(membership_id, name)
        for membership_id, name in sorted(rows, key=lambda row: (row[1].casefold(), row[0]))
    ]


def rubric_responsibles_of(
    db: Session, rubrics: Sequence[CommitteeRubric]
) -> dict[uuid.UUID, list[Responsible]]:
    """Reads the members responsible for several rubrics with a fixed number of queries.

    :param db: Database session.
    :param rubrics: The rubrics.
    :return: The responsibles by rubric id, by name; a rubric without any maps to an empty list.
    """
    found: dict[uuid.UUID, list[Responsible]] = {rubric.id: [] for rubric in rubrics}
    return _read(db, found, CommitteeRubricResponsible, CommitteeRubricResponsible.rubric_id)


def topic_responsibles_of(
    db: Session, topics: Sequence[CommitteeTopic]
) -> dict[uuid.UUID, list[Responsible]]:
    """Reads the members responsible for several topics themselves, without those of the rubric.

    :param db: Database session.
    :param topics: The topics.
    :return: The responsibles by topic id, by name; a topic without any maps to an empty list.
    """
    found: dict[uuid.UUID, list[Responsible]] = {topic.id: [] for topic in topics}
    return _read(db, found, CommitteeTopicResponsible, CommitteeTopicResponsible.topic_id)


def _read(
    db: Session,
    found: dict[uuid.UUID, list[Responsible]],
    table: type,
    parent_column: object,
) -> dict[uuid.UUID, list[Responsible]]:
    """Fills the responsibles of parents from one of the two tables.

    :param db: Database session.
    :param found: Parent ids mapped to empty lists, filled in place.
    :param table: ``CommitteeRubricResponsible`` or ``CommitteeTopicResponsible``.
    :param parent_column: Its ``rubric_id`` or ``topic_id`` column.
    :return: ``found``.
    """
    if not found:
        return found
    rows = db.execute(select(parent_column, table.membership_id).where(parent_column.in_(found)))
    pairs = [(parent_id, membership_id) for parent_id, membership_id in rows.tuples()]
    names = membership_names(db, (membership_id for _parent, membership_id in pairs))
    grouped: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}
    for parent_id, membership_id in pairs:
        if membership_id in names:
            grouped.setdefault(parent_id, []).append((membership_id, names[membership_id]))
    for parent_id, entries in grouped.items():
        found[parent_id] = _sorted(entries)
    return found


def effective_responsibles_of(
    db: Session, topics: Sequence[CommitteeTopic]
) -> dict[uuid.UUID, list[Responsible]]:
    """Reads the effective responsibles of several topics: those of the rubric plus their own.

    :param db: Database session.
    :param topics: The topics.
    :return: The members by topic id, each once, by name; a topic without any maps to an empty
        list.
    """
    return responsibles_split(db, topics)[1]


def responsibles_split(
    db: Session, topics: Sequence[CommitteeTopic]
) -> tuple[dict[uuid.UUID, list[Responsible]], dict[uuid.UUID, list[Responsible]]]:
    """Reads the own and the effective responsibles of several topics with one set of queries.

    :param db: Database session.
    :param topics: The topics.
    :return: ``(own, effective)``, each by topic id: the topics' own responsibles, and those
        plus the ones of the rubric (each member once, by name).
    """
    own = topic_responsibles_of(db, topics)
    rubric_ids = {topic.rubric_id for topic in topics if topic.rubric_id is not None}
    from_rubric = _read(
        db,
        {rubric_id: [] for rubric_id in rubric_ids},
        CommitteeRubricResponsible,
        CommitteeRubricResponsible.rubric_id,
    )
    result: dict[uuid.UUID, list[Responsible]] = {}
    for topic in topics:
        merged = {
            each.membership_id: each
            for each in (*from_rubric.get(topic.rubric_id, []), *own[topic.id])
        }
        result[topic.id] = _sorted((each.membership_id, each.name) for each in merged.values())
    return own, result


def effective_responsibles(db: Session, topic: CommitteeTopic) -> list[Responsible]:
    """Reads the members responsible for one topic: those of its rubric plus its own.

    :param db: Database session.
    :param topic: The topic.
    :return: The members, each once, by name.
    """
    return effective_responsibles_of(db, [topic])[topic.id]


def _set(
    db: Session,
    group: Group,
    parent: CommitteeRubric | CommitteeTopic,
    table: type,
    parent_column: object,
    kind: str,
    membership_ids: Iterable[uuid.UUID],
) -> bool:
    """Makes the responsibles of a rubric or topic match the entered members.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param parent: The rubric or topic.
    :param table: ``CommitteeRubricResponsible`` or ``CommitteeTopicResponsible``.
    :param parent_column: Its ``rubric_id`` or ``topic_id`` column.
    :param kind: History kind of the parent.
    :param membership_ids: The members now responsible, doubles count once.
    :return: Whether anything changed.
    :raises CommitteeError: when a member is not one of the group or the list is too long.
    """
    wanted = _checked(db, group, membership_ids)
    rows = list(db.scalars(select(table).where(parent_column == parent.id)))
    before = {row.membership_id for row in rows}
    if before == set(wanted):
        return False
    for row in rows:
        if row.membership_id not in wanted:
            db.delete(row)
    parent_field = parent_column.key
    for membership_id in wanted:
        if membership_id not in before:
            db.add(
                table(
                    id=uuid.uuid4(),
                    group_id=group.id,
                    membership_id=membership_id,
                    **{parent_field: parent.id},
                )
            )
    db.flush()
    names_before = sorted(membership_names(db, before).values(), key=str.casefold)
    names_after = sorted(membership_names(db, wanted).values(), key=str.casefold)
    record_event(
        db,
        group_id=group.id,
        kind=kind,
        object_id=parent.id,
        event="responsibles",
        data={"responsibles": [names_before, names_after]},
    )
    return True


def set_rubric_responsibles(
    db: Session, group: Group, rubric: CommitteeRubric, membership_ids: Iterable[uuid.UUID]
) -> bool:
    """Sets the members responsible for a rubric, and with it for all its topics.

    The topics of the rubric get a new change number so the app learns of it.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param rubric: The rubric, loaded with ``loading.rubric_in_group``.
    :param membership_ids: The members now responsible; none empties the list.
    :return: Whether anything changed.
    :raises CommitteeError: when a member is not one of the group or the list is too long.
    """
    return _set(
        db,
        group,
        rubric,
        CommitteeRubricResponsible,
        CommitteeRubricResponsible.rubric_id,
        RUBRIC_KIND,
        membership_ids,
    )


def set_topic_responsibles(
    db: Session, group: Group, topic: CommitteeTopic, membership_ids: Iterable[uuid.UUID]
) -> bool:
    """Sets the members responsible for a topic in addition to those of its rubric.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param topic: The topic, loaded with ``loading.topic_in_group``.
    :param membership_ids: The members now responsible; none empties the list.
    :return: Whether anything changed.
    :raises CommitteeError: when a member is not one of the group or the list is too long.
    """
    return _set(
        db,
        group,
        topic,
        CommitteeTopicResponsible,
        CommitteeTopicResponsible.topic_id,
        TOPIC_KIND,
        membership_ids,
    )
