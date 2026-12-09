# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the feedback of events of a project (#620) at the level of the service.

Covers the phase of an entry (before, during, after the event days), creating (trimmed text,
author, idempotent ``client_id`` and its conflicts, clamped and zone-less moments, links of another
project), changing (status only when evaluating), merging and unmerging, the list with its filters
and orders, the rights per project, the way back into the template (preview writes nothing, new
task, new checklist item, moved task, a new project made from the template, ``keep_origin``), the
sync of own entries only and deleting the project.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_task, make_user
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    FeedbackCategory,
    FeedbackImportance,
    FeedbackPhase,
    FeedbackStatus,
    Group,
    PlanningFeedback,
    PlanningProject,
    Role,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.organisation import feedback as fb
from tutti.modules.organisation import shifts, sync
from tutti.modules.organisation.access import FEEDBACK, OWN, READ
from tutti.modules.organisation.blueprint import (
    Assignment,
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    TaskPlan,
    keep_origin,
    read_template,
)
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.plan_templates import (
    create_template,
    edit_template,
    project_from_template,
)
from tutti.modules.organisation.service import (
    PlanningError,
    ProjectValues,
    create_project,
    delete_project,
)
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    ShiftValues,
)

FEST = date(2027, 7, 3)
# An event in the past, so "now" lies after it and moments of tests are never in the future
PAST = date(2026, 6, 6)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates an event of the group that took place on one day in the past.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=PAST)


@pytest.fixture
def author(db_session: Session) -> User:
    """Creates the user who notes entries.

    :param db_session: Database session.
    :return: The user.
    """
    return make_user(db_session, "Anna Autorin")


def note(
    db: Session,
    group: Group,
    project: PlanningProject,
    author: User,
    text: str = "Strom am Zelt fehlte",
    **kwargs,  # noqa: ANN003
) -> PlanningFeedback:
    """Notes an entry through the service and commits.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param author: Author of the entry.
    :param text: The text.
    :param kwargs: Further arguments of ``create_feedback``.
    :return: The entry.
    """
    entry, _created = fb.create_feedback(db, group, project, text, author, **kwargs)
    db.commit()
    return entry


def context(
    db: Session, group: Group, user: User, *permissions: str, role: Role = Role.MEMBER
) -> GroupContext:
    """Builds the group context of a new member holding exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param user: The account.
    :param permissions: Permission keys.
    :param role: Level of the membership.
    :return: The context.
    """
    membership = add_member(db, group, user, role, extra_roles=())
    return GroupContext(group, user, membership, frozenset(permissions))


def at(day: date, hour: int = 12) -> datetime:
    """Gives a moment of a local day.

    :param day: The day.
    :param hour: Hour of the day.
    :return: Timezone-aware datetime in local time.
    """
    return datetime.combine(day, time(hour)).astimezone()


# --- Phase ----------------------------------------------------------------------------------


def test_phase_of_one_day_event_is_before_during_after(project: PlanningProject) -> None:
    """Moments before, on and after the single event day give the matching phase."""
    assert fb.phase_of(project, at(PAST - timedelta(days=3))) == FeedbackPhase.BEFORE
    assert fb.phase_of(project, at(PAST, 8)) == FeedbackPhase.DURING
    assert fb.phase_of(project, at(PAST, 23)) == FeedbackPhase.DURING
    assert fb.phase_of(project, at(PAST + timedelta(days=1), 1)) == FeedbackPhase.AFTER


def test_phase_of_multi_day_event_is_during_on_every_day(db_session: Session, group: Group) -> None:
    """All days from the first to the last event day are "during", the day after is "after"."""
    project = create_project(
        db_session,
        group,
        ProjectValues(
            name="Festwochenende", event_starts_on=PAST, event_ends_on=PAST + timedelta(days=2)
        ),
    )

    assert fb.phase_of(project, at(PAST + timedelta(days=1))) == FeedbackPhase.DURING
    assert fb.phase_of(project, at(PAST + timedelta(days=2))) == FeedbackPhase.DURING
    assert fb.phase_of(project, at(PAST + timedelta(days=3))) == FeedbackPhase.AFTER


def test_phase_of_project_without_event_is_none(db_session: Session, group: Group) -> None:
    """A project without event days has no phase."""
    project = make_project(db_session, group, "Archiv ordnen", kind="project")

    assert fb.phase_of(project, utc_now()) is None


# --- Creating -------------------------------------------------------------------------------


def test_create_feedback_trims_text_and_stores_author_and_phase(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """The text is trimmed, author and name are stored, status is new, phase is derived."""
    entry, created = fb.create_feedback(
        db_session, group, project, "  Strom am Zelt fehlte \r\n zweite Zeile  ", author
    )

    assert created is True
    assert entry.body == "Strom am Zelt fehlte \n zweite Zeile"
    assert entry.author_id == author.id
    assert entry.author_name == "Anna Autorin"
    assert entry.status == FeedbackStatus.NEW
    assert entry.group_id == group.id
    assert entry.project_id == project.id
    assert entry.phase == FeedbackPhase.AFTER


@pytest.mark.parametrize("text", ["", "   \n ", None])
def test_create_feedback_refuses_empty_text(
    db_session: Session, group: Group, project: PlanningProject, author: User, text: str | None
) -> None:
    """An empty or blank text raises PlanningError for the field text and saves nothing."""
    with pytest.raises(PlanningError) as error:
        fb.create_feedback(db_session, group, project, text, author)  # type: ignore[arg-type]

    assert error.value.field == "text"
    assert db_session.scalar(select(func.count()).select_from(PlanningFeedback)) == 0


def test_create_feedback_refuses_too_long_text(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """The limit is MAX_TEXT characters; exactly that many are fine."""
    ok, _created = fb.create_feedback(db_session, group, project, "x" * fb.MAX_TEXT, author)
    assert len(ok.body) == fb.MAX_TEXT

    with pytest.raises(PlanningError):
        fb.create_feedback(db_session, group, project, "x" * (fb.MAX_TEXT + 1), author)


def test_create_feedback_with_same_client_id_returns_first_entry(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """A second request with the same client_id returns the first entry, created False."""
    client_id = uuid.uuid4()
    first, created_first = fb.create_feedback(
        db_session, group, project, "Erster Text", author, client_id=client_id
    )
    again, created_again = fb.create_feedback(
        db_session, group, project, "Anderer Text", author, client_id=client_id
    )

    assert created_first is True
    assert created_again is False
    assert again.id == first.id
    assert again.body == "Erster Text"
    assert db_session.scalar(select(func.count()).select_from(PlanningFeedback)) == 1


def test_create_feedback_client_id_of_other_account_conflicts(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """The client_id of an entry of another account raises FeedbackConflictError."""
    client_id = uuid.uuid4()
    fb.create_feedback(db_session, group, project, "Text", author, client_id=client_id)
    other = make_user(db_session, "Bernd Fremd")

    with pytest.raises(fb.FeedbackConflictError) as error:
        fb.create_feedback(db_session, group, project, "Text", other, client_id=client_id)

    assert error.value.field == "client_id"


def test_create_feedback_client_id_of_other_project_conflicts(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """The client_id of an entry of another project raises FeedbackConflictError."""
    client_id = uuid.uuid4()
    fb.create_feedback(db_session, group, project, "Text", author, client_id=client_id)
    other_project = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)

    with pytest.raises(fb.FeedbackConflictError):
        fb.create_feedback(db_session, group, other_project, "Text", author, client_id=client_id)


def test_create_feedback_noted_at_in_the_past_is_kept(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """A moment captured offline in the past is stored and decides the phase."""
    moment = at(PAST, 10)

    entry, _created = fb.create_feedback(
        db_session, group, project, "Bühne wackelt", author, noted_at=moment
    )

    assert entry.noted_at == moment
    assert entry.phase == FeedbackPhase.DURING


def test_create_feedback_noted_at_in_the_future_is_clamped_to_now(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """A phone clock ahead does not refuse the entry; the moment becomes now."""
    before = utc_now()

    entry, _created = fb.create_feedback(
        db_session,
        group,
        project,
        "Uhr geht vor",
        author,
        noted_at=datetime.now(UTC) + timedelta(days=30),
    )

    assert before <= entry.noted_at <= utc_now()


def test_create_feedback_noted_at_without_timezone_is_refused(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """A naive datetime raises PlanningError for the field noted_at."""
    with pytest.raises(PlanningError) as error:
        fb.create_feedback(
            db_session, group, project, "Text", author, noted_at=datetime(2026, 6, 6, 10, 0)
        )

    assert error.value.field == "noted_at"


def test_create_feedback_links_task_of_same_project(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Category, importance and a task of the same project are stored; a status is ignored."""
    task = make_task(db_session, project, "Zelt aufbauen")

    entry, _created = fb.create_feedback(
        db_session,
        group,
        project,
        "Zelt zu klein",
        author,
        details=fb.FeedbackChange(
            category=FeedbackCategory.SETUP,
            importance=FeedbackImportance.HIGH,
            task_id=task.id,
            status=FeedbackStatus.DONE,
        ),
    )

    assert entry.category == FeedbackCategory.SETUP
    assert entry.importance == FeedbackImportance.HIGH
    assert entry.task_id == task.id
    assert entry.status == FeedbackStatus.NEW


def test_create_feedback_refuses_task_of_other_project(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """A task of another project raises PlanningError for the field task_id."""
    other = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    foreign_task = make_task(db_session, other, "Plakate drucken")

    with pytest.raises(PlanningError) as error:
        fb.create_feedback(
            db_session,
            group,
            project,
            "Text",
            author,
            details=fb.FeedbackChange(task_id=foreign_task.id),
        )

    assert error.value.field == "task_id"


# --- Updating -------------------------------------------------------------------------------


def test_update_feedback_status_needs_evaluate(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Without evaluate a new status raises PlanningError and stays; with it, it is set."""
    entry = note(db_session, group, project, author)

    with pytest.raises(PlanningError) as error:
        fb.update_feedback(
            db_session, entry, fb.FeedbackChange(status=FeedbackStatus.ADOPT), evaluate=False
        )
    assert error.value.field == "status"
    assert entry.status == FeedbackStatus.NEW

    fb.update_feedback(
        db_session, entry, fb.FeedbackChange(status=FeedbackStatus.ADOPT), evaluate=True
    )
    assert entry.status == FeedbackStatus.ADOPT


def test_update_feedback_unset_leaves_fields_alone(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Fields left at UNSET stay; None clears category; a new text is cleaned."""
    entry = note(
        db_session,
        group,
        project,
        author,
        details=fb.FeedbackChange(
            category=FeedbackCategory.CATERING, importance=FeedbackImportance.LOW
        ),
    )

    fb.update_feedback(db_session, entry, fb.FeedbackChange(text="  Neuer Text "), evaluate=False)
    assert entry.body == "Neuer Text"
    assert entry.category == FeedbackCategory.CATERING
    assert entry.importance == FeedbackImportance.LOW

    fb.update_feedback(db_session, entry, fb.FeedbackChange(category=None), evaluate=False)
    assert entry.category is None
    assert entry.importance == FeedbackImportance.LOW
    assert entry.body == "Neuer Text"


def test_update_feedback_same_status_without_evaluate_is_allowed(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Sending the unchanged status (as a form does) is no change of status."""
    entry = note(db_session, group, project, author)

    fb.update_feedback(
        db_session,
        entry,
        fb.FeedbackChange(text="Anders", status=FeedbackStatus.NEW),
        evaluate=False,
    )

    assert entry.body == "Anders"


# --- Merging --------------------------------------------------------------------------------


def test_merge_feedback_hangs_entries_at_target(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Merged entries are not listed on their own but hang at the target, oldest first."""
    target = note(db_session, group, project, author, "Kabel fehlen", noted_at=at(PAST, 10))
    second = note(db_session, group, project, author, "Kabel zu kurz", noted_at=at(PAST, 12))
    first = note(db_session, group, project, author, "Kein Kabel", noted_at=at(PAST, 11))

    fb.merge_feedback(db_session, target, [second, first])
    db_session.commit()
    rows = fb.feedback_rows(db_session, project)

    assert [row.entry.id for row in rows] == [target.id]
    assert [each.id for each in rows[0].merged] == [first.id, second.id]
    assert fb.count_feedback(db_session, project)[FeedbackStatus.NEW] == 1


def test_merge_feedback_moves_chains_along(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Entries merged into a merged entry move to the new target."""
    a = note(db_session, group, project, author, "A")
    b = note(db_session, group, project, author, "B")
    c = note(db_session, group, project, author, "C")
    fb.merge_feedback(db_session, b, [c])

    fb.merge_feedback(db_session, a, [b])
    db_session.commit()

    assert b.merged_into_id == a.id
    assert c.merged_into_id == a.id
    rows = fb.feedback_rows(db_session, project)
    assert [row.entry.id for row in rows] == [a.id]
    assert {each.id for each in rows[0].merged} == {b.id, c.id}


def test_merge_feedback_refuses_other_project_nothing_and_merged_target(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """Entries of another project, only the target itself or a merged target raise errors."""
    a = note(db_session, group, project, author, "A")
    b = note(db_session, group, project, author, "B")
    other = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    foreign = note(db_session, group, other, author, "Fremd")

    with pytest.raises(PlanningError):
        fb.merge_feedback(db_session, a, [foreign])
    with pytest.raises(PlanningError):
        fb.merge_feedback(db_session, a, [a])
    fb.merge_feedback(db_session, a, [b])
    with pytest.raises(PlanningError):
        fb.merge_feedback(db_session, b, [a])


def test_unmerge_feedback_lists_entry_again(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """After unmerge the entry is listed on its own again."""
    a = note(db_session, group, project, author, "A")
    b = note(db_session, group, project, author, "B")
    fb.merge_feedback(db_session, a, [b])

    fb.unmerge_feedback(db_session, b)
    db_session.commit()

    assert {row.entry.id for row in fb.feedback_rows(db_session, project)} == {a.id, b.id}


def test_delete_feedback_shows_merged_entries_again(
    db_session: Session, settings: Settings, group: Group, project: PlanningProject, author: User
) -> None:
    """Deleting the target removes it and lists the entries merged into it again."""
    a = note(db_session, group, project, author, "A")
    b = note(db_session, group, project, author, "B")
    fb.merge_feedback(db_session, a, [b])
    db_session.commit()

    fb.delete_feedback(db_session, settings, a)
    db_session.commit()

    assert [row.entry.id for row in fb.feedback_rows(db_session, project)] == [b.id]
    assert b.merged_into_id is None
    assert db_session.get(PlanningFeedback, a.id) is None


# --- List -----------------------------------------------------------------------------------


@pytest.fixture
def mixed(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> dict[str, PlanningFeedback]:
    """Notes four entries of two authors with different category, status, importance and age.

    :param db_session: Database session.
    :param group: The group.
    :param project: The project.
    :param author: First author.
    :return: Entries by short name: tent, food, plan, misc.
    """
    other = make_user(db_session, "Bernd Zweiter")
    tent = note(
        db_session,
        group,
        project,
        author,
        "Zelt war zu klein",
        noted_at=at(PAST, 9),
        details=fb.FeedbackChange(
            category=FeedbackCategory.SETUP, importance=FeedbackImportance.HIGH
        ),
    )
    food = note(
        db_session,
        group,
        project,
        other,
        "Würstchen waren aus",
        noted_at=at(PAST, 10),
        details=fb.FeedbackChange(
            category=FeedbackCategory.CATERING, importance=FeedbackImportance.LOW
        ),
    )
    plan = note(
        db_session,
        group,
        project,
        author,
        "Ablauf zu eng",
        noted_at=at(PAST, 11),
        details=fb.FeedbackChange(category=FeedbackCategory.PROCESS),
    )
    misc = note(db_session, group, project, other, "Nett gewesen", noted_at=at(PAST, 12))
    fb.update_feedback(
        db_session, plan, fb.FeedbackChange(status=FeedbackStatus.ADOPT), evaluate=True
    )
    db_session.commit()
    return {"tent": tent, "food": food, "plan": plan, "misc": misc}


def ids(rows: list[fb.FeedbackRow]) -> list[uuid.UUID]:
    """Gives the ids of the listed entries.

    :param rows: Rows of ``feedback_rows``.
    :return: Ids in order.
    """
    return [row.entry.id for row in rows]


def test_feedback_rows_default_order_is_newest_first(
    db_session: Session, project: PlanningProject, mixed: dict[str, PlanningFeedback]
) -> None:
    """Without filter all entries are listed, the newest first."""
    rows = fb.feedback_rows(db_session, project)

    assert ids(rows) == [mixed[k].id for k in ("misc", "plan", "food", "tent")]


def test_feedback_rows_filters_by_category_and_none(
    db_session: Session, project: PlanningProject, mixed: dict[str, PlanningFeedback]
) -> None:
    """A category shows its entries; "none" shows those without a category."""
    setup = fb.feedback_rows(
        db_session, project, filters=fb.FeedbackFilter(category=FeedbackCategory.SETUP)
    )
    none = fb.feedback_rows(db_session, project, filters=fb.FeedbackFilter(category="none"))

    assert ids(setup) == [mixed["tent"].id]
    assert ids(none) == [mixed["misc"].id]


def test_feedback_rows_filters_by_status_and_author(
    db_session: Session,
    project: PlanningProject,
    author: User,
    mixed: dict[str, PlanningFeedback],
) -> None:
    """Status and author filters narrow the list."""
    adopt = fb.feedback_rows(
        db_session, project, filters=fb.FeedbackFilter(status=FeedbackStatus.ADOPT)
    )
    by_author = fb.feedback_rows(
        db_session, project, filters=fb.FeedbackFilter(author_id=author.id)
    )

    assert ids(adopt) == [mixed["plan"].id]
    assert ids(by_author) == [mixed["plan"].id, mixed["tent"].id]


def test_feedback_rows_author_id_argument_shows_only_own(
    db_session: Session,
    project: PlanningProject,
    author: User,
    mixed: dict[str, PlanningFeedback],
) -> None:
    """The author_id argument (a member who does not evaluate) hides other people's entries."""
    rows = fb.feedback_rows(db_session, project, author_id=author.id)

    assert set(ids(rows)) == {mixed["tent"].id, mixed["plan"].id}


def test_feedback_rows_search_finds_text_case_insensitive_and_merged_text(
    db_session: Session, project: PlanningProject, mixed: dict[str, PlanningFeedback]
) -> None:
    """Search matches words in any case and also the text of an entry merged into the listed one."""
    fb.merge_feedback(db_session, mixed["tent"], [mixed["food"]])
    db_session.commit()

    direct = fb.feedback_rows(db_session, project, filters=fb.FeedbackFilter(query="ZELT"))
    via_merged = fb.feedback_rows(db_session, project, filters=fb.FeedbackFilter(query="würstchen"))
    both = fb.feedback_rows(db_session, project, filters=fb.FeedbackFilter(query="klein würstchen"))
    nothing = fb.feedback_rows(db_session, project, filters=fb.FeedbackFilter(query="Feuerwerk"))

    assert ids(direct) == [mixed["tent"].id]
    assert ids(via_merged) == [mixed["tent"].id]
    assert ids(both) == [mixed["tent"].id]
    assert nothing == []


def test_feedback_rows_sorts(
    db_session: Session, project: PlanningProject, mixed: dict[str, PlanningFeedback]
) -> None:
    """Oldest, category, status and importance order the list as documented."""

    def order(sort: str) -> list[uuid.UUID]:
        """Lists the ids in a sort order.

        :param sort: One of ``SORTS``.
        :return: Ids in order.
        """
        return ids(fb.feedback_rows(db_session, project, filters=fb.FeedbackFilter(sort=sort)))

    m = mixed
    assert order("oldest") == [m[k].id for k in ("tent", "food", "plan", "misc")]
    # Category order of the enum: setup, catering, process, then none last
    assert order("category") == [m[k].id for k in ("tent", "food", "plan", "misc")]
    # Status order of the enum: new entries (newest first), then adopt
    assert order("status") == [m[k].id for k in ("misc", "food", "tent", "plan")]
    # Importance: high, normal, none, low; "plan" has none, "misc" has none, newest first
    assert order("importance") == [m[k].id for k in ("tent", "misc", "plan", "food")]


def test_authors_lists_names_sorted(
    db_session: Session, project: PlanningProject, mixed: dict[str, PlanningFeedback]
) -> None:
    """The authors of the project are listed by name."""
    assert [name for _id, name in fb.authors(db_session, project)] == [
        "Anna Autorin",
        "Bernd Zweiter",
    ]


# --- Rights ---------------------------------------------------------------------------------


def test_may_capture_with_read_permission(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """organisation.lesen allows noting feedback in any project of the group."""
    ctx = context(db_session, group, make_user(db_session, "Lena Leser"), READ)

    assert fb.may_capture(db_session, ctx, project) is True


def test_may_capture_denies_member_without_rights(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Without any organisation permission nothing may be noted."""
    ctx = context(db_session, group, make_user(db_session, "Nora Nichts"))

    assert fb.may_capture(db_session, ctx, project) is False


def test_may_capture_own_needs_assignment_in_project(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """organisation.eigene alone is enough only for somebody assigned to a shift (card index)."""
    helper = make_user(db_session, "Hanna Helferin")
    ctx = context(db_session, group, helper, OWN)
    assert fb.may_capture(db_session, ctx, project) is False, "not assigned yet"

    area = shifts.create_area(db_session, group, project, AreaValues(name="Kasse"))
    day = shifts.create_day(db_session, group, project, DayValues(day=PAST))
    shift = shifts.create_shift(
        db_session,
        group,
        project,
        ShiftValues(area_id=area.id, day_id=day.id, starts_at=time(14), ends_at=time(18)),
    )
    card = create_person(db_session, group, PersonValues(last_name="Helferin", first_name="Hanna"))
    card.membership_id = ctx.membership.id
    shifts.add_assignment(db_session, group, shift, AssignmentValues(person_id=card.id))
    db_session.commit()

    assert fb.may_capture(db_session, ctx, project) is True
    other_project = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    assert fb.may_capture(db_session, ctx, other_project) is False


def test_may_capture_own_with_task_of_member(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A member responsible for a task of the project works in it."""
    ctx = context(db_session, group, make_user(db_session, "Tom Task"), OWN)
    make_task(db_session, project, "Zelt aufbauen", assignee_membership_id=ctx.membership.id)

    assert fb.may_capture(db_session, ctx, project) is True


def test_may_evaluate_by_permission_or_lead(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """organisation.feedback and the project lead evaluate; a reader does not."""
    judge = context(db_session, group, make_user(db_session, "Jana Jury"), FEEDBACK)
    lead = context(db_session, group, make_user(db_session, "Paul Projektleiter"), READ)
    reader = context(db_session, group, make_user(db_session, "Rita Reader"), READ)
    project.lead_membership_id = lead.membership.id
    db_session.commit()

    assert fb.may_evaluate(judge, project) is True
    assert fb.may_evaluate(lead, project) is True
    assert fb.may_evaluate(reader, project) is False
    assert fb.may_capture(db_session, judge, project) is True, "evaluators may capture"


def test_may_change_own_entries_and_all_for_evaluators(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """The author changes their own entry, a stranger does not, an evaluator may."""
    writer = context(db_session, group, make_user(db_session, "Willi Writer"), READ)
    stranger = context(db_session, group, make_user(db_session, "Sven Stranger"), READ)
    judge = context(db_session, group, make_user(db_session, "Jana Jury"), FEEDBACK)
    entry = note(db_session, group, project, writer.user)

    assert fb.may_change(writer, project, entry) is True
    assert fb.may_change(stranger, project, entry) is False
    assert fb.may_change(judge, project, entry) is True
    assert fb.may_see(stranger, project, entry) is False
    assert fb.may_see(judge, project, entry) is True


def test_feedback_in_group_refuses_other_group(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """An id of another group raises LookupError."""
    entry = note(db_session, group, project, author)
    other = make_group(db_session, "musterhausen")

    assert fb.feedback_in_group(db_session, group, entry.id).id == entry.id
    with pytest.raises(LookupError):
        fb.feedback_in_group(db_session, other, entry.id)


# --- Back into the template -----------------------------------------------------------------


@pytest.fixture
def template_project(db_session: Session, group: Group):  # noqa: ANN201
    """Creates a template with a task, a checklist and a project made from it.

    :param db_session: Database session.
    :param group: The group.
    :return: Tuple of template and project (event day in the past).
    """
    template = create_template(
        db_session,
        group,
        Blueprint(
            name="Sommerfest-Vorlage",
            tasks=[
                TaskPlan(key="bühne", title="Bühne aufbauen", starts=-1, due=-1),
                TaskPlan(key="zelt", title="Zelt bestellen", starts=-14, due=-7),
            ],
            checklists=[
                ChecklistPlan(
                    key="pack", name="Packliste", items=[ItemPlan(title="Verlängerungskabel")]
                )
            ],
        ),
    )
    project = project_from_template(
        db_session, group, template, "Sommerfest 2026", PAST, Assignment()
    )
    db_session.commit()
    return template, project


def adopted(
    db: Session, group: Group, project: PlanningProject, author: User, text: str
) -> PlanningFeedback:
    """Notes an entry and sets its status to "übernehmen".

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param author: Author.
    :param text: Text.
    :return: The entry.
    """
    entry = note(db, group, project, author, text)
    fb.update_feedback(db, entry, fb.FeedbackChange(status=FeedbackStatus.ADOPT), evaluate=True)
    db.commit()
    return entry


def template_tasks(db: Session, template) -> dict[str, TaskPlan]:  # noqa: ANN001
    """Reads the tasks of a template by title.

    :param db: Database session.
    :param template: The template.
    :return: Task plans by title.
    """
    return {task.title: task for task in read_template(db, template).tasks}


def test_preview_template_change_writes_nothing(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """The preview names the change but the template and the entry stay as they were."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Strom am Zelt prüfen\nTage vorher")

    preview = fb.preview_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.TASK, starts=-7, due=-7),
    )
    db_session.expire_all()

    assert preview.template.id == template.id
    assert preview.title == "Strom am Zelt prüfen"
    assert preview.origin == "Sommerfest 2026"
    assert "Strom am Zelt prüfen" in preview.summary
    assert "Strom am Zelt prüfen" not in template_tasks(db_session, template)
    assert entry.status == FeedbackStatus.ADOPT
    assert entry.applied_change is None


@pytest.mark.parametrize("status", [FeedbackStatus.NEW, FeedbackStatus.LATER, FeedbackStatus.DONE])
def test_preview_template_change_refuses_status_other_than_adopt(
    db_session: Session, group: Group, author: User, template_project, status: FeedbackStatus
) -> None:
    """Only entries with the status "übernehmen" can change a template."""
    _template, project = template_project
    entry = note(db_session, group, project, author)
    entry.status = status
    db_session.commit()

    with pytest.raises(PlanningError) as error:
        fb.preview_template_change(
            db_session, group, project, entry, fb.TemplateChange(kind=fb.ChangeKind.TASK)
        )

    assert error.value.field == "status"


def test_preview_template_change_without_template_names_field_template_id(
    db_session: Session, group: Group, author: User
) -> None:
    """A project without origin template and without a chosen one raises for template_id."""
    project = make_project(db_session, group, "Ohne Vorlage", event_starts_on=PAST)
    entry = adopted(db_session, group, project, author, "Etwas Neues")

    with pytest.raises(PlanningError) as error:
        fb.preview_template_change(
            db_session, group, project, entry, fb.TemplateChange(kind=fb.ChangeKind.TASK)
        )

    assert error.value.field == "template_id"


def test_preview_template_change_with_chosen_template_works_without_origin(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A project without origin template can name the template in the change."""
    template, _project = template_project
    project = make_project(db_session, group, "Ohne Vorlage", event_starts_on=PAST)
    entry = adopted(db_session, group, project, author, "Etwas Neues")

    preview = fb.preview_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.TASK, template_id=template.id, due=-2),
    )

    assert preview.template.id == template.id


def test_apply_template_change_adds_task_with_days_and_origin(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A new task lands in the template with its days and the project name as origin."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Strom am Zelt prüfen")
    user = make_user(db_session, "Mara Prüferin")

    preview = fb.apply_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.TASK, starts=-7, due=-5, role="Technik"),
        user,
    )
    db_session.commit()
    db_session.expire_all()

    task = template_tasks(db_session, template)["Strom am Zelt prüfen"]
    assert (task.starts, task.due) == (-7, -5)
    assert task.origin == "Sommerfest 2026"
    assert task.description == "Strom am Zelt prüfen"
    assert task.role == "Technik"
    assert entry.status == FeedbackStatus.DONE
    assert entry.applied_template_id == template.id
    assert entry.applied_by_id == user.id
    assert entry.applied_at is not None
    assert entry.applied_change == preview.data
    assert entry.applied_change["kind"] == "task"


def test_apply_template_change_adds_item_to_existing_checklist(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A new item is appended to a checklist of the template, with origin and time of day."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Mehrfachstecker mitbringen")
    checklist = read_template(db_session, template).checklists[0]

    fb.apply_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(
            kind=fb.ChangeKind.CHECKLIST_ITEM, checklist=checklist.key, at_time=time(9, 30)
        ),
        author,
    )
    db_session.commit()
    db_session.expire_all()

    items = read_template(db_session, template).checklists[0].items
    assert [item.title for item in items] == ["Verlängerungskabel", "Mehrfachstecker mitbringen"]
    assert items[1].origin == "Sommerfest 2026"
    assert items[1].at_time == time(9, 30)
    assert items[0].origin is None
    assert entry.status == FeedbackStatus.DONE


def test_apply_template_change_adds_item_in_new_checklist(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """Without a checklist but with a name a new checklist is created holding the item."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Wasserkanister füllen")

    fb.apply_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.CHECKLIST_ITEM, checklist_name="Küche"),
        author,
    )
    db_session.commit()
    db_session.expire_all()

    lists = {each.name: each for each in read_template(db_session, template).checklists}
    assert [item.title for item in lists["Küche"].items] == ["Wasserkanister füllen"]
    assert lists["Küche"].items[0].origin == "Sommerfest 2026"
    assert len(lists["Packliste"].items) == 1


def test_preview_checklist_item_without_list_and_name_is_refused(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """Neither a checklist nor a name for a new one raises for the field checklist."""
    _template, project = template_project
    entry = adopted(db_session, group, project, author, "Etwas")

    with pytest.raises(PlanningError) as error:
        fb.preview_template_change(
            db_session,
            group,
            project,
            entry,
            fb.TemplateChange(kind=fb.ChangeKind.CHECKLIST_ITEM),
        )

    assert error.value.field == "checklist"


def test_apply_template_change_moves_task(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A moved task keeps its title, gets the new days and the project as origin."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Zelt früher bestellen")
    zelt = template_tasks(db_session, template)["Zelt bestellen"]

    preview = fb.apply_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.RESCHEDULE, task=zelt.key, starts=-30, due=-21),
        author,
    )
    db_session.commit()
    db_session.expire_all()

    moved = template_tasks(db_session, template)["Zelt bestellen"]
    assert (moved.starts, moved.due) == (-30, -21)
    assert moved.origin == "Sommerfest 2026"
    assert preview.before != preview.after
    assert entry.applied_change["before_starts"] == -14
    assert entry.applied_change["before_due"] == -7
    assert entry.status == FeedbackStatus.DONE


def test_preview_reschedule_without_days_or_task_is_refused(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A move needs a task of the template and a new day."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Verschieben")
    zelt = template_tasks(db_session, template)["Zelt bestellen"]

    with pytest.raises(PlanningError) as no_task:
        fb.preview_template_change(
            db_session,
            group,
            project,
            entry,
            fb.TemplateChange(kind=fb.ChangeKind.RESCHEDULE, task="gibt-es-nicht", due=-3),
        )
    with pytest.raises(PlanningError) as no_day:
        fb.preview_template_change(
            db_session,
            group,
            project,
            entry,
            fb.TemplateChange(kind=fb.ChangeKind.RESCHEDULE, task=zelt.key),
        )

    assert no_task.value.field == "task"
    assert no_day.value.field == "due"


def test_apply_template_change_twice_is_refused(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """After applying, the entry is done and cannot change the template again."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Nur einmal")
    change = fb.TemplateChange(kind=fb.ChangeKind.TASK, due=-3)
    fb.apply_template_change(db_session, group, project, entry, change, author)

    with pytest.raises(PlanningError):
        fb.apply_template_change(db_session, group, project, entry, change, author)

    titles = [task.title for task in read_template(db_session, template).tasks]
    assert titles.count("Nur einmal") == 1


def test_change_summary_reads_each_kind_as_text() -> None:
    """The stored change turns into a readable line per kind and into empty text for none."""
    task = fb.change_summary(
        {"kind": "task", "template_kind": "event", "title": "Strom prüfen", "starts": -7, "due": -7}
    )
    item = fb.change_summary(
        {"kind": "checklist_item", "title": "Kabel", "checklist": "Packliste", "at_time": None}
    )
    moved = fb.change_summary(
        {
            "kind": "reschedule",
            "template_kind": "event",
            "title": "Zelt bestellen",
            "before_starts": -14,
            "before_due": -7,
            "starts": -30,
            "due": -21,
        }
    )

    assert "Strom prüfen" in task
    assert "Kabel" in item and "Packliste" in item
    assert "Zelt bestellen" in moved and "→" in moved
    assert fb.change_summary({}) == ""


def test_new_project_from_template_contains_new_task_on_right_day(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A project made after the change has the new task seven days before the event day."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Strom am Zelt prüfen")
    fb.apply_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.TASK, starts=-7, due=-7),
        author,
    )
    db_session.commit()

    new = project_from_template(db_session, group, template, "Sommerfest 2027", FEST, Assignment())
    db_session.commit()

    from tutti.models import PlanningTask

    task = db_session.scalar(
        select(PlanningTask).where(
            PlanningTask.project_id == new.id, PlanningTask.title == "Strom am Zelt prüfen"
        )
    )
    assert task is not None
    assert task.due_on == FEST - timedelta(days=7)
    assert task.starts_on == FEST - timedelta(days=7)


def test_keep_origin_survives_editing_template_task_from_form(
    db_session: Session, group: Group, author: User, template_project
) -> None:
    """A form knows no origin; keep_origin carries it into the edited task."""
    template, project = template_project
    entry = adopted(db_session, group, project, author, "Strom am Zelt prüfen")
    fb.apply_template_change(
        db_session,
        group,
        project,
        entry,
        fb.TemplateChange(kind=fb.ChangeKind.TASK, due=-7),
        author,
    )
    db_session.commit()
    existing = template_tasks(db_session, template)["Strom am Zelt prüfen"]
    from_form = TaskPlan(key=existing.key, title="Strom am Zelt gründlich prüfen", due=-6)

    def change(plan: Blueprint) -> Blueprint:
        """Replaces the task by the one built from the form, as the template page does.

        :param plan: The blueprint of the template.
        :return: The changed blueprint.
        """
        plan.tasks = [
            keep_origin(existing, from_form) if task.key == existing.key else task
            for task in plan.tasks
        ]
        return plan

    edit_template(db_session, template, change)
    db_session.commit()
    db_session.expire_all()

    edited = template_tasks(db_session, template)["Strom am Zelt gründlich prüfen"]
    assert edited.origin == "Sommerfest 2026"
    assert edited.due == -6


def test_keep_origin_for_checklist_keeps_origin_by_title() -> None:
    """Items keep their origin by title; an item with a new title loses it."""
    old = ChecklistPlan(
        key="k",
        name="Packliste",
        items=[ItemPlan(title="Kabel", origin="Sommerfest 2026"), ItemPlan(title="Zange")],
    )
    new = ChecklistPlan(
        key="k", name="Packliste", items=[ItemPlan(title="Kabel"), ItemPlan(title="Hammer")]
    )

    kept = keep_origin(old, new)

    assert [item.origin for item in kept.items] == ["Sommerfest 2026", None]


# --- Sync and deleting ----------------------------------------------------------------------


def test_sync_shows_feedback_only_to_its_author(
    db_session: Session, group: Group, project: PlanningProject, author: User
) -> None:
    """changes_since lists the entries of the viewer's account, not those of others."""
    other = make_user(db_session, "Bernd Zweiter")
    mine_ctx = context(db_session, group, author, "organisation.lesen")
    other_ctx = context(db_session, group, other, "organisation.lesen")
    mine = note(db_session, group, project, author, "Meins")
    theirs = note(db_session, group, project, other, "Deins")

    page = sync.changes_since(db_session, group, None, 100, viewer=mine_ctx)
    seen = sync.changes_since(db_session, group, None, 100, viewer=other_ctx)

    assert page.changed.get("feedback") == [mine.id]
    assert seen.changed.get("feedback") == [theirs.id]


def test_delete_project_removes_feedback(
    db_session: Session,
    settings: Settings,
    group: Group,
    project: PlanningProject,
    author: User,
) -> None:
    """Deleting the project deletes its entries, including merged ones."""
    a = note(db_session, group, project, author, "A")
    b = note(db_session, group, project, author, "B")
    fb.merge_feedback(db_session, a, [b])
    db_session.commit()
    other = make_project(db_session, group, "Herbstkonzert", event_starts_on=PAST)
    kept = note(db_session, group, other, author, "Bleibt")

    delete_project(db_session, project, file_store(settings))
    db_session.commit()

    left = list(db_session.scalars(select(PlanningFeedback.id)))
    assert left == [kept.id]
