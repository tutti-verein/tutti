# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages and API routes of the info sheets (#607) and the print templates.

Covered: setup page with preview, saving and going back to the group's texts, the print page with
"Seit dem letzten Druck geändert" and an empty choice, the print templates of the group, the own
sheet under "Meine Aufgaben" (web and API), the API of the sheet and its PDF, place and hint of an
area through the API, and the rights: ``organisation.schichten`` sets up and prints, reading alone
does not, another group sees nothing. The festival comes from ``test_info_sheets``.
"""

import io
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_info_sheets import (  # noqa: F401 (fixtures)
    CONTACT_PHONE,
    FEST,
    INDEX_PHONES,
    Festival,
    contact,
    festival,
    group,
    pdf_text,
    project,
)
from tutti.config import Settings
from tutti.models import (
    AttachmentKind,
    Group,
    GroupRole,
    Membership,
    PlanningProject,
    Role,
    RolePermission,
)
from tutti.modules.organisation import feedback
from tutti.modules.organisation.documents import add_document
from tutti.modules.organisation.info_sheets import sheet_row
from tutti.modules.organisation.print_templates import (
    INFO_SHEET,
    builtin_texts,
    group_texts,
    kind_of,
)

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"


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


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:  # noqa: F811
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group, ``Role.EDITOR`` with every standard role.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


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


# --- Pages --------------------------------------------------------------------------------------


def test_setup_page_saves_previews_and_goes_back_to_the_group(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """The setup page stores texts and contact, draws both sides and drops its own texts again."""
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    base = f"{ORG}/projects/{project.id}/info-sheet"

    page = client.get(base)
    assert page.status_code == 200
    assert "Druckvorlagen" in page.text and "{vorname}" in page.text
    saved = client.post(
        base,
        data={
            "intro": "Hallo {vorname}!",
            "contact_name": "Jonas Beispiel",
            "contact_phone": CONTACT_PHONE,
            "show_team": "1",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.expire_all()
    row = sheet_row(db_session, project)
    assert row is not None and row.intro == "Hallo {vorname}!"
    # Boxes not sent are off, like an unticked checkbox
    assert row.show_team and not row.show_pledges
    for side in ("front", "back"):
        preview = client.get(f"{base}/{side}.png")
        assert preview.status_code == 200
        assert preview.headers["content-type"] == "image/png"
    assert client.get(f"{base}/side.png").status_code == 404
    refused = client.post(base, data={"contact_phone": "null-acht-fünfzehn"})
    assert refused.status_code == 422 and "is-invalid" in refused.text

    back = client.post(f"{base}/reset", follow_redirects=False)
    assert back.status_code == 303
    db_session.expire_all()
    assert sheet_row(db_session, project) is None


def test_print_page_marks_changes_and_refuses_an_empty_choice(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """Printing remembers the sheets; afterwards only a change counts, nothing gives no PDF."""
    contact(db_session, group, project)
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    base = f"{ORG}/projects/{project.id}/info-sheets"

    page = client.get(base)
    assert page.status_code == 200
    assert "Mia Muster" in page.text and "Brassband" not in page.text
    printed = client.get(f"{base}.pdf", params={"scope": "all", "format": "a4", "sides": "one"})
    assert printed.status_code == 200 and printed.headers["content-type"] == "application/pdf"
    text = "\n".join(pdf_text(printed.content))
    assert CONTACT_PHONE in text
    assert not any(phone in text for phone in INDEX_PHONES)

    # Everything printed: nothing changed, so that choice goes back to the page with a hint
    nothing = client.get(f"{base}.pdf", params={"scope": "changed"}, follow_redirects=False)
    assert nothing.status_code == 303 and nothing.headers["location"].endswith("/info-sheets")
    assert "geändert" not in client.get(base).text

    one = client.get(f"{base}.pdf", params={"person": f"p:{festival.mia.id}"})
    assert one.status_code == 200
    assert "Mia Muster" in one.headers["content-disposition"].replace("%20", " ")
    day = client.get(f"{base}.pdf", params={"scope": "day", "day": FEST.isoformat()})
    assert day.status_code == 200
    assert "Paul" in "\n".join(pdf_text(day.content))


def test_print_templates_of_the_group(
    db_session: Session,
    group: Group,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """The group's default texts are saved, checked for length and restored."""
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    base = f"{ORG}/print-templates"

    page = client.get(base)
    assert page.status_code == 200 and "Infozettel für Helfer" in page.text
    saved = client.post(
        f"{base}/{INFO_SHEET}",
        data={"intro": "Moin {vorname}", "plan_note": "", "work_note": "", "closing": "Danke"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.expire_all()
    assert group_texts(db_session, group, INFO_SHEET)["intro"] == "Moin {vorname}"
    too_long = client.post(f"{base}/{INFO_SHEET}", data={"intro": "x" * 2001})
    assert too_long.status_code == 422
    assert client.post(f"{base}/unbekannt", data={"intro": "x"}).status_code == 404

    assert client.post(f"{base}/{INFO_SHEET}/reset", follow_redirects=False).status_code == 303
    db_session.expire_all()
    assert group_texts(db_session, group, INFO_SHEET) == builtin_texts(kind_of(INFO_SHEET))


def test_reading_alone_does_not_print_and_other_groups_see_nothing(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """organisation.schichten sets up and prints; reading gets 403, another group 404."""
    reader = join(db_session, group, "Rita Lesen")
    only(db_session, group, reader, "organisation.lesen")
    shifter = join(db_session, group, "Sina Schicht")
    only(db_session, group, shifter, "organisation.lesen", "organisation.schichten")
    other = make_group(db_session, "musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    stranger = join(db_session, other, "Fremde Orga", Role.EDITOR)
    paths = (
        f"/projects/{project.id}/info-sheet",
        f"/projects/{project.id}/info-sheets",
        f"/projects/{project.id}/info-sheets.pdf",
        "/print-templates",
    )

    log_in(client, shifter.user, settings)
    assert all(client.get(f"{ORG}{path}").status_code == 200 for path in paths)
    assert "Infozettel" in client.get(f"{ORG}/projects/{project.id}/shifts/people").text
    log_in(client, reader.user, settings)
    assert all(client.get(f"{ORG}{path}").status_code == 403 for path in paths)
    assert "/info-sheets" not in client.get(f"{ORG}/projects/{project.id}/shifts/people").text
    log_in(client, stranger.user, settings)
    project_paths = paths[:3]
    assert all(
        client.get(f"/g/musterhausen/organisation{path}").status_code == 404
        for path in project_paths
    )


def test_a_private_feedback_photo_never_gets_on_the_sheet(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
) -> None:
    """Whoever only plans shifts neither finds the photo nor prints it, not even one saved before.

    A photo of the project's documents still works.
    """
    planner = api_member(db_session, group, Role.MEMBER)
    only(db_session, group, planner, "organisation.lesen", "organisation.schichten")
    author = join(db_session, group, "Autorin")
    entry, _new = feedback.create_feedback(db_session, group, project, "Vertraulich", author.user)
    buffer = io.BytesIO()
    Image.new("RGB", (400, 300), (255, 0, 255)).save(buffer, "PNG")
    private = feedback.add_feedback_photo(
        db_session, settings, project, entry, buffer.getvalue(), "privat.png", author.user
    )
    public = add_document(
        db_session, settings, project, AttachmentKind.PHOTO, buffer.getvalue(), "fest.png"
    )
    db_session.commit()
    page, sheet = f"{ORG}/projects/{project.id}/info-sheet", f"{API}/projects/{project.id}"
    headers = bearer(idp.token())
    log_in(client, planner.user, settings)

    def magenta() -> bool:
        """Looks for the color of the test photo on the preview.

        :return: ``True`` when the photo is on the front.
        """
        front = Image.open(io.BytesIO(client.get(f"{page}/front.png").content)).convert("RGB")
        colors = front.getcolors(front.width * front.height) or []
        return any(r > 240 and g < 20 and b > 240 for _count, (r, g, b) in colors)

    choice = client.get(page).text
    assert (str(public.id) in choice, str(private.id) in choice) == (True, False)
    refused = client.put(f"{sheet}/info-sheet", json={"image_id": str(private.id)}, headers=headers)
    assert refused.status_code == 422
    assert not magenta()

    stored = client.put(f"{sheet}/info-sheet", json={"image_id": str(public.id)}, headers=headers)
    assert stored.json()["image_id"] == str(public.id)
    assert magenta()

    # Saved before the check existed
    row = sheet_row(db_session, project)
    assert row is not None
    row.image_id = private.id
    db_session.commit()
    assert not magenta()
    assert client.get(f"{sheet}/info-sheet", headers=headers).json()["image_id"] is None


def test_own_sheet_under_my_tasks(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    settings: Settings,
) -> None:
    """A member prints their own sheet only; without duties there is none."""
    contact(db_session, group, project)
    mia = join(db_session, group, "Mia Muster")
    festival.mia.membership_id = mia.id
    db_session.commit()

    log_in(client, mia.user, settings)
    mine = client.get(f"{ORG}/mine")
    assert "mine/info-sheet.pdf?project_id=" in mine.text
    own = client.get(f"{ORG}/mine/info-sheet.pdf", params={"project_id": str(project.id)})
    assert own.status_code == 200
    text = "\n".join(pdf_text(own.content))
    assert "Mia Muster" in text and "Paul Probe" not in text
    assert CONTACT_PHONE in text and INDEX_PHONES[0] not in text

    log_in(client, join(db_session, group, "Ohne Einsatz").user, settings)
    assert client.get(f"{ORG}/mine/info-sheet.pdf").status_code == 404
    assert client.get(f"{ORG}/mine/info-sheet.pdf?project_id=kaputt").status_code == 404


# --- API ----------------------------------------------------------------------------------------


def test_api_reads_writes_and_prints_the_sheets(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """The API stores the sheet like the page and prints a person, a day or everybody."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    sheet = f"{API}/projects/{project.id}/info-sheet"

    first = client.get(sheet, headers=headers)
    assert first.status_code == 200
    assert first.json()["own"] is False and first.json()["intro"]
    stored = client.put(
        sheet,
        json={"intro": "Hallo {vorname}", "contact_name": "Jonas", "contact_phone": CONTACT_PHONE},
        headers=headers,
    )
    assert stored.status_code == 200
    assert stored.json()["own"] is True and stored.json()["show_team"] is True
    assert (
        client.put(sheet, json={"contact_phone": CONTACT_PHONE}, headers=headers).status_code == 422
    )

    pdf = f"{API}/projects/{project.id}/info-sheets.pdf"
    everybody = client.get(pdf, headers=headers)
    assert everybody.status_code == 200 and everybody.content.startswith(b"%PDF")
    one = client.get(
        pdf, params={"person_id": str(festival.ida.id), "format": "a4"}, headers=headers
    )
    assert one.status_code == 200
    assert "Ida Exempel" in "\n".join(pdf_text(one.content))
    placeholder_free = client.get(
        pdf, params={"area_id": str(festival.till.id), "duplex": "false"}, headers=headers
    )
    assert placeholder_free.status_code == 200
    assert "Brassband Musterhausen" not in pdf_text(placeholder_free.content)[0].split("\n")[0]
    nobody = client.get(pdf, params={"person_id": str(uuid.uuid4())}, headers=headers)
    assert nobody.status_code in (404, 422)
    assert client.get(pdf, params={"format": "a3"}, headers=headers).status_code == 422
    # A member is found by membership too, also through the card index entry linked to them
    greta = join(db_session, group, "Greta Vorlage")
    festival.greta.membership_id = greta.id
    db_session.commit()
    by_member = client.get(pdf, params={"membership_id": str(greta.id)}, headers=headers)
    assert by_member.status_code == 200
    assert "Greta Vorlage" in "\n".join(pdf_text(by_member.content))


def test_api_own_sheet_and_area_place(
    db_session: Session,
    group: Group,  # noqa: F811
    project: PlanningProject,  # noqa: F811
    festival: Festival,  # noqa: F811
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """The app prints the own sheet; areas take place and hint through the API."""
    member = api_member(db_session, group, Role.EDITOR)
    festival.paul.membership_id = member.id
    db_session.commit()
    headers = bearer(idp.token())

    own = client.get(f"{API}/mine/info-sheet.pdf", headers=headers)
    assert own.status_code == 200
    # A member linked to the card index is printed under the name of the membership
    text = "\n".join(pdf_text(own.content))
    assert "Api User" in text and "Aufbau" in text and "Mia Muster" not in text
    created = client.post(
        f"{API}/projects/{project.id}/shift-areas",
        json={"name": "Grill", "location": "Hinter dem Zelt", "hint": "Handschuhe mitbringen"},
        headers=headers,
    )
    assert created.status_code == 201
    assert created.json()["location"] == "Hinter dem Zelt"
    changed = client.patch(
        f"{API}/shift-areas/{created.json()['id']}", json={"hint": None}, headers=headers
    )
    assert changed.status_code == 200
    assert changed.json()["hint"] is None and changed.json()["location"] == "Hinter dem Zelt"
