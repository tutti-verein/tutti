# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for notes, documents, contacts and the review of projects (#449).

Covers the services (notes with day, author and package, the review and ``project_review`` for
#448, documents without EXIF with preview and quota, a task of another project, files gone after
deleting document and project, contacts with checks, anonymised links after deleting a contact,
``copy_links`` for #448), the pages (sections on the project page with the text as headings and
paragraphs, not HTML, forms with errors, upload and download, the contact list), the rights
(members read but see no phone or email and write nothing, ``organisation.helfer`` for contacts
and their details, a planner with write access but without it links contacts only,
404 for another group) and the same through the API.
"""

import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tests.test_quotas import account_with
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    AttachmentKind,
    Group,
    GroupRole,
    Membership,
    PlanningAttachment,
    PlanningContactLink,
    PlanningProject,
    ProjectStatus,
    QuotaMetric,
    Role,
    RolePermission,
)
from tutti.modules.organisation.contacts import (
    DELETED,
    ContactValues,
    copy_links,
    create_contact,
    delete_contact,
    link_contact,
    project_links,
)
from tutti.modules.organisation.documents import (
    DocumentError,
    add_document,
    delete_document,
    document_files,
    file_key,
    preview_key,
)
from tutti.modules.organisation.notes import (
    NoteValues,
    create_note,
    notes,
    project_review,
    set_review,
)
from tutti.modules.organisation.service import (
    PackageValues,
    PlanningError,
    create_package,
    delete_project,
    set_project_status,
)
from tutti.quotas.usage import book, current

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"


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
    """Creates a project of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt")


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group, ``Role.EDITOR`` with every standard role.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


def jpeg_with_gps() -> bytes:
    """Draws a small JPEG carrying a GPS position in its EXIF data.

    :return: JPEG bytes.
    """
    exif = Image.Exif()
    exif.get_ifd(0x8825)[1] = "N"
    exif.get_ifd(0x8825)[2] = (52.0, 31.0, 12.0)
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()


def pdf_bytes() -> bytes:
    """Creates a one-page synthetic PDF.

    :return: PDF bytes.
    """
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def make_contact(db: Session, group: Group, name: str = "Erika Beispiel", **values) -> object:
    """Creates a contact of the group and commits.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the contact.
    :param values: Further fields of ``ContactValues``.
    :return: The contact.
    """
    contact = create_contact(db, group, ContactValues(name=name, **values))
    db.commit()
    return contact


# --- Services: notes and review ---------------------------------------------------------------


def test_note_keeps_day_author_and_package(db_session: Session, group: Group, project) -> None:
    """A note takes today without a day, names its author and checks the package."""
    author = join(db_session, group, "Max Muster").user
    package = create_package(db_session, group, project, PackageValues(name="Getränke"))
    other = make_project(db_session, group, "Herbstkonzert")
    other_package = create_package(db_session, group, other, PackageValues(name="Bühne"))

    first = create_note(
        db_session,
        group,
        project,
        NoteValues(title="Besprechung", body="# Ergebnis\r\nZelt bestellt", package_id=package.id),
        author,
    )
    with pytest.raises(PlanningError) as wrong:
        create_note(
            db_session, group, project, NoteValues(title="X", package_id=other_package.id), None
        )
    with pytest.raises(PlanningError):
        create_note(db_session, group, project, NoteValues(title="  "), None)

    assert first.author_name == "Max Muster" and first.noted_on is not None
    assert first.body == "# Ergebnis\nZelt bestellt"
    assert wrong.value.field == "package_id"
    assert [note.title for note in notes(db_session, project)] == ["Besprechung"]


def test_review_is_written_removed_and_handed_to_next_year(
    db_session: Session, group: Group, project
) -> None:
    """``project_review`` gives the text with its writer, none for another group or none set."""
    writer = join(db_session, group, "Erika").user
    set_project_status(db_session, project, ProjectStatus.DONE)
    set_review(db_session, project, "# Lief gut\nAufbau\n\n# Nächstes Mal\nMehr Becher", writer)
    db_session.commit()
    foreign = make_group(db_session, "fremd")

    review = project_review(db_session, group, project.id)

    assert review is not None and review.updated_by == "Erika"
    assert review.text.startswith("# Lief gut") and review.closed_on is not None
    assert project_review(db_session, foreign, project.id) is None
    set_review(db_session, project, "  ", writer)
    assert project.review is None and project.review_updated_at is None
    assert project_review(db_session, group, project.id) is None


# --- Services: documents -----------------------------------------------------------------------


def test_photo_is_stored_without_exif_with_preview_and_quota(
    db_session: Session, settings: Settings, group: Group, project
) -> None:
    """The GPS block of a phone photo never reaches the file store, the quota counts the bytes."""
    task = make_task(db_session, project, "Genehmigung beantragen")
    before = current(db_session, group.account_id, QuotaMetric.STORAGE)

    photo = add_document(
        db_session,
        settings,
        project,
        AttachmentKind.PHOTO,
        jpeg_with_gps(),
        "handy.jpg",
        task_id=task.id,
    )
    db_session.commit()
    store = file_store(settings)
    with store.local_path(file_key(photo)) as path:
        stored = Image.open(path)
        gps = stored.getexif().get_ifd(0x8825)

    assert not gps
    assert preview_key(photo) is not None and photo.task_id == task.id
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == before + (
        photo.size_bytes + photo.preview_size_bytes
    )
    assert [entry.key for entry in document_files(db_session, group)] == [file_key(photo)]


def test_document_refuses_foreign_task_and_wrong_files(
    db_session: Session, settings: Settings, group: Group, project
) -> None:
    """A task of another project, a PDF as photo and a broken file are refused."""
    other = make_project(db_session, group, "Herbstkonzert")
    foreign_task = make_task(db_session, other, "Fremd")

    with pytest.raises(DocumentError):
        add_document(
            db_session,
            settings,
            project,
            AttachmentKind.DOCUMENT,
            pdf_bytes(),
            "a.pdf",
            task_id=foreign_task.id,
        )
    with pytest.raises(ValueError):
        add_document(db_session, settings, project, AttachmentKind.PHOTO, pdf_bytes(), "a.pdf")
    with pytest.raises(ValueError):
        add_document(db_session, settings, project, AttachmentKind.DOCUMENT, b"kaputt", "a.pdf")


def test_deleting_document_and_project_removes_files_and_quota(
    db_session: Session, settings: Settings, group: Group, project
) -> None:
    """Files go after the commit, the quota gets the bytes back, also when the project goes."""
    store = file_store(settings)
    before = current(db_session, group.account_id, QuotaMetric.STORAGE)
    first = add_document(
        db_session, settings, project, AttachmentKind.DOCUMENT, pdf_bytes(), "plan.pdf"
    )
    second = add_document(
        db_session, settings, project, AttachmentKind.DOCUMENT, pdf_bytes(), "vertrag.pdf"
    )
    db_session.commit()
    first_key, second_key = file_key(first), file_key(second)

    delete_document(db_session, settings, first)
    assert store.size(first_key) is not None
    db_session.commit()
    assert store.size(first_key) is None

    delete_project(db_session, project, store)
    db_session.commit()

    assert store.size(second_key) is None
    assert db_session.scalars(select(PlanningAttachment)).first() is None
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == before


# --- Services: contacts ------------------------------------------------------------------------


def test_contact_checks_phone_and_email(db_session: Session, group: Group) -> None:
    """Name is required, phone holds digits, email needs an @ and a dot."""
    with pytest.raises(PlanningError) as no_name:
        create_contact(db_session, group, ContactValues(name=" "))
    with pytest.raises(PlanningError) as phone:
        create_contact(db_session, group, ContactValues(name="A", phone="abc"))
    with pytest.raises(PlanningError) as email:
        create_contact(db_session, group, ContactValues(name="A", email="kein-at"))

    assert (no_name.value.field, phone.value.field, email.value.field) == ("name", "phone", "email")


def test_deleting_contact_anonymises_links_and_copy_skips_them(
    db_session: Session, group: Group, project
) -> None:
    """The role stays without the contact; copying takes only links of existing contacts once."""
    drinks = make_contact(db_session, group, "Getränke Muster", phone="0123 456")
    office = make_contact(db_session, group, "Ordnungsamt Beispielstadt")
    link_contact(db_session, group, project, drinks.id, "Liefert Getränke")
    link_contact(db_session, group, project, office.id, "Genehmigung")
    db_session.commit()
    next_year = make_project(db_session, group, "Sommerfest 2028")
    link_contact(db_session, group, next_year, drinks.id, "Liefert Getränke")

    anonymised = delete_contact(db_session, office)
    copied = copy_links(db_session, project, next_year)
    db_session.commit()

    rows = project_links(db_session, project)
    assert anonymised == 1
    assert [(row.name, row.link.role) for row in rows] == [
        ("Getränke Muster", "Liefert Getränke"),
        (DELETED, "Genehmigung"),
    ]
    assert copied == []
    assert len(project_links(db_session, next_year)) == 1


def test_link_needs_contact_of_the_group(db_session: Session, group: Group, project) -> None:
    """A contact of another group cannot be linked."""
    foreign = make_group(db_session, "fremd")
    stranger = make_contact(db_session, foreign, "Fremd")

    with pytest.raises(PlanningError):
        link_contact(db_session, group, project, stranger.id, "x")
    with pytest.raises(PlanningError):
        link_contact(db_session, group, project, None, "x")


# --- Pages ---------------------------------------------------------------------------------------


def test_project_page_shows_notes_documents_contacts_for_members(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A member reads notes as paragraphs (escaped), documents and contacts without phone."""
    create_note(
        db_session,
        group,
        project,
        NoteValues(title="Absprache", body="# Ergebnis\n<b>Zelt</b> steht"),
        None,
    )
    add_document(db_session, settings, project, AttachmentKind.DOCUMENT, pdf_bytes(), "plan.pdf")
    drinks = make_contact(db_session, group, "Getränke Muster", phone="0123 456789")
    link_contact(db_session, group, project, drinks.id, "Liefert Getränke")
    db_session.commit()
    log_in(client, join(db_session, group, "Max").user, settings)

    page = client.get(f"{ORG}/projects/{project.id}")
    contacts_page = client.get(f"{ORG}/contacts")
    contact_page = client.get(f"{ORG}/contacts/{drinks.id}")

    assert page.status_code == 200
    assert '<p class="nw-terms-heading">Ergebnis</p>' in page.text
    assert "&lt;b&gt;Zelt&lt;/b&gt; steht" in page.text
    assert "plan.pdf" in page.text and "Liefert Getränke" in page.text
    assert "0123 456789" not in page.text and "/notes/new" not in page.text
    assert "Rückblick" not in page.text
    assert contacts_page.status_code == 200 and "Getränke Muster" in contacts_page.text
    assert "0123 456789" not in contacts_page.text and "0123 456789" not in contact_page.text


def test_member_cannot_write_notes_documents_or_contacts(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Every form of #449 answers 403 to a plain member."""
    note = create_note(db_session, group, project, NoteValues(title="N"), None)
    contact = make_contact(db_session, group)
    link = link_contact(db_session, group, project, contact.id, "Rolle")
    db_session.commit()
    log_in(client, join(db_session, group, "Max").user, settings)

    for url in (
        f"{ORG}/projects/{project.id}/notes/new",
        f"{ORG}/notes/{note.id}/edit",
        f"{ORG}/projects/{project.id}/review",
        f"{ORG}/contacts/new",
        f"{ORG}/contacts/{contact.id}/edit",
    ):
        assert client.get(url).status_code == 403, url
    for url in (
        f"{ORG}/projects/{project.id}/notes",
        f"{ORG}/notes/{note.id}/delete",
        f"{ORG}/projects/{project.id}/review",
        f"{ORG}/contacts",
        f"{ORG}/contacts/{contact.id}/delete",
        f"{ORG}/projects/{project.id}/contacts",
        f"{ORG}/contact-links/{link.id}/delete",
    ):
        assert client.post(url, data={"title": "x", "name": "x"}).status_code == 403, url


def test_editor_writes_notes_review_documents_and_contacts(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Notes with an error at the field, the review after finishing, an upload, a contact."""
    editor = join(db_session, group, "Ella", Role.EDITOR)
    task = make_task(db_session, project, "Genehmigung beantragen")
    log_in(client, editor.user, settings)

    form = client.get(f"{ORG}/projects/{project.id}/notes/new")
    bad = client.post(f"{ORG}/projects/{project.id}/notes", data={"title": " "})
    created = client.post(
        f"{ORG}/projects/{project.id}/notes",
        data={"title": "Besprechung", "body": "Text", "noted_on": "2027-05-01"},
        follow_redirects=False,
    )
    note = notes(db_session, project)[0]
    edit = client.get(f"{ORG}/notes/{note.id}/edit")
    changed = client.post(f"{ORG}/notes/{note.id}", data={"title": "Neu", "body": ""})
    finished = client.post(
        f"{ORG}/projects/{project.id}/status", data={"status": "done"}, follow_redirects=False
    )
    review_form = client.get(f"{ORG}/projects/{project.id}/review")
    review = client.post(
        f"{ORG}/projects/{project.id}/review", data={"review": "# Lief gut\nAlles"}
    )
    uploaded = client.post(
        f"{ORG}/projects/{project.id}/documents",
        data={"kind": "document", "title": "Genehmigung", "task_id": str(task.id)},
        files={"files": ("genehmigung.pdf", pdf_bytes(), "application/pdf")},
        follow_redirects=False,
    )
    refused = client.post(
        f"{ORG}/projects/{project.id}/documents",
        data={"kind": "photo"},
        files={"files": ("a.pdf", pdf_bytes(), "application/pdf")},
    )
    document = db_session.scalars(select(PlanningAttachment)).one()
    downloaded = client.get(f"{ORG}/documents/{document.id}/file?download=1")
    preview = client.get(f"{ORG}/documents/{document.id}/preview")
    contact = client.post(
        f"{ORG}/contacts",
        data={"name": "Getränke Muster", "phone": "0123 456", "email": "info@example.org"},
        follow_redirects=False,
    )
    bad_contact = client.post(f"{ORG}/contacts", data={"name": "X", "email": "nein"})
    contact_id = contact.headers["location"].rsplit("/", 1)[1]
    linked = client.post(
        f"{ORG}/projects/{project.id}/contacts",
        data={"contact_id": contact_id, "role": "Liefert Getränke"},
    )
    page = client.get(f"{ORG}/projects/{project.id}")

    assert form.status_code == 200 and bad.status_code == 400
    assert created.status_code == 303 and created.headers["location"].endswith("#notizen")
    assert edit.status_code == 200 and changed.status_code == 200
    assert finished.headers["location"].endswith("#rueckblick")
    assert review_form.status_code == 200 and review.status_code == 200
    assert uploaded.status_code == 303 and document.task_id == task.id
    assert "Ein PDF bitte als Dokument" in refused.text
    assert downloaded.status_code == 200 and downloaded.content.startswith(b"%PDF-")
    assert "attachment" in downloaded.headers["content-disposition"]
    assert preview.headers["content-type"] == "image/jpeg"
    assert contact.status_code == 303 and bad_contact.status_code == 400
    assert linked.status_code == 200
    assert '<p class="nw-terms-heading">Lief gut</p>' in page.text
    assert "0123 456" in page.text and "Liefert Getränke" in page.text
    assert "Genehmigung beantragen" in page.text


def test_objects_of_another_group_are_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Notes, documents, contacts and links of another group answer 404."""
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "organisation"]
    other = make_project(db_session, foreign, "Fremd")
    note = create_note(db_session, foreign, other, NoteValues(title="N"), None)
    contact = make_contact(db_session, foreign)
    link = link_contact(db_session, foreign, other, contact.id, None)
    db_session.commit()
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    assert client.get(f"{ORG}/notes/{note.id}/edit").status_code == 404
    assert client.get(f"{ORG}/contacts/{contact.id}").status_code == 404
    assert client.post(f"{ORG}/contact-links/{link.id}/delete").status_code == 404
    assert client.post(f"{ORG}/notes/{note.id}/delete").status_code == 404


# --- API -----------------------------------------------------------------------------------------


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


def test_api_notes_and_review(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Create, list, change and delete a note; write and remove the review."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())

    created = client.post(
        f"{API}/projects/{project.id}/notes",
        json={"title": "Besprechung", "body": "# Ergebnis\nZelt"},
        headers=headers,
    )
    note_id = created.json()["id"]
    listed = client.get(f"{API}/projects/{project.id}/notes", headers=headers)
    changed = client.patch(f"{API}/notes/{note_id}", json={"title": "Neu"}, headers=headers)
    emptied = client.patch(f"{API}/notes/{note_id}", json={"title": None}, headers=headers)
    read = client.get(f"{API}/notes/{note_id}", headers=headers)
    review = client.put(
        f"{API}/projects/{project.id}/review", json={"text": "Lief gut"}, headers=headers
    )
    removed_review = client.put(
        f"{API}/projects/{project.id}/review", json={"text": ""}, headers=headers
    )
    gone = client.delete(f"{API}/notes/{note_id}", headers=headers)

    assert created.status_code == 201 and created.json()["author_name"] == "Api User"
    assert [each["title"] for each in listed.json()] == ["Besprechung"]
    assert changed.json()["title"] == "Neu" and changed.json()["body"] == "# Ergebnis\nZelt"
    assert emptied.status_code == 422 and read.status_code == 200
    assert review.json()["text"] == "Lief gut" and review.json()["updated_by_name"] == "Api User"
    assert removed_review.json()["text"] is None
    assert gone.status_code == 204


def test_api_documents(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Upload, list, change the task, fetch file and preview, delete."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    task = make_task(db_session, project, "Plakat drucken")

    uploaded = client.post(
        f"{API}/projects/{project.id}/documents",
        data={"kind": "document", "title": "Plakat"},
        files={"file": ("plakat.pdf", pdf_bytes(), "application/pdf")},
        headers=headers,
    )
    body = uploaded.json()
    listed = client.get(f"{API}/projects/{project.id}/documents", headers=headers)
    changed = client.patch(
        f"{API}/documents/{body['id']}", json={"task_id": str(task.id)}, headers=headers
    )
    file = client.get(body["file_path"], headers=headers)
    preview = client.get(body["preview_path"], headers=headers)
    broken = client.post(
        f"{API}/projects/{project.id}/documents",
        data={"kind": "document"},
        files={"file": ("x.pdf", b"kaputt", "application/pdf")},
        headers=headers,
    )
    gone = client.delete(f"{API}/documents/{body['id']}", headers=headers)

    assert uploaded.status_code == 201 and body["title"] == "Plakat"
    assert len(listed.json()) == 1
    assert changed.json()["task_id"] == str(task.id) and changed.json()["title"] == "Plakat"
    assert file.content.startswith(b"%PDF-") and preview.headers["content-type"] == "image/jpeg"
    assert broken.status_code == 422 and gone.status_code == 204


def test_api_full_storage_answers_409(
    app: FastAPI, settings: Settings, db_session: Session, client: TestClient, idp: FakeIdp
) -> None:
    """With limits on and the storage used up an upload answers 409 with code quota_exceeded."""
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=10)
    full = make_group(db_session, "voll", account=account)
    full.enabled_modules = [*full.enabled_modules, "organisation"]
    db_session.commit()
    project = make_project(db_session, full, "Fest")
    book(db_session, account.id, QuotaMetric.STORAGE, 10)
    db_session.commit()
    api_member(db_session, full, Role.EDITOR)

    response = client.post(
        f"/api/v1/g/voll/organisation/projects/{project.id}/documents",
        data={"kind": "document"},
        files={"file": ("a.pdf", pdf_bytes(), "application/pdf")},
        headers=bearer(idp.token()),
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "quota_exceeded"


def test_api_contacts_hide_details_from_members(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """A member reads names, roles and companies only and may not maintain or link contacts."""
    api_member(db_session, group)
    headers = bearer(idp.token())
    drinks = make_contact(db_session, group, "Getränke Muster", company="Muster GmbH", phone="0123")
    link_contact(db_session, group, project, drinks.id, "Liefert Getränke")
    db_session.commit()

    listed = client.get(f"{API}/contacts", headers=headers)
    linked = client.get(f"{API}/projects/{project.id}/contacts", headers=headers)
    created = client.post(f"{API}/contacts", json={"name": "X"}, headers=headers)
    link = client.post(
        f"{API}/projects/{project.id}/contacts",
        json={"contact_id": str(drinks.id)},
        headers=headers,
    )

    assert (
        listed.json()["items"][0]["phone"] is None and listed.json()["items"][0]["details"] is False
    )
    assert listed.json()["items"][0]["company"] == "Muster GmbH"
    assert linked.json()[0]["role"] == "Liefert Getränke"
    assert linked.json()[0]["contact"]["phone"] is None
    assert created.status_code == 403 and link.status_code == 403


def test_api_contacts_for_editors(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Maintain a contact, link it, change the role, delete the contact and see the link stay."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())

    created = client.post(
        f"{API}/contacts",
        json={"name": "Ordnungsamt", "email": "amt@example.org", "note": "Bis Mai"},
        headers=headers,
    )
    contact_id = created.json()["id"]
    bad = client.post(f"{API}/contacts", json={"name": "X", "phone": "abc"}, headers=headers)
    changed = client.patch(f"{API}/contacts/{contact_id}", json={"phone": "0123"}, headers=headers)
    searched = client.get(f"{API}/contacts", params={"q": "amt"}, headers=headers)
    linked = client.post(
        f"{API}/projects/{project.id}/contacts",
        json={"contact_id": contact_id, "role": "Genehmigung"},
        headers=headers,
    )
    link_id = linked.json()["id"]
    role = client.patch(
        f"{API}/contact-links/{link_id}", json={"role": "Auflagen"}, headers=headers
    )
    deleted = client.delete(f"{API}/contacts/{contact_id}", headers=headers)
    after = client.get(f"{API}/projects/{project.id}/contacts", headers=headers)
    unlinked = client.delete(f"{API}/contact-links/{link_id}", headers=headers)

    assert created.status_code == 201 and created.json()["note"] == "Bis Mai"
    assert bad.status_code == 422
    assert changed.json()["phone"] == "0123" and changed.json()["email"] == "amt@example.org"
    assert [each["name"] for each in searched.json()["items"]] == ["Ordnungsamt"]
    assert linked.status_code == 201 and linked.json()["contact"]["details"] is True
    assert role.json()["role"] == "Auflagen"
    assert deleted.status_code == 204
    assert after.json()[0]["contact"] is None and after.json()[0]["role"] == "Auflagen"
    assert unlinked.status_code == 204
    assert db_session.scalars(select(PlanningContactLink)).first() is None


def planner_without_helpers(db: Session, group: Group, name: str = "Paula Plan") -> Membership:
    """Adds a member whose own role reads and writes the plans but has no ``organisation.helfer``.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :return: The membership.
    """
    role = GroupRole(group_id=group.id, name="Nur planen")
    role.permissions = [
        RolePermission(permission=key) for key in ("organisation.lesen", "organisation.schreiben")
    ]
    db.add(role)
    membership = join(db, group, name)
    membership.roles = [*membership.roles, role]
    db.commit()
    return membership


def test_planner_without_helpers_links_contacts_but_sees_no_details(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Writing the plans links contacts and changes roles; details and contacts stay closed."""
    drinks = make_contact(db_session, group, "Getränke Muster", phone="0123 456789")
    planner = planner_without_helpers(db_session, group)
    log_in(client, planner.user, settings)

    linked = client.post(
        f"{ORG}/projects/{project.id}/contacts",
        data={"contact_id": str(drinks.id), "role": "Liefert Getränke"},
    )
    page = client.get(f"{ORG}/projects/{project.id}")
    contact_page = client.get(f"{ORG}/contacts/{drinks.id}")

    assert linked.status_code == 200 and "Liefert Getränke" in page.text
    assert "0123 456789" not in page.text and "0123 456789" not in contact_page.text
    assert client.get(f"{ORG}/contacts/new").status_code == 403
    assert client.get(f"{ORG}/contacts/{drinks.id}/edit").status_code == 403
    assert client.post(f"{ORG}/contacts", data={"name": "X"}).status_code == 403
    assert client.post(f"{ORG}/contacts/{drinks.id}/delete").status_code == 403


def test_api_planner_without_helpers_links_contacts_but_sees_no_details(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Through the API the same planner links and relabels, but gets no phone and no contacts."""
    membership = api_member(db_session, group)
    role = GroupRole(group_id=group.id, name="Nur planen")
    role.permissions = [
        RolePermission(permission=key) for key in ("organisation.lesen", "organisation.schreiben")
    ]
    db_session.add(role)
    membership.roles = [*membership.roles, role]
    db_session.commit()
    headers = bearer(idp.token())
    drinks = make_contact(db_session, group, "Getränke Muster", phone="0123 456789")

    linked = client.post(
        f"{API}/projects/{project.id}/contacts",
        json={"contact_id": str(drinks.id), "role": "Getränke"},
        headers=headers,
    )
    relabelled = client.patch(
        f"{API}/contact-links/{linked.json()['id']}", json={"role": "Kühlwagen"}, headers=headers
    )
    read = client.get(f"{API}/contacts/{drinks.id}", headers=headers)

    assert linked.status_code == 201 and linked.json()["contact"]["phone"] is None
    assert relabelled.json()["role"] == "Kühlwagen"
    assert read.json()["phone"] is None and read.json()["details"] is False
    assert client.post(f"{API}/contacts", json={"name": "X"}, headers=headers).status_code == 403
    assert (
        client.patch(f"{API}/contacts/{drinks.id}", json={"name": "Y"}, headers=headers).status_code
        == 403
    )
    assert client.delete(f"{API}/contacts/{drinks.id}", headers=headers).status_code == 403


def test_documents_and_contacts_are_managed_in_modals(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The editor changes and deletes in modals (#764); the routes stay, a member has none."""
    add_document(db_session, settings, project, AttachmentKind.DOCUMENT, pdf_bytes(), "plan.pdf")
    drinks = make_contact(db_session, group, "Getränke Muster")
    link = link_contact(db_session, group, project, drinks.id, "Liefert Getränke")
    db_session.commit()
    document = db_session.scalars(select(PlanningAttachment)).one()
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    page = client.get(f"{ORG}/projects/{project.id}").text

    assert '<details class="nw-file-edit"' not in page
    for modal in (
        "document-modal",
        "document-delete-modal",
        "contact-link-modal",
        "contact-link-remove-modal",
    ):
        assert f'id="{modal}"' in page and f'data-bs-target="#{modal}"' in page
    assert f'data-document-url="{ORG}/documents/{document.id}"' in page
    assert f'data-delete-url="{ORG}/documents/{document.id}/delete"' in page
    assert f'data-link-url="{ORG}/contact-links/{link.id}"' in page
    assert "js/organisation-modals.js" in page
    # The routes the modals post to are unchanged
    changed = client.post(f"{ORG}/contact-links/{link.id}", data={"role": "Bar"})
    gone = client.post(f"{ORG}/documents/{document.id}/delete", follow_redirects=False)
    assert changed.status_code == 200 and gone.status_code == 303

    member = join(db_session, group, "Max").user
    log_in(client, member, settings)
    assert 'id="document-modal"' not in client.get(f"{ORG}/projects/{project.id}").text
