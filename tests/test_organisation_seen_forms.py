# SPDX-License-Identifier: AGPL-3.0-or-later
"""Forms of the module Organisation when somebody else saves the same thing meanwhile (#1052).

Every form is opened, the object changes in the database, then the form is sent as a browser would
send it: it comes back with what was typed and saves with the next attempt.
"""

from collections.abc import Callable
from datetime import date, timedelta
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_project,
    make_task,
    make_user,
)
from tests.helpers import log_in
from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    FeedbackStatus,
    Group,
    Membership,
    PlanningProject,
    PlanningTask,
    PlanningTemplateChecklist,
    PlanningTemplateMilestone,
    PlanningTemplatePackage,
    PlanningTemplateTask,
    ProjectStatus,
    RequestStatus,
    Role,
    TaskStatus,
)
from tutti.models.base import Base
from tutti.modules.inventar.service import ensure_default_categories
from tutti.modules.organisation.blueprint import (
    Blueprint,
    ChecklistPlan,
    MilestonePlan,
    PackagePlan,
    TaskPlan,
)
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
)
from tutti.modules.organisation.bring_slips import SlipTemplateValues, create_slip_template
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    create_checklist,
    items,
)
from tutti.modules.organisation.contacts import ContactValues, create_contact
from tutti.modules.organisation.feedback import (
    FeedbackChange,
    create_feedback,
    update_feedback,
)
from tutti.modules.organisation.helpers import (
    Asker,
    PersonValues,
    add_requests,
    create_person,
    set_request_status,
)
from tutti.modules.organisation.info_sheets import save_sheet, sheet_row, sheet_values
from tutti.modules.organisation.module_links import ReservationValues, create_reservation
from tutti.modules.organisation.notes import NoteValues, create_note
from tutti.modules.organisation.plan_templates import create_template
from tutti.modules.organisation.print_templates import (
    INFO_SHEET,
    group_texts,
    reset_group_texts,
    set_group_texts,
)
from tutti.modules.organisation.service import (
    MilestoneValues,
    PackageValues,
    create_milestone,
    create_package,
    delete_task,
    set_project_status,
    set_task_status,
)
from tutti.modules.organisation.shifts import (
    AreaValues,
    DayValues,
    create_area,
    create_day,
    delete_area,
)

ORG = "/g/beispiel/organisation"
FEST = date(2027, 7, 3)
MESSAGE = "Inzwischen wurde hier etwas anderes gespeichert"


class FormReader(HTMLParser):
    """Collects the forms of a page with the fields a browser would send."""

    def __init__(self) -> None:
        """Starts without a form."""
        super().__init__()
        self.forms: list[tuple[str, dict[str, str | list[str]]]] = []
        self.select = self.area = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Notes forms and the values of their fields.

        :param tag: Name of the tag.
        :param attrs: Its attributes.
        """
        given = {name: value or "" for name, value in attrs}
        name = given.get("name", "")
        if tag == "form":
            self.forms.append((given.get("action", ""), {}))
        elif not self.forms:
            return
        elif tag == "input" and name:
            if given.get("type") not in ("checkbox", "radio") or "checked" in given:
                self.forms[-1][1][name] = given.get("value", "")
        elif tag == "select":
            self.select = name
        elif tag == "option" and self.select:
            if "selected" in given or self.select not in self.forms[-1][1]:
                self.forms[-1][1][self.select] = given.get("value", "")
        elif tag == "textarea":
            self.area = name
            self.forms[-1][1][name] = ""

    def handle_endtag(self, tag: str) -> None:
        """Leaves a selection or text area.

        :param tag: Name of the tag.
        """
        if tag == "select":
            self.select = ""
        elif tag == "textarea":
            self.area = ""

    def handle_data(self, data: str) -> None:
        """Takes the text of a text area.

        :param data: The text.
        """
        if self.area:
            self.forms[-1][1][self.area] += data


def fields(html: str, action: str) -> dict[str, str | list[str]]:
    """Reads the form that is sent to an address.

    :param html: The page.
    :param action: The address.
    :return: Its fields.
    """
    reader = FormReader()
    reader.feed(html)
    return next(values for target, values in reader.forms if target == action)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group with the modules the forms need.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "organisation", "inventar"]
    ensure_default_categories(db_session, created)
    db_session.commit()
    return created


@pytest.fixture
def editor(client: TestClient, settings: Settings, db_session: Session, group: Group) -> Membership:
    """Logs in a member with every right of the module.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The membership.
    """
    member = add_member(db_session, group, make_user(db_session, "Ella"), Role.EDITOR)
    db_session.commit()
    log_in(client, member.user, settings)
    return member


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates the project.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest", event_starts_on=FEST)


# What a form changes: page, address it is sent to, the object, the field somebody else changes
# there, and the field typed into the form (as in the form and at the object)
Case = tuple[str, str, Callable[[], Base], str, str, str]


def cases(
    db: Session, group: Group, editor: Membership, project: PlanningProject
) -> dict[str, Case]:
    """Creates one object per form.

    :param db: Database session.
    :param group: The group.
    :param editor: Member with every right.
    :param project: The project.
    :return: The forms by name.
    """
    ctx = GroupContext(
        group,
        editor.user,
        editor,
        frozenset(each.permission for role in editor.roles for each in role.permissions),
    )
    task = make_task(db, project, "Bänke holen")
    package = create_package(db, group, project, PackageValues("Technik"))
    milestone = create_milestone(db, group, project, MilestoneValues("Plakate", FEST))
    checklist = create_checklist(
        db, group, project, ChecklistValues("Aufbau"), [ItemValues("Zelt")]
    )
    item = items(db, checklist)[0]
    contact = create_contact(db, group, ContactValues("Erika Beispiel"))
    helper = create_person(db, group, PersonValues(last_name="Muster", first_name="Mia"))
    request = add_requests(db, group, project, [helper.id])[0]
    note = create_note(db, group, project, NoteValues("Besprechung"), editor.user)
    template = create_template(
        db,
        group,
        Blueprint(
            name="Fest",
            packages=[PackagePlan("p", "Technik")],
            tasks=[TaskPlan("t", "Bänke holen", package="p")],
            milestones=[MilestonePlan("m", "Plakate", -14, depends_on=["t"])],
            checklists=[ChecklistPlan("c", "Aufbau")],
        ),
    )
    slip = create_slip_template(db, group, SlipTemplateValues("Kuchen"))
    feedback, _new = create_feedback(db, group, project, "Zu wenig Bänke", editor.user)
    area = create_area(db, group, project, AreaValues("Bar"))
    day = create_day(db, group, project, DayValues(FEST))
    category = create_category(db, group, project, CategoryValues(day.id, "Kuchen", 5))
    pledge = add_pledge(db, group, category, PledgeValues(name="Uta"))
    tent = make_inventory_item(db, group, "Zelt")
    reservation = create_reservation(
        db, ctx, project, ReservationValues("inventar.item", tent.id, FEST, FEST)
    )
    save_sheet(db, group, project, sheet_values(db, group, project))
    db.commit()

    def edited(path: str, row: Base, theirs: str, typed: str, column: str = "") -> Case:
        """Describes a form with a page of its own.

        :param path: Address below the module.
        :param row: The object.
        :param theirs: Column somebody else changes.
        :param typed: Field typed into.
        :param column: Its column, the same name by default.
        :return: The case.
        """
        return f"{ORG}{path}/edit", f"{ORG}{path}", lambda: row, theirs, typed, column or typed

    def entry(kind: str, model: type[Base], theirs: str, typed: str, column: str) -> Case:
        """Describes the form of an entry of the template; saving may write new rows.

        :param kind: Path segment of the entries.
        :param model: Their table.
        :param theirs: Column somebody else changes.
        :param typed: Field typed into.
        :param column: Its column.
        :return: The case.
        """
        query = select(model).where(model.template_id == template.id)
        path = f"{ORG}/templates/{template.id}/{kind}/{db.scalars(query).one().id}"
        return path, path, lambda: db.scalars(query).one(), theirs, typed, column

    asked = f"{ORG}/helper-requests/{request.id}"
    setup = f"{ORG}/projects/{project.id}/shifts/setup"
    slips = f"{ORG}/print-templates/slips/{slip.id}"
    remark = f"{ORG}/feedback/{feedback.id}/edit"
    sheet = f"{ORG}/projects/{project.id}/info-sheet"
    review = f"{ORG}/projects/{project.id}/review"
    bring = f"{ORG}/bring-categories/{category.id}"
    assert ctx.can("organisation.schreiben")
    return {
        "project": edited(f"/projects/{project.id}", project, "location", "description"),
        "task": edited(f"/tasks/{task.id}", task, "title", "description"),
        "package": edited(f"/packages/{package.id}", package, "name", "description"),
        "milestone": edited(f"/milestones/{milestone.id}", milestone, "due_time", "name"),
        "checklist": edited(f"/checklists/{checklist.id}", checklist, "name", "name"),
        "checklist item": edited(f"/checklist-items/{item.id}", item, "assignee_name", "title"),
        "contact": edited(f"/contacts/{contact.id}", contact, "note", "company"),
        "helper": edited(f"/helpers/{helper.id}", helper, "note", "affiliation"),
        "request": (asked, asked, lambda: request, "wishes", "note", "note"),
        "reservation": edited(f"/reservations/{reservation.id}", reservation, "note", "note"),
        "note": edited(f"/notes/{note.id}", note, "title", "body"),
        "template": edited(f"/templates/{template.id}", template, "location", "description"),
        "pledge": edited(f"/bring-pledges/{pledge.id}", pledge, "variety", "hint"),
        "category": (
            bring,
            f"{bring}#kategorie",
            lambda: category,
            "drop_off_place",
            "name",
            "name",
        ),
        "review": (review, review, lambda: project, "review", "review", "review"),
        "info sheet": (sheet, sheet, lambda: sheet_row(db, project), "intro", "closing", "closing"),
        "template package": entry(
            "packages", PlanningTemplatePackage, "description", "name", "name"
        ),
        "template task": entry("tasks", PlanningTemplateTask, "assignee_role", "name", "title"),
        "template milestone": entry(
            "milestones", PlanningTemplateMilestone, "name", "name", "name"
        ),
        "template checklist": entry(
            "checklists", PlanningTemplateChecklist, "name", "name", "name"
        ),
        "feedback": (remark, remark, lambda: feedback, "body", "text", "body"),
        "slip template": (slips, slips, lambda: slip, "title", "body", "body"),
        "shift day": (
            setup,
            f"{ORG}/shift-days/{day.id}#tag-{day.id}",
            lambda: day,
            "title",
            "title",
            "title",
        ),
        "shift area": (
            setup,
            f"{ORG}/shift-areas/{area.id}#bereich-{area.id}",
            lambda: area,
            "location",
            "hint",
            "hint",
        ),
    }


def test_no_form_takes_back_what_somebody_else_saved(
    client: TestClient,
    db_session: Session,
    group: Group,
    editor: Membership,
    project: PlanningProject,
) -> None:
    """The form comes back with the typed text and saves when it is sent once more."""
    failed = {}
    for name, (page, action, row, theirs, typed, column) in cases(
        db_session, group, editor, project
    ).items():
        form = fields(client.get(page).text, action)
        assert form.get("seen"), name
        unchanged = client.post(action, data=form, follow_redirects=False).status_code
        value = "12:30" if theirs == "due_time" else "von jemand anderem"
        setattr(row(), theirs, value)
        db_session.commit()

        refused = client.post(action, data=form | {typed: "getippt"}, follow_redirects=False)
        db_session.expire_all()
        kept = str(getattr(row(), theirs)).startswith(value)
        again = fields(refused.text, action) if refused.status_code != 303 else {}
        saved = client.post(action, data=again, follow_redirects=False).status_code
        # A double click sends the same once more, the page still knows the state before
        twice = client.post(action, data=again, follow_redirects=False).status_code
        db_session.expire_all()

        result = (
            unchanged,
            refused.status_code in (400, 422),
            MESSAGE in refused.text,
            kept,
            again.get(typed),
            saved,
            twice,
            getattr(row(), column),
        )
        if result != (303, True, True, True, "getippt", 303, 303, "getippt"):
            failed[name] = result

    assert not failed


def test_the_default_texts_of_a_sheet_are_not_taken_back(
    client: TestClient, db_session: Session, group: Group, editor: Membership
) -> None:
    """Also when somebody else saves the first own texts of the group or drops them."""
    page = f"{ORG}/print-templates"
    action = f"{page}/{INFO_SHEET}#{INFO_SHEET}"
    form = fields(client.get(page).text, action)
    assert form["seen"]
    set_group_texts(db_session, group, INFO_SHEET, {"intro": "Von jemand anderem"})
    db_session.commit()

    refused = client.post(action, data=form | {"closing": "getippt"}, follow_redirects=False)
    db_session.expire_all()
    assert refused.status_code == 422 and MESSAGE in refused.text
    assert group_texts(db_session, group, INFO_SHEET)["intro"] == "Von jemand anderem"
    again = fields(refused.text, action)
    assert (again["closing"], again["intro"]) == ("getippt", form["intro"])
    assert client.post(action, data=again, follow_redirects=False).status_code == 303
    db_session.expire_all()
    assert group_texts(db_session, group, INFO_SHEET)["closing"] == "getippt"

    form = fields(client.get(page).text, action)
    reset_group_texts(db_session, group, INFO_SHEET)
    db_session.commit()
    changed = form | {"closing": "neu", "seen": "x" * 5000}
    assert client.post(action, data=changed, follow_redirects=False).status_code == 422
    old = {name: value for name, value in changed.items() if not name.startswith("seen")}
    assert client.post(action, data=old, follow_redirects=False).status_code == 303


def test_a_refused_row_of_the_setup_leaves_the_others_alone(
    client: TestClient,
    db_session: Session,
    group: Group,
    editor: Membership,
    project: PlanningProject,
) -> None:
    """The message stands at the area it is about; a deleted area is not found."""
    bar = create_area(db_session, group, project, AreaValues("Bar"))
    grill = create_area(db_session, group, project, AreaValues("Grill"))
    db_session.commit()
    page = f"{ORG}/projects/{project.id}/shifts/setup"
    paths = [f"{ORG}/shift-areas/{each.id}#bereich-{each.id}" for each in (bar, grill)]
    form = fields(client.get(page).text, paths[0])
    bar.name = "Theke"
    db_session.commit()

    refused = client.post(paths[0], data=form | {"name": "Ausschank"})

    assert refused.text.count(MESSAGE) == 1
    assert [fields(refused.text, path)["name"] for path in paths] == ["Ausschank", "Grill"]
    assert f'href="{page}#bereich-{bar.id}"' in refused.text
    delete_area(db_session, bar)
    db_session.commit()
    assert client.post(paths[0], data=form).status_code == 404


def test_the_status_of_feedback_set_in_the_list_survives(
    client: TestClient,
    db_session: Session,
    group: Group,
    editor: Membership,
    project: PlanningProject,
) -> None:
    """The page "Ergänzen" keeps a status set meanwhile, unless it is changed there."""
    entry, _new = create_feedback(db_session, group, project, "Zu wenig Bänke", editor.user)
    db_session.commit()
    path = f"{ORG}/feedback/{entry.id}/edit"
    form = fields(client.get(path).text, path)
    update_feedback(db_session, entry, FeedbackChange(status=FeedbackStatus.DONE), evaluate=True)
    db_session.commit()

    sent = client.post(path, data=form | {"text": "Mehr Bänke"}, follow_redirects=False)
    db_session.expire_all()

    assert sent.status_code == 303
    assert (entry.status, entry.body) == (FeedbackStatus.DONE, "Mehr Bänke")


def test_a_quick_tick_survives_the_open_form(
    client: TestClient,
    db_session: Session,
    group: Group,
    editor: Membership,
    project: PlanningProject,
) -> None:
    """Task, request and project keep the status set meanwhile, unless the form changes it."""
    task = make_task(db_session, project, "Bänke holen")
    helper = create_person(db_session, group, PersonValues(last_name="Muster"))
    request = add_requests(db_session, group, project, [helper.id])[0]
    db_session.commit()
    paths = {
        "task": f"{ORG}/tasks/{task.id}",
        "request": f"{ORG}/helper-requests/{request.id}",
        "project": f"{ORG}/projects/{project.id}",
    }
    # The form of a request is its own page
    pages = {name: p if name == "request" else f"{p}/edit" for name, p in paths.items()}
    forms = {name: fields(client.get(pages[name]).text, p) for name, p in paths.items()}
    set_task_status(db_session, task, TaskStatus.DONE, editor.user)
    set_request_status(db_session, request, RequestStatus.ASKED, Asker(editor.id, "Ella"))
    set_project_status(db_session, project, ProjectStatus.DONE, today())
    db_session.commit()

    for name, text in (("task", "description"), ("request", "note"), ("project", "description")):
        sent = client.post(paths[name], data=forms[name] | {text: "neu"}, follow_redirects=False)
        assert sent.status_code == 303, name
    db_session.expire_all()

    assert (task.status, task.description) == (TaskStatus.DONE, "neu")
    assert task.completed_at is not None
    assert (request.status, request.note) == (RequestStatus.ASKED, "neu")
    assert request.requested_on is not None
    assert (project.status, project.closed_on) == (ProjectStatus.DONE, today())

    form = fields(client.get(f"{paths['task']}/edit").text, paths["task"])
    client.post(paths["task"], data=form | {"status": "open"})
    db_session.expire_all()
    assert task.status == TaskStatus.OPEN


def test_sending_the_same_text_twice_is_no_conflict(
    client: TestClient,
    db_session: Session,
    group: Group,
    editor: Membership,
    project: PlanningProject,
) -> None:
    """Line breaks of the browser and blanks at the edges make no difference."""
    note = create_note(db_session, group, project, NoteValues("Besprechung"), editor.user)
    db_session.commit()
    path = f"{ORG}/notes/{note.id}"
    form = fields(client.get(f"{path}/edit").text, path) | {"body": " Zelt\r\nBänke "}

    first = client.post(path, data=form, follow_redirects=False)
    second = client.post(path, data=form, follow_redirects=False)
    other = client.post(path, data=form | {"body": "Zelt"}, follow_redirects=False)

    assert (first.status_code, second.status_code) == (303, 303)
    assert other.status_code != 303 and MESSAGE in other.text


def test_a_deleted_object_is_not_found_and_old_pages_still_save(
    client: TestClient, db_session: Session, editor: Membership, project: PlanningProject
) -> None:
    """A form without the hidden fields (opened before an update) is saved as before."""
    task = make_task(db_session, project, "Bänke holen", due_on=FEST - timedelta(days=1))
    db_session.commit()
    path = f"{ORG}/tasks/{task.id}"
    form = fields(client.get(f"{path}/edit").text, path)
    broken = client.post(path, data=form | {"seen_quick": "{", "title": "Tische holen"})
    old = {name: value for name, value in form.items() if not name.startswith("seen")}

    assert broken.status_code == 200
    assert client.post(path, data=old | {"title": "Stühle holen"}).status_code == 200
    db_session.expire_all()
    assert db_session.get_one(PlanningTask, task.id).title == "Stühle holen"
    delete_task(db_session, task)
    db_session.commit()
    assert client.post(path, data=form).status_code == 404
