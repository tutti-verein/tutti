# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the slips of the list to bring (#608).

Covered: slip templates (ingredients with "(Sorte)", unique names, the example "Kuchen" with its
picture), the numbers (one per piece, given on the first print and kept, a later pledge does not
move them, blank slips go on with the counter, unsure pledges only on request, a smaller quantity
keeps the first numbers), the PDF (pages, A5 two-up and A4, single-sided, no phone numbers),
copies and templates (template, place and time come along, numbers do not), the pages of the
setup and the print, the API and the rights (``organisation.helfer`` prints,
``organisation.vorlagen`` keeps the templates, reading alone does neither). The list comes from
``test_organisation_bring``.
"""

from datetime import time, timedelta

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer
from tests.helpers import log_in
from tests.test_organisation_bring import (  # noqa: F401 (fixtures)
    API,
    FEST,
    ORG,
    Plan,
    group,
    idp,
    join,
    person,
    plan,
    project,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    PlanningBringPledge,
    PlanningProject,
    Role,
    RolePermission,
)
from tutti.modules.organisation import bring_slips
from tutti.modules.organisation.blueprint import Assignment
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    bring_list,
    update_category,
    update_pledge,
)
from tutti.modules.organisation.bring_slip_pdf import slips_document
from tutti.modules.organisation.bring_slips import (
    Ingredient,
    SlipChoice,
    SlipTemplateValues,
    create_example,
    create_slip_template,
    numbers_of,
    parse_ingredients,
    pick_slips,
)
from tutti.modules.organisation.plan_templates import (
    copy_project,
    project_from_template,
    save_as_template,
)
from tutti.modules.organisation.service import PlanningError
from tutti.print_sheets import SheetFormat


def only(db: Session, group: Group, membership: Membership, *keys: str) -> None:  # noqa: F811
    """Gives a member a role with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param membership: The member.
    :param keys: Permission keys.
    """
    role = GroupRole(group_id=group.id, name=f"Nur {'+'.join(keys)} {membership.id}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()


def with_slips(
    db: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
) -> None:
    """Gives the cakes a template "Kuchen", a place and a time; salads stay without template.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param plan: The list.
    """
    template = create_slip_template(
        db,
        group,
        SlipTemplateValues(
            name="Kuchen",
            title="Danke, {vorname}!",
            body="Abgabe ab {uhrzeit} am {ort}. {verein}",
            ingredients=(Ingredient("Mehl", True), Ingredient("Eier")),
        ),
    )
    update_category(
        db,
        group,
        project,
        plan.cakes,
        CategoryValues(
            plan.saturday.id,
            "Kuchen",
            30,
            slip_template_id=template.id,
            drop_off_place="Kuchenstand",
            drop_off_from=time(13, 30),
        ),
    )
    db.commit()


def pledge(
    db: Session,
    group: Group,  # noqa: F811
    plan: Plan,  # noqa: F811
    last: str,
    quantity: int = 1,
    tentative: bool = False,
) -> PlanningBringPledge:
    """Pledges cakes of a new person of the card index.

    :param db: Database session.
    :param group: The group.
    :param plan: The list.
    :param last: Last name of the person.
    :param quantity: Pieces.
    :param tentative: "unsicher".
    :return: The pledge.
    """
    created = add_pledge(
        db,
        group,
        plan.cakes,
        PledgeValues(
            person(db, group, last).id,
            variety="Käsekuchen",
            quantity=quantity,
            tentative=tentative,
        ),
    )
    db.commit()
    return created


def print_slips(
    db: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    choice: SlipChoice,
    sheet_format: SheetFormat = SheetFormat.A5_TWO_UP,
    duplex: bool = True,
) -> bytes:
    """Prints slips the way the routes do and commits the numbers.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param project: The project.
    :param choice: What to print.
    :param sheet_format: A5 two-up or A4.
    :param duplex: Double-sided.
    :return: The PDF.
    """
    parts = pick_slips(db, group, project, choice)
    pdf = slips_document(db, file_store(settings), group, project, parts, sheet_format, duplex)
    db.commit()
    return pdf


def page_count(pdf: bytes) -> int:
    """Counts the pages of a PDF.

    :param pdf: The PDF.
    :return: Number of pages.
    """
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return document.page_count


def pdf_text(pdf: bytes) -> str:
    """Reads the text of a whole PDF.

    :param pdf: The PDF.
    :return: Text of every page.
    """
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        return "\n".join(page.get_text() for page in document)


# --- Templates ----------------------------------------------------------------------------------


def test_ingredients_with_sort_and_rules(db_session: Session, group: Group) -> None:  # noqa: F811
    """One ingredient per line, "(Sorte)" adds a line for the sort; names are unique per group."""
    assert parse_ingredients("Mehl (Sorte)\n\n Eier \nNüsse (sorte)") == (
        Ingredient("Mehl", True),
        Ingredient("Eier", False),
        Ingredient("Nüsse", True),
    )
    create_slip_template(db_session, group, SlipTemplateValues(name="Kuchen"))
    with pytest.raises(PlanningError) as error:
        create_slip_template(db_session, group, SlipTemplateValues(name="kuchen"))
    assert error.value.field == "name"
    db_session.rollback()
    with pytest.raises(PlanningError) as error:
        create_slip_template(
            db_session,
            group,
            SlipTemplateValues(name="Salat", ingredients=(Ingredient("x" * 61),)),
        )
    assert error.value.field == "ingredients.0.name"
    db_session.rollback()


def test_example_cake_with_allergens_and_picture(
    db_session: Session,
    group: Group,  # noqa: F811
    settings: Settings,
) -> None:
    """The example has the old paper slip's ingredients, the main allergens and a drawing."""
    store = file_store(settings)
    first = create_example(db_session, store, group)
    second = create_example(db_session, store, group)
    db_session.commit()
    assert (first.name, second.name) == ("Kuchen", "Kuchen 2")
    names = [each.name for each in bring_slips.ingredients_of(first)]
    for expected in ("Mehl", "Eier", "Nüsse", "Erdnüsse", "Soja", "Sesam", "Lupinen"):
        assert expected in names
    assert "Fisch" not in " ".join(names)
    key = bring_slips.image_key(first)
    assert key is not None
    with store.local_path(key) as path:
        assert path.read_bytes().startswith(b"\x89PNG")


# --- Numbers ------------------------------------------------------------------------------------


def test_two_cakes_two_slips_and_numbers_stay(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
) -> None:
    """Two cakes get two slips and two numbers; a later pledge does not change printed numbers."""
    with_slips(db_session, group, project, plan)
    anna = pledge(db_session, group, plan, "Zwei", quantity=2)
    ben = pledge(db_session, group, plan, "Eins")
    pdf = print_slips(db_session, settings, group, project, SlipChoice())
    # Three slips: A5 two-up double-sided gives two sheets (fronts and backs)
    assert page_count(pdf) == 4
    assert sorted([*numbers_of(anna), *numbers_of(ben)]) == [1, 2, 3]
    before = (numbers_of(anna), numbers_of(ben))
    # A later pledge sorted before both by name gets the next number
    early = pledge(db_session, group, plan, "Aaron")
    print_slips(db_session, settings, group, project, SlipChoice())
    assert (numbers_of(anna), numbers_of(ben)) == before
    assert numbers_of(early) == [4]
    # More cakes give more numbers, fewer keep the first ones
    update_pledge(
        db_session,
        group,
        anna,
        PledgeValues(anna.person_id, variety="Käsekuchen", quantity=3),
    )
    print_slips(db_session, settings, group, project, SlipChoice(pledge_ids=(anna.id,)))
    assert numbers_of(anna) == [*before[0], 5]
    update_pledge(
        db_session, group, anna, PledgeValues(anna.person_id, variety="Käsekuchen", quantity=1)
    )
    db_session.commit()
    assert numbers_of(anna) == before[0][:1]
    assert plan.cakes.next_slip_number == 6


def test_blank_slips_go_on_and_unsure_only_on_request(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
) -> None:
    """Unsure pledges print only when asked; blank slips take the next numbers of the counter."""
    with_slips(db_session, group, project, plan)
    firm = pledge(db_session, group, plan, "Fest")
    unsure = pledge(db_session, group, plan, "Vielleicht", tentative=True)
    print_slips(db_session, settings, group, project, SlipChoice())
    assert numbers_of(firm) == [1] and numbers_of(unsure) == []
    pdf = print_slips(db_session, settings, group, project, SlipChoice(blank=2, blank_only=True))
    assert page_count(pdf) == 2
    assert plan.cakes.next_slip_number == 4
    print_slips(db_session, settings, group, project, SlipChoice(tentative=True))
    assert numbers_of(unsure) == [4]


def test_print_without_slip_or_from_another_project_is_refused(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
) -> None:
    """Categories without template print nothing; a foreign category or pledge is refused."""
    pledge(db_session, group, plan, "Ohne")
    with pytest.raises(PlanningError):
        print_slips(db_session, settings, group, project, SlipChoice())
    db_session.rollback()
    with pytest.raises(PlanningError):
        pick_slips(db_session, group, project, SlipChoice(category_id=plan.saturday.id))
    with pytest.raises(PlanningError):
        pick_slips(db_session, group, project, SlipChoice(blank=101))


def test_pdf_formats_and_no_phone_numbers(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
) -> None:
    """A4 has one slip per page, single-sided no backs; the card index phone is never printed."""
    with_slips(db_session, group, project, plan)
    pledge(db_session, group, plan, "Muster")
    a4 = print_slips(db_session, settings, group, project, SlipChoice(), SheetFormat.A4)
    assert page_count(a4) == 2
    one = print_slips(db_session, settings, group, project, SlipChoice(), duplex=False)
    assert page_count(one) == 1
    text = pdf_text(a4)
    assert "Danke, Mia!" in text and "Kuchenstand" in text and "13:30" in text
    assert "Mehl" in text and "Sorte" in text
    assert "0123" not in text


# --- Copies and templates -----------------------------------------------------------------------


def test_copy_and_template_take_slip_fields_but_no_numbers(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
) -> None:
    """Copies and templates keep template, place and time; numbers start at 1 again."""
    with_slips(db_session, group, project, plan)
    pledge(db_session, group, plan, "Muster", quantity=2)
    print_slips(db_session, settings, group, project, SlipChoice())
    anchor = FEST + timedelta(days=364)
    copy = copy_project(db_session, group, project, "Sommerfest 2028", anchor)
    template = save_as_template(db_session, group, project, "Sommerfest", {})
    created = project_from_template(
        db_session, group, template, "Fest 2029", anchor + timedelta(days=7), Assignment()
    )
    db_session.commit()
    for target in (copy, created):
        cakes = bring_list(db_session, group, target).views[0].category
        assert cakes.slip_template_id == plan.cakes.slip_template_id
        assert (cakes.drop_off_place, cakes.drop_off_from) == ("Kuchenstand", time(13, 30))
        assert cakes.next_slip_number == 1


# --- Pages and API ------------------------------------------------------------------------------


def test_setup_and_print_pages(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """The board creates the example, edits it, previews it, sets the category and prints."""
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    templates = f"{ORG}/print-templates"
    assert "Beispiel Kuchen anlegen" in client.get(templates).text
    created = client.post(f"{templates}/slips/example", follow_redirects=False)
    assert created.status_code == 303
    template = bring_slips.slip_templates(db_session, group)[0]
    base = f"{templates}/slips/{template.id}"
    page = client.get(base)
    assert page.status_code == 200 and "Erdnüsse" in page.text
    for side in ("front", "back"):
        image = client.get(f"{base}/{side}.png")
        assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    saved = client.post(
        base,
        data={
            "name": "Kuchen",
            "title": "Danke!",
            "body": "Hallo {vorname}",
            "ingredients": "Mehl (Sorte)",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.expire_all()
    assert bring_slips.ingredients_of(template) == (Ingredient("Mehl", True),)
    category = client.post(
        f"{ORG}/bring-categories/{plan.cakes.id}",
        data={
            "day_id": str(plan.saturday.id),
            "name": "Kuchen",
            "needed": "30",
            "slip_template_id": str(template.id),
            "drop_off_place": "Kuchenstand",
            "drop_off_from": "13:30",
        },
        follow_redirects=False,
    )
    assert category.status_code == 303
    db_session.expire_all()
    assert plan.cakes.slip_template_id == template.id
    pledge(db_session, group, plan, "Muster", quantity=2)
    slips = f"{ORG}/projects/{project.id}/bring-slips"
    page = client.get(slips)
    assert page.status_code == 200 and "noch nicht gedruckt" in page.text
    pdf = client.get(f"{slips}.pdf", params={"day": FEST.isoformat()})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert "Nr. 1, 2" in client.get(slips).text
    # What is no day chooses nothing: the page shows its first day, the PDF every day
    assert "Nr. 1, 2" in client.get(slips, params={"day": "bald"}).text
    assert client.get(f"{slips}.pdf", params={"day": "bald"}).status_code == 200
    # Printed list shows the numbers too
    assert "1, 2" in client.get(f"{ORG}/projects/{project.id}/bring-list/print").text
    empty = client.get(f"{slips}.pdf", params={"blank_only": "1"}, follow_redirects=False)
    assert empty.status_code == 303


def test_rights_of_print_and_templates(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """``organisation.helfer`` prints, ``organisation.vorlagen`` keeps templates, reading not."""
    with_slips(db_session, group, project, plan)
    template = bring_slips.slip_templates(db_session, group)[0]
    reader = join(db_session, group, "Rita Lesen")
    helper = join(db_session, group, "Hans Helfer")
    only(db_session, group, helper, "organisation.lesen", "organisation.helfer")
    keeper = join(db_session, group, "Vera Vorlagen")
    only(db_session, group, keeper, "organisation.lesen", "organisation.vorlagen")
    slips = f"{ORG}/projects/{project.id}/bring-slips"
    setup = f"{ORG}/print-templates/slips/{template.id}"
    log_in(client, reader.user, settings)
    assert client.get(slips).status_code == 403
    assert client.get(setup).status_code == 403
    assert client.get(f"{ORG}/print-templates").status_code == 403
    log_in(client, helper.user, settings)
    assert client.get(slips).status_code == 200
    assert client.get(setup).status_code == 403
    log_in(client, keeper.user, settings)
    assert client.get(slips).status_code == 403
    assert client.get(setup).status_code == 200
    page = client.get(f"{ORG}/print-templates")
    assert page.status_code == 200 and "Kuchen" in page.text


def test_api_templates_numbers_and_pdf(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """The API creates and changes templates, sets the category and prints with numbers."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    created = client.post(
        f"{API}/bring-slip-templates",
        json={"name": "Salat", "ingredients": [{"name": "Senf"}, {"name": "Öl", "variety": True}]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    template = created.json()
    assert template["ingredients"][1] == {"name": "Öl", "variety": True}
    assert template["has_image"] is False
    example = client.post(f"{API}/bring-slip-templates/example", headers=headers)
    assert example.status_code == 201 and example.json()["has_image"] is True
    image = client.get(f"{API}/bring-slip-templates/{example.json()['id']}/image", headers=headers)
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    changed = client.patch(
        f"{API}/bring-slip-templates/{template['id']}", json={"title": "Danke!"}, headers=headers
    )
    assert changed.status_code == 200 and changed.json()["title"] == "Danke!"
    category = client.patch(
        f"{API}/bring-categories/{plan.salads.id}",
        json={
            "slip_template_id": template["id"],
            "drop_off_place": "Küche",
            "drop_off_time": "11:00",
        },
        headers=headers,
    )
    assert category.status_code == 200, category.text
    assert category.json()["slip_template_id"] == template["id"]
    added = client.post(
        f"{API}/bring-categories/{plan.salads.id}/pledges",
        json={"name": "Nachbarin", "variety": "Nudelsalat", "quantity": 2},
        headers=headers,
    )
    assert added.status_code == 201 and added.json()["slip_numbers"] == []
    pdf = client.get(
        f"{API}/projects/{project.id}/bring-slips.pdf",
        params={"format": "a4", "duplex": "false"},
        headers=headers,
    )
    # A4 single-sided: front and back of each of the two slips on pages of their own
    assert pdf.status_code == 200 and page_count(pdf.content) == 4
    listed = client.get(f"{API}/projects/{project.id}/bring-list", headers=headers).json()
    assert "[1, 2]" in str(listed)
    none = client.get(
        f"{API}/projects/{project.id}/bring-slips.pdf",
        params={"blank_only": "true"},
        headers=headers,
    )
    assert none.status_code == 422
    one = client.get(
        f"{API}/projects/{project.id}/bring-slips.pdf",
        params={"pledge_ids": added.json()["id"], "format": "a4", "duplex": "false"},
        headers=headers,
    )
    assert one.status_code == 200 and page_count(one.content) == 4
    stranger = client.get(
        f"{API}/projects/{project.id}/bring-slips.pdf",
        params={"pledge_ids": project.id},
        headers=headers,
    )
    assert stranger.status_code == 422
    assert [each["field"] for each in stranger.json()["detail"]["errors"]] == ["pledge_ids"]
    gone = client.delete(f"{API}/bring-slip-templates/{template['id']}", headers=headers)
    assert gone.status_code == 204
    db_session.expire_all()
    assert plan.salads.slip_template_id is None


# --- Refusals -----------------------------------------------------------------------------------


def test_too_many_slips_number_nothing(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A print over the limit of one PDF is refused before any number is given."""
    from tutti.modules.organisation import bring_slip_pdf

    with_slips(db_session, group, project, plan)
    cakes = pledge(db_session, group, plan, "Viele", quantity=3)
    monkeypatch.setattr(bring_slip_pdf, "MAX_LEAVES", 2)
    with pytest.raises(PlanningError):
        print_slips(db_session, settings, group, project, SlipChoice(blank=1))
    db_session.rollback()
    db_session.expire_all()
    assert numbers_of(cakes) == [] and plan.cakes.next_slip_number == 1


def test_template_of_another_group_is_refused(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    client: TestClient,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """A category takes only a slip template of its own group, in the service and the API."""
    from tests.factories import make_group

    other = make_group(db_session, "musterhausen")
    foreign = create_slip_template(db_session, other, SlipTemplateValues(name="Fremd"))
    db_session.commit()
    with pytest.raises(PlanningError):
        update_category(
            db_session,
            group,
            project,
            plan.cakes,
            CategoryValues(plan.saturday.id, "Kuchen", 30, slip_template_id=foreign.id),
        )
    db_session.rollback()
    api_member(db_session, group, Role.EDITOR)
    answer = client.patch(
        f"{API}/bring-categories/{plan.cakes.id}",
        json={"slip_template_id": str(foreign.id)},
        headers=bearer(idp.token()),
    )
    assert answer.status_code == 422
    db_session.expire_all()
    assert plan.cakes.slip_template_id is None


def test_pictures_are_checked_and_leave_nothing_behind(
    db_session: Session,
    group: Group,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """SVG, broken and too large files are refused on upload; the template keeps no picture."""
    store = file_store(settings)
    template = create_slip_template(db_session, group, SlipTemplateValues(name="Kuchen"))
    db_session.commit()
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'
    for content in (svg, b"kein Bild", b"\x89PNG" + b"0" * bring_slips.MAX_IMAGE_BYTES):
        with pytest.raises(PlanningError) as error:
            bring_slips.set_image(db_session, store, template, content)
        assert error.value.field == "image"
        db_session.rollback()
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    base = f"{ORG}/print-templates/slips/{template.id}"
    answer = client.post(f"{base}/image", files={"image": ("bild.svg", svg, "image/svg+xml")})
    assert answer.status_code == 422 and "PNG, JPEG oder WebP" in answer.text
    db_session.expire_all()
    assert template.image_name is None
    # The tests store files locally; no picture of a refused upload is left in the folder
    folder = store.path(bring_slips.slip_template_prefix(group.id))
    assert not folder.exists() or not any(folder.iterdir())


@pytest.mark.parametrize("change", ["replace", "remove", "delete"])
def test_a_picture_outlives_a_change_that_is_not_saved(
    db_session: Session,
    group: Group,  # noqa: F811
    settings: Settings,
    change: str,
) -> None:
    """The old file goes after the commit, not before (#1056)."""
    store = file_store(settings)
    template = bring_slips.create_example(db_session, store, group)
    db_session.commit()
    key = bring_slips.image_key(template)
    picture = store.path(key).read_bytes()

    def apply() -> None:
        """Runs the change of this case."""
        if change == "replace":
            bring_slips.set_image(db_session, store, template, picture)
        elif change == "remove":
            bring_slips.remove_image(db_session, store, template)
        else:
            bring_slips.delete_slip_template(db_session, store, template)

    apply()
    db_session.rollback()
    assert store.path(key).exists() and bring_slips.image_key(template) == key
    apply()
    db_session.commit()
    assert not store.path(key).exists()


def test_back_shows_the_number_as_nr_at_the_top_right(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    plan: Plan,  # noqa: F811
    settings: Settings,
) -> None:
    """The back of a slip reads "Nr. 1" in the top right corner, no circle is drawn (#681)."""
    with_slips(db_session, group, project, plan)
    pledge(db_session, group, plan, "Eins")

    pdf = print_slips(db_session, settings, group, project, SlipChoice(), SheetFormat.A4, False)

    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        back = document[1]
        words = [word for word in back.get_text("words") if word[4] in ("Nr.", "1")]
        assert "Nr. 1" in back.get_text()
        label = next(word for word in words if word[4] == "Nr.")
        assert label[0] > back.rect.width / 2 and label[1] < back.rect.height / 4
