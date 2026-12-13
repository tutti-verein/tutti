# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the import of the sheet "Reparaturen-Wartung" into maintenance records (#212).

Covers the guessed role and columns, planning and writing records (for items of the file and
items only in Tutti), the defaults for status, kind and days, the rows that are skipped or
refused, idempotence, and the review page, the confirm message and the API. Workbooks are built
in memory with openpyxl and hold invented data only.
"""

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_import import (
    HEAD,
    LOAN_HEAD,
    book,
    instrument_sheet,
    run,
    write,
    xlsx,
)
from tests.test_inventar_import_pages import XLSX, form_of
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    Role,
    User,
)
from tutti.modules.inventar.excel_import.service import suggest_plan
from tutti.modules.inventar.maintenance import records_of
from tutti.modules.inventar.service import ensure_default_categories, retire_item

SHEET = "Reparaturen-Wartung"
MHEAD = [
    "Inventarnummer",
    "Vorgangs-Nr.",
    "Art",
    "Schaden / Wartungsarbeit",
    "Gemeldet am",
    "Dienstleister",
    "Kosten",
    "Status",
    "Erledigt am",
    "Nächste Wartung",
    "Bemerkungen",
]
SHORT = ["Inventarnummer", "Schaden / Wartungsarbeit", "Gemeldet am", "Status", "Erledigt am"]


def next_due_day() -> str:
    """Returns a day 90 days ahead as ISO text, computed at call time and not while collecting."""
    return (today() + timedelta(days=90)).isoformat()


BASE = "/g/stadt/inventory/import"
ANALYZE = "/api/v1/g/stadt/inventory/import/analyze"
APPLY = "/api/v1/g/stadt/inventory/import/apply"


def mrow(
    number: str = "IN-0001",
    description: str = "Ventil gängig machen",
    *,
    reference: str = "",
    kind: str = "",
    reported: str = "2026-01-10",
    provider: str = "",
    cost: str = "",
    status: str = "",
    done: str = "",
    next_due: str = "",
    note: str = "",
) -> list[object]:
    """Builds a data row with the columns of ``MHEAD``.

    :param number: Inventory number.
    :param description: Damage or work.
    :param reference: Number of the process.
    :param kind: Value of "Art".
    :param reported: Day reported.
    :param provider: Company.
    :param cost: Cost as text.
    :param status: Value of "Status".
    :param done: Day finished.
    :param next_due: Day of the next service.
    :param note: Note.
    :return: The row.
    """
    return [
        number,
        reference,
        kind,
        description,
        reported,
        provider,
        cost,
        status,
        done,
        next_due,
        note,
    ]


def sheets(*rows: list[object], items: bool = True) -> dict[str, list[list[object]]]:
    """Builds a workbook with the instrument sheet (two items) and the maintenance sheet.

    :param rows: Data rows of the maintenance sheet.
    :param items: Whether the sheet "Gesamtinventar" is in the file.
    :return: Sheets for ``run``.
    """
    base = (
        instrument_sheet(
            ["IN-0001", "Instrumente", "", "Tuba"], ["IN-0002", "Instrumente", "", "Horn"]
        )
        if items
        else {}
    )
    return {**base, SHEET: [MHEAD, *rows]}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` with the inventory switched on and default categories.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    ensure_default_categories(db_session, created)
    db_session.commit()
    return created


def all_records(db: Session) -> list[InventoryMaintenance]:
    """Reads all maintenance records, oldest report first.

    :param db: Database session.
    :return: The records.
    """
    db.expire_all()
    return list(db.scalars(select(InventoryMaintenance).order_by(InventoryMaintenance.reported_on)))


def item_named(db: Session, number: str) -> InventoryItem:
    """Loads an item by its inventory number.

    :param db: Database session.
    :param number: Inventory number.
    :return: The item.
    """
    db.expire_all()
    return db.scalars(select(InventoryItem).where(InventoryItem.number == number)).one()


# --- plan of the sheets -------------------------------------------------------------------------


def test_suggest_plan_gives_the_sheet_the_role_maintenance_and_maps_its_columns():
    """The sheet "Reparaturen-Wartung" is a maintenance sheet with every column mapped."""
    plan = suggest_plan(book(sheets(mrow())))[1]

    assert plan.role == "maintenance"
    assert list(plan.columns.values()) == [
        "number",
        "reference",
        "kind",
        "description",
        "reported_on",
        "provider",
        "cost",
        "status",
        "done_on",
        "next_due_on",
        "note",
    ]


def test_suggest_plan_maps_the_short_header_names_too():
    """Synonyms such as "Inventar-Nr.", "Schaden" and "Erledigt" fill their fields."""
    head = ["Inventar-Nr.", "Vorgang", "Schaden", "Gemeldet", "Firma", "Erledigt", "Bemerkung"]
    plan = suggest_plan(book({"Wartung": [head, ["IN-0001", "7", "Riss", "2026-01-01"]]}))[0]

    assert plan.role == "maintenance"
    assert list(plan.columns.values()) == [
        "number",
        "reference",
        "description",
        "reported_on",
        "provider",
        "done_on",
        "note",
    ]


# --- planning and writing -----------------------------------------------------------------------


def test_records_are_planned_for_items_of_the_file_and_written(db_session, group):
    """A row of a new item is planned and apply writes kind, status, days, cost, firm and note."""
    next_due = next_due_day()
    row = mrow(
        reference="V-17",
        kind="Reparatur",
        provider="Musik Beispiel",
        cost="120,50",
        status="Erledigt",
        done="2026-01-20",
        next_due=next_due,
        note="Neue Feder",
    )
    report = run(db_session, group, sheets(row))

    planned = next(i for i in report.items if i.number == "IN-0001").maintenance
    assert len(planned) == 1
    assert report.errors == 0
    assert report.maintenance_records == 1
    assert [r.action for r in report.maintenance] == ["create"]
    outcome = write(db_session, group, report)

    assert outcome.maintenance == 1
    record = all_records(db_session)[0]
    assert record.kind == MaintenanceKind.REPAIR
    assert record.status == MaintenanceStatus.DONE
    assert record.description == "Ventil gängig machen"
    assert record.reported_on == date(2026, 1, 10)
    assert record.done_on == date(2026, 1, 20)
    assert record.cost == Decimal("120.50")
    assert record.provider == "Musik Beispiel"
    assert record.next_due_on == date.fromisoformat(next_due)
    assert record.note == "Vorgang V-17\nNeue Feder"
    assert record.item_id == item_named(db_session, "IN-0001").id


def test_a_row_for_an_item_only_in_tutti_is_planned_as_an_unchanged_item(db_session, group):
    """An item that is not in the file still gets its record; the item itself stays unchanged."""
    existing = make_inventory_item(db_session, group, "Posaune", number="IN-0042")
    report = run(db_session, group, sheets(mrow("IN-0042", "Zug klemmt"), items=False))

    entry = next(i for i in report.items if i.number == "IN-0042")
    assert entry.action == "unchanged"
    assert len(entry.maintenance) == 1
    assert report.importable == 1
    outcome = write(db_session, group, report)

    assert (outcome.created, outcome.updated, outcome.maintenance) == (0, 0, 1)
    assert [r.description for r in records_of(db_session, existing)] == ["Zug klemmt"]


def test_a_finished_inspection_and_maintenance_move_last_checked_on(db_session, group):
    """The newest finished inspection or service becomes the last check; a repair does not."""
    report = run(
        db_session,
        group,
        sheets(
            mrow("IN-0001", "Prüfung der Ventile", reported="2026-01-05", done="2026-01-06"),
            mrow("IN-0001", "Wartung jährlich", reported="2026-03-01", done="2026-03-02"),
            mrow(
                "IN-0001",
                "Ventil kaputt",
                kind="Reparatur",
                reported="2026-05-01",
                done="2026-05-02",
            ),
        ),
    )
    write(db_session, group, report)

    assert item_named(db_session, "IN-0001").last_checked_on == date(2026, 3, 2)


# --- defaults and guessing ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "status", "reported", "done", "hint"),
    [
        (mrow(reported="2026-01-10", done="2026-01-12"), "done", "2026-01-10", "2026-01-12", None),
        (mrow(reported="2026-01-10"), "open", "2026-01-10", None, None),
        (
            mrow(reported="2026-01-10", status="Erledigt"),
            "done",
            "2026-01-10",
            "2026-01-10",
            "Meldedatum",
        ),
        (
            mrow(reported="", status="Erledigt", done="2026-02-02"),
            "done",
            "2026-02-02",
            "2026-02-02",
            "Tag der Erledigung",
        ),
        (mrow(reported="", done="2026-02-02"), "done", "2026-02-02", "2026-02-02", "Tag der"),
    ],
)
def test_status_and_days_get_their_defaults(db_session, group, row, status, reported, done, hint):
    """Missing status, "Erledigt am" or "Gemeldet am" are filled in, with a hint where guessed."""
    report = run(db_session, group, sheets(row))

    planned = next(i for i in report.items if i.number == "IN-0001").maintenance[0]
    assert planned.status.value == status
    assert planned.reported_on.isoformat() == reported
    assert (planned.done_on.isoformat() if planned.done_on else None) == done
    messages = " ".join(report.maintenance[0].messages)
    assert (hint in messages) if hint else messages == ""


def test_a_row_without_any_day_is_an_error(db_session, group):
    """Neither "Gemeldet am" nor "Erledigt am": the row is refused with a reason."""
    report = run(db_session, group, sheets(mrow(reported="")))

    row = report.maintenance[0]
    assert row.action == "error"
    assert "Meldedatum" in row.messages[0]
    assert report.errors == 1
    assert report.maintenance_records == 0


@pytest.mark.parametrize(
    ("description", "kind"),
    [
        ("Prüfung der Anlage", MaintenanceKind.INSPECTION),
        ("Jährliche Wartung", MaintenanceKind.MAINTENANCE),
        ("Ventil klemmt", MaintenanceKind.REPAIR),
    ],
)
def test_the_kind_is_guessed_from_the_description(db_session, group, description, kind):
    """Without "Art" the words Prüfung and Wartung decide, anything else is a repair."""
    report = run(db_session, group, sheets(mrow(description=description)))

    assert report.maintenance[0].kind == kind


def test_the_column_art_wins_over_the_guess(db_session, group):
    """ "Art" = Reparatur stays a repair although the description says Wartung."""
    report = run(db_session, group, sheets(mrow(description="Wartung defekt", kind="Reparatur")))

    assert report.maintenance[0].kind == MaintenanceKind.REPAIR


@pytest.mark.parametrize(
    ("row", "text"),
    [(mrow(kind="Zauberei"), "Art"), (mrow(status="Vielleicht"), "Status")],
)
def test_an_unknown_kind_or_status_is_an_error(db_session, group, row, text):
    """A value outside the known ones refuses the row and names the column."""
    report = run(db_session, group, sheets(row))

    result = report.maintenance[0]
    assert result.action == "error"
    assert text in result.messages[0]
    assert report.maintenance_records == 0


# --- errors and skips ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "text"),
    [
        (mrow(number=""), "Inventarnummer"),
        (mrow(description=""), "Schaden"),
        (mrow(number="IN-9999"), "weder in der Datei noch in Tutti"),
    ],
)
def test_rows_without_number_description_or_known_item_are_errors(db_session, group, row, text):
    """A missing number or description and an unknown number are errors that write nothing."""
    report = run(db_session, group, sheets(row))

    result = report.maintenance[0]
    assert result.action == "error"
    assert text in result.messages[0]
    assert report.errors == 1
    outcome = write(db_session, group, report)
    assert outcome.maintenance == 0
    assert all_records(db_session) == []


def test_a_row_of_an_item_with_an_error_is_skipped(db_session, group):
    """When the item of the file has an error, its maintenance is not taken over."""
    content = {
        "Gesamtinventar": [HEAD, ["IN-0001", "Instrumente", "", ""]],
        SHEET: [MHEAD, mrow("IN-0001")],
    }
    report = run(db_session, group, content)

    assert report.items[0].action == "error"
    assert report.maintenance[0].action == "skip"
    assert "Fehlers" in report.maintenance[0].messages[0]
    assert write(db_session, group, report).maintenance == 0


def test_a_row_of_an_item_retired_in_tutti_or_by_the_file_is_skipped(db_session, group):
    """Retired items get no record, whether Tutti or the file retires them."""
    old = make_inventory_item(db_session, group, "Alte Tuba", number="IN-0050")
    retire_item(db_session, old, today(), "defekt")
    db_session.commit()
    content = {
        "Gesamtinventar": [
            [*HEAD, "Zustand"],
            ["IN-0060", "Instrumente", "", "Flöte", "ausgemustert"],
        ],
        SHEET: [MHEAD, mrow("IN-0050"), mrow("IN-0060")],
    }
    report = run(db_session, group, content)

    assert [r.action for r in report.maintenance] == ["skip", "skip"]
    assert all("ausgesondert" in r.messages[0] for r in report.maintenance)
    assert write(db_session, group, report).maintenance == 0
    assert all_records(db_session) == []


def test_a_duplicate_row_in_the_file_is_skipped(db_session, group):
    """The same item, day and description twice (any case) creates one record."""
    report = run(
        db_session,
        group,
        sheets(mrow(description="Ventil gängig"), mrow(description="VENTIL GÄNGIG")),
    )

    assert [r.action for r in report.maintenance] == ["create", "skip"]
    assert "zweimal" in report.maintenance[1].messages[0]
    assert write(db_session, group, report).maintenance == 1


def test_a_record_that_exists_in_tutti_is_skipped(db_session, group):
    """Same item, "Gemeldet am" and description (case-insensitive) as a record in Tutti: skip."""
    write(db_session, group, run(db_session, group, sheets(mrow(description="Ventil gängig"))))
    again = run(db_session, group, sheets(mrow(description="ventil GÄNGIG")))

    assert again.maintenance[0].action == "skip"
    assert "in Tutti schon" in again.maintenance[0].messages[0]
    assert again.importable == 0
    assert write(db_session, group, again).maintenance == 0
    assert len(all_records(db_session)) == 1


def test_a_different_day_is_no_duplicate(db_session, group):
    """The same work on another reported day is a new record."""
    write(db_session, group, run(db_session, group, sheets(mrow())))
    again = run(db_session, group, sheets(mrow(reported="2026-02-10")))

    assert again.maintenance[0].action == "create"
    assert write(db_session, group, again).maintenance == 1
    assert len(all_records(db_session)) == 2


def test_running_the_import_twice_does_not_duplicate_records(db_session, group):
    """A second analyze and apply of the same file writes no further record."""
    content = sheets(mrow(), mrow("IN-0002", "Beule", reported="2026-02-01"))
    first = write(db_session, group, run(db_session, group, content))
    second = write(db_session, group, run(db_session, group, content))

    assert first.maintenance == 2
    assert second.maintenance == 0
    assert len(all_records(db_session)) == 2


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (lambda: mrow(status="Offen", done="2026-01-12"), "Nur erledigte Einträge"),
        (
            lambda: mrow(reported="2026-01-10", done="2026-01-05"),
            "Erledigt kann nicht vor der Meldung",
        ),
        (lambda: mrow(reported=(today() + timedelta(days=5)).isoformat()), "in der Zukunft"),
    ],
)
def test_rows_the_service_check_rejects_are_errors_with_its_message(
    db_session, group, row, message
):
    """Values that ``check_values`` refuses become an error row carrying the service message.

    ``row`` builds the row at run time, so a relative date does not depend on the day of collecting.
    """
    report = run(db_session, group, sheets(row()))

    result = report.maintenance[0]
    assert result.action == "error"
    assert message in " ".join(result.messages)
    assert report.errors == 1
    assert report.maintenance_records == 0
    assert write(db_session, group, report).maintenance == 0
    assert all_records(db_session) == []


def test_an_item_only_in_tutti_with_a_loan_and_a_maintenance_row_has_one_result(db_session, group):
    """One ItemResult holds loans and maintenance of an item not in the file; apply writes both."""
    existing = make_inventory_item(db_session, group, "Posaune", number="IN-0042")
    content = {
        **sheets(mrow("IN-0042", "Zug klemmt"), items=False),
        "Ausgabe-Rückgabe": [LOAN_HEAD, ["IN-0042", "Muster, Erika", "2026-01-01", "", "", "", ""]],
    }
    report = run(db_session, group, content)

    entries = [i for i in report.items if i.number == "IN-0042"]
    assert len(entries) == 1
    assert len(entries[0].loans) == 1
    assert len(entries[0].maintenance) == 1
    outcome = write(db_session, group, report)

    assert (outcome.loans, outcome.maintenance) == (1, 1)
    assert db_session.scalars(select(Loan)).one().object_id == existing.id
    assert [r.description for r in records_of(db_session, existing)] == ["Zug klemmt"]


# --- web ----------------------------------------------------------------------------------------


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member with every right of the group.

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


def review(client: TestClient, content: dict[str, list[list[object]]]):
    """Uploads a workbook to the import page.

    :param client: Logged-in test client.
    :param content: Sheets of the workbook.
    :return: The review response.
    """
    return client.post(BASE, files={"file": ("inventar.xlsx", xlsx(content), XLSX)})


def test_the_review_page_shows_the_record_of_an_item(client, db_session, group, keeper):
    """A planned record shows as a line below its item; nothing is written yet."""
    response = review(client, sheets(mrow(kind="Reparatur", status="Offen")))

    assert response.status_code == 200
    assert "Reparatur vom 10.01.2026: Ventil gängig machen (Offen)" in response.text
    assert "1 Wartungseinträge" in response.text
    assert "Zeilen der Wartung, die nicht übernommen werden" not in response.text
    assert all_records(db_session) == []


def test_the_review_page_lists_refused_rows_in_their_own_section(client, group, keeper):
    """A row with an unknown number appears under "Zeilen der Wartung, die nicht übernommen"."""
    response = review(client, sheets(mrow("IN-9999", "Geisterarbeit")))

    assert response.status_code == 200
    assert "Zeilen der Wartung, die nicht übernommen werden" in response.text
    assert "IN-9999: Geisterarbeit" in response.text
    assert "weder in der Datei noch in Tutti" in response.text


def test_confirm_writes_the_records_and_flashes_their_number(client, db_session, group, keeper):
    """Confirming creates the records and the flash names the "Wartungseinträge"."""
    page = review(client, sheets(mrow(), mrow("IN-0002", "Beule", reported="2026-02-01"))).text

    response = client.post(
        f"{BASE}/confirm", data=form_of(page, "/confirm"), follow_redirects=False
    )

    assert response.status_code == 303
    assert len(all_records(db_session)) == 2
    assert "2 Wartungseinträge" in client.get("/g/stadt/inventory").text


# --- API ----------------------------------------------------------------------------------------


@pytest.fixture
def api(app: FastAPI, settings: Settings, db_session: Session, group: Group) -> dict[str, str]:
    """Makes the user of a fake token a member with every right and returns its header.

    :param app: App under test.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: Authorization header.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token())


def test_api_analyze_returns_rows_and_item_plans_and_writes_nothing(client, db_session, api):
    """``analyze`` lists the maintenance rows and the planned records per item."""
    content = xlsx(sheets(mrow(provider="Musik Beispiel", cost="80"), mrow("IN-9999", "Nichts")))

    response = client.post(ANALYZE, files={"file": ("inventar.xlsx", content, XLSX)}, headers=api)

    assert response.status_code == 200
    body = response.json()
    assert [(r["number"], r["action"]) for r in body["maintenance"]] == [
        ("IN-0001", "create"),
        ("IN-9999", "error"),
    ]
    assert body["maintenance"][0]["kind"] == "repair"
    assert body["maintenance"][1]["kind"] is None
    plan = next(i for i in body["items"] if i["number"] == "IN-0001")["maintenance"]
    assert len(plan) == 1
    assert (plan[0]["status"], plan[0]["cost"], plan[0]["provider"]) == (
        "open",
        "80.00",
        "Musik Beispiel",
    )
    assert body["outcome"] is None
    assert body["errors"] == 1
    assert all_records(db_session) == []


def test_api_apply_returns_the_number_of_records(client, db_session, api):
    """``apply`` writes the records and reports them in ``outcome.maintenance``."""
    content = xlsx(sheets(mrow(), mrow("IN-0002", "Beule", reported="2026-02-01")))

    response = client.post(APPLY, files={"file": ("inventar.xlsx", content, XLSX)}, headers=api)

    assert response.status_code == 200
    assert response.json()["outcome"]["maintenance"] == 2
    assert len(all_records(db_session)) == 2


def test_api_apply_accepts_the_role_maintenance_in_a_plan(client, db_session, api):
    """A plan can give the role ``maintenance`` and its columns to a sheet with any name."""
    content = xlsx({**sheets(items=True), "Journal": [MHEAD, mrow()]})
    columns = {"Inventarnummer": "number", "Schaden / Wartungsarbeit": "description"}
    columns["Gemeldet am"] = "reported_on"
    plan = json.dumps({"Journal": {"role": "maintenance", "columns": columns}})

    response = client.post(
        APPLY, files={"file": ("inventar.xlsx", content, XLSX)}, data={"plan": plan}, headers=api
    )

    assert response.status_code == 200
    assert response.json()["outcome"]["maintenance"] == 1


def test_api_plan_with_a_new_role_guesses_its_columns(client, db_session, api):
    """A plan that only changes the role guesses the columns for that role again (#279)."""
    content = xlsx({**sheets(items=True), "Journal": [MHEAD, mrow()]})
    plan = json.dumps({"Journal": {"role": "maintenance"}})

    response = client.post(
        APPLY, files={"file": ("inventar.xlsx", content, XLSX)}, data={"plan": plan}, headers=api
    )

    assert response.status_code == 200
    journal = next(s for s in response.json()["sheets"] if s["name"] == "Journal")
    assert "description" in journal["columns"].values()
    assert response.json()["outcome"]["maintenance"] == 1
