# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the schedule of a project as Gantt chart in the organisation module (#446).

Covers the rows (packages with their tasks and milestones, periods of tasks and packages, states,
order, links and violated dependencies, the range and unit of the axis, the overview of
projects), the SVG (no inline style or script, patterns, links to the project page, today and
the event days, violated arrows, the heights shared with layout.css), the PDF (A4 and A3
landscape, several pages for long projects, title, date and legend), the pages (chart, table,
unit to choose, empty state, the link from the project page, the overview on the start page,
404 for another group, the PDF download) and the API.
"""

import re
import uuid
from datetime import date, timedelta
from pathlib import Path

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import any_day
from tutti.models import Group, Membership, PlanningProject, PlanningTask, Role, TaskStatus
from tutti.modules.organisation import gantt as gantt_module
from tutti.modules.organisation.gantt import HEAD, ROW, axis_for, gantt, legend
from tutti.modules.organisation.service import (
    DependencyKind,
    DependencyRef,
    MilestoneValues,
    PackageValues,
    Progress,
    TaskValues,
    create_milestone,
    create_package,
    create_task,
    project_rows,
    set_milestone_reached,
    set_task_status,
)
from tutti.modules.organisation.timeline import (
    MAX_AXIS_DAYS,
    RowKind,
    RowState,
    Timeline,
    TimelineRow,
    TimelineScale,
    auto_scale,
    overview,
    parse_scale,
    project_timeline,
    task_period,
)
from tutti.modules.organisation.timeline_pdf import (
    Paper,
    TimelinePrint,
    render_timeline,
    slices_of,
)
from tutti.ratelimit import DEFAULT_LIMITS, Limit

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"
LAYOUT_CSS = Path(__file__).parent.parent / "src" / "tutti" / "static" / "css" / "layout.css"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates a festival 30 days from today.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(
        db_session, group, "Sommerfest Beispielstadt", event_starts_on=today() + timedelta(days=30)
    )


def day(offset: int) -> date:
    """Gives a day relative to today.

    :param offset: Days from today, negative for the past.
    :return: The day.
    """
    return today() + timedelta(days=offset)


def task(
    db: Session,
    project: PlanningProject,
    title: str,
    first: int | None,
    last: int | None,
    *,
    package_id: uuid.UUID | None = None,
    depends_on: tuple[DependencyRef, ...] = (),
) -> PlanningTask:
    """Creates a task with a period relative to today and commits.

    :param db: Database session.
    :param project: The project.
    :param title: Title.
    :param first: First day from today, ``None`` for none.
    :param last: Due day from today, ``None`` for none.
    :param package_id: Work package.
    :param depends_on: What it waits for.
    :return: The task.
    """
    created = create_task(
        db,
        db.get(Group, project.group_id),
        project,
        TaskValues(
            title=title,
            package_id=package_id,
            starts_on=day(first) if first is not None else None,
            due_on=day(last) if last is not None else None,
            depends_on=depends_on,
        ),
    )
    db.commit()
    return created


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


@pytest.fixture
def plan(db_session: Session, group: Group, project: PlanningProject) -> dict[str, object]:
    """Builds a schedule: a package with a done, a running and an overdue task and a milestone,
    a task without package that begins before the running task ends, an undated task.

    :param db_session: Database session.
    :param group: The group.
    :param project: The project.
    :return: The entries by short name.
    """
    drinks = create_package(db_session, group, project, PackageValues(name="Getränke"))
    db_session.commit()
    done = task(db_session, project, "Angebote", -20, -10, package_id=drinks.id)
    set_task_status(db_session, done, TaskStatus.DONE, None)
    running = task(db_session, project, "Bestellen", -5, 8, package_id=drinks.id)
    set_task_status(db_session, running, TaskStatus.IN_PROGRESS, None)
    late = task(db_session, project, "Wechselgeld", -9, -2, package_id=drinks.id)
    ordered = create_milestone(
        db_session,
        group,
        project,
        MilestoneValues(name="Bestellt", due_on=day(9), package_id=drinks.id),
    )
    pick_up = task(
        db_session,
        project,
        "Abholen",
        4,
        6,
        depends_on=(DependencyRef(DependencyKind.TASK, running.id),),
    )
    undated = task(db_session, project, "Plakate", None, None)
    db_session.commit()
    return {
        "drinks": drinks,
        "done": done,
        "running": running,
        "late": late,
        "ordered": ordered,
        "pick_up": pick_up,
        "undated": undated,
    }


# --- Rows ---------------------------------------------------------------------------------------


def test_task_period_uses_the_day_it_has() -> None:
    """A task with only one of its days lasts that day; without either it has no period."""
    both = PlanningTask(title="A", starts_on=date(2026, 5, 1), due_on=date(2026, 5, 3))
    due = PlanningTask(title="B", due_on=date(2026, 5, 3))
    first = PlanningTask(title="C", starts_on=date(2026, 5, 1))
    none = PlanningTask(title="D")

    assert task_period(both) == (date(2026, 5, 1), date(2026, 5, 3))
    assert task_period(due) == (date(2026, 5, 3), date(2026, 5, 3))
    assert task_period(first) == (date(2026, 5, 1), date(2026, 5, 1))
    assert task_period(none) == (None, None)


def test_rows_put_tasks_and_milestones_below_their_package(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """Package first, its entries indented by first day, then the entries without package."""
    timeline = project_timeline(db_session, project)

    names = [(row.name, row.level) for row in timeline.rows]
    assert names == [
        ("Getränke", 0),
        ("Angebote", 1),
        ("Wechselgeld", 1),
        ("Bestellen", 1),
        ("Bestellt", 1),
        ("Abholen", 0),
        ("Plakate", 0),
    ]


def test_rows_carry_states_periods_and_progress(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """Each task has its state; the package spans its entries and counts its tasks."""
    rows = {row.name: row for row in project_timeline(db_session, project).rows}

    assert rows["Angebote"].state == RowState.DONE
    assert rows["Bestellen"].state == RowState.IN_PROGRESS
    assert rows["Wechselgeld"].state == RowState.OVERDUE
    assert rows["Abholen"].state == RowState.OPEN
    assert rows["Bestellt"].state == RowState.OPEN and rows["Bestellt"].kind == RowKind.MILESTONE
    package = rows["Getränke"]
    assert (package.starts_on, package.ends_on) == (day(-20), day(9))
    assert package.progress == Progress(1, 3)
    assert package.state == RowState.OVERDUE
    assert not rows["Plakate"].dated


def test_package_period_set_by_hand_wins(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A package with its own days keeps them, a package without anything has no bar."""
    setup = create_package(
        db_session,
        group,
        project,
        PackageValues(name="Aufbau", starts_on=day(28), ends_on=day(32)),
    )
    create_package(db_session, group, project, PackageValues(name="Leer"))
    db_session.commit()
    task(db_session, project, "Zelt", 29, 29, package_id=setup.id)

    rows = {row.name: row for row in project_timeline(db_session, project).rows}

    assert (rows["Aufbau"].starts_on, rows["Aufbau"].ends_on) == (day(28), day(32))
    assert rows["Leer"].starts_on is None and rows["Leer"].state == RowState.OPEN


def test_package_begun_by_hand_after_its_tasks_keeps_a_forward_period(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A first day set after the tasks gives no reversed bar: the period runs forward."""
    late = create_package(db_session, group, project, PackageValues(name="Spät", starts_on=day(40)))
    db_session.commit()
    task(db_session, project, "Früh", 10, 12, package_id=late.id)

    rows = {row.name: row for row in project_timeline(db_session, project).rows}

    assert (rows["Spät"].starts_on, rows["Spät"].ends_on) == (day(12), day(40))


def test_package_states_follow_their_tasks(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """All done is done; something done or running is in progress."""
    finished = create_package(db_session, group, project, PackageValues(name="Fertig"))
    started = create_package(db_session, group, project, PackageValues(name="Begonnen"))
    db_session.commit()
    for title in ("A", "B"):
        set_task_status(
            db_session,
            task(db_session, project, title, 1, 2, package_id=finished.id),
            TaskStatus.DONE,
            None,
        )
    set_task_status(
        db_session,
        task(db_session, project, "C", 1, 2, package_id=started.id),
        TaskStatus.DONE,
        None,
    )
    task(db_session, project, "D", 3, 4, package_id=started.id)
    db_session.commit()

    rows = {row.name: row for row in project_timeline(db_session, project).rows}

    assert rows["Fertig"].state == RowState.DONE
    assert rows["Begonnen"].state == RowState.IN_PROGRESS


def test_links_mark_a_violated_dependency(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """ "Abholen" begins before "Bestellen" ends: the link is violated and the row names it."""
    timeline = project_timeline(db_session, project)
    rows = {row.name: row for row in timeline.rows}

    (link,) = timeline.links
    assert link.predecessor == (DependencyKind.TASK, plan["running"].id)  # type: ignore[attr-defined]
    assert link.successor == (DependencyKind.TASK, plan["pick_up"].id)  # type: ignore[attr-defined]
    assert link.violated
    assert rows["Abholen"].late == ("Bestellen",)


def test_link_is_fine_once_the_predecessor_is_done(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """A finished predecessor no longer holds anything up."""
    set_task_status(db_session, plan["running"], TaskStatus.DONE, None)  # type: ignore[arg-type]
    db_session.commit()

    (link,) = project_timeline(db_session, project).links

    assert not link.violated


def test_milestone_waiting_for_a_milestone_draws_a_link(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Links between milestones are kept, a reached one is no longer violated."""
    first = create_milestone(db_session, group, project, MilestoneValues(name="A", due_on=day(5)))
    create_milestone(
        db_session,
        group,
        project,
        MilestoneValues(
            name="B",
            due_on=day(3),
            depends_on=(DependencyRef(DependencyKind.MILESTONE, first.id),),
        ),
    )
    db_session.commit()
    violated = project_timeline(db_session, project).links[0].violated
    set_milestone_reached(db_session, first, today())
    db_session.commit()

    rows = {row.name: row for row in project_timeline(db_session, project).rows}
    assert violated
    assert not project_timeline(db_session, project).links[0].violated
    assert rows["A"].state == RowState.REACHED


def test_axis_spans_rows_event_and_today(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """The axis runs from the earliest day to the event and picks weeks for 51 days."""
    timeline = project_timeline(db_session, project)

    assert (timeline.first, timeline.last) == (day(-20), day(30))
    assert timeline.scale == TimelineScale.WEEK
    assert timeline.event_starts_on == day(30) == timeline.event_ends_on


def test_axis_of_a_closed_project_leaves_out_today(db_session: Session, group: Group) -> None:
    """A finished project of last year is not stretched to today."""
    old = make_project(db_session, group, "Vorjahr", status="done")
    task(db_session, old, "Alt", -400, -390)

    timeline = project_timeline(db_session, old)

    assert timeline.last == day(-390)
    assert timeline.scale == TimelineScale.DAY


def test_empty_project_has_no_axis(db_session: Session, group: Group) -> None:
    """Without any day there is nothing to draw."""
    empty = make_project(db_session, group, "Leer", kind="project")

    timeline = project_timeline(db_session, empty)

    assert timeline.empty and timeline.rows == []


@pytest.mark.parametrize(
    ("days", "scale"),
    [
        (31, TimelineScale.DAY),
        (32, TimelineScale.WEEK),
        (180, TimelineScale.WEEK),
        (181, TimelineScale.MONTH),
    ],
)
def test_auto_scale_by_length(days: int, scale: TimelineScale) -> None:
    """Days up to a month, weeks up to half a year, months beyond."""
    first = date(2026, 1, 1)

    assert auto_scale(first, first + timedelta(days=days - 1)) == scale


def test_parse_scale_ignores_unknown_values() -> None:
    """Anything but a unit means automatic."""
    assert parse_scale("month") == TimelineScale.MONTH
    assert parse_scale("year") is None
    assert parse_scale("") is None


def test_overview_has_one_row_per_project(
    db_session: Session, group: Group, project: PlanningProject, plan: dict[str, object]
) -> None:
    """A project without planning period covers its event day and shows it as a mark."""
    make_project(db_session, group, "Ohne Termin", kind="project")
    entries = project_rows(db_session, group)

    rows = {row.name: row for row in overview(entries).rows}

    festival = rows["Sommerfest Beispielstadt"]
    assert festival.kind == RowKind.PROJECT
    assert (festival.starts_on, festival.ends_on) == (day(30), day(30))
    assert festival.event_starts_on == day(30)
    assert festival.progress == Progress(1, 5)
    assert not rows["Ohne Termin"].dated


# --- SVG ----------------------------------------------------------------------------------------


def href(row: TimelineRow) -> str:
    """Links every row to a fake page, for the drawing tests.

    :param row: The row.
    :return: A path with the id.
    """
    return f"/x#{row.kind.value}-{row.id}"


def test_svg_has_no_inline_style_or_script(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """The CSP forbids both; colours come from classes."""
    chart = gantt(project_timeline(db_session, project), href)

    assert chart is not None
    svg = str(chart.svg)
    assert "style=" not in svg and "<script" not in svg and "<style" not in svg
    assert 'class="nw-gantt-bar nw-gantt-done"' in svg
    assert 'fill="url(#gantt-hatch)"' in svg and 'fill="url(#gantt-alert)"' in svg
    assert "nw-gantt-milestone" in svg and "nw-gantt-track-done" in svg
    assert "nw-gantt-link nw-gantt-link-violated" in svg
    assert "nw-gantt-today" in svg and "nw-gantt-event-band" in svg
    assert "ohne Termin" in svg
    assert f'href="/x#task-{plan["running"].id}"' in svg  # type: ignore[attr-defined]


def test_every_class_of_the_drawing_is_styled(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """A class of the SVG without a rule in layout.css would draw in black."""
    svg = str(gantt(project_timeline(db_session, project), href).svg)  # type: ignore[union-attr]
    legend_svg = "".join(str(entry.svg) for entry in legend())
    css = LAYOUT_CSS.read_text()

    used = {
        name
        for attribute in re.findall(r'class="([^"]*)"', svg + legend_svg)
        for name in attribute.split()
    }

    assert used and all(f".{name}" in css for name in used)


def test_scale_changes_the_width(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """Days are wider than weeks, weeks wider than months."""
    timeline = project_timeline(db_session, project)

    widths = [
        gantt(timeline, href, scale=scale).width  # type: ignore[union-attr]
        for scale in (TimelineScale.DAY, TimelineScale.WEEK, TimelineScale.MONTH)
    ]

    assert widths[0] > widths[1] > widths[2]


def test_axis_aligns_to_whole_units() -> None:
    """Weeks start on Monday, months on the first."""
    week = axis_for(date(2026, 12, 9), date(2026, 12, 20), TimelineScale.WEEK)
    month = axis_for(date(2026, 12, 9), date(2027, 2, 3), TimelineScale.MONTH)

    assert (week.start, week.end) == (date(2026, 12, 7), date(2026, 12, 20))
    assert (month.start, month.end) == (date(2026, 12, 1), date(2027, 2, 28))


def test_month_axis_crosses_the_year() -> None:
    """A December end runs to New Year's Eve, a span over the year keeps whole months."""
    month = axis_for(date(2026, 11, 20), date(2026, 12, 5), TimelineScale.MONTH)

    assert (month.start, month.end) == (date(2026, 11, 1), date(2026, 12, 31))


@pytest.mark.parametrize("scale", [None, *TimelineScale])
def test_mistyped_years_keep_the_chart_drawable(
    db_session: Session, group: Group, project: PlanningProject, scale: TimelineScale | None
) -> None:
    """A year 26 or 9999 from before #1183 neither stretches the axis nor breaks page or PDF."""
    task(db_session, project, "Normal", 2, 5)
    for title, first, last in (
        ("Tippfehler", date(26, 3, 1), date(26, 3, 2)),
        ("Ganz spät", date(9999, 12, 30), date(9999, 12, 31)),
        ("Ganz früh", date.min, date.min),
    ):
        with any_day():
            create_task(
                db_session, group, project, TaskValues(title=title, starts_on=first, due_on=last)
            )
    db_session.commit()

    timeline = project_timeline(db_session, project)
    chart = gantt(timeline, href, scale=scale)
    document = pymupdf.open(stream=render_timeline(sheet(timeline)))

    assert (timeline.last - timeline.first).days <= MAX_AXIS_DAYS  # type: ignore[operator]
    assert timeline.first <= day(2) and day(5) <= timeline.last  # type: ignore[operator]
    assert chart is not None
    assert chart.width < (MAX_AXIS_DAYS + 62) * gantt_module.DAY_WIDTH[chart.scale] + 200
    assert 'width="-' not in chart.svg
    assert document.page_count >= 1


def test_empty_timeline_draws_nothing() -> None:
    """No row with a day gives no chart."""
    empty = Timeline([], [], None, None, today(), TimelineScale.WEEK)

    assert gantt(empty, href) is None


def test_row_and_head_heights_match_the_stylesheet() -> None:
    """The name column and the SVG rows only line up with the same heights."""
    css = LAYOUT_CSS.read_text()

    assert f"--nw-gantt-row: {ROW}px" in css
    assert f"--nw-gantt-head: {HEAD}px" in css


def test_legend_names_every_state() -> None:
    """The legend explains fill and pattern of each state, the overview its own marks."""
    labels = [entry.label for entry in legend()]

    assert {"Erledigt", "In Arbeit", "Offen", "Überfällig", "Entfällt"} <= set(labels)
    assert "Abhängigkeit verletzt" in labels
    assert [entry.label for entry in legend(overview=True)][0].startswith("Projekt")
    assert gantt_module.DAY_WIDTH[TimelineScale.DAY] > gantt_module.DAY_WIDTH[TimelineScale.WEEK]


# --- PDF ----------------------------------------------------------------------------------------


def sheet(timeline: Timeline, paper: Paper = Paper.A4) -> TimelinePrint:
    """Wraps a schedule for the PDF.

    :param timeline: The schedule.
    :param paper: Paper size.
    :return: The sheet.
    """
    return TimelinePrint(
        timeline=timeline,
        project_name="Sommerfest Beispielstadt",
        group_name="Stadtkapelle Beispielstadt",
        drawn_on=today(),
        scale=timeline.scale,
        paper=paper,
    )


def test_pdf_is_landscape_with_title_date_and_legend(
    db_session: Session, project: PlanningProject, plan: dict[str, object]
) -> None:
    """A4 landscape by default, A3 landscape to choose; title, "Stand" and legend on the page."""
    timeline = project_timeline(db_session, project)

    a4 = pymupdf.open(stream=render_timeline(sheet(timeline)))
    a3 = pymupdf.open(stream=render_timeline(sheet(timeline, Paper.A3)))

    assert a4.page_count == 1
    assert round(a4[0].rect.width) == 842 and round(a4[0].rect.height) == 595
    assert round(a3[0].rect.width) == 1191 and round(a3[0].rect.height) == 842
    text = a4[0].get_text()
    assert "Zeitplan: Sommerfest Beispielstadt" in text
    assert f"Stand {today().strftime('%d.%m.%Y')}" in text
    assert "Überfällig" in text and "Abhängigkeit" in text
    assert "Bestellen" in text


def test_long_project_runs_over_several_pages() -> None:
    """Many rows and a long period split into pages, each with its number."""
    first = date(2026, 1, 1)
    rows = [
        TimelineRow(
            kind=RowKind.TASK,
            id=uuid.uuid4(),
            name=f"Aufgabe {number}",
            level=0,
            starts_on=first + timedelta(days=number * 5),
            ends_on=first + timedelta(days=number * 5 + 3),
            state=RowState.OPEN,
        )
        for number in range(80)
    ]
    last = first + timedelta(days=500)
    timeline = Timeline(rows, [], first, last, first, auto_scale(first, last))

    document = pymupdf.open(stream=render_timeline(sheet(timeline)))

    assert document.page_count > 2
    assert f"Seite 1 von {document.page_count}" in document[0].get_text()


def test_slices_hold_whole_units_and_short_ones_stretch() -> None:
    """A long axis is cut at month starts, a short one fills the page."""
    pieces, _ = slices_of(date(2026, 1, 1), date(2027, 12, 31), TimelineScale.MONTH, 500)
    short, per_day = slices_of(date(2026, 1, 1), date(2026, 1, 10), TimelineScale.DAY, 500)

    assert len(pieces) > 1 and all(start.day == 1 for start, _ in pieces)
    assert short == [(date(2026, 1, 1), date(2026, 1, 10))] and per_day * 10 <= 500


def test_pdf_of_an_empty_project_says_so() -> None:
    """Without rows the page carries a note."""
    empty = Timeline([], [], None, None, today(), TimelineScale.WEEK)

    document = pymupdf.open(stream=render_timeline(sheet(empty)))

    assert "Noch keine Arbeitspakete" in document[0].get_text()


def test_pdf_has_a_rate_limit() -> None:
    """Drawing is not cached, so it is limited like the other PDFs."""
    assert DEFAULT_LIMITS["timeline"] == Limit(30, 60)


# --- Pages --------------------------------------------------------------------------------------


def test_member_sees_the_schedule_with_table(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: dict[str, object],
) -> None:
    """A plain member reads the chart, the names link to the project page, the table repeats."""
    log_in(client, join(db_session, group, "Mia").user, settings)

    page = client.get(f"{ORG}/projects/{project.id}/timeline")

    assert page.status_code == 200
    assert "nw-gantt-svg" in page.text and "nw-gantt-names" in page.text
    running = plan["running"].id  # type: ignore[attr-defined]
    assert f'href="{ORG}/projects/{project.id}#task-{running}"' in page.text
    package = plan["drinks"].id  # type: ignore[attr-defined]
    assert f'href="{ORG}/projects/{project.id}#package-{package}"' in page.text
    assert "Als Tabelle" in page.text and "1 von 3 erledigt" in page.text
    assert "Beginnt, bevor „Bestellen“ fertig ist." in page.text
    assert 'aria-current="page">Automatisch' in page.text
    assert "js/gantt.js" in page.text


def test_unit_of_the_axis_can_be_chosen(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: dict[str, object],
) -> None:
    """``?scale=day`` draws days, an unknown value falls back to automatic."""
    log_in(client, join(db_session, group, "Mia").user, settings)

    days = client.get(f"{ORG}/projects/{project.id}/timeline?scale=day")
    unknown = client.get(f"{ORG}/projects/{project.id}/timeline?scale=year")

    assert 'aria-current="page">Tage' in days.text and "Einheit: Tage" in days.text
    assert 'aria-current="page">Automatisch' in unknown.text


def test_project_without_dates_shows_the_empty_state(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without any day the page explains what is missing."""
    log_in(client, join(db_session, group, "Mia").user, settings)
    empty = make_project(db_session, group, "Leer", kind="project")
    make_task(db_session, empty, "Ohne Tag")

    page = client.get(f"{ORG}/projects/{empty.id}/timeline")

    assert page.status_code == 200 and "Noch nichts mit Termin." in page.text
    assert "nw-gantt-svg" not in page.text


def test_project_page_links_the_schedule_and_anchors_packages(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: dict[str, object],
) -> None:
    """The project page leads to the schedule; packages carry the anchor the chart links to."""
    log_in(client, join(db_session, group, "Mia").user, settings)

    page = client.get(f"{ORG}/projects/{project.id}")

    assert f'href="{ORG}/projects/{project.id}/timeline"' in page.text
    assert f'id="package-{plan["drinks"].id}"' in page.text  # type: ignore[attr-defined]


def test_start_page_shows_the_projects_as_gantt(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    project: PlanningProject,
) -> None:
    """The start page draws one row per project that is not over yet."""
    log_in(client, join(db_session, group, "Mia").user, settings)

    page = client.get(ORG)

    assert "Zeitplan der Projekte" in page.text
    assert "nw-gantt-svg" in page.text
    assert f'href="{ORG}/projects/{project.id}"' in page.text
    assert "nw-gantt-event-mark" in page.text


def test_start_page_without_dated_projects_has_no_chart(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A project without any day gives no overview."""
    log_in(client, join(db_session, group, "Mia").user, settings)
    make_project(db_session, group, "Ohne Termin", kind="project")

    page = client.get(ORG)

    assert "Zeitplan der Projekte" not in page.text


def test_pdf_download(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: dict[str, object],
) -> None:
    """A member downloads the PDF; A3 is larger, an unknown paper falls back to A4."""
    log_in(client, join(db_session, group, "Mia").user, settings)
    base = f"{ORG}/projects/{project.id}/timeline.pdf"

    a4 = client.get(base)
    a3 = client.get(f"{base}?paper=a3&scale=month")
    unknown = client.get(f"{base}?paper=letter")

    assert a4.status_code == 200 and a4.headers["content-type"] == "application/pdf"
    assert "attachment" in a4.headers["content-disposition"]
    assert a4.headers["cache-control"] == "private, no-store"
    width = pymupdf.open(stream=a4.content)[0].rect.width
    assert pymupdf.open(stream=a3.content)[0].rect.width > width
    assert pymupdf.open(stream=unknown.content)[0].rect.width == width


def test_schedule_of_another_group_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Page and PDF of a project of another group answer 404."""
    other = make_group(db_session, "andere")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    foreign = make_project(db_session, other, "Fremd")
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    assert client.get(f"{ORG}/projects/{foreign.id}/timeline").status_code == 404
    assert client.get(f"{ORG}/projects/{foreign.id}/timeline.pdf").status_code == 404


# --- API ----------------------------------------------------------------------------------------


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake provider that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def test_api_timeline_gives_rows_with_periods(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: dict[str, object],
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """A member reads rows, dependencies, the event day and the axis."""
    api_member(db_session, group)
    headers = bearer(idp.token())

    answer = client.get(f"{API}/projects/{project.id}/timeline", headers=headers)

    body = answer.json()
    assert answer.status_code == 200
    assert body["project_id"] == str(project.id)
    assert body["scale"] == "week" and body["today"] == today().isoformat()
    assert body["starts_on"] == day(-20).isoformat() and body["ends_on"] == day(30).isoformat()
    assert body["event_starts_on"] == day(30).isoformat()
    package = body["rows"][0]
    assert package["kind"] == "package" and package["level"] == 0
    assert package["progress"] == {"done": 1, "open": 2, "total": 3, "percent": 33}
    pick_up = next(row for row in body["rows"] if row["name"] == "Abholen")
    assert pick_up["starts_on"] == day(4).isoformat() and pick_up["ends_on"] == day(6).isoformat()
    assert pick_up["state"] == "open" and pick_up["schedule_conflict"] == ["Bestellen"]
    undated = next(row for row in body["rows"] if row["name"] == "Plakate")
    assert undated["starts_on"] is None and undated["progress"] is None
    (link,) = body["dependencies"]
    assert link["violated"] is True and link["successor"]["kind"] == "task"


def test_api_timeline_of_an_empty_project(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """Without any day the axis is empty."""
    api_member(db_session, group)
    empty = make_project(db_session, group, "Leer", kind="project")

    body = client.get(f"{API}/projects/{empty.id}/timeline", headers=bearer(idp.token())).json()

    assert body["rows"] == [] and body["scale"] is None and body["starts_on"] is None


def test_api_timeline_of_another_group_is_404(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """A project of another group answers 404."""
    api_member(db_session, group, Role.EDITOR)
    foreign = make_project(db_session, make_group(db_session, "andere"), "Fremd")

    answer = client.get(f"{API}/projects/{foreign.id}/timeline", headers=bearer(idp.token()))

    assert answer.status_code == 404
