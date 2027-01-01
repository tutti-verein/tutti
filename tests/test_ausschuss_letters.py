# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the letters of the committee (#1433): drafts, recipients, address book, PDF, sending.

Everything runs through the API below ``/api/v1/g/{slug}/committee``, which calls the services the
pages use, too. Groups, clubs and people are invented.
"""

import uuid
from datetime import date, timedelta
from typing import Any

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_project
from tutti.config import Settings
from tutti.models import (
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeSettings,
    Group,
    GroupRole,
    ObjectEvent,
    PlanningProject,
    QuotaMetric,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss import letter_pdf
from tutti.modules.ausschuss.letters import delete_letter, mark_sent
from tutti.quotas.usage import current

BASE = "/api/v1/g/beispiel/committee"
ADDRESSES = "/api/v1/g/beispiel/addresses"
READ = "ausschuss.lesen"
WRITE = "ausschuss.schreiben"
CLUB = {
    "name": "Brassband Musterhausen",
    "contact_person": "Erika Muster",
    "address": "Musterweg 1\n12345 Musterhausen",
    "email": "vorstand@example.org",
    "salutation": "Liebe Erika,",
}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def member(db: Session, group: Group, idp: FakeIdp, subject: str, *keys: str) -> dict[str, str]:
    """Makes a member with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :param subject: OIDC subject.
    :param keys: Permission keys.
    :return: Authorization header.
    """
    membership = api_member(db, group, Role.MEMBER, subject=subject)
    role = GroupRole(group_id=group.id, name=f"Rolle {subject}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return bearer(idp.token(sub=subject, email=f"{subject}@example.org"))


@pytest.fixture
def writer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a secretary who also reads the organisation.

    :return: Authorization header.
    """
    return member(db_session, group, idp, "schrift", READ, WRITE, "organisation.lesen")


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates a project with a day and a place.

    :return: The project.
    """
    project = make_project(db_session, group, "Sommerfest")
    project.event_starts_on = date(2027, 7, 3)
    project.location = "Festplatz"
    db_session.commit()
    return project


def new(client: TestClient, headers: dict[str, str], **body: Any) -> dict[str, Any]:
    """Writes a letter through the API.

    :param client: Test client.
    :param headers: Authorization header.
    :param body: Fields over an ordinary letter.
    :return: The letter.
    """
    values = {"subject": "Einladung", "body": "Wir laden euch ein.", **body}
    answer = client.post(f"{BASE}/letters", headers=headers, json=values)
    assert answer.status_code == 201, answer.text
    return answer.json()


def text_of(content: bytes) -> list[str]:
    """Reads the text of every page of a PDF.

    :param content: The PDF.
    :return: Text by page.
    """
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return [page.get_text() for page in document]


def pdf(
    client: TestClient, headers: dict[str, str], letter: dict[str, Any], query: str = ""
) -> list[str]:
    """Loads the PDF of a letter.

    :return: Text by page.
    """
    answer = client.get(f"{BASE}/letters/{letter['id']}/pdf{query}", headers=headers)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "application/pdf"
    assert answer.headers["cache-control"] == "private, no-store"
    return text_of(answer.content)


# --- Drafts --------------------------------------------------------------------------------------


def test_placeholders_of_the_project_are_filled_when_writing(
    client: TestClient, writer: dict[str, str], project: PlanningProject
) -> None:
    """Name, day and place come from the project, the time stays open and blocks sending."""
    letter = new(
        client,
        writer,
        subject="Einladung zum {projekt}",
        body="Am {tag} auf dem {ort} um {uhrzeit}.",
        project_id=str(project.id),
    )

    assert letter["status"] == "draft"
    assert letter["project"] == {"id": str(project.id), "name": "Sommerfest"}
    assert letter["subject"] == "Einladung zum Sommerfest"
    assert "2027" in letter["body"] and "{tag}" not in letter["body"]
    assert "Festplatz" in letter["body"]
    assert letter["open_points"] == [{"placeholder": "uhrzeit", "recipient": None}]
    refused = client.post(f"{BASE}/letters/{letter['id']}/mark-sent", headers=writer)
    assert refused.status_code == 422, refused.text


def test_every_recipient_gets_a_letter_of_their_own(
    client: TestClient, writer: dict[str, str]
) -> None:
    """Address, salutation and club differ; one alone can be loaded; without one it is a sheet."""
    letter = new(
        client,
        writer,
        body="Wir freuen uns auf die Mitglieder von {verein}.",
        salutation="Liebe Musikfreunde,",
        recipients=[CLUB, {"name": "Exampleton Community Band"}],
    )

    pages = pdf(client, writer, letter)
    second = letter["recipients"][1]["id"]
    alone = pdf(client, writer, letter, f"?recipient_id={second}")

    assert len(pages) == 2
    assert "Musterweg 1" in pages[0] and "Liebe Erika," in pages[0]
    assert "Exampleton Community Band" in pages[1] and "Liebe Musikfreunde," in pages[1]
    assert len(alone) == 1 and "Exampleton" in alone[0]
    foreign = client.get(
        f"{BASE}/letters/{letter['id']}/pdf?recipient_id={uuid.uuid4()}", headers=writer
    )
    assert foreign.status_code == 404
    client.patch(f"{BASE}/letters/{letter['id']}", headers=writer, json={"body": "Aushang"})
    client.patch(f"{BASE}/letters/{letter['id']}", headers=writer, json={"recipients": []})
    assert len(pdf(client, writer, letter)) == 1


def test_patch_changes_only_what_is_sent(client: TestClient, writer: dict[str, str]) -> None:
    """The recipients stay when they are not named and keep their ids when they are."""
    letter = new(client, writer, place="Beispielstadt", recipients=[CLUB])
    path = f"{BASE}/letters/{letter['id']}"

    changed = client.patch(path, headers=writer, json={"subject": "Absage"}).json()
    kept = {"id": letter["recipients"][0]["id"], "name": "Neuer Name"}
    renamed = client.patch(path, headers=writer, json={"recipients": [kept]}).json()

    assert changed["subject"] == "Absage" and changed["place"] == "Beispielstadt"
    assert changed["recipients"] == letter["recipients"]
    assert [each["id"] for each in renamed["recipients"]] == [kept["id"]]
    assert renamed["recipients"][0]["name"] == "Neuer Name"
    assert client.patch(path, headers=writer, json={"subject": None}).status_code == 422
    assert client.patch(path, headers=writer, json={"written_on": None}).status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"subject": "  "},
        {"recipients": [{"name": " "}]},
        {"recipients": [{}]},
        {"recipients": [{"name": "Verein", "email": "keine-adresse"}]},
        {"recipients": [{"name": "Verein", "address": "1\n2\n3\n4\n5\n6\n7"}]},
        {"recipients": [{"id": str(uuid.uuid4()), "name": "Verein"}]},
        {"recipients": [{"address_id": str(uuid.uuid4())}]},
        {"written_on": "1700-01-01"},
        {"project_id": str(uuid.uuid4())},
    ],
)
def test_values_that_break_a_rule_answer_422(
    client: TestClient, db_session: Session, writer: dict[str, str], body: dict[str, Any]
) -> None:
    """Nothing is saved, and the message is there for the app."""
    answer = client.post(
        f"{BASE}/letters", headers=writer, json={"subject": "Einladung", "body": "Text", **body}
    )

    assert answer.status_code == 422, answer.text
    assert db_session.scalar(select(func.count()).select_from(CommitteeLetter)) == 0


def test_new_letter_takes_over_template_and_last_letter(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, writer: dict[str, str]
) -> None:
    """The texts come from the template, place and signer from the last letter, the day is today."""
    setup = member(db_session, group, idp, "vorlage", READ, "ausschuss.vorlagen")
    template = client.post(
        f"{BASE}/letter-templates",
        headers=setup,
        json={"name": "Einladung", "subject": "Einladung zum Fest", "body": "Kommt vorbei."},
    )
    assert template.status_code == 201, template.text
    new(client, writer, place="Beispielstadt", signer="Max Muster", signer_role="Schriftführer")

    answer = client.post(
        f"{BASE}/letters",
        headers=writer,
        json={"letter_template_id": template.json()["id"]},
    )

    assert answer.status_code == 201, answer.text
    letter = answer.json()
    assert letter["subject"] == "Einladung zum Fest" and letter["body"] == "Kommt vorbei."
    assert (letter["place"], letter["signer"]) == ("Beispielstadt", "Max Muster")
    assert letter["signer_role"] == "Schriftführer"
    assert abs(date.fromisoformat(letter["written_on"]) - date.today()) <= timedelta(days=1)


# --- Sent letters --------------------------------------------------------------------------------


def test_sent_letter_is_closed_and_filed(
    client: TestClient,
    app: FastAPI,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    writer: dict[str, str],
) -> None:
    """Its PDF is stored and counted, changes answer 409, only a releaser deletes it."""
    letter = new(client, writer, recipients=[CLUB, {"name": "Exampleton Community Band"}])
    path = f"{BASE}/letters/{letter['id']}"

    sent = client.post(f"{path}/mark-sent", headers=writer)

    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent" and sent.json()["sent_on"]
    row = db_session.get(CommitteeLetter, uuid.UUID(letter["id"]))
    assert row is not None and row.size_bytes
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == row.size_bytes
    for refused in (
        client.patch(path, headers=writer, json={"subject": "Anders"}),
        client.post(f"{path}/mark-sent", headers=writer),
    ):
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "closed"
    second = letter["recipients"][1]["id"]
    assert len(pdf(client, writer, letter)) == 2
    alone = pdf(client, writer, letter, f"?recipient_id={second}")
    assert len(alone) == 1 and "Exampleton" in alone[0]

    assert client.delete(path, headers=writer).status_code == 403
    releaser = member(db_session, group, idp, "leitung", READ, WRITE, "ausschuss.freigeben")
    assert client.delete(path, headers=releaser).status_code == 204
    db_session.expire_all()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0
    assert db_session.scalar(select(func.count()).select_from(CommitteeLetterRecipient)) == 0


def stored_letters(settings: Settings) -> list[str]:
    """Lists the filed PDFs of letters.

    :param settings: Settings naming the file store.
    :return: Names of the files.
    """
    return [path.name for path in settings.data_dir.rglob("*.pdf")]


def test_filed_pdf_goes_with_the_letter_and_with_a_rollback(
    client: TestClient,
    db_session: Session,
    group: Group,
    settings: Settings,
    writer: dict[str, str],
) -> None:
    letter = db_session.get_one(CommitteeLetter, uuid.UUID(new(client, writer)["id"]))
    mark_sent(db_session, settings, group, letter)
    assert len(stored_letters(settings)) == 1
    db_session.rollback()
    assert stored_letters(settings) == []

    mark_sent(db_session, settings, group, letter)
    db_session.commit()
    assert stored_letters(settings) == [letter.stored_name]
    delete_letter(db_session, settings, letter, may_delete_sent=True)
    assert len(stored_letters(settings)) == 1
    db_session.commit()
    assert stored_letters(settings) == []


def test_a_club_named_like_a_list_stays_text(client: TestClient, writer: dict[str, str]) -> None:
    letter = new(
        client,
        writer,
        body="{verein}\n\nkommt.",
        recipients=[{"name": "1. Musikverein *Beispiel*"}, {"name": "- Verein"}],
    )
    first, second = pdf(client, writer, letter)
    assert first.count("1. Musikverein *Beispiel*") == 2 and "\\" not in first
    assert second.count("- Verein") == 2 and "\\" not in second


def test_long_sender_is_printed_completely(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    sender = "Stadtkapelle Beispielstadt und Umgebung von 1897 e. V., " * 3 + "12345 Beispielstadt"
    db_session.add(CommitteeSettings(group_id=group.id, letter_sender=sender))
    db_session.commit()
    letter = new(client, writer, recipients=[CLUB])
    assert " ".join(sender.split()) in " ".join(pdf(client, writer, letter)[0].split())


def test_copy_of_a_sent_letter_is_a_new_draft(client: TestClient, writer: dict[str, str]) -> None:
    """Texts and recipients come along, the state does not."""
    letter = new(client, writer, recipients=[CLUB], closing="Viele Grüße")
    client.post(f"{BASE}/letters/{letter['id']}/mark-sent", headers=writer)

    answer = client.post(f"{BASE}/letters/{letter['id']}/copy", headers=writer)

    assert answer.status_code == 201, answer.text
    copy = answer.json()
    assert copy["id"] != letter["id"] and copy["status"] == "draft" and copy["sent_on"] is None
    assert copy["closing"] == "Viele Grüße"
    assert [each["name"] for each in copy["recipients"]] == [CLUB["name"]]


def test_draft_that_is_too_long_answers_422(
    client: TestClient, writer: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """More pages than one request may draw are refused with a message."""
    monkeypatch.setattr(letter_pdf, "MAX_PAGES", 1)
    letter = new(client, writer, recipients=[CLUB, {"name": "Exampleton Community Band"}])

    answer = client.get(f"{BASE}/letters/{letter['id']}/pdf", headers=writer)

    assert answer.status_code == 422, answer.text


# --- List ----------------------------------------------------------------------------------------


def test_list_filters_and_leaves_out_the_text(
    client: TestClient, writer: dict[str, str], project: PlanningProject
) -> None:
    """Drafts stand first; status, project and text filter; the text finds a recipient."""
    sent = new(client, writer, subject="Dank", recipients=[CLUB])
    client.post(f"{BASE}/letters/{sent['id']}/mark-sent", headers=writer)
    new(client, writer, subject="Einladung", project_id=str(project.id))

    def subjects(query: str = "") -> list[str]:
        """Lists the subjects for a query."""
        page = client.get(f"{BASE}/letters{query}", headers=writer).json()
        assert page["total"] == len(page["items"])
        return [each["subject"] for each in page["items"]]

    assert subjects() == ["Einladung", "Dank"]
    assert subjects("?status=sent") == ["Dank"]
    assert subjects("?status=draft") == ["Einladung"]
    assert subjects(f"?project_id={project.id}") == ["Einladung"]
    assert subjects("?q=musterhausen") == ["Dank"]
    listed = client.get(f"{BASE}/letters", headers=writer).json()["items"][1]
    assert "body" not in listed and listed["recipient_names"] == [CLUB["name"]]


def test_reader_without_organisation_sees_no_project(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    writer: dict[str, str],
    project: PlanningProject,
) -> None:
    """Name and id of the project stay hidden, linking is refused, a change keeps the link."""
    letter = new(client, writer, project_id=str(project.id))
    plain = member(db_session, group, idp, "nur-ausschuss", READ, WRITE)
    path = f"{BASE}/letters/{letter['id']}"

    assert client.get(path, headers=plain).json()["project"] is None
    assert client.get(f"{BASE}/letters", headers=plain).json()["items"][0]["project"] is None
    filtered = client.get(f"{BASE}/letters?project_id={project.id}", headers=plain).json()
    assert filtered["total"] == 0
    refused = client.post(
        f"{BASE}/letters",
        headers=plain,
        json={"subject": "Einladung", "project_id": str(project.id)},
    )
    assert refused.status_code == 422, refused.text
    changed = client.patch(path, headers=plain, json={"subject": "Neu", "project_id": None})
    assert changed.status_code == 200, changed.text
    assert client.get(path, headers=writer).json()["project"]["name"] == "Sommerfest"


# --- Address book --------------------------------------------------------------------------------


def test_address_book_is_followed_by_drafts_only(
    client: TestClient, writer: dict[str, str]
) -> None:
    """A changed address reaches the draft, a sent letter keeps the old one."""
    address = client.post(ADDRESSES, headers=writer, json=CLUB)
    assert address.status_code == 201, address.text
    address_id = address.json()["id"]
    chosen = [{"address_id": address_id, "name": "wird nicht genommen"}]
    draft = new(client, writer, recipients=chosen)
    sent = new(client, writer, recipients=chosen)
    client.post(f"{BASE}/letters/{sent['id']}/mark-sent", headers=writer)
    assert draft["recipients"][0]["name"] == CLUB["name"]

    changed = client.patch(
        f"{ADDRESSES}/{address_id}", headers=writer, json={"name": "Brassband Neu"}
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["email"] == CLUB["email"]

    def name_in(letter: dict[str, Any]) -> str:
        """Reads the name of the first recipient again."""
        shown = client.get(f"{BASE}/letters/{letter['id']}", headers=writer).json()
        return shown["recipients"][0]["name"]

    assert name_in(draft) == "Brassband Neu"
    assert name_in(sent) == CLUB["name"]
    found = client.get(f"{ADDRESSES}?q=erika", headers=writer).json()
    assert [each["name"] for each in found["items"]] == ["Brassband Neu"]
    assert client.delete(f"{ADDRESSES}/{address_id}", headers=writer).status_code == 204
    shown = client.get(f"{BASE}/letters/{draft['id']}", headers=writer).json()
    assert shown["recipients"][0]["address_id"] is None
    assert shown["recipients"][0]["name"] == "Brassband Neu"


# --- Setup ---------------------------------------------------------------------------------------


def test_sender_and_footer_are_printed(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, writer: dict[str, str]
) -> None:
    """The settings stand on the paper; without the right for the setup they are only read."""
    setup = member(db_session, group, idp, "vorlage", READ, "ausschuss.vorlagen")
    values = {"sender": "Stadtkapelle, Beispielweg 2", "footer": "Bank\n\nVorstand Max Muster"}

    assert client.put(f"{BASE}/letter-settings", headers=writer, json=values).status_code == 403
    stored = client.put(f"{BASE}/letter-settings", headers=setup, json=values)

    assert stored.status_code == 200 and stored.json() == values
    assert client.get(f"{BASE}/letter-settings", headers=writer).json() == values
    page = pdf(client, writer, new(client, writer, recipients=[CLUB]))[0]
    assert "Stadtkapelle, Beispielweg 2" in page and "Vorstand Max Muster" in page


def test_templates_are_changed_with_their_own_right(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, writer: dict[str, str]
) -> None:
    """Create, change, list and delete; a secretary only reads them."""
    setup = member(db_session, group, idp, "vorlage", READ, "ausschuss.vorlagen")
    path = f"{BASE}/letter-templates"
    body = {"name": "Dank", "body": "Danke, {verein}!"}

    assert client.post(path, headers=writer, json=body).status_code == 403
    created = client.post(path, headers=setup, json=body).json()
    changed = client.patch(
        f"{path}/{created['id']}", headers=setup, json={"subject": "Vielen Dank"}
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["body"] == body["body"] and changed.json()["subject"] == "Vielen Dank"
    assert [each["name"] for each in client.get(path, headers=writer).json()] == ["Dank"]
    assert client.delete(f"{path}/{created['id']}", headers=setup).status_code == 204
    assert client.get(path, headers=writer).json() == []


# --- Rights and history --------------------------------------------------------------------------


def test_reader_may_not_write_and_other_groups_answer_404(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, writer: dict[str, str]
) -> None:
    """A reader gets the letter and its PDF, writing is 403, objects of another group are 404."""
    letter = new(client, writer, recipients=[CLUB])
    reader = member(db_session, group, idp, "lesend", READ)
    path = f"/letters/{letter['id']}"

    assert client.get(BASE + path, headers=reader).status_code == 200
    assert client.get(f"{BASE}{path}/pdf", headers=reader).status_code == 200
    assert client.patch(BASE + path, headers=reader, json={}).status_code == 403
    assert client.delete(BASE + path, headers=reader).status_code == 403
    assert client.post(f"{BASE}{path}/mark-sent", headers=reader).status_code == 403
    assert client.post(ADDRESSES, headers=reader, json=CLUB).status_code == 403

    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    stranger = member(db_session, other, idp, "fremd", READ, WRITE)
    there = "/api/v1/g/nachbar/committee"
    assert client.get(there + path, headers=stranger).status_code == 404
    assert client.get(f"{there}{path}/pdf", headers=stranger).status_code == 404
    assert client.get(BASE + path, headers=stranger).status_code == 404


def test_history_names_no_text_and_no_recipient(
    client: TestClient, db_session: Session, writer: dict[str, str]
) -> None:
    """Every change leaves an entry; text and people of the letter are not in it."""
    letter = new(client, writer, recipients=[CLUB])
    client.patch(f"{BASE}/letters/{letter['id']}", headers=writer, json={"body": "Geheimer Text"})
    client.post(f"{BASE}/letters/{letter['id']}/mark-sent", headers=writer)

    events = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == uuid.UUID(letter["id"]))
    ).all()

    assert len(events) >= 3
    told = " ".join(str(event.data) for event in events)
    assert "Geheimer" not in told and "Muster" not in told
