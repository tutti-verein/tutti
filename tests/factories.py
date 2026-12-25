# SPDX-License-Identifier: AGPL-3.0-or-later
"""Factories that create committed model objects with sensible test defaults."""

import uuid
from datetime import date, time

from sqlalchemy import delete, select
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
    AccountUsage,
    Group,
    InventoryCategory,
    InventoryItem,
    Membership,
    Piece,
    PlanningProject,
    PlanningTask,
    Role,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    UsageDaily,
    UsageEvent,
    User,
)
from tutti.modules.noten.setlists.types import setlist_types


def forget_usage(db: Session) -> None:
    """Empties the counters of storage and use after a test with sessions that really commit.

    They belong to the account, which stays, so they do not go with the group a test deletes. A
    later test of the same worker would count them as its own (#1306).

    :param db: Database session, committed at the end.
    """
    for counter in (UsageEvent, UsageDaily, AccountUsage):
        db.execute(delete(counter))
    db.commit()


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
    """Creates an event setlist of the first type of the group (Konzert).

    :param db: Database session, committed at the end.
    :param group: Group owning the setlist.
    :param name: Name of the setlist.
    :param values: Further column values, for example ``status`` or ``share_token``.
    :return: The new setlist.
    """
    values.setdefault("type", setlist_types(db, group)[0])
    setlist = Setlist(group_id=group.id, name=name, kind=SetlistKind.EVENT, **values)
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

    Like a seed it never refuses a size or colour outside a list (``extend_lists``, #485).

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
        extend_lists=True,
    )
    db.commit()
    return item


def list_values(
    db: Session,
    group: Group,
    *,
    area: str = "instrument",
    manufacturer: str | None = None,
    model: str | None = None,
    location: str | None = None,
    shop: str | None = None,
) -> None:
    """Puts values on the lists of makers, models, locations and shops of a group (#490).

    Forms and the API refuse values outside these lists, so a test that sends a maker, location
    or shop names it here first.

    :param db: Database session, committed at the end.
    :param group: The group whose lists grow.
    :param area: Key of the area the maker and model belong to.
    :param manufacturer: Maker to add.
    :param model: Model to add under the maker (needs ``manufacturer``).
    :param location: Location to add.
    :param shop: Shop to add.
    """
    from tutti.value_lists import (
        LOCATION,
        MANUFACTURER,
        MODEL,
        SHOP,
        extend_list,
        model_scope,
    )

    if manufacturer:
        extend_list(db, group.id, MANUFACTURER, area, [manufacturer])
        if model:
            extend_list(db, group.id, MODEL, model_scope(area, manufacturer), [model])
    if location:
        extend_list(db, group.id, LOCATION, "", [location])
    if shop:
        extend_list(db, group.id, SHOP, "", [shop])
    db.commit()


def inspect_item(
    db: Session,
    item: InventoryItem,
    *,
    intervals: tuple[int, ...] = (1, 3, 6, 12, 24),
    kinds: tuple[str, ...] = (),
    default: int | None = None,
) -> InventoryCategory:
    """Puts an item into a category that inspects its items (#488), so intervals apply to it.

    An item without category gets the category "Geprüft" of its group and area (created once);
    the lists of the category gain the intervals and kinds given and the interval of the item.

    :param db: Database session, committed at the end.
    :param item: The item.
    :param intervals: Intervals in months the category lists.
    :param kinds: Kinds of inspection the category lists.
    :param default: Default interval of the category, ``None`` keeps it.
    :return: The category of the item.
    """
    category = item.category
    if category is None:
        category = db.scalar(
            select(InventoryCategory).where(
                InventoryCategory.group_id == item.group_id,
                InventoryCategory.area == item.area,
                InventoryCategory.name == "Geprüft",
            )
        )
    if category is None:
        category = InventoryCategory(
            id=uuid.uuid4(),
            group_id=item.group_id,
            area=item.area,
            name="Geprüft",
            number_prefix="GP",
        )
        db.add(category)
    listed = set(category.check_intervals or []) | set(intervals)
    if item.check_interval_months is not None:
        listed.add(item.check_interval_months)
    if default is not None:
        listed.add(default)
        category.check_interval_months = default
    category.check_intervals = sorted(listed)
    category.check_kinds = [*(category.check_kinds or []), *kinds]
    item.category = category
    db.commit()
    return category


def make_project(
    db: Session,
    group: Group,
    name: str = "Sommerfest",
    *,
    kind: str = "event",
    event_starts_on: date | None = None,
    status: str = "planning",
) -> PlanningProject:
    """Creates a planning project through the service (#442), so checks and history apply.

    :param db: Database session, committed at the end.
    :param group: Group of the project.
    :param name: Name of the project.
    :param kind: ``event`` or ``project``.
    :param event_starts_on: Day of the event, only for an event.
    :param status: Status of the project.
    :return: The new project.
    """
    from tutti.models import ProjectKind, ProjectStatus
    from tutti.modules.organisation.service import ProjectValues, create_project

    project = create_project(
        db,
        group,
        ProjectValues(
            name=name,
            kind=ProjectKind(kind),
            event_starts_on=event_starts_on,
            status=ProjectStatus(status),
        ),
    )
    db.commit()
    return project


def make_task(
    db: Session,
    project: PlanningProject,
    title: str = "Getränke bestellen",
    *,
    assignee_membership_id: uuid.UUID | None = None,
    assignee_name: str | None = None,
    due_on: date | None = None,
    due_time: time | None = None,
) -> PlanningTask:
    """Creates an open task of a project through the service (#442).

    :param db: Database session, committed at the end.
    :param project: The project.
    :param title: Title of the task.
    :param assignee_membership_id: Responsible member, or none.
    :param assignee_name: Responsible person without an account, or none.
    :param due_on: Due day.
    :param due_time: Due time of day on a quarter of an hour.
    :return: The new task.
    """
    from tutti.modules.organisation.service import Person, TaskValues, create_task

    group = db.get(Group, project.group_id)
    task = create_task(
        db,
        group,
        project,
        TaskValues(
            title=title,
            assignee=Person(membership_id=assignee_membership_id, name=assignee_name),
            due_on=due_on,
            due_time=due_time,
        ),
    )
    db.commit()
    return task


def make_rubric(db: Session, group: Group, name: str = "Vorstand", position: int = 0):  # noqa: ANN201
    """Creates a rubric of the committee agenda (#592).

    :param db: Database session, committed at the end.
    :param group: Group of the committee.
    :param name: Name of the rubric.
    :param position: Place in the order of rubrics.
    :return: The new rubric.
    """
    from tutti.models import CommitteeRubric

    rubric = CommitteeRubric(group_id=group.id, name=name, position=position)
    db.add(rubric)
    db.commit()
    return rubric


def make_template(  # noqa: ANN201
    db: Session,
    group: Group,
    rubrics: tuple = (),
    *,
    name: str = "Ausschusssitzung",
    title: str | None = "Ausschusssitzung",
    location: str | None = "Probelokal",
    starts_at: time | None = time(19, 30),
    ends_at: time | None = None,
    presets: dict | None = None,
    blocks: dict | None = None,
):
    """Creates a committee meeting template with sections in the order of the rubrics (#592).

    :param db: Database session, committed at the end.
    :param group: Group of the committee.
    :param rubrics: Rubrics the template lists, in order.
    :param name: Name of the template.
    :param title: Title of meetings made from it.
    :param location: Place of meetings made from it.
    :param starts_at: Start of meetings made from it.
    :param ends_at: End of meetings made from it.
    :param presets: Text preset by rubric id.
    :param blocks: Building blocks (list of text) by rubric id.
    :return: The new template.
    """
    from tutti.models import CommitteeTemplate, CommitteeTemplateSection

    template = CommitteeTemplate(
        group_id=group.id,
        name=name,
        title=title,
        location=location,
        starts_at=starts_at,
        ends_at=ends_at,
    )
    db.add(template)
    db.flush()
    for position, rubric in enumerate(rubrics):
        db.add(
            CommitteeTemplateSection(
                group_id=group.id,
                template_id=template.id,
                rubric_id=rubric.id,
                position=position,
                preset=(presets or {}).get(rubric.id),
                blocks=list((blocks or {}).get(rubric.id, [])),
            )
        )
    db.commit()
    return template


def make_committee_meeting(  # noqa: ANN201
    db: Session,
    group: Group,
    day: date = date(2027, 5, 12),
    *,
    title: str = "Ausschusssitzung",
    template=None,  # noqa: ANN001
):
    """Creates a committee meeting through the service (#592), so checks and history apply.

    :param db: Database session, committed at the end.
    :param group: Group of the committee.
    :param day: Day of the meeting.
    :param title: Title of the meeting.
    :param template: Template whose sections the meeting gets, or none.
    :return: The new meeting, status ``planned``.
    """
    from tutti.modules.ausschuss.meetings import MeetingValues, create_meeting

    meeting = create_meeting(db, group, MeetingValues(day=day, title=title), template)
    db.commit()
    return meeting


def make_committee_section(db: Session, group: Group, meeting, name: str = "Vorstand"):  # noqa: ANN001, ANN201
    """Adds a section with a name of its own to a committee meeting (#592).

    :param db: Database session, committed at the end.
    :param group: Group of the committee.
    :param meeting: The meeting.
    :param name: Name of the section.
    :return: The new section.
    """
    from tutti.modules.ausschuss.meetings import add_section

    section = add_section(db, group, meeting, name=name)
    db.commit()
    return section


def make_committee_item(  # noqa: ANN201
    db: Session,
    group: Group,
    section,  # noqa: ANN001
    title: str = "Neues Probenlokal",
    *,
    confidential: bool = False,
):
    """Adds an agenda item to a section through the service (#592).

    :param db: Database session, committed at the end.
    :param group: Group of the committee.
    :param section: The section.
    :param title: Title of the item.
    :param confidential: Whether the item is confidential.
    :return: The new item.
    """
    from tutti.modules.ausschuss.items import ItemValues, create_item

    item = create_item(db, group, section, ItemValues(title=title, confidential=confidential))
    db.commit()
    return item


def make_committee_topic(  # noqa: ANN201
    db: Session, group: Group, title: str = "Jugendkonzert", *, confidential: bool = False
):
    """Puts a topic into the committee topic store through the service (#592).

    :param db: Database session, committed at the end.
    :param group: Group of the committee.
    :param title: Title of the topic.
    :param confidential: Whether the topic is confidential.
    :return: The new topic, status ``requested``.
    """
    from tutti.modules.ausschuss.topics import TopicValues, create_topic

    topic = create_topic(db, group, TopicValues(title=title, confidential=confidential))
    db.commit()
    return topic
