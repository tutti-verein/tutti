# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the letters of the committee (#1433): letters and setup.

The rules of the services are covered by ``test_ausschuss_letters.py``; here it is about what the
pages show to whom, the way from the template to the filed PDF and the forms with their refusals.
Groups, clubs and people are invented.
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_project
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tutti.config import Settings
from tutti.models import (
    Address,
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
    CommitteeSettings,
    Group,
)
from tutti.modules.ausschuss.access import READ, RELEASE, TEMPLATES, WRITE

BASE = "/g/beispiel/committee"
LETTERS = f"{BASE}/letters"
SETUP = f"{BASE}/letter-templates"
ORGANISATION = "organisation.lesen"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


@pytest.fixture
def writer(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a secretary who reads the organisation, too.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ, WRITE, ORGANISATION)
    return client


def make_letter(db: Session, group: Group, *names: str, **values: object) -> CommitteeLetter:
    """Creates a draft.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param names: Names of the recipients.
    :param values: Further columns.
    :return: The draft.
    """
    fields = {
        "subject": "Einladung zum Fest",
        "body": "Wir laden euch **herzlich** ein.",
        "written_on": date(2027, 5, 12),
        **values,
    }
    letter = CommitteeLetter(id=uuid.uuid4(), group_id=group.id, **fields)
    db.add(letter)
    db.flush()
    for position, name in enumerate(names):
        db.add(
            CommitteeLetterRecipient(
                group_id=group.id,
                letter_id=letter.id,
                position=position,
                name=name,
                email="vorstand@example.org",
            )
        )
    db.commit()
    return letter


def recipients_in(db: Session) -> list[str]:
    """Lists the names of all recipients in order.

    :param db: Database session.
    :return: The names.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(CommitteeLetterRecipient.name).order_by(CommitteeLetterRecipient.position)
        )
    )


# --- Access ------------------------------------------------------------------------------------


def test_reader_sees_everything_and_no_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """List, letter and address book open, no form is there, writing is 403."""
    letter = make_letter(db_session, group, "Brassband Musterhausen")
    sign_in(client, settings, db_session, group, READ)

    listed = client.get(LETTERS)
    shown = client.get(f"{LETTERS}/{letter.id}")
    book = client.get("/g/beispiel/addresses")

    assert "Einladung zum Fest" in listed.text and "Brassband Musterhausen" in listed.text
    assert "new-letter-modal" not in listed.text
    assert "<strong>herzlich</strong>" in shown.text
    assert "recipient-modal" not in shown.text and "mark-sent" not in shown.text
    assert book.status_code == 200 and "address-modal" not in book.text
    assert client.get(f"{LETTERS}/{letter.id}/pdf").content.startswith(b"%PDF")
    assert client.get(f"{LETTERS}/{letter.id}/edit").status_code == 403
    assert client.post(LETTERS, data={"subject": "Neu"}).status_code == 403
    assert client.post(f"{LETTERS}/{letter.id}/delete").status_code == 403
    assert client.get(SETUP).status_code == 403


def test_letter_of_another_group_is_404(writer: TestClient, db_session: Session) -> None:
    """Every page and action of a foreign letter answers 404."""
    other = make_group(db_session, "nachbar")
    foreign = make_letter(db_session, other, "Fremder Verein")
    row = db_session.scalar(select(CommitteeLetterRecipient))
    assert row is not None

    for tail in ("", "/edit", "/pdf", "/history"):
        assert writer.get(f"{LETTERS}/{foreign.id}{tail}").status_code == 404, tail
    for tail in ("/edit", "/copy", "/delete", "/mark-sent", "/recipients", f"/recipients/{row.id}"):
        assert writer.post(f"{LETTERS}/{foreign.id}{tail}", data={}).status_code == 404, tail
    own = make_letter(db_session, db_session.scalar(select(Group).filter_by(slug="beispiel")))  # type: ignore[arg-type]
    for tail in ("", "/delete"):
        answer = writer.post(f"{LETTERS}/{own.id}/recipients/{row.id}{tail}", data={"name": "X"})
        assert answer.status_code == 404
    assert recipients_in(db_session) == ["Fremder Verein"]


# --- From the template to the filed PDF ----------------------------------------------------------


def test_from_template_to_sent_letter(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """Template and project fill the draft, the form saves, sending files the PDF and closes it."""
    project = make_project(db_session, group, "Sommerfest")
    template = CommitteeLetterTemplate(
        group_id=group.id, name="Einladung", subject="Einladung zum {projekt}", body="Um {uhrzeit}."
    )
    db_session.add(template)
    db_session.commit()

    form = writer.post(LETTERS, data={"template": str(template.id), "project": str(project.id)})
    letter = db_session.scalar(select(CommitteeLetter))
    assert letter is not None
    page = f"{LETTERS}/{letter.id}"
    assert form.url.path == f"{page}/edit"
    assert 'value="Einladung zum Sommerfest"' in form.text
    warned = writer.get(page)
    assert "{uhrzeit}" in warned.text and "Platzhalter ohne Wert" in warned.text
    assert f"/organisation/projects/{project.id}" in warned.text

    saved = writer.post(
        f"{page}/edit",
        data={
            "subject": "Einladung zum Sommerfest",
            "body": "Um 19 Uhr.",
            "written_on": "2027-05-12",
            "project_id": str(project.id),
        },
    )
    assert saved.url.path == page and "Platzhalter ohne Wert" not in saved.text
    sent = writer.post(f"{page}/mark-sent")

    db_session.expire_all()
    assert letter.sent_on is not None and letter.stored_name
    assert "/edit" not in sent.text and f"{page}/delete" not in sent.text
    assert writer.get(f"{page}/edit").url.path == page
    assert writer.post(f"{page}/delete").status_code == 403
    assert "Verschickt" in writer.get(f"{LETTERS}?state=sent&project={project.id}").text
    copy = writer.post(f"{page}/copy")
    assert copy.url.path != page and "Entwurf" in copy.text


def test_refused_text_comes_back_with_what_was_typed(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The form answers 422 with the message at the field and loses nothing."""
    letter = make_letter(db_session, group)

    answer = writer.post(
        f"{LETTERS}/{letter.id}/edit",
        data={"subject": " ", "body": "Langer neuer Text", "written_on": "2027-05-12"},
    )

    assert answer.status_code == 422
    assert "Langer neuer Text" in answer.text and 'id="subject-error"' in answer.text
    missing = writer.post(f"{LETTERS}/{letter.id}/edit", data={"subject": "Neu", "body": "Text"})
    assert missing.status_code == 422 and 'id="written_on-error"' in missing.text


def test_releaser_deletes_a_sent_letter(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``ausschuss.freigeben`` the button is there and the letter goes."""
    letter = make_letter(db_session, group)
    sign_in(client, settings, db_session, group, READ, WRITE, RELEASE)
    page = client.post(f"{LETTERS}/{letter.id}/mark-sent")
    assert f"{LETTERS}/{letter.id}/delete" in page.text

    client.post(f"{LETTERS}/{letter.id}/delete")

    assert db_session.scalar(select(func.count()).select_from(CommitteeLetter)) == 0


# --- Recipients ----------------------------------------------------------------------------------


def test_recipients_are_typed_chosen_changed_and_removed(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """A typed one goes to the address book on request; a chosen one is not offered again."""
    letter = make_letter(db_session, group)
    page = f"{LETTERS}/{letter.id}"
    db_session.add(Address(group_id=group.id, name="Exampleton Community Band"))
    db_session.commit()

    writer.post(f"{page}/recipients", data={"name": "Brassband Musterhausen", "remember": "1"})
    writer.post(f"{page}/recipients", data={"name": "Gemeinde Beispielstadt"})
    band = db_session.scalar(select(Address.id).where(Address.name.startswith("Exampleton")))
    shown = writer.post(f"{page}/recipients/from-book", data={"address": [str(band)]})

    assert recipients_in(db_session) == [
        "Brassband Musterhausen",
        "Gemeinde Beispielstadt",
        "Exampleton Community Band",
    ]
    assert db_session.scalar(select(func.count()).select_from(Address)) == 2
    assert f'id="book-{band}"' not in shown.text
    first = db_session.scalar(select(CommitteeLetterRecipient).filter_by(position=0))
    assert first is not None and first.address_id is not None
    writer.post(f"{page}/recipients/{first.id}", data={"name": "Brassband", "email": "a@b.example"})
    db_session.expire_all()
    assert first.name == "Brassband" and first.address_id is None
    assert "mailto:a@b.example?subject=Einladung%20zum%20Fest" in writer.get(page).text
    writer.post(f"{page}/recipients/{first.id}/delete")
    assert recipients_in(db_session) == ["Gemeinde Beispielstadt", "Exampleton Community Band"]


def test_mail_and_file_name_the_recipient_of_the_subject(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """What the PDF fills in is filled in the subject of the mail, too."""
    letter = make_letter(
        db_session, group, "Brassband Musterhausen", "Trachtenverein", subject="Für {verein}"
    )
    for row in db_session.scalars(select(CommitteeLetterRecipient)):
        row.email = "a@b.example"
    db_session.commit()
    page = writer.get(f"{LETTERS}/{letter.id}").text
    assert "mailto:a@b.example?subject=F%C3%BCr%20Brassband%20Musterhausen" in page
    assert 'data-title="Für Trachtenverein"' in page
    assert 'data-filename="Für Trachtenverein - Trachtenverein.pdf"' in page


def test_refused_recipient_names_its_field(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The field is named as in the dialog, not by its place in the list."""
    letter = make_letter(db_session, group, "Brassband Musterhausen")

    answer = writer.post(
        f"{LETTERS}/{letter.id}/recipients", data={"name": "Verein", "email": "keine Adresse"}
    )
    nothing = writer.post(f"{LETTERS}/{letter.id}/recipients/from-book", data={})

    assert "Das ist keine E-Mail-Adresse." in answer.text
    assert 'data-nw-field="email"' in answer.text or 'data-field="email"' in answer.text
    assert "Bitte mindestens einen Eintrag wählen." in nothing.text
    assert recipients_in(db_session) == ["Brassband Musterhausen"]


# --- Setup ----------------------------------------------------------------------


def test_setup_of_the_letters(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Templates, sender and footer are kept in the administration."""
    sign_in(client, settings, db_session, group, READ, TEMPLATES)
    client.post(SETUP, data={"name": "Einladung", "body": "Um {uhrzeit}."})
    template = db_session.scalar(select(CommitteeLetterTemplate))
    assert template is not None

    client.post(f"{SETUP}/{template.id}", data={"name": "Dank", "subject": "Vielen Dank"})
    client.post(f"{SETUP}/settings", data={"sender": "Stadtkapelle, Weg 2", "footer": "Bank"})
    page = client.get(SETUP)

    db_session.expire_all()
    assert (template.name, template.body) == ("Dank", None)
    assert "Vielen Dank" in page.text and "Stadtkapelle, Weg 2" in page.text
    stored = db_session.scalar(select(CommitteeSettings).filter_by(group_id=group.id))
    assert stored is not None and stored.letter_footer == "Bank"
    assert client.post(f"{SETUP}/{uuid.uuid4()}/delete").status_code == 404
    client.post(f"{SETUP}/{template.id}/delete")
    assert "Noch keine Vorlagen." in client.get(SETUP).text


def test_history_shows_what_happened(writer: TestClient, db_session: Session, group: Group) -> None:
    """The history is loaded on request and takes a correction."""
    letter = make_letter(db_session, group)
    page = f"{LETTERS}/{letter.id}"
    writer.post(f"{page}/recipients", data={"name": "Brassband Musterhausen"})

    writer.post(f"{page}/history", data={"note": "Falscher Verein"})

    assert "hx-get" not in writer.get(page).text.split('id="recipients"')[1].split("nw-section")[0]
    assert f'hx-get="{page}/history"' in writer.get(f"{page}?history=1").text
    history = writer.get(f"{page}/history", headers={"HX-Request": "true"}).text
    assert "Empfänger geändert" in history and "Falscher Verein" in history
    assert "Musterhausen" not in history


# --- Page of the project ----------------------------------------------------------------------


def test_project_page_lists_its_letters_for_readers_of_the_committee(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The letter stands with the documents; without ``ausschuss.lesen`` nothing tells of it."""
    project = make_project(db_session, group, "Sommerfest")
    letter = make_letter(db_session, group, link_kind="organisation.project", link_id=project.id)
    make_letter(db_session, group, subject="Anderer Brief")
    page = f"/g/beispiel/organisation/projects/{project.id}"

    sign_in(client, settings, db_session, group, ORGANISATION, READ)
    shown = client.get(page).text
    client.cookies.clear()
    log_in(client, with_permissions(db_session, group, "Andere", ORGANISATION)[0], settings)
    hidden = client.get(page).text

    assert f"{LETTERS}/{letter.id}/pdf" in shown and "Anderer Brief" not in shown
    assert "Einladung zum Fest" not in hidden and "Schreiben des Ausschusses" not in hidden
