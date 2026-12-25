# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the export of the inventory as CSV or Excel file (#205).

Covers the download on the page and in the API (headers, rights, tenants, module switch), the
cell formats of both file types (German dates and amounts, formulas defused), filters and the
area, what a member may see (purchase data, recipients, shared items), the way back through the
import (``excel_import``) and the limit ``MAX_EXPORT``. Data is invented.
"""

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_api import category_of
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import Group, InventoryItem, ItemCondition, Role, ShareLevel, User
from tutti.modules.inventar import export as export_module
from tutti.modules.inventar.excel_import.service import (
    ITEM_SYNONYMS,
    analyze,
    suggest_columns,
    suggest_plan,
)
from tutti.modules.inventar.export import EXTRA_COLUMNS, IMPORT_COLUMNS, columns_for
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import ItemValues, create_item, retire_item
from tutti.modules.inventar.sharing import set_grant
from tutti.purchase import PurchaseValues
from tutti.table_import import parse_workbook

EXPORT = "/g/stadt/inventory/export"
API_EXPORT = "/api/v1/g/stadt/inventory/export"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMULA = "=SUMME(A1)"
LEND = ["inventar.lesen", "inventar.ausgeben"]
BUY = ["inventar.lesen", "inventar.schreiben"]


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The first group, which fixes the account.
    :return: The group ``jugend``.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member with every right of ``stadt``.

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


def add_item(
    db: Session,
    group: Group,
    name: str,
    *,
    area: str = "instrument",
    category: str | None = None,
    **values: object,
) -> InventoryItem:
    """Creates an item through the service with any of its values.

    :param db: Database session, committed at the end.
    :param group: Primary group.
    :param name: Name of the item.
    :param area: Key of the area.
    :param category: Name of a default category of the area, none for no category.
    :param values: Further ``ItemValues`` fields.
    :return: The item.
    """
    category_id = category_of(db, group, area, category).id if category else None
    # Sizes the category does not list join its list, like test data of a seed (#485)
    item = create_item(
        db,
        group,
        area,
        ItemValues(name=name, category_id=category_id, **values),
        extend_lists=True,
    )
    db.commit()
    return item


def lend(db: Session, group: Group, item: InventoryItem, who: str = "Erika Muster") -> None:
    """Records an open loan of an item to an invented person.

    :param db: Database session, committed at the end.
    :param group: The group that issues the item.
    :param item: The item.
    :param who: Recipient.
    """
    record_loan(
        db,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient=who,
        membership_id=None,
        issued_on=date(2026, 1, 5),
        due_on=date(2026, 6, 30),
    )
    db.commit()


def csv_table(response) -> list[dict[str, str]]:
    """Reads the CSV body of a response as rows by header name.

    :param response: Response with the file.
    :return: One dict per data row.
    """
    text = response.content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def xlsx_sheet(content: bytes):
    """Opens the first sheet of an Excel file.

    :param content: File content.
    :return: The worksheet.
    """
    return load_workbook(io.BytesIO(content)).active


def xlsx_table(content: bytes) -> list[dict[str, object]]:
    """Reads an Excel file as rows by header name.

    :param content: File content.
    :return: One dict per data row, values as stored.
    """
    rows = list(xlsx_sheet(content).iter_rows(values_only=True))
    return [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]


# --- download on the page ---------------------------------------------------------------------


@pytest.mark.parametrize(("file_format", "media_type"), [("xlsx", XLSX_TYPE), ("csv", "text/csv")])
def test_page_download_has_type_attachment_name_and_no_store(
    client, db_session, group, keeper, file_format, media_type
):
    """A reader gets the file with its media type, as attachment named after group, area and day."""
    make_inventory_item(db_session, group, "Tuba")

    response = client.get(EXPORT, params={"format": file_format})
    area = client.get(EXPORT, params={"format": file_format, "area": "instrument"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    assert response.headers["content-disposition"] == (
        f'attachment; filename="inventar-stadt-alle-{today().isoformat()}.{file_format}"'
    )
    assert response.headers["cache-control"] == "private, no-store"
    assert area.headers["content-disposition"] == (
        f'attachment; filename="inventar-stadt-instruments-{today().isoformat()}.{file_format}"'
    )


def test_page_download_for_a_reader_with_only_inventar_lesen(client, settings, db_session, group):
    """The right ``inventar.lesen`` alone is enough to download."""
    make_inventory_item(db_session, group, "Tuba")
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)

    response = client.get(EXPORT, params={"format": "csv"})

    assert response.status_code == 200
    assert [row["Bezeichnung"] for row in csv_table(response)] == ["Tuba"]


def test_page_refuses_outsider_with_404_member_without_right_with_403(
    client, settings, db_session, group
):
    """Non-members learn nothing (404), a member without ``inventar.lesen`` gets 403."""
    make_inventory_item(db_session, group, "Tuba")
    log_in(client, make_user(db_session, "Fremd"), settings)
    outsider = client.get(EXPORT)

    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)
    without_right = client.get(EXPORT)

    assert outsider.status_code == 404
    assert without_right.status_code == 403


def test_page_answers_404_when_the_group_switched_the_module_off(client, settings, db_session):
    """A group without the inventory module answers 404, even for its keeper."""
    other = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    user = make_user(db_session, "Iris")
    add_member(db_session, other, user, Role.EDITOR)
    log_in(client, user, settings)

    assert client.get(EXPORT).status_code == 404


def test_export_of_another_group_is_not_reachable(
    client, settings, db_session, group, youth, keeper
):
    """A member of ``stadt`` gets 404 for the export of ``jugend`` and no foreign item in theirs."""
    make_inventory_item(db_session, youth, "Jugendtuba")

    foreign = client.get("/g/jugend/inventory/export")
    own = client.get(EXPORT, params={"format": "csv"})

    assert foreign.status_code == 404
    assert csv_table(own) == []


# --- file contents: CSV -----------------------------------------------------------------------


def test_csv_has_bom_semicolon_german_formats_and_defused_formulas(
    client, db_session, group, keeper
):
    """The CSV starts with a BOM, uses semicolons, 31.12.2025 and 1234,50, and quotes formulas."""
    add_item(
        db_session,
        group,
        "Tuba",
        last_checked_on=date(2025, 12, 31),
        replacement_value=Decimal("1234.50"),
        note=FORMULA,
    )

    response = client.get(EXPORT, params={"format": "csv"})

    assert response.content.startswith(b"\xef\xbb\xbf")
    header_line = response.content.decode("utf-8-sig").splitlines()[0]
    assert header_line.startswith("Inventarnummer;Bereich;Kategorie;Bezeichnung;")
    row = csv_table(response)[0]
    assert row["Letzte Prüfung"] == "31.12.2025"
    assert row["Wiederbeschaffungswert"] == "1234,50"
    assert row["Bemerkungen"] == "'" + FORMULA


# --- file contents: Excel ---------------------------------------------------------------------


def test_xlsx_has_header_typed_cells_and_formula_stays_text(client, db_session, group, keeper):
    """Excel: header from ``columns_for``, dates as dates, amounts as numbers, formula as text."""
    add_item(
        db_session,
        group,
        "Tuba",
        last_checked_on=date(2025, 12, 31),
        replacement_value=Decimal("1234.50"),
        note=FORMULA,
    )

    response = client.get(EXPORT, params={"format": "xlsx"})

    sheet = xlsx_sheet(response.content)
    headers = [cell.value for cell in sheet[1]]
    assert headers == [label for _, label in columns_for(None)]
    row = {name: cell for name, cell in zip(headers, sheet[2], strict=True)}
    assert row["Letzte Prüfung"].value.date() == date(2025, 12, 31)
    assert row["Wiederbeschaffungswert"].value == pytest.approx(1234.5)
    assert row["Wiederbeschaffungswert"].data_type == "n"
    assert row["Bemerkungen"].value == FORMULA
    assert row["Bemerkungen"].data_type == "s"


# --- filters and area -------------------------------------------------------------------------


def test_area_limits_rows_and_detail_columns(client, db_session, group, keeper):
    """``area=instrument`` exports only instruments with their extra fields, no area exports all."""
    add_item(db_session, group, "Tuba", details={"tuning": "Es"})
    add_item(db_session, group, "Jacke", area="clothing", details={"size": "52"})

    only = client.get(EXPORT, params={"format": "csv", "area": "instrument"})
    everything = client.get(EXPORT, params={"format": "csv"})

    only_rows = csv_table(only)
    assert [row["Bezeichnung"] for row in only_rows] == ["Tuba"]
    assert only_rows[0]["Stimmung"] == "Es"
    assert "Größe" not in only_rows[0]
    all_rows = csv_table(everything)
    assert {row["Bezeichnung"] for row in all_rows} == {"Tuba", "Jacke"}
    assert {row["Bezeichnung"]: row["Größe"] for row in all_rows}["Jacke"] == "52"


def test_query_filters_the_rows(client, db_session, group, keeper):
    """``q`` narrows the export like the list."""
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, group, "Posaune")

    response = client.get(EXPORT, params={"format": "csv", "q": "Posaune"})

    assert [row["Bezeichnung"] for row in csv_table(response)] == ["Posaune"]


def test_retired_items_only_with_status_retired_or_all(client, db_session, group, keeper):
    """Retired items stay out by default and come with ``status=retired`` or ``all``."""
    make_inventory_item(db_session, group, "Tuba")
    old = make_inventory_item(db_session, group, "Alte Trompete")
    retire_item(db_session, old, date(2026, 2, 1), "irreparabel")
    db_session.commit()

    def names(**params: str) -> set[str]:
        response = client.get(EXPORT, params={"format": "csv", **params})
        return {row["Bezeichnung"] for row in csv_table(response)}

    assert names() == {"Tuba"}
    assert names(status="retired") == {"Alte Trompete"}
    assert names(status="all") == {"Tuba", "Alte Trompete"}
    retired_row = csv_table(client.get(EXPORT, params={"format": "csv", "status": "retired"}))[0]
    assert retired_row["Status"] == "Ausgesondert"
    assert retired_row["Grund der Aussonderung"] == "irreparabel"


def test_repeated_id_limits_the_export_to_these_items(client, db_session, group, keeper):
    """Ticked rows (``id`` repeated) are the only ones in the file."""
    first = make_inventory_item(db_session, group, "Tuba")
    second = make_inventory_item(db_session, group, "Posaune")
    make_inventory_item(db_session, group, "Horn")

    response = client.get(
        EXPORT, params=[("format", "csv"), ("id", str(first.id)), ("id", str(second.id))]
    )

    assert {row["Bezeichnung"] for row in csv_table(response)} == {"Tuba", "Posaune"}


def test_page_unknown_area_and_format_answer_422(client, db_session, group, keeper):
    """An unknown area or format is refused with 422 on the page."""
    assert client.get(EXPORT, params={"area": "raketen"}).status_code == 422
    assert client.get(EXPORT, params={"format": "pdf"}).status_code == 422


def test_page_ignores_an_unknown_status(client, db_session, group, keeper):
    """The page treats ``status=quatsch`` like the list: the items in use."""
    make_inventory_item(db_session, group, "Tuba")

    response = client.get(EXPORT, params={"format": "csv", "status": "quatsch"})

    assert response.status_code == 200
    assert [row["Bezeichnung"] for row in csv_table(response)] == ["Tuba"]


def test_too_many_items_answer_422_with_a_message(client, db_session, group, keeper, monkeypatch):
    """Above ``MAX_EXPORT`` matching items the page answers 422 and says to filter."""
    monkeypatch.setattr(export_module, "MAX_EXPORT", 1)
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, group, "Posaune")

    response = client.get(EXPORT, params={"format": "csv"})

    assert response.status_code == 422
    # The page renders its error page, the message is in the text
    assert "bitte die Liste filtern" in response.text


def test_api_too_many_items_answer_422_with_a_message(client, db_session, group, idp, monkeypatch):
    """Above ``MAX_EXPORT`` matching items the API answers 422 with the message as detail."""
    api_member(db_session, group, Role.EDITOR)
    monkeypatch.setattr(export_module, "MAX_EXPORT", 1)
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, group, "Posaune")

    response = client.get(API_EXPORT, params={"format": "csv"}, headers=bearer(idp.token()))

    assert response.status_code == 422
    assert "filtern" in response.json()["detail"]["message"]


# --- what a member may see --------------------------------------------------------------------


def purchased(db: Session, group: Group) -> InventoryItem:
    """Creates an item with purchase data and an open loan.

    :param db: Database session.
    :param group: Owner group.
    :return: The item.
    """
    item = add_item(
        db,
        group,
        "Tuba",
        purchase=PurchaseValues(
            purchase_date=date(2020, 3, 4),
            purchase_shop="Musikhaus Muster",
            invoice_number="R-2020-17",
            purchase_cost=Decimal("2500.00"),
        ),
    )
    lend(db, group, item)
    return item


PURCHASE_COLUMNS = ("Anschaffungsdatum", "Anschaffungswert", "Händler", "Rechnungsnummer")
RECIPIENT_COLUMNS = ("Zugeordnet an", "Ausgabedatum", "Geplante Rückgabe")


def test_purchase_data_only_with_inventar_schreiben(client, settings, db_session, group):
    """Purchase data show for a member with ``inventar.schreiben`` and stay empty for a reader."""
    purchased(db_session, group)

    log_in(client, member_with(db_session, group, BUY, "Bea"), settings)
    writer = csv_table(client.get(EXPORT, params={"format": "csv"}))[0]
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)
    reader = csv_table(client.get(EXPORT, params={"format": "csv"}))[0]

    assert writer["Anschaffungsdatum"] == "04.03.2020"
    assert writer["Anschaffungswert"] == "2500,00"
    assert writer["Händler"] == "Musikhaus Muster"
    assert writer["Rechnungsnummer"] == "R-2020-17"
    assert all(reader[column] == "" for column in PURCHASE_COLUMNS)


def test_recipient_only_with_inventar_ausgeben_but_status_always(
    client, settings, db_session, group
):
    """The recipient needs ``inventar.ausgeben``; the status ``Ausgegeben`` shows for everybody."""
    purchased(db_session, group)

    log_in(client, member_with(db_session, group, LEND, "Ida"), settings)
    issuer = csv_table(client.get(EXPORT, params={"format": "csv"}))[0]
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)
    reader = csv_table(client.get(EXPORT, params={"format": "csv"}))[0]

    assert issuer["Zugeordnet an"] == "Erika Muster"
    assert issuer["Ausgabedatum"] == "05.01.2026"
    assert issuer["Geplante Rückgabe"] == "30.06.2026"
    assert all(reader[column] == "" for column in RECIPIENT_COLUMNS)
    assert issuer["Status"] == reader["Status"] == "Ausgegeben"


def test_shared_item_has_owner_and_no_purchase_data(
    client, settings, db_session, group, youth, keeper
):
    """An item of ``jugend`` shared read-only shows its owner and hides the purchase data."""
    purchased(db_session, youth)
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    row = csv_table(client.get(EXPORT, params={"format": "csv"}))[0]

    assert row["Bezeichnung"] == "Tuba"
    assert row["Gehört zu"] == "Jugendkapelle Beispielstadt"
    assert all(row[column] == "" for column in PURCHASE_COLUMNS)
    # The loan was made by the owner group: not even a keeper of the other group sees who has it
    assert all(row[column] == "" for column in RECIPIENT_COLUMNS)
    assert row["Status"] == "Ausgegeben"


def test_recipient_of_a_loan_by_another_group_stays_hidden(
    client, db_session, group, youth, keeper
):
    """A shared item at level issue, lent by the owner, shows no recipient to the other group."""
    item = add_item(db_session, youth, "Tuba")
    lend(db_session, youth, item)
    set_grant(db_session, youth, group.id, ShareLevel.ISSUE)
    db_session.commit()

    row = csv_table(client.get(EXPORT, params={"format": "csv"}))[0]

    assert all(row[column] == "" for column in RECIPIENT_COLUMNS)
    assert row["Status"] == "Ausgegeben"


# --- the way back through the import ----------------------------------------------------------


def fill_inventory(db: Session, group: Group) -> None:
    """Creates items of several areas with categories, extra fields, condition and purchase data.

    :param db: Database session.
    :param group: The group.
    """
    add_item(
        db,
        group,
        "Tuba",
        category="Blechblasinstrument",
        manufacturer="Musterbau",
        model="MB 45",
        serial_number="SN-1001",
        condition=ItemCondition.GOOD,
        location="Probenraum",
        last_checked_on=date(2025, 5, 6),
        replacement_value=Decimal("3200.50"),
        details={"tuning": "Es"},
        note="Mit Koffer",
        purchase=PurchaseValues(
            purchase_date=date(2019, 9, 1),
            purchase_shop="Musikhaus Muster",
            invoice_number="R-19-4",
            purchase_cost=Decimal("2999.00"),
        ),
    )
    add_item(
        db,
        group,
        "Jacke",
        area="clothing",
        category="Uniform",
        condition=ItemCondition.USED,
        location="Kleiderkammer",
        details={"size": "52", "colour": "Blau", "cut": "Damen"},
    )
    add_item(db, group, "Notenständer", area="other", category="Zubehör", quantity=25, unit="Stück")
    add_item(db, group, "Mischpult", area="technology", category="Beschallung", location="Bühne")


def import_actions(db: Session, target: Group, file_name: str, content: bytes):
    """Reads a file into a group with the suggested plan, without issuing and without writing.

    :param db: Database session.
    :param target: Group the items would belong to.
    :param file_name: Name of the file, for the format.
    :param content: File content.
    :return: The report of ``analyze``.
    """
    sheets = parse_workbook(file_name, content)
    return analyze(db, target, sheets, suggest_plan(sheets), may_issue=False)


@pytest.mark.parametrize("file_format", ["xlsx", "csv"])
def test_export_goes_back_into_the_same_group_unchanged(
    client, db_session, group, keeper, file_format
):
    """Importing the export into its own group finds every item unchanged and no error."""
    fill_inventory(db_session, group)
    response = client.get(EXPORT, params={"format": file_format})

    report = import_actions(db_session, group, f"inventar.{file_format}", response.content)

    assert len(report.items) == 4
    assert report.count("unchanged") == 4
    assert report.count("error") == 0
    assert report.errors == 0


@pytest.mark.parametrize("file_format", ["xlsx", "csv"])
def test_export_creates_every_item_in_a_new_empty_group(
    client, db_session, group, keeper, file_format
):
    """Importing the export into a new group of the same account only creates items."""
    fill_inventory(db_session, group)
    fresh = make_group(db_session, "neu", "Brassband Musterhausen", account=group.account)
    fresh.enabled_modules = [*fresh.enabled_modules, "inventar"]
    db_session.commit()
    response = client.get(EXPORT, params={"format": file_format})

    report = import_actions(db_session, fresh, f"inventar.{file_format}", response.content)

    assert report.count("create") == 4
    assert report.count("error") == 0
    assert report.count("unchanged") == 0


def test_export_of_one_area_goes_back_unchanged_with_its_categories(
    client, db_session, group, keeper
):
    """An area sheet ("Instrumente") with "Kategorie" reads back into the same categories."""
    fill_inventory(db_session, group)
    response = client.get(EXPORT, params={"format": "xlsx", "area": "instrument"})

    report = import_actions(db_session, group, "inventar.xlsx", response.content)

    assert report.items
    assert report.count("unchanged") == len(report.items)
    assert report.errors == 0


def test_control_characters_do_not_break_the_excel_file(client, db_session, group, keeper):
    """A note with a control character pasted from elsewhere is dropped from the cell, no 500."""
    add_item(db_session, group, "Tuba", note="Mit\x0bKoffer")

    response = client.get(EXPORT, params={"format": "xlsx"})

    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content)).active
    values = [cell.value for row in sheet.iter_rows(min_row=2) for cell in row]
    assert "MitKoffer" in values


def test_suggest_columns_maps_each_import_column_of_the_export_head():
    """Every column of ``IMPORT_COLUMNS`` is found again under its key by the import."""
    headers = [label for _, label in [*IMPORT_COLUMNS, *EXTRA_COLUMNS]]

    columns = suggest_columns(headers, "items")

    by_key = {key: headers[index] for index, key in columns.items()}
    for key, label in IMPORT_COLUMNS:
        assert by_key.get(key) == label, key


def test_template_with_category_and_subcategory_keeps_its_meaning():
    """Without "Bereich" the template keeps Kategorie as area and Unterkategorie as category."""
    columns = suggest_columns(
        ["Inventar-Nr.", "Kategorie", "Unterkategorie", "Gegenstand"], "items"
    )

    assert columns == {0: "number", 1: "area", 2: "category", 3: "name"}
    assert "kategorie" in ITEM_SYNONYMS["area"]


# --- API --------------------------------------------------------------------------------------


def test_api_member_downloads_csv(client, db_session, group, idp):
    """A member with a token gets the CSV with the media type text/csv."""
    api_member(db_session, group, Role.EDITOR)
    make_inventory_item(db_session, group, "Tuba")

    response = client.get(API_EXPORT, params={"format": "csv"}, headers=bearer(idp.token()))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert [row["Bezeichnung"] for row in csv_table(response)] == ["Tuba"]


def test_api_refuses_unknown_status_and_format_with_422(client, db_session, group, idp):
    """The API, unlike the page, refuses an unknown filter value; an unknown format too."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())

    assert client.get(API_EXPORT, params={"status": "quatsch"}, headers=headers).status_code == 422
    assert client.get(API_EXPORT, params={"format": "pdf"}, headers=headers).status_code == 422


def test_api_refuses_unknown_area_with_422(client, db_session, group, idp):
    """An unknown area is 422 in the API."""
    api_member(db_session, group, Role.EDITOR)

    response = client.get(API_EXPORT, params={"area": "raketen"}, headers=bearer(idp.token()))

    assert response.status_code == 422


def test_api_outsider_gets_404_and_reader_without_right_403(client, db_session, group, idp):
    """A token of a non-member gets 404, of a member without ``inventar.lesen`` 403."""
    outsider = client.get(API_EXPORT, headers=bearer(idp.token()))
    api_member(db_session, group, Role.MEMBER)
    without_right = client.get(API_EXPORT, headers=bearer(idp.token()))

    assert outsider.status_code == 404
    assert without_right.status_code == 403


def test_api_without_token_is_refused(client, db_session, group):
    """Without a token the API answers 401."""
    assert client.get(API_EXPORT).status_code == 401
