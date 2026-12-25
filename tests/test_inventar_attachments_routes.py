# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the routes of the photos and documents of inventory items (#203).

API below ``/api/v1/g/{slug}/inventory/items/{item_id}/attachments`` (upload, list, change, remove,
file with ``Range``, rights of readers and partner groups, quota, offline sync) and the pages
below ``/g/{slug}/inventory/{type_path}/{item_id}/attachments`` (forms of the item page, redirects,
errors, file download, thumbnail in the list). The service itself is tested in
``test_inventar_attachments.py``.
"""

import io
import os
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tests.test_inventar_sync import item_ids, pull, settle
from tests.test_quotas import account_with
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryAttachment,
    InventoryItem,
    MaintenanceKind,
    MaintenanceStatus,
    Role,
    ShareLevel,
)
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.sharing import set_grant
from tutti.quotas.usage import QuotaMetric, book

API = "/api/v1/g/stadt/inventory"
YOUTH_API = "/api/v1/g/jugend/inventory"
WEB = "/g/stadt/inventory/instruments"


# --- fixtures and helpers ---------------------------------------------------------------------


def jpeg_bytes(color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    """Creates a small valid JPEG.

    :param color: Fill colour, a different one gives a different file.
    :return: JPEG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buffer, "JPEG")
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


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the owner group ``stadt`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates the partner group ``jugend`` of the same account with the inventory on.

    :param db_session: Database session of the test.
    :param group: The owner group.
    :return: The group.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def item(db_session: Session, group: Group) -> InventoryItem:
    """Creates an instrument of ``stadt``.

    :param db_session: Database session of the test.
    :param group: The owner group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Tuba")


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake IdP.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def api(idp: FakeIdp) -> dict[str, str]:
    """Returns the header of the default token.

    :param idp: The fake IdP.
    :return: Authorization header.
    """
    return bearer(idp.token())


@pytest.fixture
def keeper(db_session: Session, group: Group, api: dict[str, str]) -> None:
    """Makes the user of the default token a member of ``stadt`` with every right.

    :param db_session: Database session of the test.
    :param group: The group.
    :param api: Ensures the fake IdP is in place.
    """
    api_member(db_session, group, Role.EDITOR)


def upload(
    client: TestClient,
    api: dict[str, str],
    item: InventoryItem,
    *,
    kind: str = "photo",
    content: bytes | None = None,
    name: str | None = None,
    base: str = API,
    **form: str,
):
    """Uploads one file through the API.

    :param client: Test client.
    :param api: Token header.
    :param item: The item.
    :param kind: ``photo`` or ``document``.
    :param content: File bytes, a JPEG or PDF by kind by default.
    :param name: File name.
    :param base: API prefix of the group.
    :param form: Further form fields.
    :return: The response.
    """
    if content is None:
        content = jpeg_bytes() if kind == "photo" else pdf_bytes()
    name = name or ("foto.jpg" if kind == "photo" else "rechnung.pdf")
    return client.post(
        f"{base}/items/{item.id}/attachments",
        headers=api,
        data={"kind": kind, **form},
        files={"file": (name, content)},
    )


# --- API: upload ------------------------------------------------------------------------------


def test_api_photo_upload_returns_201_with_cover_preview_and_checksum(
    client, db_session, item, keeper, api
):
    """A JPEG upload answers 201, becomes the cover and carries preview url and sha256."""
    response = upload(client, api, item, title="Seitenansicht")

    body = response.json()
    assert response.status_code == 201, response.text
    assert body["kind"] == "photo" and body["title"] == "Seitenansicht"
    assert body["is_cover"] is True
    assert body["preview_path"] and len(body["sha256"]) == 64
    assert body["file_path"].endswith(f"/attachments/{body['id']}/file")
    stored = db_session.get(InventoryAttachment, uuid.UUID(body["id"]))
    assert stored is not None and stored.item_id == item.id


def test_api_second_photo_is_no_cover(client, item, keeper, api):
    """Only the first photo becomes the cover, the next one does not."""
    upload(client, api, item)
    second = upload(client, api, item, content=jpeg_bytes((10, 200, 10)))

    assert second.status_code == 201
    assert second.json()["is_cover"] is False


def test_api_document_upload_stores_a_pdf(client, item, keeper, api):
    """A PDF uploaded as document is stored with its content type and size."""
    response = upload(client, api, item, kind="document", title="Kaufbeleg")

    body = response.json()
    assert response.status_code == 201, response.text
    assert body["kind"] == "document"
    assert body["content_type"] == "application/pdf"
    assert body["is_cover"] is False and body["size_bytes"] > 0


def test_api_random_bytes_are_refused_with_422(client, db_session, item, keeper, api):
    """Bytes that are no picture are refused with 422 and nothing is stored."""
    response = upload(client, api, item, content=os.urandom(2000), name="foto.jpg")

    assert response.status_code == 422
    assert db_session.scalars(select(InventoryAttachment)).all() == []


def test_api_purchase_receipt_on_a_photo_is_refused_with_422(client, item, keeper, api):
    """Only a document can be the invoice of the purchase."""
    response = upload(client, api, item, purchase_receipt="true")
    photo = upload(client, api, item).json()
    patched = client.patch(
        f"{API}/items/{item.id}/attachments/{photo['id']}",
        headers=api,
        json={"purchase_receipt": True},
    )

    assert response.status_code == 422
    assert patched.status_code == 422


# --- API: rights ------------------------------------------------------------------------------


def test_api_non_member_gets_404(client, db_session, item, idp):
    """A user who is no member of the group does not see that the item exists."""
    outsider = make_user(db_session, "Fremder")
    headers = bearer(idp.token(sub=outsider.oidc_subject))

    listing = client.get(f"{API}/items/{item.id}/attachments", headers=headers)
    posted = upload(client, headers, item)

    assert listing.status_code == 404
    assert posted.status_code == 404


def test_api_reader_sees_photos_but_no_documents_and_cannot_upload(
    client, db_session, group, item, keeper, api, idp
):
    """A member with read access only lists the photos; documents are hidden, upload is 403."""
    photo = upload(client, api, item).json()
    document = upload(client, api, item, kind="document").json()
    user = member_with(db_session, group, ["inventar.lesen"], "Lena")
    reader = bearer(idp.token(sub=user.oidc_subject))

    listing = client.get(f"{API}/items/{item.id}/attachments", headers=reader)
    posted = upload(client, reader, item)
    hidden = client.get(f"{API}/items/{item.id}/attachments/{document['id']}/file", headers=reader)
    shown = client.get(f"{API}/items/{item.id}/attachments/{photo['id']}/file", headers=reader)

    assert listing.status_code == 200
    assert [a["id"] for a in listing.json()] == [photo["id"]]
    assert posted.status_code == 403
    assert hidden.status_code == 404
    assert shown.status_code == 200


def test_api_read_grant_shows_photos_only_and_refuses_upload(
    client, db_session, group, youth, item, keeper, api
):
    """A partner group with level read sees photos, no documents, and may not upload."""
    photo = upload(client, api, item).json()
    upload(client, api, item, kind="document")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    listing = client.get(f"{YOUTH_API}/items/{item.id}/attachments", headers=api)
    posted = upload(client, api, item, base=YOUTH_API)

    assert listing.status_code == 200
    assert [a["id"] for a in listing.json()] == [photo["id"]]
    assert posted.status_code == 403


def test_api_write_grant_uploads_but_cannot_link_a_maintenance_record(
    client, db_session, group, youth, item, keeper, api
):
    """Level write lets the partner group upload; the maintenance link stays with the owner."""
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    api_member(db_session, youth, Role.EDITOR)

    created = upload(client, api, item, base=YOUTH_API, kind="document")
    patched = client.patch(
        f"{YOUTH_API}/items/{item.id}/attachments/{created.json()['id']}",
        headers=api,
        json={"maintenance_id": str(uuid.uuid4())},
    )

    assert created.status_code == 201, created.text
    assert patched.status_code == 403


def test_api_maintenance_record_of_another_item_is_404(
    client, db_session, group, item, keeper, api
):
    """A maintenance record that belongs to a different item cannot be linked."""
    other = make_inventory_item(db_session, group, "Horn")
    record = create_record(
        db_session,
        other,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR, status=MaintenanceStatus.OPEN, description="Ventil"
        ),
    )
    db_session.commit()
    document = upload(client, api, item, kind="document").json()

    response = client.patch(
        f"{API}/items/{item.id}/attachments/{document['id']}",
        headers=api,
        json={"maintenance_id": str(record.id)},
    )

    assert response.status_code == 404


def test_api_maintenance_record_of_the_item_can_be_linked(client, db_session, item, keeper, api):
    """A record of the same item is linked and reported in maintenance_id."""
    record = create_record(
        db_session,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR, status=MaintenanceStatus.OPEN, description="Ventil"
        ),
    )
    db_session.commit()
    document = upload(client, api, item, kind="document").json()

    response = client.patch(
        f"{API}/items/{item.id}/attachments/{document['id']}",
        headers=api,
        json={"maintenance_id": str(record.id)},
    )

    assert response.status_code == 200
    assert response.json()["maintenance_id"] == str(record.id)


# --- API: change, detail, files, delete -------------------------------------------------------


def test_api_patch_is_cover_moves_the_cover(client, item, keeper, api):
    """Making the second photo the cover takes the cover from the first."""
    first = upload(client, api, item).json()
    second = upload(client, api, item, content=jpeg_bytes((10, 200, 10))).json()

    response = client.patch(
        f"{API}/items/{item.id}/attachments/{second['id']}", headers=api, json={"is_cover": True}
    )
    listing = client.get(f"{API}/items/{item.id}/attachments", headers=api).json()

    assert response.status_code == 200 and response.json()["is_cover"] is True
    covers = {a["id"]: a["is_cover"] for a in listing}
    assert covers == {first["id"]: False, second["id"]: True}


def test_api_patch_changes_title_and_position(client, item, keeper, api):
    """Title and position are changed, fields left out stay as they are."""
    photo = upload(client, api, item, title="Alt").json()

    response = client.patch(
        f"{API}/items/{item.id}/attachments/{photo['id']}",
        headers=api,
        json={"title": "Neu", "position": 3},
    )

    assert response.json()["title"] == "Neu"
    assert response.json()["position"] == 3
    assert response.json()["is_cover"] is True


def test_api_item_detail_lists_attachments_and_the_receipt(client, item, keeper, api):
    """GET item has the attachments and names the document marked as purchase receipt."""
    upload(client, api, item)
    document = upload(client, api, item, kind="document", name="beleg.pdf").json()
    client.patch(
        f"{API}/items/{item.id}/attachments/{document['id']}",
        headers=api,
        json={"purchase_receipt": True},
    )

    body = client.get(f"{API}/items/{item.id}", headers=api).json()

    assert {a["kind"] for a in body["attachments"]} == {"photo", "document"}
    assert body["purchase"]["receipt_attachment_id"] == document["id"]
    assert body["purchase"]["receipt_filename"] == "beleg.pdf"


def test_api_file_answers_range_with_206(client, item, keeper, api):
    """A Range request on the file answers 206 with exactly the asked bytes."""
    document = upload(client, api, item, kind="document").json()
    url = f"{API}/items/{item.id}/attachments/{document['id']}/file"
    whole = client.get(url, headers=api)

    part = client.get(url, headers={**api, "Range": "bytes=0-9"})

    assert whole.status_code == 200
    assert part.status_code == 206
    assert part.content == whole.content[:10]


def test_api_preview_is_a_jpeg(client, item, keeper, api):
    """The preview of a photo is served as JPEG."""
    photo = upload(client, api, item).json()

    response = client.get(photo["preview_path"], headers=api)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/jpeg")


def test_api_delete_answers_204_and_then_404(client, item, keeper, api):
    """A deleted attachment is gone: its file and a second delete answer 404."""
    photo = upload(client, api, item).json()
    url = f"{API}/items/{item.id}/attachments/{photo['id']}"

    deleted = client.delete(url, headers=api)

    assert deleted.status_code == 204
    assert client.get(f"{url}/file", headers=api).status_code == 404
    assert client.delete(url, headers=api).status_code == 404


def test_api_attachment_of_another_item_is_404(client, db_session, group, item, keeper, api):
    """An attachment id under a different item of the group is not found."""
    other = make_inventory_item(db_session, group, "Horn")
    photo = upload(client, api, item).json()

    response = client.get(f"{API}/items/{other.id}/attachments/{photo['id']}/file", headers=api)

    assert response.status_code == 404


# --- API: sync and quota ----------------------------------------------------------------------


def test_api_upload_brings_the_item_again_in_the_next_delta(client, db_session, item, keeper, api):
    """After an upload the item is in the next delta of the offline sync, with its attachments."""
    quiet = make_inventory_item(db_session, item_group(db_session, item), "Horn")
    cursor = settle(client, api)

    photo = upload(client, api, item).json()
    body = pull(client, api, cursor, url=f"{API}/sync")

    assert item_ids(body) == {str(item.id)}
    assert str(quiet.id) not in item_ids(body)
    synced = next(i for i in body["items"] if i["id"] == str(item.id))
    assert [a["id"] for a in synced["attachments"]] == [photo["id"]]


def item_group(db: Session, item: InventoryItem) -> Group:
    """Loads the group of an item.

    :param db: Database session of the test.
    :param item: The item.
    :return: Its group.
    """
    group = db.get(Group, item.group_id)
    assert group is not None
    return group


def test_api_full_storage_answers_409_quota_exceeded(client, app, settings, db_session, idp):
    """With limits on and the storage used up an upload answers 409 with code quota_exceeded."""
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=10)
    full = make_group(db_session, "voll", account=account)
    full.enabled_modules = [*full.enabled_modules, "inventar"]
    db_session.commit()
    item = make_inventory_item(db_session, full, "Tuba")
    book(db_session, account.id, QuotaMetric.STORAGE, 10)
    db_session.commit()
    api_member(db_session, full, Role.EDITOR)

    response = upload(client, bearer(idp.token()), item, base="/api/v1/g/voll/inventory")

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "quota_exceeded"


# --- web --------------------------------------------------------------------------------------


@pytest.fixture
def web(client: TestClient, settings: Settings, db_session: Session, group: Group):
    """Logs in a member of ``stadt`` with every right.

    :param client: Test client.
    :param settings: App settings.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def web_upload(client: TestClient, item: InventoryItem, files: list, **form: str):
    """Posts the upload form of the item page.

    :param client: Logged-in test client.
    :param item: The item.
    :param files: Tuples ``(name, bytes)``.
    :param form: Form fields, ``kind`` defaults to photo.
    :return: The response, redirects not followed.
    """
    return client.post(
        f"{WEB}/{item.id}/attachments",
        data={"kind": "photo", **form},
        files=[("files", f) for f in files],
        follow_redirects=False,
    )


def stored(db: Session, item: InventoryItem) -> list[InventoryAttachment]:
    """Reads the attachments of an item from the database.

    :param db: Database session of the test.
    :param item: The item.
    :return: Its attachments.
    """
    db.expire_all()
    return list(
        db.scalars(select(InventoryAttachment).where(InventoryAttachment.item_id == item.id))
    )


def test_web_upload_redirects_to_the_attachment_section(client, db_session, item, web):
    """A photo upload stores the file and redirects to the section anchor."""
    response = web_upload(client, item, [("foto.jpg", jpeg_bytes())])

    assert response.status_code in (302, 303)
    assert response.headers["location"].endswith(f"{WEB}/{item.id}#anhaenge")
    assert len(stored(db_session, item)) == 1


def test_web_upload_of_two_files_stores_both(client, db_session, item, web):
    """Two files chosen at once are both stored."""
    response = web_upload(
        client,
        item,
        [("a.jpg", jpeg_bytes()), ("b.jpg", jpeg_bytes((10, 200, 10)))],
    )

    assert response.status_code in (302, 303)
    assert len(stored(db_session, item)) == 2


def test_web_broken_file_answers_422_with_message_and_stores_nothing(client, db_session, item, web):
    """A broken file shows the error in the section and stores nothing, not even the good file."""
    response = web_upload(
        client, item, [("gut.jpg", jpeg_bytes()), ("kaputt.jpg", os.urandom(2000))]
    )

    assert response.status_code == 422
    assert 'id="photo_files-error"' in response.text
    assert "kaputt.jpg" in response.text
    assert stored(db_session, item) == []


def test_web_document_with_receipt_flag_is_marked(client, db_session, item, web):
    """A single document uploaded with purchase_receipt is marked as invoice of the purchase."""
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document", purchase_receipt="true")

    (document,) = stored(db_session, item)
    assert document.purchase_receipt is True


def test_web_change_title_receipt_cover_and_delete(client, db_session, item, web):
    """The forms for title, receipt mark, cover and delete each change the stored state."""
    web_upload(client, item, [("a.jpg", jpeg_bytes())])
    web_upload(client, item, [("b.jpg", jpeg_bytes((10, 200, 10)))])
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document")
    first, second = sorted(
        (a for a in stored(db_session, item) if a.kind.value == "photo"),
        key=lambda a: a.created_at,
    )
    document = next(a for a in stored(db_session, item) if a.kind.value == "document")
    base = f"{WEB}/{item.id}/attachments"

    titled = client.post(
        f"{base}/{document.id}", data={"title": "Rechnung 2026"}, follow_redirects=False
    )
    receipt = client.post(
        f"{base}/{document.id}/receipt", data={"value": "true"}, follow_redirects=False
    )
    cover = client.post(f"{base}/{second.id}/cover", follow_redirects=False)
    photo_receipt = client.post(
        f"{base}/{first.id}/receipt", data={"value": "true"}, follow_redirects=False
    )
    deleted = client.post(f"{base}/{first.id}/delete", follow_redirects=False)

    for response in (titled, receipt, cover, deleted):
        assert response.status_code in (302, 303)
        assert response.headers["location"].endswith("#anhaenge")
    assert photo_receipt.status_code == 422
    db_session.expire_all()
    assert db_session.get(InventoryAttachment, document.id).title == "Rechnung 2026"
    assert db_session.get(InventoryAttachment, document.id).purchase_receipt is True
    assert db_session.get(InventoryAttachment, second.id).is_cover is True
    assert db_session.get(InventoryAttachment, first.id) is None


def test_web_change_with_maintenance_of_another_item_is_404(client, db_session, group, item, web):
    """Linking a maintenance record of another item through the form is 404."""
    other = make_inventory_item(db_session, group, "Horn")
    record = create_record(
        db_session,
        other,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR, status=MaintenanceStatus.OPEN, description="Ventil"
        ),
    )
    db_session.commit()
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document")
    (document,) = stored(db_session, item)

    response = client.post(
        f"{WEB}/{item.id}/attachments/{document.id}",
        data={"title": "x", "maintenance_id": str(record.id)},
        follow_redirects=False,
    )

    assert response.status_code == 404


def test_web_file_is_inline_and_download_is_an_attachment(client, db_session, item, web):
    """The file is shown inline; with download=1 it is sent as attachment."""
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document")
    (document,) = stored(db_session, item)
    url = f"{WEB}/{item.id}/attachments/{document.id}/file"

    inline = client.get(url)
    download = client.get(url, params={"download": 1})

    assert inline.status_code == 200
    assert inline.headers["content-disposition"].startswith("inline")
    assert download.headers["content-disposition"].startswith("attachment")


def test_web_preview_is_a_jpeg(client, db_session, item, web):
    """The preview of an uploaded photo is a JPEG."""
    web_upload(client, item, [("a.jpg", jpeg_bytes())])
    (photo,) = stored(db_session, item)

    response = client.get(f"{WEB}/{item.id}/attachments/{photo.id}/preview")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/jpeg")


def test_web_detail_shows_photos_and_documents_to_a_writer(client, db_session, item, web):
    """The writer sees the section with photo and document and the upload forms."""
    web_upload(client, item, [("a.jpg", jpeg_bytes())], title="Ansicht")
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document", title="Kaufbeleg")

    page = client.get(f"{WEB}/{item.id}").text

    assert 'id="anhaenge"' in page
    assert "Ansicht" in page and "Kaufbeleg" in page
    assert f"{WEB}/{item.id}/attachments" in page


def test_web_detail_has_a_manage_dialog_per_attachment_with_the_unchanged_routes(
    client, db_session, item, web
):
    """Each attachment has a "Verwalten" button and a dialog with the unchanged routes (#763)."""
    web_upload(client, item, [("a.jpg", jpeg_bytes())], title="Ansicht")
    web_upload(client, item, [("b.jpg", jpeg_bytes((10, 200, 10)))])
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document", title="Kaufbeleg")
    photos = [a for a in stored(db_session, item) if a.kind.value == "photo"]
    (document,) = [a for a in stored(db_session, item) if a.kind.value == "document"]
    base = f"{WEB}/{item.id}/attachments"

    page = client.get(f"{WEB}/{item.id}").text

    assert "nw-file-edit" not in page
    for attachment in (*photos, document):
        assert f'data-bs-target="#attachment-{attachment.id}"' in page
        assert f'id="attachment-{attachment.id}"' in page
        assert f'action="{base}/{attachment.id}"' in page
        assert f'action="{base}/{attachment.id}/delete"' in page
    assert f'action="{base}/{document.id}/receipt"' in page
    assert f'action="{base}/{document.id}/cover"' not in page
    # The first photo is the cover, the second can become it
    second = sorted(photos, key=lambda a: a.created_at)[1]
    assert f'action="{base}/{second.id}/cover"' in page
    delete_form = (
        f'id="att-delete-{document.id}" method="post" action="{base}/{document.id}/delete"'
    )
    assert delete_form in page
    assert f"{delete_form} data-nw-no-retry data-confirm=" in page


def test_web_detail_hides_documents_from_a_reader(client, settings, db_session, group, item, web):
    """A member with read access sees photos, not the documents or the upload form."""
    web_upload(client, item, [("a.jpg", jpeg_bytes())], title="Ansicht")
    web_upload(client, item, [("beleg.pdf", pdf_bytes())], kind="document", title="Kaufbeleg")
    (document,) = [a for a in stored(db_session, item) if a.kind.value == "document"]
    reader = member_with(db_session, group, ["inventar.lesen"], "Lena")
    log_in(client, reader, settings)

    page = client.get(f"{WEB}/{item.id}")
    file = client.get(f"{WEB}/{item.id}/attachments/{document.id}/file")

    assert page.status_code == 200
    assert "Ansicht" in page.text
    assert "Kaufbeleg" not in page.text
    assert f'action="{WEB}/{item.id}/attachments"' not in page.text
    assert file.status_code == 404


def test_web_list_shows_the_cover_thumbnail(client, db_session, item, web):
    """The list shows the preview of the cover photo of an item."""
    web_upload(client, item, [("a.jpg", jpeg_bytes())])
    (photo,) = stored(db_session, item)

    page = client.get(WEB).text

    assert f"{item.id}/attachments/{photo.id}/preview" in page


def test_web_non_member_gets_404(client, settings, db_session, item):
    """A logged-in user outside the group gets 404 on upload and detail."""
    outsider = make_user(db_session, "Fremder")
    log_in(client, outsider, settings)

    posted = web_upload(client, item, [("a.jpg", jpeg_bytes())])
    page = client.get(f"{WEB}/{item.id}")

    assert posted.status_code == 404
    assert page.status_code == 404


def test_web_member_without_write_right_gets_403_on_post(client, settings, db_session, group, item):
    """A member who may only read gets 403 when posting an upload, and nothing is stored."""
    reader = member_with(db_session, group, ["inventar.lesen"], "Lena")
    log_in(client, reader, settings)

    response = web_upload(client, item, [("a.jpg", jpeg_bytes())])

    assert response.status_code == 403
    assert stored(db_session, item) == []


def test_web_purchase_block_links_an_invoice_without_other_purchase_data(client, item, web):
    """An item whose only purchase data is the invoice shows the link, not "Keine Kaufdaten"."""
    web_upload(
        client, item, [("rechnung.pdf", pdf_bytes())], kind="document", purchase_receipt="true"
    )

    page = client.get(f"{WEB}/{item.id}").text
    purchase = page[page.index('id="kauf"') :]

    assert "Keine Kaufdaten" not in purchase
    assert "/file" in purchase.split("</section>")[0]
