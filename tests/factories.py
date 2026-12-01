# SPDX-License-Identifier: AGPL-3.0-or-later
"""Factories that create committed model objects with sensible test defaults."""

import uuid

from sqlalchemy.orm import Session

from tutti.groups.accounts import default_account
from tutti.groups.roles import (
    LEVEL_KEYS,
    create_standard_roles,
    set_standard_role,
    standard_role,
    standard_roles,
)
from tutti.models import (
    Account,
    Group,
    InventoryItem,
    Membership,
    Piece,
    Role,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    User,
)


def make_user(db: Session, name: str = "Max", *, is_admin: bool = False) -> User:
    """Creates a user with a unique subject and email address.

    :param db: Database session, committed at the end.
    :param name: Display name.
    :param is_admin: Whether the user is an OIDC admin.
    :return: The new user.
    """
    user = User(
        oidc_subject=f"sub-{uuid.uuid4()}",
        email=f"{uuid.uuid4()}@example.org",
        display_name=name,
        is_admin=is_admin,
    )
    db.add(user)
    db.commit()
    return user


def make_group(
    db: Session,
    slug: str = "musikverein",
    name: str | None = None,
    account: Account | None = None,
) -> Group:
    """Creates a group.

    :param db: Database session, committed at the end.
    :param slug: Slug of the group.
    :param name: Display name, derived from the slug when left out.
    :param account: Account of the group, the default account when left out.
    :return: The new group.
    """
    group = Group(
        slug=slug, name=name or slug.title(), account_id=(account or default_account(db)).id
    )
    db.add(group)
    db.flush()
    create_standard_roles(db, group)
    db.commit()
    return group


def add_member(
    db: Session,
    group: Group,
    user: User,
    role: Role = Role.MEMBER,
    *,
    extra_roles: tuple[str, ...] | None = None,
) -> Membership:
    """Adds a user to a group with the given level and further standard roles.

    :param db: Database session, committed at the end.
    :param group: Group to join.
    :param user: New member.
    :param role: Level in the group. App admins come from ``make_user(is_admin=True)``.
    :param extra_roles: Keys of further standard roles (``"board"``, ``"inventar"``). Left out,
        ``Role.EDITOR`` gets every standard role, so "editor" in a test means a member with all
        rights of the group; pass ``()`` for a Notenwart who only runs the score archive.
    :return: The membership.
    """
    membership = Membership(user_id=user.id, group_id=group.id)
    set_standard_role(db, membership, role)
    if extra_roles is None:
        extra_roles = tuple(standard_roles()) if role == Role.EDITOR else ()
    for key in extra_roles:
        if key not in LEVEL_KEYS:
            membership.roles.append(standard_role(db, group.id, key))
    db.add(membership)
    db.commit()
    return membership


def make_score_set(
    db: Session,
    group: Group,
    title: str = "Böhmischer Traum",
    *,
    composer: str | None = None,
    arranger: str | None = None,
    genre: str | None = None,
    archive_number: str | None = None,
    status: ScoreSetStatus = ScoreSetStatus.COMPLETE,
    piece: Piece | None = None,
) -> ScoreSet:
    """Creates a score set with a new piece or an existing one.

    :param db: Database session, committed at the end.
    :param group: Group owning the score set.
    :param title: Title of the new piece.
    :param composer: Composer of the new piece.
    :param arranger: Arranger of the new piece.
    :param genre: Genre of the new piece.
    :param archive_number: Archive number of the score set.
    :param status: Completeness of the score set.
    :param piece: Existing piece to use instead of a new one.
    :return: The new score set.
    """
    score_set = ScoreSet(
        group_id=group.id,
        piece=piece
        or Piece(
            account_id=group.account_id,
            title=title,
            composer=composer,
            arranger=arranger,
            genre=genre,
        ),
        archive_number=archive_number,
        status=status,
    )
    db.add(score_set)
    db.commit()
    return score_set


def make_setlist(
    db: Session, group: Group, name: str = "Frühjahrskonzert", **values: object
) -> Setlist:
    """Creates a concert setlist.

    :param db: Database session, committed at the end.
    :param group: Group owning the setlist.
    :param name: Name of the setlist.
    :param values: Further column values, for example ``status`` or ``share_token``.
    :return: The new setlist.
    """
    setlist = Setlist(group_id=group.id, name=name, kind=SetlistKind.CONCERT, **values)
    db.add(setlist)
    db.commit()
    return setlist


def add_piece_entry(db: Session, setlist: Setlist, score_set: ScoreSet) -> SetlistEntry:
    """Appends a piece to a setlist.

    :param db: Database session, committed at the end.
    :param setlist: Setlist to extend, refreshed afterwards.
    :param score_set: Score set of the piece.
    :return: The new entry.
    """
    entry = SetlistEntry(
        group_id=setlist.group_id,
        setlist_id=setlist.id,
        position=len(setlist.entries),
        kind=SetlistEntryKind.PIECE,
        score_set_id=score_set.id,
    )
    db.add(entry)
    db.commit()
    db.refresh(setlist)
    return entry


def add_heading_entry(db: Session, setlist: Setlist, text: str) -> SetlistEntry:
    """Appends a heading to a setlist.

    :param db: Database session, committed at the end.
    :param setlist: Setlist to extend, refreshed afterwards.
    :param text: Text of the heading.
    :return: The new entry.
    """
    entry = SetlistEntry(
        group_id=setlist.group_id,
        setlist_id=setlist.id,
        position=len(setlist.entries),
        kind=SetlistEntryKind.HEADING,
        text=text,
    )
    db.add(entry)
    db.commit()
    db.refresh(setlist)
    return entry


def make_inventory_item(
    db: Session,
    group: Group,
    name: str = "Tuba",
    *,
    area: str = "instrument",
    number: str | None = None,
    quantity: int = 1,
    details: dict[str, str] | None = None,
) -> InventoryItem:
    """Creates an inventory item through the service, so numbers and checks apply.

    :param db: Database session, committed at the end.
    :param group: Primary group of the item.
    :param name: Name of the item.
    :param area: Key of the area (``tutti.modules.inventar.types``).
    :param number: Inventory number; empty takes the next one of the area.
    :param quantity: Number of equal things.
    :param details: Extra fields of the area.
    :return: The new item.
    """
    from tutti.modules.inventar.service import ItemValues, create_item

    item = create_item(
        db,
        group,
        area,
        ItemValues(name=name, number=number, quantity=quantity, details=details or {}),
    )
    db.commit()
    return item
