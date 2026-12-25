# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the purchase data of score sets (#228): parsing, form, receipt, API, stock import,
account export and import, and the statistics figures.

All files are generated on the fly, real scores and invoices never belong in the repository.
"""

import io
import zipfile
from contextlib import nullcontext
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import add_member, list_values, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_accounts import second_account
from tests.test_quotas import account_with
from tests.test_score_files import make_pdf
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import export_directory, run_export
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import create_account
from tutti.models import (
    Account,
    AccountExport,
    Group,
    Loan,
    ObjectEvent,
    QuotaMetric,
    RecipientKind,
    Role,
    ScoreSet,
    User,
)
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.receipt import replace_receipt
from tutti.modules.noten.stats import stat_snapshot
from tutti.modules.noten.stock_import.service import (
    analyze,
    apply_import,
    parse_csv,
    suggest_mapping,
)
from tutti.purchase import (
    PurchaseError,
    parse_cost,
    parse_day,
    parse_purchase,
    receipt_type,
    store_receipt,
)
from tutti.quotas.usage import book, current
from tutti.storage import receipt_key, receipt_prefix

BASE = "/g/beispiel/scores"
API = "/api/v1/g/beispiel/scores"

# Smallest bytes that pass for a PNG: only the signature counts for the receipt check
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in, in an account of its own.

    The default account is shared by all tests of a worker and the import worker commits
    bookings on it, so the exact storage counters asserted here need a fresh account.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    account = create_account(db_session, "Frisch", [make_user(db_session)])
    db_session.commit()
    return make_group(db_session, "beispiel", "Beispielstadt", account=account)


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set without purchase data.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-1")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates a Notenwart of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The member.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def outsider(db_session: Session) -> User:
    """Creates a Notenwart of another group, who is no member of ``beispiel``.

    :param db_session: Database session of the test.
    :return: The user.
    """
    other = make_group(db_session, "fremd", "Musterhausen")
    user = make_user(db_session, "Fremde")
    add_member(db_session, other, user, Role.EDITOR)
    return user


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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def upload_receipt(client: TestClient, score_set: ScoreSet, content: bytes, name: str):
    """Uploads a receipt through the page like the form does.

    :param client: Logged-in client.
    :param score_set: Target score set.
    :param content: File content.
    :param name: Client file name.
    :return: Response without following the redirect.
    """
    return client.post(
        f"{BASE}/{score_set.id}/receipt",
        files={"file": (name, content, "application/octet-stream")},
        follow_redirects=False,
    )


def stored_receipt_exists(settings: Settings, score_set: ScoreSet, stored_name: str) -> bool:
    """Tells whether a receipt file is in the file store.

    :param settings: Settings naming the file store.
    :param score_set: Score set the receipt belongs to.
    :param stored_name: Generated name of the receipt.
    :return: ``True`` when the file exists.
    """
    key = receipt_key(score_set.group_id, score_set.id, stored_name)
    return file_store(settings).size(key) is not None


# --- parsing ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [("49,90", "49.90"), ("1.234,50", "1234.50"), ("12.50 €", "12.50"), ("", None)],
)
def test_parse_cost_reads_german_and_english_notation(text: str, expected: str | None) -> None:
    """Amounts in German or English notation become a decimal with two places; empty is None."""
    assert parse_cost(text) == (Decimal(expected) if expected else None)


@pytest.mark.parametrize("text", ["-5", "-0,01", "viel", "12,5x", "1e999"])
def test_parse_cost_refuses_negative_and_text(text: str) -> None:
    """Negative amounts and text are no cost and raise a PurchaseError."""
    with pytest.raises(PurchaseError):
        parse_cost(text)


def test_parse_day_reads_iso_and_german_dates() -> None:
    """Both ``2025-12-24`` and ``24.12.2025`` give the same day; garbage is refused."""
    assert parse_day("2025-12-24") == date(2025, 12, 24)
    assert parse_day("24.12.2025") == date(2025, 12, 24)
    assert parse_day("") is None
    with pytest.raises(PurchaseError):
        parse_day("31.02.2025")


def test_purchase_date_in_the_future_is_refused() -> None:
    """A purchase cannot lie in the future, today is fine."""
    tomorrow = today() + timedelta(days=1)

    with pytest.raises(PurchaseError, match="Zukunft"):
        parse_purchase(tomorrow.isoformat(), None, None, None)
    assert parse_purchase(today().isoformat(), None, None, None).purchase_date == today()


def test_receipt_type_accepts_pdf_and_png_and_refuses_text() -> None:
    """The first bytes decide, not the file name."""
    assert receipt_type(b"%PDF-1.7") == ("application/pdf", ".pdf")
    assert receipt_type(PNG[:16]) == ("image/png", ".png")
    with pytest.raises(PurchaseError):
        receipt_type(b"Rechnung als Text")


def test_store_receipt_stores_content_under_a_generated_name(settings: Settings) -> None:
    """The file lands in the store below the prefix; the upload name is cleaned for the download."""
    content = make_pdf(1)

    stored = store_receipt(io.BytesIO(content), "../../Rechnung 1.pdf", settings, "praefix")

    assert stored.content_type == "application/pdf"
    assert stored.size_bytes == len(content)
    assert stored.filename == "Rechnung 1.pdf"
    assert "/" not in stored.stored_name and stored.stored_name.endswith(".pdf")
    assert file_store(settings).size(f"praefix/{stored.stored_name}") == len(content)


def test_store_receipt_refuses_empty_file(settings: Settings) -> None:
    """An empty upload is refused and nothing is stored."""
    with pytest.raises(PurchaseError, match="leer"):
        store_receipt(io.BytesIO(b""), "leer.pdf", settings, "praefix")


# --- web form --------------------------------------------------------------------------------


def edit_form(**purchase: str) -> dict[str, str]:
    """Builds the fields of the edit form with the given purchase fields.

    :param purchase: Purchase fields by form name.
    :return: Form data.
    """
    return {"title": "Böhmischer Traum", "archive_number": "A-1", "status": "complete", **purchase}


def test_form_saves_purchase_data(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """The edit form stores date, shop, invoice number and cost on the score set."""
    list_values(db_session, db_session.get(Group, score_set.group_id), shop="Notenhaus Beispiel")
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{score_set.id}/edit",
        data=edit_form(
            purchase_date="24.12.2025",
            purchase_shop="Notenhaus Beispiel",
            invoice_number="RE-2025-17",
            purchase_cost="49,90",
        ),
        follow_redirects=False,
    )

    db_session.refresh(score_set)
    assert response.status_code == 303
    assert score_set.purchase_date == date(2025, 12, 24)
    assert score_set.purchase_shop == "Notenhaus Beispiel"
    assert score_set.invoice_number == "RE-2025-17"
    assert score_set.purchase_cost == Decimal("49.90")
    # The form shows the stored values again, the cost in German notation
    form = client.get(f"{BASE}/{score_set.id}/edit").text
    assert "49,90" in form and "Notenhaus Beispiel" in form


def test_form_with_wrong_cost_shows_message_and_changes_nothing(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A wrong amount gives 400 with the message at the form; the stored data stay as they were."""
    score_set.purchase_shop = "Alter Shop"
    db_session.commit()
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{score_set.id}/edit",
        data=edit_form(purchase_shop="Neuer Shop", purchase_cost="viel Geld"),
    )

    db_session.refresh(score_set)
    assert response.status_code == 400
    assert "Die Kosten bitte als Betrag angeben" in response.text
    assert score_set.purchase_shop == "Alter Shop"
    assert score_set.purchase_cost is None


# --- receipt on the pages --------------------------------------------------------------------


def test_editor_uploads_a_pdf_receipt(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """The receipt is recorded on the score set, lands in the store and counts as storage."""
    log_in(client, editor, settings)
    content = make_pdf(1)

    response = upload_receipt(client, score_set, content, "Rechnung.pdf")

    db_session.refresh(score_set)
    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/scores/{score_set.id}#kauf"
    assert score_set.receipt_filename == "Rechnung.pdf"
    assert score_set.receipt_content_type == "application/pdf"
    assert score_set.receipt_size_bytes == len(content)
    assert stored_receipt_exists(settings, score_set, score_set.receipt_stored_name)
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == len(content)


def test_text_file_is_refused_as_receipt(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """A text file gives 400 and leaves no receipt behind."""
    log_in(client, editor, settings)

    response = upload_receipt(client, score_set, b"Das ist keine Rechnung", "rechnung.pdf")

    db_session.refresh(score_set)
    assert response.status_code == 400
    assert score_set.receipt_stored_name is None
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0


def test_receipt_download_returns_the_file(
    client: TestClient, settings: Settings, score_set: ScoreSet, editor: User
) -> None:
    """The download delivers the uploaded bytes with their media type as attachment."""
    log_in(client, editor, settings)
    content = make_pdf(1)
    upload_receipt(client, score_set, content, "Rechnung.pdf")

    response = client.get(f"{BASE}/{score_set.id}/receipt")

    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]


def test_deleting_the_receipt_removes_the_file(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """Delete clears columns and file, the storage counter drops back, download gives 404."""
    log_in(client, editor, settings)
    upload_receipt(client, score_set, make_pdf(1), "Rechnung.pdf")
    db_session.refresh(score_set)
    stored_name = score_set.receipt_stored_name

    response = client.post(f"{BASE}/{score_set.id}/receipt/delete", follow_redirects=False)

    db_session.refresh(score_set)
    assert response.status_code == 303
    assert score_set.receipt_stored_name is None and score_set.receipt_filename is None
    assert not stored_receipt_exists(settings, score_set, stored_name)
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0
    assert client.get(f"{BASE}/{score_set.id}/receipt").status_code == 404


def test_new_receipt_replaces_the_old_file(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """Uploading again keeps only the new file in the store and in the counter."""
    log_in(client, editor, settings)
    upload_receipt(client, score_set, make_pdf(1), "alt.pdf")
    db_session.refresh(score_set)
    old_name = score_set.receipt_stored_name

    upload_receipt(client, score_set, PNG, "neu.png")

    db_session.refresh(score_set)
    assert score_set.receipt_content_type == "image/png"
    assert not stored_receipt_exists(settings, score_set, old_name)
    assert stored_receipt_exists(settings, score_set, score_set.receipt_stored_name)
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == len(PNG)


def test_member_cannot_touch_receipts(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, member: User
) -> None:
    """A member without noten.schreiben gets 403 for upload, download and delete."""
    log_in(client, member, settings)

    upload = upload_receipt(client, score_set, make_pdf(1), "Rechnung.pdf")
    download = client.get(f"{BASE}/{score_set.id}/receipt")
    delete = client.post(f"{BASE}/{score_set.id}/receipt/delete")

    db_session.refresh(score_set)
    assert (upload.status_code, download.status_code, delete.status_code) == (403, 403, 403)
    assert score_set.receipt_stored_name is None


def test_outsider_gets_404_for_receipts_of_another_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    outsider: User,
) -> None:
    """Whoever is no member of the group sees 404, even with a receipt in place."""
    log_in(client, editor, settings)
    upload_receipt(client, score_set, make_pdf(1), "Rechnung.pdf")
    log_in(client, outsider, settings)

    upload = upload_receipt(client, score_set, make_pdf(1), "Fremd.pdf")
    download = client.get(f"{BASE}/{score_set.id}/receipt")
    delete = client.post(f"{BASE}/{score_set.id}/receipt/delete")

    db_session.refresh(score_set)
    assert (upload.status_code, download.status_code, delete.status_code) == (404, 404, 404)
    assert score_set.receipt_filename == "Rechnung.pdf"


# --- API -------------------------------------------------------------------------------------


def test_api_detail_shows_purchase_only_to_editors(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
    member: User,
) -> None:
    """The detail carries the purchase data for noten.schreiben and null for a member."""
    score_set.purchase_shop = "Notenhaus Beispiel"
    score_set.purchase_cost = Decimal("49.90")
    db_session.commit()

    as_editor = client.get(f"{API}/{score_set.id}", headers=auth(idp, editor)).json()
    as_member = client.get(f"{API}/{score_set.id}", headers=auth(idp, member)).json()

    assert as_editor["purchase"]["purchase_shop"] == "Notenhaus Beispiel"
    assert Decimal(str(as_editor["purchase"]["purchase_cost"])) == Decimal("49.90")
    assert as_member["purchase"] is None
    assert "Notenhaus" not in str(as_member)


def test_api_put_without_purchase_keeps_it_and_with_purchase_replaces_it(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """Leaving ``purchase`` out keeps the stored data; giving it replaces all four fields."""
    score_set.purchase_shop = "Alter Shop"
    score_set.invoice_number = "RE-1"
    db_session.commit()
    headers = auth(idp, editor)
    url = f"{API}/{score_set.id}"

    kept = client.put(
        url, json={"title": "Böhmischer Traum", **seen(client, url, headers)}, headers=headers
    )
    db_session.refresh(score_set)
    assert kept.status_code == 200
    assert (score_set.purchase_shop, score_set.invoice_number) == ("Alter Shop", "RE-1")

    replaced = client.put(
        url,
        json={
            "title": "Böhmischer Traum",
            "purchase": {"purchase_date": "2025-12-24", "purchase_cost": "12.50"},
            **seen(client, url, headers),
        },
        headers=headers,
    )
    db_session.refresh(score_set)
    assert replaced.status_code == 200
    assert score_set.purchase_date == date(2025, 12, 24)
    assert score_set.purchase_cost == Decimal("12.50")
    assert score_set.purchase_shop is None and score_set.invoice_number is None


def test_api_put_with_future_purchase_date_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A purchase date in the future is refused with 422 and nothing changes."""
    tomorrow = today() + timedelta(days=1)

    headers = auth(idp, editor)
    url = f"{API}/{score_set.id}"

    response = client.put(
        url,
        json={
            "title": "Böhmischer Traum",
            "purchase": {"purchase_date": tomorrow.isoformat()},
            **seen(client, url, headers),
        },
        headers=headers,
    )

    db_session.refresh(score_set)
    assert response.status_code == 422
    assert score_set.purchase_date is None


@pytest.mark.parametrize(
    ("purchase", "field"),
    [
        ({"purchase_date": "2999-01-01"}, "purchase_date"),
        ({"purchase_date": "0026-01-01"}, "purchase_date"),
        ({"purchase_cost": "100000000"}, "purchase_cost"),
        ({"purchase_shop": "Unbekannter Laden"}, "purchase_shop"),
    ],
    ids=["future", "year", "cost", "shop"],
)
def test_api_names_the_wrong_field_of_the_purchase(
    client: TestClient,
    idp: FakeIdp,
    score_set: ScoreSet,
    editor: User,
    purchase: dict[str, str],
    field: str,
) -> None:
    """The refusal leads to the field inside of ``purchase`` (#1260)."""
    headers = auth(idp, editor)
    url = f"{API}/{score_set.id}"
    body = {"title": "Böhmischer Traum", "purchase": purchase, **seen(client, url, headers)}

    response = client.put(url, json=body, headers=headers)

    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]["errors"]
    assert error["field"] == f"purchase.{field}"


def test_api_receipt_upload_download_and_delete(
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """PUT answers 200 with the purchase data, GET delivers the file, DELETE gives 204, then 404."""
    headers = auth(idp, editor)
    url = f"{API}/{score_set.id}/receipt"
    content = make_pdf(1)

    stored = client.put(
        url, files={"file": ("Rechnung.pdf", content, "application/pdf")}, headers=headers
    )
    downloaded = client.get(url, headers=headers)
    deleted = client.delete(url, headers=headers)
    after = client.get(url, headers=headers)

    assert stored.status_code == 200
    assert stored.json()["receipt_filename"] == "Rechnung.pdf"
    assert stored.json()["receipt_content_type"] == "application/pdf"
    assert stored.json()["receipt_size_bytes"] == len(content)
    assert downloaded.content == content
    assert deleted.status_code == 204
    assert after.status_code == 404
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0


def test_api_receipt_of_wrong_type_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """A text file as receipt gives 422 and no receipt is recorded."""
    response = client.put(
        f"{API}/{score_set.id}/receipt",
        files={"file": ("notiz.txt", b"nur Text", "text/plain")},
        headers=auth(idp, editor),
    )

    db_session.refresh(score_set)
    assert response.status_code == 422
    assert [error["field"] for error in response.json()["detail"]["errors"]] == ["file"]
    assert score_set.receipt_stored_name is None


def test_api_member_gets_403_for_the_receipt(
    client: TestClient, idp: FakeIdp, score_set: ScoreSet, member: User
) -> None:
    """A member may neither upload, read nor delete a receipt."""
    headers = auth(idp, member)
    url = f"{API}/{score_set.id}/receipt"

    codes = (
        client.put(url, files={"file": ("a.pdf", make_pdf(1), "application/pdf")}, headers=headers),
        client.get(url, headers=headers),
        client.delete(url, headers=headers),
    )

    assert [response.status_code for response in codes] == [403, 403, 403]


# --- stock import ----------------------------------------------------------------------------


def test_stock_import_recognises_purchase_columns_and_stores_values(
    db_session: Session, group: Group
) -> None:
    """Headers "Kaufdatum" and "Preis" are mapped by themselves; the values reach the score set."""
    table = parse_csv(
        "Titel;Archivnummer;Kaufdatum;Shop;Rechnungsnummer;Preis\n"
        "Böhmischer Traum;A-1;24.12.2025;Notenhaus Beispiel;RE-17;49,90\n".encode()
    )
    mapping = suggest_mapping(table.headers)

    report = analyze(db_session, group.id, group.account_id, table, mapping)
    created = apply_import(db_session, group.id, group.account_id, report)

    score_set = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).one()
    assert {"purchase_date", "purchase_shop", "invoice_number", "purchase_cost"} <= set(mapping)
    assert created == 1
    assert score_set.purchase_date == date(2025, 12, 24)
    assert score_set.purchase_shop == "Notenhaus Beispiel"
    assert score_set.invoice_number == "RE-17"
    assert score_set.purchase_cost == Decimal("49.90")


def test_stock_import_flags_a_wrong_cost_as_row_error(db_session: Session, group: Group) -> None:
    """A row with an invalid amount is an error with the message; the good row stays importable."""
    table = parse_csv(
        "Titel;Preis\nBöhmischer Traum;kostenlos\nEgerländer Musikantenmarsch;12,00\n".encode()
    )

    report = analyze(db_session, group.id, group.account_id, table, suggest_mapping(table.headers))
    created = apply_import(db_session, group.id, group.account_id, report)

    assert [row.action for row in report.rows] == ["error", "create"]
    assert "Kosten" in report.rows[0].messages[0]
    assert created == 1


# --- account export and import ---------------------------------------------------------------


def exported_archive(db: Session, settings: Settings, account: Account) -> Path:
    """Runs an export and returns the ZIP file.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :param account: Account to export.
    :return: Path of the ZIP.
    """
    export = AccountExport(account_id=account.id, requested_by=account.owners[0].id)
    db.add(export)
    db.commit()
    run_export(lambda: nullcontext(db), settings, export.id)
    return export_directory(settings.data_dir, account.id) / export.file_name


def test_account_round_trip_keeps_purchase_receipt_history_and_loans(
    db_session: Session, settings: Settings
) -> None:
    """Purchase data, receipt, history and loans arrive in the new account, no extra "created"."""
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db_session, "orchester", "Orchester", account)
    membership = add_member(db_session, group, owner, Role.EDITOR)
    score_set = make_score_set(db_session, group, "Böhmischer Traum", archive_number="A/1")
    score_set.purchase_date = date(2025, 12, 24)
    score_set.purchase_shop = "Notenhaus Beispiel"
    score_set.invoice_number = "RE-17"
    score_set.purchase_cost = Decimal("49.90")
    db_session.commit()
    content = make_pdf(1)
    replace_receipt(
        db_session, settings, account.id, score_set, io.BytesIO(content), "Rechnung.pdf"
    )
    db_session.add(
        Loan(
            group_id=group.id,
            kind=SCORE_SET_KIND,
            object_id=score_set.id,
            recipient_kind=RecipientKind.MEMBER,
            recipient_membership_id=membership.id,
            recipient_name="Besitzerin",
            issued_on=date(2026, 1, 5),
            due_on=date(2026, 2, 5),
        )
    )
    db_session.commit()
    events_before = db_session.scalars(
        select(ObjectEvent.event).where(ObjectEvent.object_id == score_set.id)
    ).all()
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new_group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    new_set = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == new_group.id)).one()
    loan = db_session.scalars(select(Loan).where(Loan.group_id == new_group.id)).one()
    new_events = db_session.scalars(
        select(ObjectEvent.event).where(ObjectEvent.object_id == new_set.id)
    ).all()
    with file_store(settings).local_path(
        receipt_key(new_group.id, new_set.id, new_set.receipt_stored_name)
    ) as stored:
        stored_bytes = stored.read_bytes()
    assert notes == []
    assert new_set.id != score_set.id
    assert new_set.purchase_date == date(2025, 12, 24)
    assert (new_set.purchase_shop, new_set.invoice_number) == ("Notenhaus Beispiel", "RE-17")
    assert new_set.purchase_cost == Decimal("49.90")
    assert new_set.receipt_filename == "Rechnung.pdf" and stored_bytes == content
    # Recipients are free text in the new account, the member does not come along
    assert (loan.recipient_kind, loan.recipient_membership_id) == (RecipientKind.TEXT, None)
    assert (loan.recipient_name, loan.object_id) == ("Besitzerin", new_set.id)
    assert (loan.issued_on, loan.due_on, loan.returned_on) == (
        date(2026, 1, 5),
        date(2026, 2, 5),
        None,
    )
    # The archive brings its own history; the import adds no second "created"
    assert sorted(new_events) == sorted(events_before)
    assert new_events.count("created") == 1


def test_export_archive_holds_the_receipt_and_purchase_data(
    db_session: Session, settings: Settings
) -> None:
    """The ZIP carries the receipt under ``beleg-…`` and the purchase block in export.json."""
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Brassband Musterhausen")
    group = make_group(db_session, "brass", "Brass", account)
    add_member(db_session, group, owner, Role.EDITOR)
    score_set = make_score_set(db_session, group, "Alte Kameraden")
    score_set.purchase_shop = "Notenhaus Beispiel"
    db_session.commit()
    replace_receipt(db_session, settings, account.id, score_set, io.BytesIO(PNG), "Scan.png")

    archive = exported_archive(db_session, settings, account)

    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        export = zipped.read("export.json").decode()
    assert any("/beleg-Scan.png" in name for name in names)
    assert "Notenhaus Beispiel" in export


# --- statistics ------------------------------------------------------------------------------


def test_stat_snapshot_sums_this_years_spending_and_counts_purchase_data(
    db_session: Session, group: Group
) -> None:
    """Spending counts only this year (whole euros); counters split score sets by purchase data."""
    this_year = date(today().year, 1, 1)
    first = make_score_set(db_session, group, "Eins")
    second = make_score_set(db_session, group, "Zwei")
    older = make_score_set(db_session, group, "Drei")
    make_score_set(db_session, group, "Vier")
    first.purchase_date, first.purchase_cost = this_year, Decimal("49.90")
    second.purchase_date, second.purchase_cost = this_year, Decimal("20.20")
    older.purchase_date, older.purchase_cost = date(today().year - 1, 6, 1), Decimal("100.00")
    db_session.commit()

    figures = stat_snapshot(db_session, group)

    assert figures["noten.purchase_cost_year"] == 70
    assert figures["noten.with_purchase"] == 3
    assert figures["noten.without_purchase"] == 1
    assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 4


# --- quota, failed commit and counter on delete -----------------------------------------------


def receipt_dir_files(settings: Settings, score_set: ScoreSet) -> list[Path]:
    """Lists the files below the receipt prefix of a score set in the local store.

    :param settings: Settings naming the file store.
    :param score_set: The score set.
    :return: Files found, empty when the directory does not exist.
    """
    root = file_store(settings).path(receipt_prefix(score_set.group_id, score_set.id))
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


def full_storage_group(
    db: Session, app: FastAPI, settings: Settings
) -> tuple[Group, ScoreSet, User]:
    """Creates a group whose account has no storage left, with the limits switched on.

    :param db: Database session of the test.
    :param app: App whose settings get ``QUOTAS_ENABLED``.
    :param settings: Test settings.
    :return: Group, a score set in it and a Notenwart of it.
    """
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db, max_storage_bytes=10)
    full = make_group(db, "beispiel", "Beispielstadt", account=account)
    book(db, account.id, QuotaMetric.STORAGE, 10)
    user = make_user(db, "Notenwart Voll")
    add_member(db, full, user, Role.EDITOR)
    return full, make_score_set(db, full, "Voller Speicher"), user


def test_web_receipt_upload_with_full_storage_answers_409_and_stores_nothing(
    client: TestClient, app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """A full storage refuses the receipt: 409, no file in the store, receipt columns stay empty."""
    _, score_set, user = full_storage_group(db_session, app, settings)
    log_in(client, user, app.state.settings)

    response = upload_receipt(client, score_set, make_pdf(1), "Rechnung.pdf")

    db_session.refresh(score_set)
    assert response.status_code == 409
    assert score_set.receipt_stored_name is None and score_set.receipt_filename is None
    assert receipt_dir_files(settings, score_set) == []


def test_api_receipt_upload_with_full_storage_answers_409_quota_exceeded(
    client: TestClient, app: FastAPI, idp: FakeIdp, settings: Settings, db_session: Session
) -> None:
    """PUT on the receipt with a full storage gives 409 with code quota_exceeded, stores nothing."""
    _, score_set, user = full_storage_group(db_session, app, settings)

    response = client.put(
        f"{API}/{score_set.id}/receipt",
        files={"file": ("Rechnung.pdf", make_pdf(1), "application/pdf")},
        headers=auth(idp, user),
    )

    db_session.refresh(score_set)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "quota_exceeded"
    assert score_set.receipt_stored_name is None
    assert receipt_dir_files(settings, score_set) == []


def test_replace_receipt_removes_the_new_file_when_the_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    settings: Settings,
    group: Group,
    score_set: ScoreSet,
) -> None:
    """If the commit throws, the freshly stored file is deleted again and the error propagates."""
    real_commit = db_session.commit
    calls = {"count": 0}

    def failing_commit() -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("commit failed")
        real_commit()

    monkeypatch.setattr(db_session, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="commit failed"):
        replace_receipt(
            db_session,
            settings,
            group.account_id,
            score_set,
            io.BytesIO(make_pdf(1)),
            "Rechnung.pdf",
        )

    assert receipt_dir_files(settings, score_set) == []


def test_web_deleting_a_score_set_with_receipt_gives_the_storage_back(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """POST delete of a score set with receipt sets the STORAGE counter back to zero."""
    log_in(client, editor, settings)
    upload_receipt(client, score_set, make_pdf(1), "Rechnung.pdf")
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) > 0

    response = client.post(f"{BASE}/{score_set.id}/delete", follow_redirects=False)

    assert response.status_code == 303
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0


def test_api_deleting_a_score_set_with_receipt_gives_the_storage_back(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """DELETE of a score set with receipt answers 204 and sets the STORAGE counter back to zero."""
    headers = auth(idp, editor)
    client.put(
        f"{API}/{score_set.id}/receipt",
        files={"file": ("Rechnung.pdf", make_pdf(1), "application/pdf")},
        headers=headers,
    )
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) > 0

    response = client.delete(f"{API}/{score_set.id}", headers=headers)

    assert response.status_code == 204
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0
