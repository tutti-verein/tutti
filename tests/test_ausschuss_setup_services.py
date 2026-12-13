# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the setup services of the committee (#593): rubrics, templates, line-up.

Groups, names and dates are invented.
"""

import uuid
from datetime import date, time

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_rubric,
    make_template,
    make_user,
)
from tutti.i18n import reset_language, set_language
from tutti.models import (
    CommitteeItem,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeTemplate,
    CommitteeTemplateSection,
    Group,
    GroupRole,
    ObjectEvent,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.loading import rubric_in_group, seat_in_group, template_in_group
from tutti.modules.ausschuss.rubrics import (
    DEFAULT_RUBRICS,
    create_default_rubrics,
    create_rubric,
    delete_rubric,
    order_rubrics,
    rename_rubric,
    rubric_rows,
    rubrics_of,
    set_rubric_archived,
)
from tutti.modules.ausschuss.seats import (
    SeatValues,
    create_seat,
    delete_seat,
    end_seat,
    order_seats,
    seats_of,
    seats_without_read,
    update_seat,
)
from tutti.modules.ausschuss.templates import (
    SectionValues,
    TemplateValues,
    copy_template,
    create_template,
    default_template,
    delete_template,
    template_from_meeting,
    template_sections,
    templates_of,
    update_template,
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


def event_data(db: Session, kind: str, event: str) -> dict:
    """Reads the details of the first recorded event of a kind.

    :param db: Database session.
    :param kind: Kind of the object.
    :param event: Event name.
    :return: The stored details.
    """
    return db.scalars(
        select(ObjectEvent.data).where(ObjectEvent.kind == kind, ObjectEvent.event == event)
    ).first()


def events_of(db: Session, kind: str) -> list[str]:
    """Lists the recorded events of a kind in order.

    :param db: Database session.
    :param kind: Kind of the object.
    :return: Event names.
    """
    return list(
        db.scalars(
            select(ObjectEvent.event)
            .where(ObjectEvent.kind == kind)
            .order_by(ObjectEvent.occurred_at, ObjectEvent.id)
        )
    )


# --- Rubrics --------------------------------------------------------------------------------


def test_rubrics_are_added_at_the_end_and_names_are_unique_per_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A second "vorstand" clashes with "Vorstand", another group may have it."""
    first = create_rubric(db_session, group, "  Vorstand ")
    second = create_rubric(db_session, group, "Finanzen")

    assert (first.name, first.position, second.position) == ("Vorstand", 0, 1)
    with pytest.raises(CommitteeError) as error:
        create_rubric(db_session, group, "vorstand")
    assert error.value.field == "name"
    create_rubric(db_session, other_group, "Vorstand")


def test_empty_or_too_long_rubric_name_is_refused(db_session: Session, group: Group) -> None:
    """The name is required and limited like the column."""
    with pytest.raises(CommitteeError):
        create_rubric(db_session, group, "   ")
    with pytest.raises(CommitteeError):
        create_rubric(db_session, group, "x" * 201)


def test_renaming_keeps_past_meetings_and_can_keep_the_own_name(
    db_session: Session, group: Group
) -> None:
    """The section of a meeting keeps the copied name; saving the same name again is no clash."""
    rubric = make_rubric(db_session, group, "Orga")
    section = make_committee_section(
        db_session, group, make_committee_meeting(db_session, group), "Orga"
    )
    section.rubric_id = rubric.id
    db_session.commit()

    rename_rubric(db_session, group, rubric, "Organisation")
    rename_rubric(db_session, group, rubric, "Organisation")

    assert rubric.name == "Organisation"
    assert section.name == "Orga"
    assert events_of(db_session, "ausschuss.rubric") == ["updated"]
    assert event_data(db_session, "ausschuss.rubric", "updated")["changes"]["name"][1] == (
        "Organisation"
    )


def test_order_puts_the_listed_first_and_refuses_foreign_and_double_ids(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """The unlisted rubrics follow in their old order; another group's id is not found."""
    a, b, c = (make_rubric(db_session, group, name, i) for i, name in enumerate("ABC"))
    foreign = make_rubric(db_session, other_group, "X")

    order_rubrics(db_session, group, [c.id])

    assert [rubric.name for rubric in rubrics_of(db_session, group)] == ["C", "A", "B"]
    with pytest.raises(CommitteeError):
        order_rubrics(db_session, group, [a.id, a.id])
    with pytest.raises(LookupError):
        order_rubrics(db_session, group, [foreign.id])
    assert b.position == 2


def test_archived_rubrics_can_be_left_out_and_restored(db_session: Session, group: Group) -> None:
    """Archiving is recorded, repeating it is not."""
    rubric = make_rubric(db_session, group)

    set_rubric_archived(db_session, rubric, True)
    set_rubric_archived(db_session, rubric, True)

    assert rubrics_of(db_session, group, include_archived=False) == []
    set_rubric_archived(db_session, rubric, False)
    assert events_of(db_session, "ausschuss.rubric") == ["archived", "restored"]


def test_unused_rubric_is_deleted_a_used_one_is_refused(db_session: Session, group: Group) -> None:
    """A section of a meeting or a template keeps the rubric from deletion."""
    free = make_rubric(db_session, group, "Frei")
    in_meeting = make_rubric(db_session, group, "Sitzung", 1)
    in_template = make_rubric(db_session, group, "Vorlage", 2)
    section = make_committee_section(db_session, group, make_committee_meeting(db_session, group))
    section.rubric_id = in_meeting.id
    make_template(db_session, group, (in_template,))
    db_session.commit()

    delete_rubric(db_session, free)
    db_session.commit()
    for used in (in_meeting, in_template):
        with pytest.raises(CommitteeError):
            delete_rubric(db_session, used)

    rows = {row.rubric.name: row for row in rubric_rows(db_session, group)}
    assert set(rows) == {"Sitzung", "Vorlage"}
    assert (rows["Sitzung"].meetings, rows["Sitzung"].templates) == (1, 0)
    assert (rows["Vorlage"].meetings, rows["Vorlage"].templates) == (0, 1)
    assert db_session.get(CommitteeRubric, free.id) is None


def test_default_rubrics_only_add_what_is_missing(db_session: Session, group: Group) -> None:
    """Existing names (also archived, any case) stay, the rest is added once."""
    existing = make_rubric(db_session, group, "FINANZEN")
    set_rubric_archived(db_session, existing, True)

    created = create_default_rubrics(db_session, group)

    assert len(created) == len(DEFAULT_RUBRICS) - 1
    assert "Finanzen" not in [rubric.name for rubric in created]
    assert create_default_rubrics(db_session, group) == []
    assert len(rubrics_of(db_session, group)) == len(DEFAULT_RUBRICS)


def test_default_rubrics_follow_the_language_and_do_not_double_up(
    db_session: Session, group: Group
) -> None:
    """In English the names are English, and pressing the button again in German adds nothing."""
    token = set_language("en")
    try:
        create_default_rubrics(db_session, group)
    finally:
        reset_language(token)

    names = {rubric.name for rubric in rubrics_of(db_session, group)}
    assert {"Board", "Music", "Youth", "Finance", "Events", "Other"} <= names
    assert create_default_rubrics(db_session, group) == []


def test_default_rubrics_are_per_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Another group's rubrics do not count as present."""
    make_rubric(db_session, other_group, "Vorstand")

    assert len(create_default_rubrics(db_session, group)) == len(DEFAULT_RUBRICS)


def test_rubric_of_another_group_is_not_found(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """The loader raises ``LookupError`` for it."""
    with pytest.raises(LookupError):
        rubric_in_group(db_session, group, make_rubric(db_session, other_group).id)


# --- Templates ------------------------------------------------------------------------------


def values_for(*rubrics: CommitteeRubric, **changes) -> TemplateValues:  # noqa: ANN003
    """Builds template values with the rubrics as sections in order.

    :param rubrics: Rubrics in order.
    :param changes: Further fields of ``TemplateValues``.
    :return: The values.
    """
    return TemplateValues(
        **{"name": "Ausschusssitzung", **changes},
        sections=[SectionValues(rubric.id) for rubric in rubrics],
    )


def test_first_template_becomes_the_default_and_a_new_default_takes_over(
    db_session: Session, group: Group
) -> None:
    """At most one default: the mark moves."""
    first = create_template(db_session, group, values_for(name="Eins"))
    second = create_template(db_session, group, values_for(name="Zwei"))
    third = create_template(db_session, group, values_for(name="Drei", is_default=True))
    db_session.commit()

    assert (first.is_default, second.is_default, third.is_default) == (False, False, True)
    assert default_template(db_session, group) == third
    assert templates_of(db_session, group)[0] == third

    update_template(db_session, group, first, values_for(name="Eins", is_default=True))
    db_session.commit()
    assert [t.is_default for t in (first, second, third)] == [True, False, False]


def test_template_keeps_rubrics_in_order_with_blocks_and_preset(
    db_session: Session, group: Group
) -> None:
    """Order, blocks (once each) and the text preset are stored."""
    a, b = make_rubric(db_session, group, "A"), make_rubric(db_session, group, "B", 1)

    template = create_template(
        db_session,
        group,
        TemplateValues(
            name="Sitzung",
            starts_at=time(19, 30),
            sections=[
                SectionValues(b.id, ["birthdays", "appointments", "birthdays"], " * Offen "),
                SectionValues(a.id),
            ],
        ),
    )

    rows = template_sections(db_session, template)
    assert [rubric.name for _section, rubric in rows] == ["B", "A"]
    assert rows[0][0].blocks == ["birthdays", "appointments"]
    assert rows[0][0].preset == "* Offen"


@pytest.mark.parametrize(
    "bad",
    [
        {"starts_at": time(19, 10)},
        {"starts_at": time(20), "ends_at": time(19)},
        {"name": ""},
        {"title": "x" * 201},
    ],
)
def test_template_values_are_checked(db_session: Session, group: Group, bad: dict) -> None:
    """Quarter hours, end after start, name and length."""
    with pytest.raises(CommitteeError):
        create_template(db_session, group, values_for(**bad))


def test_template_sections_are_checked(db_session: Session, group: Group) -> None:
    """Unknown block, a rubric twice, an archived rubric and foreign rubrics are refused."""
    rubric = make_rubric(db_session, group)
    archived = make_rubric(db_session, group, "Alt", 1)
    set_rubric_archived(db_session, archived, True)

    with pytest.raises(CommitteeError):
        create_template(
            db_session,
            group,
            TemplateValues(name="X", sections=[SectionValues(rubric.id, ["tabelle"])]),
        )
    with pytest.raises(CommitteeError):
        create_template(db_session, group, values_for(rubric, rubric))
    with pytest.raises(CommitteeError):
        create_template(db_session, group, values_for(archived))
    with pytest.raises(LookupError):
        create_template(db_session, group, values_for(CommitteeRubric(id=uuid.uuid4())))


def test_archived_rubric_may_stay_in_a_template_that_already_has_it(
    db_session: Session, group: Group
) -> None:
    """Archiving does not break saving the template again."""
    rubric = make_rubric(db_session, group)
    template = create_template(db_session, group, values_for(rubric))
    set_rubric_archived(db_session, rubric, True)

    update_template(db_session, group, template, values_for(rubric, title="Neu"))

    assert template.title == "Neu"
    assert len(template_sections(db_session, template)) == 1


def test_update_without_sections_keeps_them_and_records_changes(
    db_session: Session, group: Group
) -> None:
    """``sections=None`` leaves the rubrics; a new list replaces them and is recorded."""
    a, b = make_rubric(db_session, group, "A"), make_rubric(db_session, group, "B", 1)
    template = create_template(db_session, group, values_for(a))

    update_template(
        db_session, group, template, TemplateValues(name="Neu", is_default=template.is_default)
    )
    assert [r.name for _s, r in template_sections(db_session, template)] == ["A"]

    update_template(
        db_session,
        group,
        template,
        TemplateValues(name="Neu", is_default=True, sections=[SectionValues(b.id)]),
    )
    assert [r.name for _s, r in template_sections(db_session, template)] == ["B"]
    assert events_of(db_session, "ausschuss.template") == ["created", "updated", "sections"]
    assert event_data(db_session, "ausschuss.template", "updated") == {
        "changes": {"name": ["Ausschusssitzung", "Neu"]}
    }


def test_copy_has_the_same_rubrics_and_is_not_the_default(
    db_session: Session, group: Group
) -> None:
    """The copy gets "(Kopie)" or the given name."""
    rubric = make_rubric(db_session, group)
    template = create_template(
        db_session,
        group,
        TemplateValues(
            name="Hauptversammlung",
            location="Saal",
            sections=[SectionValues(rubric.id, ["appointments"], "Text")],
        ),
    )

    copy = copy_template(db_session, group, template)
    named = copy_template(db_session, group, template, "Sondersitzung")

    assert (copy.name, named.name) == ("Hauptversammlung (Kopie)", "Sondersitzung")
    assert not copy.is_default
    assert copy.location == "Saal"
    section, _rubric = template_sections(db_session, copy)[0]
    assert (section.blocks, section.preset) == (["appointments"], "Text")


def test_deleting_a_template_keeps_the_meeting_made_from_it(
    db_session: Session, group: Group
) -> None:
    """The meeting stays, without the link; the sections of the template go."""
    template = make_template(db_session, group, (make_rubric(db_session, group),))
    meeting = make_committee_meeting(db_session, group)
    meeting.template_id = template.id
    db_session.commit()

    delete_template(db_session, template)
    db_session.commit()
    db_session.refresh(meeting)

    assert meeting.template_id is None
    assert not db_session.scalars(select(CommitteeTemplateSection)).all()


def test_template_of_another_group_is_not_found(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """The loader raises ``LookupError`` for it."""
    with pytest.raises(LookupError):
        template_in_group(db_session, group, make_template(db_session, other_group).id)


def test_template_from_a_meeting_takes_the_structure_only(
    db_session: Session, group: Group
) -> None:
    """Rubrics in order and blocks, place and times; no item, text, person or title."""
    vorstand = make_rubric(db_session, group, "Vorstand")
    meeting = make_committee_meeting(db_session, group)
    meeting.title = "Sitzung vom 12.12. mit Anna"
    meeting.location = "Probelokal"
    meeting.starts_at = time(19, 30)
    meeting.chair_name = "Toni"
    first = make_committee_section(db_session, group, meeting, "Vorstand")
    first.rubric_id = vorstand.id
    first.blocks = ["birthdays"]
    first.position = 0
    own = make_committee_section(db_session, group, meeting, "Fest Helfer")
    own.position = 1
    db_session.commit()

    template = template_from_meeting(db_session, group, meeting, "Ausschusssitzung")
    db_session.commit()

    assert (template.name, template.title) == ("Ausschusssitzung", "Ausschusssitzung")
    assert (template.location, template.starts_at, template.is_default) == (
        "Probelokal",
        time(19, 30),
        False,
    )
    rows = template_sections(db_session, template)
    assert [(rubric.name, section.blocks) for section, rubric in rows] == [
        ("Vorstand", ["birthdays"]),
        ("Fest Helfer", []),
    ]
    assert all(section.preset is None for section, _rubric in rows)
    assert not db_session.scalars(select(CommitteeItem)).all()
    # The stand-alone section got a rubric of its own, the meeting itself is unchanged
    assert {rubric.name for rubric in rubrics_of(db_session, group)} == {"Vorstand", "Fest Helfer"}
    assert meeting.title == "Sitzung vom 12.12. mit Anna"
    assert db_session.scalars(select(CommitteeTemplate)).all() == [template]


# --- Line-up --------------------------------------------------------------------------------


def test_seat_is_a_member_or_a_name_with_a_period(db_session: Session, group: Group) -> None:
    """A member is stored by key only, a name as text; the period is checked."""
    member = add_member(db_session, group, make_user(db_session, "Anna"), Role.MEMBER)

    by_member = create_seat(
        db_session,
        group,
        SeatValues(Person(membership_id=member.id), "Anna B.", "Kassier", date(2025, 1, 1)),
    )
    by_name = create_seat(db_session, group, SeatValues(Person(name=" Toni Beispiel ")))

    assert (by_member.membership_id, by_member.name) == (member.id, None)
    assert (by_name.membership_id, by_name.name) == (None, "Toni Beispiel")
    assert (by_member.position, by_name.position) == (0, 1)
    with pytest.raises(CommitteeError):
        create_seat(db_session, group, SeatValues(Person()))
    with pytest.raises(CommitteeError):
        create_seat(
            db_session,
            group,
            SeatValues(Person(name="X"), active_from=date(2026, 5, 1), active_to=date(2026, 4, 1)),
        )


def test_member_of_another_group_is_refused(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A membership of another group is no seat of this one."""
    stranger = add_member(db_session, other_group, make_user(db_session, "Fremd"), Role.MEMBER)

    with pytest.raises(CommitteeError):
        create_seat(db_session, group, SeatValues(Person(membership_id=stranger.id)))


def test_nickname_is_unique_per_group_ignoring_case(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """ "toni" clashes with "Toni", the seat itself and another group do not."""
    seat = create_seat(db_session, group, SeatValues(Person(name="Toni A."), "Toni"))

    with pytest.raises(CommitteeError) as error:
        create_seat(db_session, group, SeatValues(Person(name="Toni B."), "toni"))
    assert error.value.field == "short_name"
    update_seat(db_session, group, seat, SeatValues(Person(name="Toni A."), "Toni", "Kassier"))
    create_seat(db_session, other_group, SeatValues(Person(name="Toni C."), "Toni"))
    create_seat(db_session, group, SeatValues(Person(name="Ohne"), None))
    create_seat(db_session, group, SeatValues(Person(name="Auch ohne"), " "))


def test_stepping_down_sets_the_end_date_and_keeps_the_seat(
    db_session: Session, group: Group
) -> None:
    """The seat stays, ``seats_of(current_only)`` drops it once the day has passed."""
    seat = create_seat(
        db_session, group, SeatValues(Person(name="Toni"), "Toni", active_from=date(2020, 1, 1))
    )
    other = create_seat(db_session, group, SeatValues(Person(name="Anna"), "Anna"))

    end_seat(db_session, group, seat, date(2024, 12, 31))

    assert seat.active_to == date(2024, 12, 31)
    assert seats_of(db_session, group, current_only=True) == [other]
    assert seats_of(db_session, group) == [seat, other]
    assert events_of(db_session, "ausschuss.seat") == ["created", "created", "ended"]
    assert event_data(db_session, "ausschuss.seat", "ended") == {
        "changes": {"active_to": [None, "2024-12-31"]}
    }
    with pytest.raises(CommitteeError):
        end_seat(db_session, group, seat, date(2019, 1, 1))


def test_order_and_delete_seats(db_session: Session, group: Group, other_group: Group) -> None:
    """Sorting like the rubrics; another group's seat is not found."""
    a, b, c = (
        create_seat(db_session, group, SeatValues(Person(name=name))) for name in ("A", "B", "C")
    )
    foreign = create_seat(db_session, other_group, SeatValues(Person(name="F")))

    order_seats(db_session, group, [c.id, a.id])
    assert seats_of(db_session, group) == [c, a, b]
    with pytest.raises(LookupError):
        order_seats(db_session, group, [foreign.id])
    with pytest.raises(LookupError):
        seat_in_group(db_session, group, foreign.id)
    delete_seat(db_session, b)
    assert seats_of(db_session, group) == [c, a]


def test_seats_without_read_lists_members_the_roles_do_not_let_read(
    db_session: Session, group: Group
) -> None:
    """The line-up grants nothing: only roles with ``ausschuss.lesen`` do."""
    reader = add_member(db_session, group, make_user(db_session, "Lena"), Role.MEMBER)
    plain = add_member(db_session, group, make_user(db_session, "Paul"), Role.MEMBER)
    admin = add_member(db_session, group, make_user(db_session, "Ada", is_admin=True), Role.MEMBER)
    role = GroupRole(group_id=group.id, name="Leser")
    role.permissions = [RolePermission(permission="ausschuss.lesen")]
    db_session.add(role)
    reader.roles = [role]
    db_session.commit()
    seats = {
        name: create_seat(db_session, group, SeatValues(Person(membership_id=each.id)))
        for name, each in (("reader", reader), ("plain", plain), ("admin", admin))
    }
    ended = create_seat(
        db_session,
        group,
        SeatValues(Person(membership_id=plain.id), active_to=date(2000, 1, 1)),
    )
    create_seat(db_session, group, SeatValues(Person(name="Ohne Konto")))

    lacking = seats_without_read(db_session, group)

    assert lacking == [seats["plain"]]
    assert ended not in lacking
    assert isinstance(db_session.get(CommitteeSeat, seats["plain"].id), CommitteeSeat)
