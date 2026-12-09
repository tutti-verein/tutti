# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web pages of the feedback of events (#620).

Covers the quick entry (htmx answer with the empty form and the new row, error at the field, the
same ``client_id`` twice, the plain form with a redirect), the rights (members see and change only
their own entries, evaluators with ``organisation.feedback`` and the lead see all, an assigned
member with only ``organisation.eigene`` reaches the page of their project and no other, a member
without either gets 403), the status set in the row, "Ergänzen" with links and a photo, merging and
splitting, the export as CSV and PDF, and taking an entry into the template: the preview writes
nothing, confirming needs ``organisation.vorlagen`` and a project made from the template then holds
the new task. Also the button on the project page, the link under "Meine Aufgaben" and the badge
"aus Feedback" on the template page.
"""

import io
from datetime import date

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    FeedbackCategory,
    FeedbackStatus,
    Group,
    GroupRole,
    Membership,
    PlanningAttachment,
    PlanningFeedback,
    PlanningProject,
    PlanningTask,
    Role,
    RolePermission,
    User,
)
from tutti.modules.organisation import feedback as fb
from tutti.modules.organisation.access import FEEDBACK, OWN, READ, TEMPLATES, WRITE
from tutti.modules.organisation.blueprint import Assignment, read_template
from tutti.modules.organisation.plan_templates import project_from_template, save_as_template
from tutti.modules.organisation.service import Person, ProjectValues, create_project

ORG = "/g/beispiel/organisation"
# The event lies in the past, so entries noted now are "after the event"
PAST = date(2026, 6, 6)
HTMX = {"HX-Request": "true"}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates the summer festival of the group, held in the past.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=PAST)


def only_with(db: Session, group: Group, name: str, *permissions: str) -> Membership:
    """Adds a member whose only role holds exactly the given permissions.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param permissions: Keys of the permissions, none for a member without rights here.
    :return: The membership.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    membership = add_member(db, group, make_user(db, name), Role.MEMBER, extra_roles=())
    membership.roles = [role]
    db.commit()
    return membership


def note(
    db: Session, group: Group, project: PlanningProject, user: User, text: str
) -> PlanningFeedback:
    """Notes an entry through the service.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param user: Author.
    :param text: The text.
    :return: The entry.
    """
    entry, _created = fb.create_feedback(db, group, project, text, user)
    db.commit()
    return entry


def png() -> bytes:
    """Draws a small picture to upload as a photo.

    :return: PNG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 120, 40)).save(buffer, "PNG")
    return buffer.getvalue()


def test_quick_entry_by_htmx_returns_empty_form_and_new_row(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """htmx gets the emptied form and the row out of band; errors stay at the field."""
    reader = only_with(db_session, group, "Rita", READ)
    log_in(client, reader.user, settings)
    base = f"{ORG}/projects/{project.id}/feedback"

    page = client.get(base)
    saved = client.post(base, data={"text": "Strom am Zelt fehlte", "client_id": ""}, headers=HTMX)
    empty = client.post(base, data={"text": "  "}, headers=HTMX)
    plain_empty = client.post(base, data={"text": ""})

    assert page.status_code == 200
    assert "autofocus" in page.text and 'enterkeyhint="send"' in page.text
    assert saved.status_code == 200
    assert 'hx-swap-oob="afterbegin:#feedback-list"' in saved.text
    assert "Strom am Zelt fehlte" in saved.text
    # The form came back empty: the text only stands in the row
    assert saved.text.count("Strom am Zelt fehlte") == 1
    assert empty.status_code == 200 and "is-invalid" in empty.text
    assert plain_empty.status_code == 400 and "is-invalid" in plain_empty.text
    entries = db_session.scalars(select(PlanningFeedback)).all()
    assert [(each.body, each.author_id) for each in entries] == [
        ("Strom am Zelt fehlte", reader.user.id)
    ]


def test_plain_form_redirects_and_same_client_id_saves_once(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Without htmx the form redirects back; a form sent twice saves one entry."""
    reader = only_with(db_session, group, "Rita", READ)
    log_in(client, reader.user, settings)
    base = f"{ORG}/projects/{project.id}/feedback"
    data = {"text": "Kasse zu klein", "client_id": "8c1f4e5a-3e3c-4a51-9d55-0f6d8e2b9a10"}

    first = client.post(base, data=data, follow_redirects=False)
    second = client.post(base, data=data, follow_redirects=False)

    assert first.status_code == 303 and first.headers["location"] == base
    assert second.status_code == 303
    assert db_session.scalars(select(PlanningFeedback)).all()[0].body == "Kasse zu klein"
    assert len(db_session.scalars(select(PlanningFeedback)).all()) == 1


def test_members_see_and_change_only_their_own_entries(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Another member's entry is not listed and answers 404; the status is for evaluators."""
    anna = only_with(db_session, group, "Anna", READ)
    bert = only_with(db_session, group, "Bert", READ)
    foreign = note(db_session, group, project, anna.user, "Anna sagt etwas")
    own = note(db_session, group, project, bert.user, "Bert sagt etwas")
    log_in(client, bert.user, settings)

    page = client.get(f"{ORG}/projects/{project.id}/feedback")
    edit_foreign = client.get(f"{ORG}/feedback/{foreign.id}/edit")
    change_foreign = client.post(f"{ORG}/feedback/{foreign.id}/edit", data={"text": "x"})
    delete_foreign = client.post(f"{ORG}/feedback/{foreign.id}/delete")
    status_own = client.post(f"{ORG}/feedback/{own.id}/status", data={"status": "adopt"})
    export = client.get(f"{ORG}/projects/{project.id}/feedback/export.csv")
    apply = client.get(f"{ORG}/feedback/{own.id}/apply")

    assert page.status_code == 200
    assert "Bert sagt etwas" in page.text and "Anna sagt etwas" not in page.text
    assert 'id="feedback-merge"' not in page.text
    assert edit_foreign.status_code == 404
    assert change_foreign.status_code == 404 and delete_foreign.status_code == 404
    assert status_own.status_code == 403
    assert export.status_code == 403 and apply.status_code == 403
    db_session.expire_all()
    assert foreign.body == "Anna sagt etwas" and own.status == FeedbackStatus.NEW


def test_evaluator_and_lead_see_all_entries_with_filter(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """``organisation.feedback`` and the lead of the project see every entry and filter them."""
    lead = only_with(db_session, group, "Lena", OWN)
    project = create_project(
        db_session,
        group,
        ProjectValues(
            name="Herbstfest Beispielstadt",
            event_starts_on=PAST,
            lead=Person(membership_id=lead.id),
        ),
    )
    db_session.commit()
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    anna = only_with(db_session, group, "Anna", READ)
    first = note(db_session, group, project, anna.user, "Zu wenig Becher")
    second = note(db_session, group, project, lead.user, "Bühne zu klein")
    fb.update_feedback(
        db_session,
        second,
        fb.FeedbackChange(category=FeedbackCategory.SETUP),
        evaluate=True,
    )
    db_session.commit()
    base = f"{ORG}/projects/{project.id}/feedback"

    log_in(client, evaluator.user, settings)
    everything = client.get(base)
    without_category = client.get(base, params={"category": "none"})
    by_author = client.get(base, params={"author": str(lead.user.id)})
    log_in(client, lead.user, settings)
    as_lead = client.get(base)

    for page in (everything, as_lead):
        assert page.status_code == 200
        assert "Zu wenig Becher" in page.text and "Bühne zu klein" in page.text
        assert 'id="feedback-merge"' in page.text
    assert "Zu wenig Becher" in without_category.text
    assert "Bühne zu klein" not in without_category.text
    assert "Bühne zu klein" in by_author.text and "Zu wenig Becher" not in by_author.text
    assert first.id != second.id


def test_assigned_member_with_own_tasks_reaches_only_their_project(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """``organisation.eigene`` reaches a project one works in; others 404, no right 403."""
    helper = only_with(db_session, group, "Hugo", OWN)
    make_task(db_session, project, "Kasse besetzen", assignee_membership_id=helper.id)
    other = make_project(db_session, group, "Winterfeier Beispielstadt", event_starts_on=PAST)
    nobody = only_with(db_session, group, "Nora")
    log_in(client, helper.user, settings)

    page = client.get(f"{ORG}/projects/{project.id}/feedback")
    saved = client.post(
        f"{ORG}/projects/{project.id}/feedback", data={"text": "Wechselgeld fehlte"}
    )
    foreign = client.get(f"{ORG}/projects/{other.id}/feedback")
    mine = client.get(f"{ORG}/mine")
    log_in(client, nobody.user, settings)
    refused = client.get(f"{ORG}/projects/{project.id}/feedback")

    assert page.status_code == 200 and saved.status_code == 200
    assert foreign.status_code == 404
    assert mine.status_code == 200
    assert f"/projects/{project.id}/feedback" in mine.text
    assert f"/projects/{other.id}/feedback" not in mine.text
    assert refused.status_code == 403


def test_status_in_the_row_and_details_on_the_edit_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Evaluators set the status by htmx; the edit page links a task and takes a photo."""
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    anna = only_with(db_session, group, "Anna", READ)
    task = make_task(db_session, project, "Strom legen")
    entry = note(db_session, group, project, anna.user, "Strom am Zelt fehlte")

    log_in(client, anna.user, settings)
    edited = client.post(
        f"{ORG}/feedback/{entry.id}/edit",
        data={
            "text": "Strom am Zelt fehlte ganz",
            "category": "technology",
            "importance": "high",
            "task_id": str(task.id),
            "status": "rejected",
        },
        follow_redirects=False,
    )
    photo = client.post(
        f"{ORG}/feedback/{entry.id}/photo",
        files={"file": ("zelt.png", png(), "image/png")},
        follow_redirects=False,
    )
    log_in(client, evaluator.user, settings)
    row = client.post(f"{ORG}/feedback/{entry.id}/status", data={"status": "adopt"}, headers=HTMX)
    page = client.get(f"{ORG}/projects/{project.id}/feedback")

    assert edited.status_code == 303 and photo.status_code == 303
    assert row.status_code == 200 and f'id="feedback-{entry.id}"' in row.text
    assert "In Vorlage übernehmen" in row.text
    db_session.expire_all()
    assert entry.body == "Strom am Zelt fehlte ganz"
    assert entry.category == FeedbackCategory.TECHNOLOGY and entry.task_id == task.id
    # The member's status was ignored, the evaluator's counts
    assert entry.status == FeedbackStatus.ADOPT
    photos = db_session.scalars(
        select(PlanningAttachment).where(PlanningAttachment.feedback_id == entry.id)
    ).all()
    assert len(photos) == 1
    assert (
        f"/feedback/{entry.id}/photos/{photos[0].id}/" in page.text
        and "Aufgabe: Strom legen" in page.text
    )


def test_merge_and_unmerge(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The first ticked entry stays, the others hang below; "Trennen" lists one again."""
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    first = note(db_session, group, project, evaluator.user, "Becher fehlten")
    second = note(db_session, group, project, evaluator.user, "Zu wenig Becher")
    other_project = make_project(db_session, group, "Winterfeier", event_starts_on=PAST)
    stranger = note(db_session, group, other_project, evaluator.user, "Anderes Projekt")
    log_in(client, evaluator.user, settings)
    base = f"{ORG}/projects/{project.id}/feedback"

    alone = client.post(f"{base}/merge", data={"ids": [str(first.id)]}, follow_redirects=False)
    foreign = client.post(
        f"{base}/merge", data={"ids": [str(first.id), str(stranger.id)]}, follow_redirects=False
    )
    merged = client.post(
        f"{base}/merge", data={"ids": [str(first.id), str(second.id)]}, follow_redirects=False
    )
    db_session.expire_all()
    merged_into = second.merged_into_id
    page = client.get(base)
    split = client.post(f"{ORG}/feedback/{second.id}/unmerge", follow_redirects=False)

    assert alone.status_code == 303 and foreign.status_code == 404
    assert merged.status_code == 303 and merged_into == first.id
    assert "1 zusammengeführter Eintrag" in page.text and "Trennen" in page.text
    assert split.status_code == 303
    db_session.expire_all()
    assert second.merged_into_id is None


def test_export_as_csv_and_pdf(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Evaluators download the list; the CSV uses semicolons and names the project."""
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    note(db_session, group, project, evaluator.user, "Strom am Zelt; zu schwach")
    log_in(client, evaluator.user, settings)
    base = f"{ORG}/projects/{project.id}/feedback"

    csv = client.get(f"{base}/export.csv")
    pdf = client.get(f"{base}/export.pdf", params={"status": "new"})

    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    text = csv.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Zeitpunkt;Phase;Verfasser")
    assert '"Strom am Zelt; zu schwach"' in text and "Eva" in text
    assert "Sommerfest%20Beispielstadt.csv" in csv.headers["content-disposition"]
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_apply_previews_then_needs_the_template_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The preview writes nothing; confirming needs ``organisation.vorlagen`` and then a new
    project from the template holds the task with its origin."""
    template = save_as_template(db_session, group, project, "Sommerfest", {})
    project.origin_template_id = template.id
    db_session.commit()
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    keeper = only_with(db_session, group, "Vera", READ, FEEDBACK, TEMPLATES, WRITE)
    entry = note(db_session, group, project, evaluator.user, "Strom am Zelt prüfen")
    fb.update_feedback(
        db_session, entry, fb.FeedbackChange(status=FeedbackStatus.ADOPT), evaluate=True
    )
    db_session.commit()
    url = f"{ORG}/feedback/{entry.id}/apply"
    change = {"kind": "task", "template_id": "", "due": "-7", "action": "preview"}

    log_in(client, evaluator.user, settings)
    form = client.get(url)
    preview = client.post(url, data=change)
    refused = client.post(url, data={**change, "action": "confirm"})
    db_session.expire_all()
    untouched = [each.title for each in read_template(db_session, template).tasks]
    log_in(client, keeper.user, settings)
    confirmed = client.post(url, data={**change, "action": "confirm"}, follow_redirects=False)
    template_page = client.get(f"{ORG}/templates/{template.id}")

    assert form.status_code == 200 and "Sommerfest" in form.text
    assert preview.status_code == 200
    assert "Neue Aufgabe „Strom am Zelt prüfen“" in preview.text
    assert "aus Feedback Sommerfest Beispielstadt" in preview.text
    assert "jemanden mit diesem Recht" in preview.text
    assert refused.status_code == 403
    assert "Strom am Zelt prüfen" not in untouched
    assert confirmed.status_code == 303
    assert template_page.status_code == 200
    assert "aus Feedback Sommerfest Beispielstadt" in template_page.text
    db_session.expire_all()
    plan = read_template(db_session, template)
    added = next(each for each in plan.tasks if each.title == "Strom am Zelt prüfen")
    assert added.origin == "Sommerfest Beispielstadt" and added.due == -7
    assert entry.status == FeedbackStatus.DONE
    new = project_from_template(
        db_session, group, template, "Sommerfest 2027", date(2027, 6, 5), Assignment()
    )
    db_session.commit()
    titles = db_session.scalars(
        select(PlanningTask.title).where(PlanningTask.project_id == new.id)
    ).all()
    assert "Strom am Zelt prüfen" in titles


def test_project_page_shows_the_button_with_new_entries(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Every reader gets the button; evaluators see how many entries are new."""
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    reader = only_with(db_session, group, "Rita", READ)
    note(db_session, group, project, reader.user, "Toiletten zu weit weg")
    note(db_session, group, project, reader.user, "Parkplatz ausgeschildert?")

    log_in(client, reader.user, settings)
    as_reader = client.get(f"{ORG}/projects/{project.id}")
    log_in(client, evaluator.user, settings)
    as_evaluator = client.get(f"{ORG}/projects/{project.id}")

    for page in (as_reader, as_evaluator):
        assert page.status_code == 200
        assert f'href="{ORG}/projects/{project.id}/feedback"' in page.text
    assert ">2<span" not in as_reader.text
    assert '<span class="nw-badge nw-badge-accent">2<span' in as_evaluator.text


def test_another_groups_project_answers_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A project of another group is unknown here, also to an evaluator."""
    other = make_group(db_session, "muster", "Brassband Musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    foreign = make_project(db_session, other, "Fest in Musterhausen", event_starts_on=PAST)
    evaluator = only_with(db_session, group, "Eva", READ, FEEDBACK)
    log_in(client, evaluator.user, settings)

    response = client.get(f"{ORG}/projects/{foreign.id}/feedback")

    assert response.status_code == 404


def test_photo_of_an_entry_is_seen_only_by_author_and_evaluators(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A reader who did not write the entry gets neither list, file nor feedback route (404)."""
    bernd = only_with(db_session, group, "Bernd", OWN)
    make_task(db_session, project, "Kasse besetzen", assignee_membership_id=bernd.id)
    lena = only_with(db_session, group, "Lena", READ)
    eva = only_with(db_session, group, "Eva", READ, FEEDBACK)
    entry = note(db_session, group, project, bernd.user, "Wechselgeld fehlte")
    log_in(client, bernd.user, settings)
    client.post(
        f"{ORG}/feedback/{entry.id}/photo",
        files={"file": ("kasse.png", png(), "image/png")},
        follow_redirects=False,
    )
    photo = db_session.scalars(
        select(PlanningAttachment).where(PlanningAttachment.feedback_id == entry.id)
    ).one()
    mine = f"{ORG}/feedback/{entry.id}/photos/{photo.id}"
    document = f"{ORG}/documents/{photo.id}"

    # The author works in the project with the own tasks alone: the feedback routes show it
    own_file = client.get(f"{mine}/file")
    own_preview = client.get(f"{mine}/preview")
    own_page = client.get(f"{ORG}/feedback/{entry.id}/edit")
    log_in(client, lena.user, settings)
    lena_project = client.get(f"{ORG}/projects/{project.id}")
    lena_document = client.get(f"{document}/file")
    lena_preview = client.get(f"{document}/preview")
    lena_feedback = client.get(f"{mine}/file")
    log_in(client, eva.user, settings)
    eva_project = client.get(f"{ORG}/projects/{project.id}")
    eva_document = client.get(f"{document}/file")
    eva_feedback = client.get(f"{mine}/file")

    assert own_file.status_code == 200 and own_preview.status_code == 200
    assert mine in own_page.text
    assert lena_project.status_code == 200 and str(photo.id) not in lena_project.text
    assert (lena_document.status_code, lena_preview.status_code) == (404, 404)
    assert lena_feedback.status_code == 404
    assert str(photo.id) in eva_project.text
    assert eva_document.status_code == 200 and eva_feedback.status_code == 200


def test_deleting_an_entry_deletes_its_photos(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The photos do not stay behind as documents every reader of the project would see."""
    anna = only_with(db_session, group, "Anna", READ)
    entry = note(db_session, group, project, anna.user, "Strom am Zelt fehlte")
    log_in(client, anna.user, settings)
    client.post(
        f"{ORG}/feedback/{entry.id}/photo",
        files={"file": ("zelt.png", png(), "image/png")},
        follow_redirects=False,
    )
    assert db_session.scalar(select(PlanningAttachment.id)) is not None

    deleted = client.post(f"{ORG}/feedback/{entry.id}/delete", follow_redirects=False)

    db_session.expire_all()
    assert deleted.status_code == 303
    assert db_session.scalar(select(PlanningAttachment.id)) is None


def test_edit_page_offers_and_accepts_only_own_tasks_without_the_read_permission(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """With ``organisation.eigene`` alone the page lists just the own tasks and refuses others."""
    helper = only_with(db_session, group, "Hugo", OWN)
    mine = make_task(db_session, project, "Kasse besetzen", assignee_membership_id=helper.id)
    foreign = make_task(db_session, project, "Bühne bauen")
    entry = note(db_session, group, project, helper.user, "Wechselgeld fehlte")
    log_in(client, helper.user, settings)

    page = client.get(f"{ORG}/feedback/{entry.id}/edit")
    refused = client.post(
        f"{ORG}/feedback/{entry.id}/edit", data={"text": "Neu", "task_id": str(foreign.id)}
    )
    saved = client.post(
        f"{ORG}/feedback/{entry.id}/edit",
        data={"text": "Neu", "task_id": str(mine.id)},
        follow_redirects=False,
    )

    assert str(mine.id) in page.text and str(foreign.id) not in page.text
    assert refused.status_code == 400
    assert saved.status_code == 303
