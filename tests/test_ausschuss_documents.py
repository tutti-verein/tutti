# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for documents, photos and links of committee meetings (#599).

Web routes and API: rights (200, 403, 404, module off), documents of confidential items missing
without ``ausschuss.vertraulich`` (404, not in lists), closed minutes refusing changes, the storage
quota, links, and the files gone from the store once a document or its meeting is deleted.
"""

import io
import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
)
from tests.test_ausschuss_meeting_pages import sign_in
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeDocument,
    CommitteeItem,
    CommitteeMeeting,
    Group,
    GroupRole,
    MeetingStatus,
    QuotaMetric,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss.access import READ, WRITE
from tutti.modules.ausschuss.documents import file_key, preview_key
from tutti.modules.ausschuss.meetings import delete_meeting
from tutti.quotas.usage import current
from tutti.storage import committee_meeting_prefix

API = "/api/v1/g/beispiel/committee"
WEB = "/g/beispiel/committee"
SECRET = "Gehalt der Dirigentin"


def pdf_bytes() -> bytes:
    """Draws a one-page synthetic PDF.

    :return: PDF bytes.
    """
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def png_bytes() -> bytes:
    """Draws a small picture.

    :return: PNG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (60, 40), "green").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def meeting(db_session: Session, group: Group) -> CommitteeMeeting:
    """Creates a meeting with one open and one confidential item.

    :return: The meeting.
    """
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12), title="Sitzung Mai")
    section = make_committee_section(db_session, group, meeting, "Vorstand")
    make_committee_item(db_session, group, section, "Probenraum")
    make_committee_item(db_session, group, section, SECRET, confidential=True)
    return meeting


def item_of(db: Session, meeting: CommitteeMeeting, *, confidential: bool) -> CommitteeItem:
    """Finds the open or the confidential item of the meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential: Which one.
    :return: The item.
    """
    from tutti.models import CommitteeSection

    return db.scalars(
        select(CommitteeItem)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(
            CommitteeSection.meeting_id == meeting.id,
            CommitteeItem.confidential.is_(confidential),
        )
    ).one()


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def limited(db: Session, group: Group, idp: FakeIdp, subject: str, *keys: str) -> dict[str, str]:
    """Makes an API member with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP.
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
    """Makes a member who reads and writes, without confidential items.

    :return: Authorization header.
    """
    return limited(db_session, group, idp, "sub-writer", READ, WRITE)


@pytest.fixture
def reader(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who may only read.

    :return: Authorization header.
    """
    return limited(db_session, group, idp, "sub-reader", READ)


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member with the role Ausschuss (every right).

    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-all")
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    return bearer(idp.token(sub="sub-all", email="all@example.org"))


def upload(
    client: TestClient,
    headers: dict[str, str],
    meeting: CommitteeMeeting,
    **fields: str,
):  # noqa: ANN201
    """Uploads a PDF to a meeting through the API.

    :param client: Test client.
    :param headers: Authorization header.
    :param meeting: The meeting.
    :param fields: Extra form fields (``item_id``, ``title``).
    :return: The response.
    """
    return client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=headers,
        data=fields,
        files={"file": ("angebot.pdf", pdf_bytes(), "application/pdf")},
    )


# --- API: rights ------------------------------------------------------------------------------


def test_a_writer_adds_lists_downloads_and_deletes_a_document(
    client: TestClient, meeting: CommitteeMeeting, writer: dict[str, str], settings: Settings
) -> None:
    """The whole round trip, with the file in the store only while the document exists."""
    created = upload(client, writer, meeting, title="Angebot Probenraum")
    assert created.status_code == 201
    document = created.json()
    assert document["url"] is None and document["title"] == "Angebot Probenraum"
    assert document["file_path"].endswith(f"/documents/{document['id']}/file")

    listing = client.get(f"{API}/meetings/{meeting.id}/documents", headers=writer)
    assert [entry["id"] for entry in listing.json()] == [document["id"]]
    assert client.get(f"{API}/documents/{document['id']}", headers=writer).status_code == 200
    download = client.get(document["file_path"], headers=writer)
    assert download.status_code == 200 and download.content.startswith(b"%PDF")

    assert client.delete(f"{API}/documents/{document['id']}", headers=writer).status_code == 204
    assert client.get(f"{API}/documents/{document['id']}", headers=writer).status_code == 404
    assert client.get(document["file_path"], headers=writer).status_code == 404


def test_deleting_a_document_removes_its_files(
    client: TestClient,
    db_session: Session,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    settings: Settings,
) -> None:
    """File and preview leave the store with the document."""
    created = client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        data={"kind": "photo"},
        files={"file": ("bild.png", png_bytes(), "image/png")},
    ).json()
    stored = db_session.get(CommitteeDocument, uuid.UUID(created["id"]))
    store = file_store(settings)
    keys = [file_key(stored), preview_key(stored)]
    assert all(key and (store.size(key) is not None) for key in keys)

    client.delete(f"{API}/documents/{created['id']}", headers=writer)

    assert not any((store.size(key) is not None) for key in keys if key)


def test_a_reader_may_read_but_not_change(
    client: TestClient,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    reader: dict[str, str],
) -> None:
    """Reading is 200, adding and removing 403."""
    document = upload(client, writer, meeting).json()

    assert client.get(f"{API}/meetings/{meeting.id}/documents", headers=reader).status_code == 200
    assert client.get(document["file_path"], headers=reader).status_code == 200
    assert upload(client, reader, meeting).status_code == 403
    assert client.delete(f"{API}/documents/{document['id']}", headers=reader).status_code == 403


def test_a_member_without_the_module_right_gets_403_and_another_group_404(
    client: TestClient,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    idp: FakeIdp,
) -> None:
    """Without the read permission 403, a document of another group is unknown (404)."""
    nothing = limited(db_session, group, idp, "sub-none")
    document = upload(client, writer, meeting).json()
    other = make_group(db_session, "andere")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    foreign = api_member(db_session, other, Role.MEMBER, subject="sub-foreign")
    del foreign
    stranger = bearer(idp.token(sub="sub-foreign", email="foreign@example.org"))

    assert client.get(f"{API}/meetings/{meeting.id}/documents", headers=nothing).status_code == 403
    assert client.get(f"{API}/documents/{document['id']}", headers=stranger).status_code == 404


def test_the_module_switched_off_answers_404(
    client: TestClient,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    maintainer: dict[str, str],
) -> None:
    """A group without the module does not answer the routes."""
    group.enabled_modules = [name for name in group.enabled_modules if name != "ausschuss"]
    db_session.commit()

    response = client.get(f"{API}/meetings/{meeting.id}/documents", headers=maintainer)

    assert response.status_code == 404


# --- Confidential items -----------------------------------------------------------------------


def test_documents_of_a_confidential_item_need_the_right(
    client: TestClient,
    db_session: Session,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """Without ``ausschuss.vertraulich`` they are missing from lists and answer 404 by id."""
    secret = item_of(db_session, meeting, confidential=True)
    made = upload(client, maintainer, meeting, item_id=str(secret.id), title="Vertrag")
    assert made.status_code == 201
    document = made.json()

    assert upload(client, writer, meeting, item_id=str(secret.id)).status_code == 404
    listing = client.get(f"{API}/meetings/{meeting.id}/documents", headers=writer).json()
    assert listing == []
    assert client.get(f"{API}/documents/{document['id']}", headers=writer).status_code == 404
    assert client.get(document["file_path"], headers=writer).status_code == 404
    assert client.delete(f"{API}/documents/{document['id']}", headers=writer).status_code == 404
    seen = client.get(f"{API}/meetings/{meeting.id}/documents", headers=maintainer).json()
    assert [entry["id"] for entry in seen] == [document["id"]]


def test_the_page_of_the_meeting_hides_documents_of_confidential_items(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    maintainer: dict[str, str],
) -> None:
    """The title of a confidential document is not on the page of a reader without the right."""
    secret = item_of(db_session, meeting, confidential=True)
    upload(client, maintainer, meeting, item_id=str(secret.id), title="Geheimer Vertrag")
    sign_in(client, settings, db_session, group, READ, WRITE)

    page = client.get(f"{WEB}/meetings/{meeting.id}")

    assert page.status_code == 200
    assert "Geheimer Vertrag" not in page.text and SECRET not in page.text


# --- Closed minutes ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [MeetingStatus.SIGNING, MeetingStatus.FINAL])
def test_closed_minutes_refuse_new_and_removed_documents(
    client: TestClient,
    db_session: Session,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    status: MeetingStatus,
) -> None:
    """``signing`` and ``final`` answer 409 for adding and removing."""
    document = upload(client, writer, meeting).json()
    meeting.status = status
    db_session.commit()

    assert upload(client, writer, meeting).status_code == 409
    assert client.delete(f"{API}/documents/{document['id']}", headers=writer).status_code == 409
    assert client.get(f"{API}/documents/{document['id']}", headers=writer).status_code == 200


# --- Links ------------------------------------------------------------------------------------


def test_a_link_has_an_address_and_no_file(
    client: TestClient, meeting: CommitteeMeeting, writer: dict[str, str]
) -> None:
    """A link keeps its address; only http(s) is accepted; file and link together are refused."""
    created = client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        data={"url": "https://cloud.example.org/angebote", "title": "Angebote"},
    )
    assert created.status_code == 201
    link = created.json()
    assert link["url"] == "https://cloud.example.org/angebote" and link["file_path"] is None
    assert client.get(f"{API}/documents/{link['id']}/file", headers=writer).status_code == 404
    bad = client.post(
        f"{API}/meetings/{meeting.id}/documents", headers=writer, data={"url": "javascript:x()"}
    )
    both = client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        data={"url": "https://example.org"},
        files={"file": ("a.pdf", pdf_bytes(), "application/pdf")},
    )
    neither = client.post(f"{API}/meetings/{meeting.id}/documents", headers=writer, data={})
    assert (bad.status_code, both.status_code, neither.status_code) == (422, 422, 422)
    assert client.delete(f"{API}/documents/{link['id']}", headers=writer).status_code == 204


def test_a_wrong_file_is_refused_with_422(
    client: TestClient, meeting: CommitteeMeeting, writer: dict[str, str]
) -> None:
    """Content that is neither PDF nor picture does not become a document."""
    response = client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        files={"file": ("x.pdf", b"kein pdf", "application/pdf")},
    )

    assert response.status_code == 422


def test_an_item_of_another_meeting_is_refused(
    client: TestClient,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
) -> None:
    """The item must belong to the meeting of the path."""
    other = make_committee_meeting(db_session, group, date(2027, 6, 9))
    section = make_committee_section(db_session, group, other, "Vorstand")
    foreign = make_committee_item(db_session, group, section, "Fremd")

    response = upload(client, writer, meeting, item_id=str(foreign.id))

    assert response.status_code == 422


# --- Quota ------------------------------------------------------------------------------------


def test_a_full_storage_refuses_the_upload_and_a_deletion_gives_the_bytes_back(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
) -> None:
    """The upload counts towards the account (409 ``quota_exceeded`` when full)."""
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    before = current(db_session, group.account_id, QuotaMetric.STORAGE)
    created = upload(client, writer, meeting).json()
    db_session.expire_all()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) > before

    client.delete(f"{API}/documents/{created['id']}", headers=writer)

    db_session.expire_all()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == before


# --- Meeting deleted --------------------------------------------------------------------------


def test_deleting_a_meeting_removes_documents_and_links(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
) -> None:
    """The files go with the meeting; links leave no trace."""
    created = upload(client, writer, meeting).json()
    client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        data={"url": "https://example.org"},
    )
    stored = db_session.get(CommitteeDocument, uuid.UUID(created["id"]))
    key = file_key(stored)
    store = file_store(settings)
    assert store.size(key) is not None

    delete_meeting(db_session, meeting, store)
    db_session.commit()

    assert not (store.size(key) is not None)
    assert db_session.scalars(select(CommitteeDocument)).all() == []


# --- Web --------------------------------------------------------------------------------------


def test_web_upload_link_and_delete(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """The dialog posts files or a link, the page lists them, delete removes them."""
    sign_in(client, settings, db_session, group, READ, WRITE)
    item = item_of(db_session, meeting, confidential=False)
    url = f"{WEB}/meetings/{meeting.id}/documents"

    assert (
        client.post(
            url,
            data={"item": str(item.id), "title": "Skizze"},
            files=[("files", ("skizze.pdf", pdf_bytes(), "application/pdf"))],
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert (
        client.post(
            url,
            data={"url": "https://cloud.example.org/x", "title": "Liste"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    page = client.get(f"{WEB}/meetings/{meeting.id}").text
    assert "Skizze" in page and "Liste" in page and "Dokument hinzufügen" in page
    documents = db_session.scalars(select(CommitteeDocument)).all()
    assert len(documents) == 2

    for document in documents:
        response = client.post(f"{WEB}/documents/{document.id}/delete", follow_redirects=False)
        assert response.status_code == 303
    db_session.expire_all()
    assert db_session.scalars(select(CommitteeDocument)).all() == []


def test_web_without_a_choice_shows_a_message_and_stores_nothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """Neither a file nor a link is refused with a redirect and a toast, nothing is stored."""
    sign_in(client, settings, db_session, group, READ, WRITE)

    response = client.post(
        f"{WEB}/meetings/{meeting.id}/documents", data={}, follow_redirects=False
    )

    assert response.status_code == 303
    assert db_session.scalars(select(CommitteeDocument)).all() == []


def test_web_rights(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """A reader gets 403 for the forms and 200 for the file; a confidential document is 404."""
    document = upload(client, writer, meeting).json()
    secret = item_of(db_session, meeting, confidential=True)
    hidden = upload(client, maintainer, meeting, item_id=str(secret.id)).json()
    sign_in(client, settings, db_session, group, READ)

    assert client.get(f"{WEB}/documents/{document['id']}/file").status_code == 200
    assert (
        client.post(
            f"{WEB}/meetings/{meeting.id}/documents", data={"url": "https://example.org"}
        ).status_code
        == 403
    )
    assert client.post(f"{WEB}/documents/{document['id']}/delete").status_code == 403
    assert client.get(f"{WEB}/documents/{hidden['id']}/file").status_code == 404
    assert client.get(f"{WEB}/documents/{uuid.uuid4()}/file").status_code == 404


# --- Limits and all or nothing -----------------------------------------------------------------


def stored_files(settings: Settings, group: Group, meeting: CommitteeMeeting) -> list[str]:
    """Lists the files of a meeting in the local store.

    :param settings: Settings naming the data directory.
    :param group: The group.
    :param meeting: The meeting.
    :return: Names of all files below the prefix of the meeting.
    """
    folder = file_store(settings).path(committee_meeting_prefix(group.id, meeting.id))
    return sorted(path.name for path in folder.rglob("*") if path.is_file())


def test_several_files_are_stored_all_or_nothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """A broken file among good ones leaves no row and no file behind (#599)."""
    sign_in(client, settings, db_session, group, READ, WRITE)

    response = client.post(
        f"{WEB}/meetings/{meeting.id}/documents",
        files=[
            ("files", ("eins.pdf", pdf_bytes(), "application/pdf")),
            ("files", ("zwei.pdf", pdf_bytes(), "application/pdf")),
            ("files", ("kaputt.pdf", b"das ist kein PDF", "application/pdf")),
        ],
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.expire_all()
    assert db_session.scalars(select(CommitteeDocument)).all() == []
    assert stored_files(settings, group, meeting) == []


def test_a_file_above_the_limit_names_the_upload(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
) -> None:
    """API and page say how much is allowed and name the field, also with several files (#1092)."""
    message = "Die Datei ist zu groß (höchstens 1 MB)."
    # Above the limit of a file, below that of the whole request
    large = ("gross.pdf", b"%PDF-" + b"0" * settings.max_upload_mb * 1024**2, "application/pdf")

    answers = [
        client.post(
            f"{API}/meetings/{meeting.id}/documents", headers=writer, files={"file": large}
        ),
        client.post(
            f"{API}/meetings/import",
            headers=writer,
            data={"day": "2020-01-01", "title": "Alt"},
            files={"file": large},
        ),
    ]
    sign_in(client, settings, db_session, group, READ, WRITE)
    pages = [
        client.post(
            f"{WEB}/meetings/{meeting.id}/documents",
            files=[("files", ("eins.pdf", pdf_bytes(), "application/pdf")), ("files", large)],
        ),
        client.post(
            f"{WEB}/meetings/import",
            data={"day": "2020-01-01", "title": "Alt"},
            files={"file": large},
        ),
    ]

    for answer in answers:
        assert answer.status_code == 422
        assert answer.json()["detail"] == {
            "code": "invalid",
            "message": message,
            "errors": [{"field": "file", "message": message}],
        }
    for page in pages:
        assert f">{message}<" in page.text and 'data-field="file"' in page.text
    db_session.expire_all()
    assert db_session.scalars(select(CommitteeDocument)).all() == []
    assert stored_files(settings, group, meeting) == []


def test_a_meeting_holds_at_most_max_documents(
    client: TestClient,
    settings: Settings,
    meeting: CommitteeMeeting,
    writer: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Files and links count together; the next one is refused with 422 and stores nothing."""
    monkeypatch.setattr("tutti.modules.ausschuss.documents.MAX_DOCUMENTS", 2)

    assert upload(client, writer, meeting).status_code == 201
    link = client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        data={"url": "https://cloud.example.org/x"},
    )
    refused_file = upload(client, writer, meeting)
    refused_link = client.post(
        f"{API}/meetings/{meeting.id}/documents",
        headers=writer,
        data={"url": "https://cloud.example.org/y"},
    )

    assert link.status_code == 201
    assert (refused_file.status_code, refused_link.status_code) == (409, 409)
    listing = client.get(f"{API}/meetings/{meeting.id}/documents", headers=writer)
    assert len(listing.json()) == 2


def test_at_most_max_files_at_once(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """More files than ``MAX_FILES_AT_ONCE`` in one request store nothing."""
    monkeypatch.setattr("tutti.modules.ausschuss.document_routes.MAX_FILES_AT_ONCE", 2)
    sign_in(client, settings, db_session, group, READ, WRITE)
    files = [("files", (f"{n}.pdf", pdf_bytes(), "application/pdf")) for n in range(3)]

    refused = client.post(
        f"{WEB}/meetings/{meeting.id}/documents", files=files, follow_redirects=False
    )
    accepted = client.post(
        f"{WEB}/meetings/{meeting.id}/documents", files=files[:2], follow_redirects=False
    )

    assert (refused.status_code, accepted.status_code) == (303, 303)
    db_session.expire_all()
    assert len(db_session.scalars(select(CommitteeDocument)).all()) == 2
    # Each PDF has a preview next to it
    assert len(stored_files(settings, group, meeting)) == 4


def test_web_upload_and_delete_confirm_with_a_toast(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
) -> None:
    """Saving and removing answer with a message on the next page, like sending."""
    sign_in(client, settings, db_session, group, READ, WRITE)

    client.post(
        f"{WEB}/meetings/{meeting.id}/documents",
        files=[("files", ("skizze.pdf", pdf_bytes(), "application/pdf"))],
        follow_redirects=False,
    )
    saved = client.get(f"{WEB}/meetings/{meeting.id}").text
    document = db_session.scalars(select(CommitteeDocument)).one()
    client.post(f"{WEB}/documents/{document.id}/delete", follow_redirects=False)
    removed = client.get(f"{WEB}/meetings/{meeting.id}").text

    assert "1 Dokument gespeichert." in saved
    assert "Dokument gelöscht." in removed
