# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for agenda items and the topic store of the committee (#592).

Version conflict, moving, postponing, scheduling topics, text presets. Groups, names and dates
are invented.
"""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_rubric,
    make_template,
)
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeTopic,
    Group,
    ItemOutcome,
    ObjectEvent,
    TopicStatus,
)
from tutti.modules.ausschuss.common import CommitteeError, ItemConflict
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.items import (
    ItemValues,
    create_item,
    defer_item,
    delete_item,
    move_item,
    schedule_topic,
    set_item_outcome,
    update_item,
)
from tutti.modules.ausschuss.loading import item_in_group, topic_in_group
from tutti.modules.ausschuss.meetings import MeetingValues, create_meeting
from tutti.modules.ausschuss.topics import (
    TopicValues,
    create_topic,
    delete_topic,
    set_topic_status,
    update_topic,
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def other_group(db_session: Session) -> Group:
    """Creates a second group ``nachbar``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "nachbar")


def test_every_change_counts_the_version_up(db_session: Session, group: Group) -> None:
    """A new item has version 0, a change raises it, an equal save does not."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = make_committee_item(db_session, group, section)

    update_item(db_session, group, item, ItemValues(title="Anderer Titel"), 0)
    update_item(db_session, group, item, ItemValues(title="Anderer Titel"), 1)

    assert item.version == 1


def test_stale_version_raises_conflict_with_current_item(db_session: Session, group: Group) -> None:
    """Two writers: the second, who saw version 0, gets the conflict and the item as it is now."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = make_committee_item(db_session, group, section)
    update_item(db_session, group, item, ItemValues(title="Von Anna", result="Zugesagt"), 0)

    with pytest.raises(ItemConflict) as raised:
        update_item(db_session, group, item, ItemValues(title="Von Ben"), 0)

    assert raised.value.field == "version"
    assert raised.value.item.title == "Von Anna"
    assert item.title == "Von Anna"


def test_no_version_skips_the_check(db_session: Session, group: Group) -> None:
    """The caller may leave the version out (API without one)."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = make_committee_item(db_session, group, section)
    update_item(db_session, group, item, ItemValues(title="Eins"), 0)

    update_item(db_session, group, item, ItemValues(title="Zwei"), None)

    assert (item.title, item.version) == ("Zwei", 2)


def test_conflict_leaves_the_other_actions_checked_too(db_session: Session, group: Group) -> None:
    """Outcome, move and delete check the version as well."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section)
    update_item(db_session, group, item, ItemValues(title="Neu"), 0)

    with pytest.raises(ItemConflict):
        set_item_outcome(db_session, item, ItemOutcome.DONE, 0)
    with pytest.raises(ItemConflict):
        move_item(db_session, item, section, 0, 0)
    with pytest.raises(ItemConflict):
        delete_item(db_session, item, 0)
    with pytest.raises(ItemConflict):
        defer_item(db_session, item, 0)


def test_items_are_appended_and_moved_between_sections(db_session: Session, group: Group) -> None:
    """Positions stay without gaps in both sections after a move."""
    meeting = make_committee_meeting(db_session, group)
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    second = make_committee_section(db_session, group, meeting, "Musik")
    a = make_committee_item(db_session, group, first, "A")
    b = make_committee_item(db_session, group, first, "B")
    c = make_committee_item(db_session, group, first, "C")
    x = make_committee_item(db_session, group, second, "X")

    move_item(db_session, b, second, 0)
    move_item(db_session, a, first, 99)

    assert [(i.title, i.section_id, i.position) for i in (a, b, c, x)] == [
        ("A", first.id, 1),
        ("B", second.id, 0),
        ("C", first.id, 0),
        ("X", second.id, 1),
    ]
    assert b.version == 1


def test_move_into_a_section_of_another_meeting_is_refused(
    db_session: Session, group: Group
) -> None:
    """A section of another meeting is no target."""
    meeting = make_committee_meeting(db_session, group)
    other = make_committee_meeting(db_session, group, date(2027, 6, 9))
    section = make_committee_section(db_session, group, meeting)
    foreign = make_committee_section(db_session, group, other)
    item = make_committee_item(db_session, group, section)

    with pytest.raises(CommitteeError) as raised:
        move_item(db_session, item, foreign, 0)

    assert raised.value.field == "section"


def test_new_item_takes_the_preset_of_the_template(db_session: Session, group: Group) -> None:
    """The text preset of the template section fills the preparation of a new item."""
    rubric = make_rubric(db_session, group, "Finanzen")
    template = make_template(db_session, group, (rubric,), presets={rubric.id: "- Kassenstand\n"})
    meeting = create_meeting(db_session, group, MeetingValues(day=date(2027, 5, 12)), template)
    db_session.commit()
    section = meeting_sections(db_session, meeting)[0]

    preset = create_item(db_session, group, section, ItemValues(title="Kasse"))
    written = create_item(
        db_session, group, section, ItemValues(title="Eigener Text", preparation="Eigener Text")
    )

    assert preset.preparation == "- Kassenstand\n"
    assert written.preparation == "Eigener Text"


def meeting_sections(db: Session, meeting):  # noqa: ANN001, ANN201
    """Lists the sections of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Sections in order.
    """
    from tutti.models import CommitteeSection

    return list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position)
        )
    )


def test_scheduling_a_topic_creates_the_item_and_marks_the_topic(
    db_session: Session, group: Group
) -> None:
    """The item takes the topic's data, the topic becomes ``scheduled``."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    topic = create_topic(
        db_session,
        group,
        TopicValues(title="Jugendkonzert", description="Termin klären", confidential=True),
    )

    item = schedule_topic(db_session, group, topic, section)

    assert (item.topic_id, item.title, item.preparation, item.confidential) == (
        topic.id,
        "Jugendkonzert",
        "Termin klären",
        True,
    )
    assert topic.status == TopicStatus.SCHEDULED
    with pytest.raises(CommitteeError):
        schedule_topic(db_session, group, topic, section)


def test_deferring_an_item_defers_its_topic(db_session: Session, group: Group) -> None:
    """The item is ``deferred`` and its topic back in the store as ``deferred``."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    topic = make_committee_topic(db_session, group)
    item = schedule_topic(db_session, group, topic, section)

    defer_item(db_session, item)

    assert item.outcome == ItemOutcome.DEFERRED
    assert topic.status == TopicStatus.DEFERRED
    # And it can go on the next agenda
    next_section = make_committee_section(
        db_session, group, make_committee_meeting(db_session, group, date(2027, 6, 9))
    )
    schedule_topic(db_session, group, topic, next_section)
    assert topic.status == TopicStatus.SCHEDULED


def test_deferring_an_item_without_topic_creates_one(db_session: Session, group: Group) -> None:
    """What was postponed lands in the topic store with title, text and rubric."""
    rubric = make_rubric(db_session, group, "Finanzen")
    template = make_template(db_session, group, (rubric,))
    meeting = create_meeting(db_session, group, MeetingValues(day=date(2027, 5, 12)), template)
    section = meeting_sections(db_session, meeting)[0]
    item = create_item(
        db_session,
        group,
        section,
        ItemValues(title="Instrumentenkauf", preparation="Angebote", confidential=True),
    )

    defer_item(db_session, item)

    topic = db_session.get(CommitteeTopic, item.topic_id)
    assert (topic.title, topic.description, topic.rubric_id, topic.status, topic.confidential) == (
        "Instrumentenkauf",
        "Angebote",
        rubric.id,
        TopicStatus.DEFERRED,
        True,
    )


def test_outcome_done_finishes_the_topic_and_open_reopens_it(
    db_session: Session, group: Group
) -> None:
    """The topic follows the outcome of its item."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    topic = make_committee_topic(db_session, group)
    item = schedule_topic(db_session, group, topic, section)

    set_item_outcome(db_session, item, ItemOutcome.DONE, None)
    assert topic.status == TopicStatus.DONE
    set_item_outcome(db_session, item, ItemOutcome.OPEN, None)
    assert topic.status == TopicStatus.SCHEDULED
    set_item_outcome(db_session, item, ItemOutcome.DEFERRED, None)
    assert (item.outcome, topic.status) == (ItemOutcome.DEFERRED, TopicStatus.DEFERRED)


def test_deleting_the_only_item_releases_the_topic(db_session: Session, group: Group) -> None:
    """The topic is ``requested`` again, and the deleted event names the meeting."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    topic = make_committee_topic(db_session, group)
    item = schedule_topic(db_session, group, topic, section)
    item_id = item.id

    delete_item(db_session, item)

    assert topic.status == TopicStatus.REQUESTED
    assert db_session.get(CommitteeItem, item_id) is None
    event = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == item_id, ObjectEvent.event == "deleted")
    ).one()
    assert event.data["meeting"] == str(meeting.id)


def test_confidential_item_with_a_decision_cannot_be_deleted(
    db_session: Session, group: Group
) -> None:
    """Deleting would empty the item of the decision and so expose it."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section, "Personalfrage", confidential=True)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Zustimmung", item_id=item.id)
    )

    with pytest.raises(CommitteeError):
        delete_item(db_session, item)

    assert decision.item_id == item.id


def test_open_item_with_a_decision_can_be_deleted_and_the_decision_stays(
    db_session: Session, group: Group
) -> None:
    """For a normal item the decision stays in the meeting without the item."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Kaufen!", item_id=item.id)
    )

    delete_item(db_session, item)
    db_session.refresh(decision)

    assert decision.item_id is None
    assert db_session.get(CommitteeDecision, decision.id) is not None


def test_topic_rules(db_session: Session, group: Group, other_group: Group) -> None:
    """A rubric of another group is refused, done is set by hand, deleting keeps the items."""
    foreign_rubric = make_rubric(db_session, other_group, "Fremd")
    with pytest.raises(LookupError):
        create_topic(db_session, group, TopicValues(title="Thema", rubric_id=foreign_rubric.id))

    topic = make_committee_topic(db_session, group)
    update_topic(db_session, group, topic, TopicValues(title="Neu", wanted_for=date(2027, 6, 9)))
    set_topic_status(db_session, topic, TopicStatus.DONE)
    with pytest.raises(CommitteeError):
        set_topic_status(db_session, topic, TopicStatus.SCHEDULED)
    assert (topic.title, topic.status, topic.wanted_for) == (
        "Neu",
        TopicStatus.DONE,
        date(2027, 6, 9),
    )

    scheduled = make_committee_topic(db_session, group, "Zweites")
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = schedule_topic(db_session, group, scheduled, section)
    delete_topic(db_session, scheduled)
    db_session.refresh(item)
    assert item.topic_id is None


def test_loaders_check_group_and_confidentiality(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Items and topics of another group or confidential for the reader raise ``LookupError``."""
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    item = make_committee_item(db_session, group, section, confidential=True)
    topic = make_committee_topic(db_session, group, confidential=True)

    assert item_in_group(db_session, group, item.id, can_confidential=True) is item
    assert topic_in_group(db_session, group, topic.id, can_confidential=True) is topic
    for load, ident in ((item_in_group, item.id), (topic_in_group, topic.id)):
        with pytest.raises(LookupError):
            load(db_session, other_group, ident, can_confidential=True)
        with pytest.raises(LookupError):
            load(db_session, group, ident, can_confidential=False)


def test_items_and_scheduling_refuse_objects_of_another_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Section and topic must belong to the group the call is made for."""
    foreign_section = make_committee_section(
        db_session, other_group, make_committee_meeting(db_session, other_group)
    )
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    foreign_topic = make_committee_topic(db_session, other_group)
    topic = make_committee_topic(db_session, group)

    with pytest.raises(LookupError):
        create_item(db_session, group, foreign_section, ItemValues(title="Fremd"))
    with pytest.raises(LookupError):
        create_item(db_session, group, section, ItemValues(title="Fremd"), topic=foreign_topic)
    with pytest.raises(LookupError):
        schedule_topic(db_session, group, foreign_topic, section)
    with pytest.raises(LookupError):
        schedule_topic(db_session, group, topic, foreign_section)

    assert topic.status == TopicStatus.REQUESTED
    assert db_session.scalars(select(CommitteeItem)).all() == []
