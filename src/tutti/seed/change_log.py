# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the change log of a group (#1458): who changed something, where, and what is gone.

The rest of the demo is written in the name of the first member (``acting_as``) and without an
origin, like entries from before it was recorded. The last changes here have one each: on the web,
in the app and by the assistant, a new place in the settings, and a score set that was entered twice
and deleted again.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.history.actor import ACTOR_KEY, ORIGIN_KEY, set_actor
from tutti.models import Group, InventoryItem, Membership, Piece, ScoreSet, ScoreSetStatus, User
from tutti.models.history import EventOrigin
from tutti.seed.language import english
from tutti.seed.members import SUBJECT_PREFIX
from tutti.value_lists import LOCATION, extend_list


@contextmanager
def acting_as(
    db: Session,
    members: list[tuple[Membership, User]],
    index: int,
    origin: EventOrigin | None = None,
) -> Iterator[None]:
    """Writes the history of the block in the name of a member, as a request of theirs would.

    :param db: Database session.
    :param members: Memberships and users of the group.
    :param index: Position of the member; without one the history stays as it was.
    :param origin: Where the member works.
    :return: A context manager without value.
    """
    saved = {key: db.info.get(key) for key in (ACTOR_KEY, ORIGIN_KEY)}
    if index < len(members):
        set_actor(db, members[index][1])
        db.info[ORIGIN_KEY] = origin
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                db.info.pop(key, None)
            else:
                db.info[key] = value


def demo_members(db: Session, group: Group) -> list[tuple[Membership, User]]:
    """Loads the invented members of a group.

    :param db: Database session.
    :param group: A demo group.
    :return: Memberships and users in the order of ``members.MEMBERS``.
    """
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.group_id == group.id,
            User.oidc_subject.startswith(f"{SUBJECT_PREFIX}{group.slug}:"),
        )
    ).tuples()
    return sorted(rows, key=lambda row: int(row[1].oidc_subject.rpartition(":")[2]))


def seed_change_log(db: Session, group: Group) -> None:
    """Makes the last changes of a demo group.

    :param db: Database session, the caller commits.
    :param group: The new demo group, with all its data.
    """
    in_english = english(group)
    members = demo_members(db, group)
    score_sets = db.scalars(
        select(ScoreSet).where(ScoreSet.group_id == group.id).order_by(ScoreSet.archive_number)
    ).all()
    if len(score_sets) < 5:
        # A group without content has nothing to change
        return
    # What came before is written first, each flush below holds one change
    db.flush()
    cabinet = "Display cabinet" if in_english else "Vitrine"
    with acting_as(db, members, 0, EventOrigin.WEB):
        # Something without a history of its own: the list of places in the settings
        extend_list(db, group.id, LOCATION, "", [cabinet])
        db.flush()
        score_sets[1].storage_location = cabinet
        db.flush()
        twice = ScoreSet(
            group_id=group.id,
            piece=Piece(
                account_id=group.account_id,
                title="March, entered twice" if in_english else "Marsch, doppelt erfasst",
            ),
            archive_number="A-099",
            status=ScoreSetStatus.MISSING,
        )
        db.add(twice)
        db.flush()
    with acting_as(db, members, 1, EventOrigin.WEB):
        piece = twice.piece
        db.delete(twice)
        db.flush()
        db.delete(piece)
        db.flush()
    item = db.scalar(
        select(InventoryItem)
        .where(InventoryItem.group_id == group.id)
        .order_by(InventoryItem.number)
        .limit(1)
    )
    if item is not None:
        with acting_as(db, members, 1, EventOrigin.APP):
            item.location = "Rehearsal room, shelf 2" if in_english else "Probenraum, Regal 2"
            db.flush()
    with acting_as(db, members, 0, EventOrigin.ASSISTANT):
        score_sets[4].storage_location = "Cabinet 2, shelf 1" if in_english else "Schrank 2, Fach 1"
        db.flush()
