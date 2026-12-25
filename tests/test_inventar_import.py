# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the service of the inventory import from a workbook (#204).

Covers guessing and checking the plan of the sheets, merging rows by inventory number, area,
category and value reading, update on a second import, loans from "Zugeordnet an" and from the
loan sheet, items of other groups, and the reading of workbooks in ``tutti.table_import``.
Workbooks are built in memory with openpyxl and hold invented data only.
"""

import io
from datetime import date, timedelta
from decimal import Decimal

import pytest
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tutti.clock import today
from tutti.history.service import ANONYMOUS
from tutti.loans.service import record_loan
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    Loan,
    ObjectEvent,
    RecipientKind,
    Role,
    ShareLevel,
)
from tutti.modules.inventar.excel_import.service import (
    InventoryReport,
    SheetPlan,
    _amount,
    _day,
    _quantity,
    _ValueError,
    analyze,
    apply_import,
    checked_plan,
    count_group_items,
    suggest_plan,
)
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import delete_item, ensure_default_categories, retire_item
from tutti.modules.inventar.sharing import set_grant
from tutti.table_import import (
    MAX_ROWS,
    ImportFileError,
    Sheet,
    parse_workbook,
    sheets_from_json,
)


def future_day() -> str:
    """Returns a day five days ahead as ISO text, computed at call time and not while collecting."""
    return (today() + timedelta(days=5)).isoformat()


HEAD = ["Inventar-Nr.", "Kategorie", "Unterkategorie", "Gegenstand"]
LOAN_HEAD = [
    "Inventar-Nr.",
    "Ausgegeben an",
    "Ausgabedatum",
    "Geplante Rückgabe",
    "Tatsächliche Rückgabe",
    "Rückgabe geprüft von",
    "Zustand bei Rückgabe",
]


def xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    """Builds an Excel file with one sheet per entry.

    :param sheets: Rows (header first) by sheet name.
    :return: Content of the xlsx file.
    """
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def book(sheets: dict[str, list[list[object]]]) -> tuple[Sheet, ...]:
    """Builds the parsed sheets of an in-memory workbook.

    :param sheets: Rows (header first) by sheet name.
    :return: The sheets as ``parse_workbook`` reads them.
    """
    return parse_workbook("inventar.xlsx", xlsx(sheets))


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the import writes into, with its default categories.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    ensure_default_categories(db_session, created)
    db_session.commit()
    return created


def run(
    db: Session,
    group: Group,
    sheets: dict[str, list[list[object]]],
    *,
    may_issue: bool = True,
    create_categories: bool = True,
    plans: list[SheetPlan] | None = None,
) -> InventoryReport:
    """Guesses the plan of a workbook and analyzes it.

    :param db: Database session.
    :param group: The group.
    :param sheets: Rows by sheet name.
    :param may_issue: Whether loans are taken over.
    :param create_categories: Whether unknown categories are created.
    :param plans: A plan to use instead of the guess.
    :return: The report.
    """
    parsed = book(sheets)
    return analyze(
        db,
        group,
        parsed,
        plans if plans is not None else suggest_plan(parsed),
        may_issue=may_issue,
        create_categories=create_categories,
    )


def write(db: Session, group: Group, report: InventoryReport):
    """Applies a report as the import does.

    :param db: Database session.
    :param group: The group.
    :param report: The report to write.
    :return: The outcome.
    """
    return apply_import(db, group, report, None)


def only(report: InventoryReport):
    """Returns the single item of a report.

    :param report: The report.
    :return: Its only item.
    """
    assert len(report.items) == 1, [(i.number, i.errors) for i in report.items]
    return report.items[0]


def instrument_sheet(*rows: list[object]) -> dict[str, list[list[object]]]:
    """Builds a workbook with one sheet "Gesamtinventar".

    :param rows: Data rows with the columns of ``HEAD``.
    :return: Sheets for ``run``.
    """
    return {"Gesamtinventar": [HEAD, *rows]}


# --- plan of the sheets -------------------------------------------------------------------------


def test_suggest_plan_gives_the_sheets_of_the_template_their_roles():
    """Sheets of the template get items, area, loans or skip with a note."""
    sheets = book(
        {
            "Start": [["Hinweis"], ["Willkommen"]],
            "Gesamtinventar": [HEAD, ["IN-0001", "Instrumente", "Schlagwerk", "Pauke"]],
            "Instrumente": [["Inventar-Nr.", "Gegenstand", "Stimmung"], ["IN-0001", "Pauke", "C"]],
            "Uniformen": [["Inventar-Nr.", "Gegenstand", "Größe"], ["U-0001", "Jacke", "L"]],
            "Ausgabe-Rückgabe": [
                LOAN_HEAD,
                ["IN-0001", "Muster, Erika", "2026-01-01", "", "", "", ""],
            ],
            "Inventur": [["Inventar-Nr.", "Gegenstand"], ["IN-0001", "Pauke"]],
            "Musiker": [["Name", "Gegenstand"], ["Muster, Erika", "x"]],
            "QR-Etiketten": [["Inventar-Nr.", "Gegenstand"], ["IN-0001", "Pauke"]],
            "Reparaturen-Wartung": [["Inventar-Nr.", "Gegenstand"], ["IN-0001", "Pauke"]],
        }
    )

    roles = {plan.name: plan.role for plan in suggest_plan(sheets)}

    assert roles == {
        "Start": "skip",
        "Gesamtinventar": "items",
        "Instrumente": "area:instrument",
        "Uniformen": "area:clothing",
        "Ausgabe-Rückgabe": "loans",
        "Inventur": "skip",
        "Musiker": "skip",
        "QR-Etiketten": "skip",
        "Reparaturen-Wartung": "maintenance",
    }
    skipped = [p for p in suggest_plan(sheets) if p.role == "skip"]
    assert len(skipped) == 4
    assert all(p.note for p in skipped)


@pytest.mark.parametrize("name", ["Bekleidung", "Uniformen", "Uniform", "Kleidung"])
def test_suggest_plan_puts_sheets_of_clothing_and_former_uniforms_into_clothing(name: str):
    """Lists from before #494 name the sheet "Uniformen"; it lands in "Bekleidung" too."""
    sheets = book({name: [["Inventar-Nr.", "Gegenstand", "Größe"], ["U-0001", "Polo", "L"]]})

    assert [plan.role for plan in suggest_plan(sheets)] == ["area:clothing"]


def test_suggest_plan_recognizes_the_columns_of_the_template():
    """Headers of the template map to their fields, including the extra fields of the area."""
    head = [
        "Inventar-Nr.",
        "Kategorie",
        "Unterkategorie",
        "Gegenstand",
        "Anschaffungswert (€)",
        "Zugeordnet an",
        "Stimmung",
        "Größe",
        "Farbe / Ausführung",
    ]
    sheets = book(
        {
            "Gesamtinventar": [
                head,
                ["IN-1", "Instrumente", "Schlagwerk", "Pauke", "5", "", "", "", ""],
            ]
        }
    )

    plan = suggest_plan(sheets)[0]

    assert plan.role == "items"
    assert plan.columns == {
        0: "number",
        1: "area",
        2: "category",
        3: "name",
        4: "purchase_cost",
        5: "assigned_to",
        6: "details.tuning",
        7: "details.size",
        8: "details.colour",
    }


def test_suggest_plan_skips_a_sheet_without_number_or_name_column():
    """A sheet with neither an inventory number nor a name column is skipped with a note."""
    sheets = book({"Sonstige Liste": [["Farbe", "Ort"], ["rot", "Keller"]]})

    plan = suggest_plan(sheets)[0]

    assert plan.role == "skip"
    assert plan.note


def test_checked_plan_drops_unknown_roles_columns_and_fields_of_other_roles():
    """Tampered plans lose unknown roles, columns outside the sheet and foreign fields."""
    sheets = book(
        {"A": [["Nr", "Name"], ["IN-1", "Pauke"]], "B": [["Nr", "Name"], ["IN-2", "Horn"]]}
    )
    plans = [
        SheetPlan("A", "hacker", {0: "number"}),
        SheetPlan(
            "B",
            "area:instrument",
            {0: "number", 1: "name", 7: "model", -1: "model", 5: "details.size"},
        ),
    ]

    checked = checked_plan(sheets, plans)

    assert checked[0].role == "skip"
    assert checked[0].columns == {}
    assert checked[1].columns == {0: "number", 1: "name"}


def test_checked_plan_rejects_a_wrong_number_of_plans():
    """One plan per sheet is required."""
    sheets = book({"A": [["Nr", "Name"], ["IN-1", "Pauke"]]})

    with pytest.raises(ValueError):
        checked_plan(sheets, [])


def test_checked_plan_drops_details_of_another_area_on_an_area_sheet():
    """``details.size`` is no field of an instrument sheet and is dropped there."""
    sheets = book({"Instrumente": [["Nr", "Name", "Größe"], ["IN-1", "Pauke", "L"]]})
    plan = SheetPlan("Instrumente", "area:instrument", {0: "number", 1: "name", 2: "details.size"})

    checked = checked_plan(sheets, [plan])

    assert checked[0].columns == {0: "number", 1: "name"}


# --- merging, area and category -----------------------------------------------------------------


def test_a_new_item_is_planned_as_create_and_written(db_session, group):
    """A plain row becomes a ``create`` and, after apply, a stored item with area and category."""
    report = run(
        db_session, group, instrument_sheet(["IN-0100", "Instrumente", "Schlagwerk", "Pauke"])
    )

    item = only(report)
    assert (item.action, item.area, item.name) == ("create", "instrument", "Pauke")
    outcome = write(db_session, group, report)

    stored = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == group.id)
    ).one()
    assert (outcome.created, outcome.updated) == (1, 0)
    assert (stored.number, stored.name, stored.area) == ("IN-0100", "Pauke", "instrument")
    assert stored.category_id is not None
    assert db_session.get(InventoryCategory, stored.category_id).name == "Schlagwerk"


def test_rows_of_two_sheets_merge_by_number_and_fill_empty_values(db_session, group):
    """The same number (case ignored) in two sheets gives one item with both sheets' values."""
    report = run(
        db_session,
        group,
        {
            "Gesamtinventar": [
                ["Inventar-Nr.", "Kategorie", "Gegenstand", "Hersteller"],
                ["in-0001", "Instrumente", "Pauke", "Muster & Söhne"],
            ],
            "Instrumente": [
                ["Inventar-Nr.", "Gegenstand", "Stimmung", "Hersteller"],
                ["IN-0001", "Pauke", "C", ""],
            ],
        },
    )

    item = only(report)
    assert item.action == "create"
    assert not item.warnings
    assert item.values.manufacturer == "Muster & Söhne"
    assert item.values.details == {"tuning": "C"}
    assert len(item.sources) == 2


def test_different_values_in_two_sheets_warn_and_the_area_sheet_wins(db_session, group):
    """Two different values give a warning; the sheet of the area decides."""
    report = run(
        db_session,
        group,
        {
            "Gesamtinventar": [
                ["Inventar-Nr.", "Kategorie", "Gegenstand", "Hersteller"],
                ["IN-0001", "Instrumente", "Pauke", "Alt GmbH"],
            ],
            "Instrumente": [
                ["Inventar-Nr.", "Gegenstand", "Hersteller"],
                ["IN-0001", "Pauke", "Neu AG"],
            ],
        },
    )

    item = only(report)
    assert item.action == "create"
    assert item.values.manufacturer == "Neu AG"
    assert any("Alt GmbH" in w and "Neu AG" in w for w in item.warnings)


def test_the_same_number_twice_in_one_sheet_is_an_error(db_session, group):
    """A duplicated inventory number inside a sheet makes the item an error."""
    report = run(
        db_session,
        group,
        instrument_sheet(
            ["IN-0001", "Instrumente", "", "Pauke"], ["IN-0001", "Instrumente", "", "Horn"]
        ),
    )

    item = only(report)
    assert item.action == "error"
    assert any("zweimal" in e for e in item.errors)
    assert write(db_session, group, report).created == 0
    assert count_group_items(db_session, group) == 0


@pytest.mark.parametrize(
    ("category", "subcategory", "number", "area"),
    [
        ("Instrumente", "", "X-1", "instrument"),
        ("Mobiliar", "", "X-1", "event"),
        ("Zubehör", "Instrumentenzubehör", "X-1", "instrument"),
        ("Zubehör", "", "X-1", "other"),
        ("", "", "U-0042", "clothing"),
    ],
)
def test_area_comes_from_category_column_subcategory_or_number_prefix(
    db_session, group, category, subcategory, number, area
):
    """The area is found from the column, an unambiguous subcategory or the number prefix."""
    report = run(db_session, group, instrument_sheet([number, category, subcategory, "Ding"]))

    item = only(report)
    assert item.errors == []
    assert item.area == area


def test_an_unknown_area_is_an_error(db_session, group):
    """Without any hint the area is not recognized and the item is an error."""
    report = run(db_session, group, instrument_sheet(["X-1", "Rätselhaft", "", "Ding"]))

    item = only(report)
    assert item.action == "error"
    assert any("Bereich" in e for e in item.errors)


def test_an_existing_item_of_another_area_is_an_error(db_session, group):
    """A number that belongs to another area in Tutti is not taken over."""
    make_inventory_item(db_session, group, "Jacke", area="clothing", number="X-1")

    report = run(db_session, group, instrument_sheet(["X-1", "Instrumente", "", "Pauke"]))

    item = only(report)
    assert item.action == "error"
    assert any("gehört in Tutti zu" in e for e in item.errors)


def test_known_categories_are_assigned_and_unknown_ones_are_created_with_the_number_prefix(
    db_session, group
):
    """A default category is used; an unknown one is planned with the prefix of the number."""
    report = run(
        db_session,
        group,
        instrument_sheet(
            ["IN-0001", "Instrumente", "Schlagwerk", "Pauke"],
            ["MO-0001", "Mobiliar", "Biertisch", "Festtisch"],
        ),
    )

    assert [(c.area, c.name, c.prefix) for c in report.new_categories] == [
        ("event", "Biertisch", "MO")
    ]
    outcome = write(db_session, group, report)

    created = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == "Biertisch"
        )
    ).one()
    table = db_session.scalars(select(InventoryItem).where(InventoryItem.number == "MO-0001")).one()
    assert outcome.categories == 1
    assert (created.area, created.number_prefix) == ("event", "MO")
    assert table.category_id == created.id


def test_without_create_categories_an_unknown_category_warns_and_stays_empty(db_session, group):
    """With ``create_categories=False`` nothing is planned; the item has no category."""
    report = run(
        db_session,
        group,
        instrument_sheet(["MO-0001", "Mobiliar", "Biertisch", "Festtisch"]),
        create_categories=False,
    )

    item = only(report)
    assert report.new_categories == []
    assert any("Biertisch" in w for w in item.warnings)
    write(db_session, group, report)
    stored = db_session.scalars(
        select(InventoryItem).where(InventoryItem.number == "MO-0001")
    ).one()
    assert stored.category_id is None


# --- values -------------------------------------------------------------------------------------


def values_sheet(*extra: tuple[str, object]) -> dict[str, list[list[object]]]:
    """Builds a one-item workbook with extra columns.

    :param extra: Header and value pairs next to number, area and name.
    :return: Sheets for ``run``.
    """
    head = ["Inventar-Nr.", "Kategorie", "Gegenstand", *(h for h, _ in extra)]
    row = ["IN-0001", "Instrumente", "Pauke", *(v for _, v in extra)]
    return {"Gesamtinventar": [head, row]}


def test_amount_and_dates_are_read_in_german_and_iso_form(db_session, group):
    """ "1.234,50 € (brutto)" is 1234.50, ISO and "1.1.2026" are dates."""
    report = run(
        db_session,
        group,
        values_sheet(
            ("Anschaffungswert", "1.234,50 € (brutto)"),
            ("Anschaffungsdatum", "1.1.2026"),
            ("Letzte Prüfung", "2026-02-03"),
        ),
    )

    item = only(report)
    assert item.errors == []
    assert str(item.values.purchase.purchase_cost) == "1234.50"
    assert item.values.purchase.purchase_date == date(2026, 1, 1)
    assert item.values.last_checked_on == date(2026, 2, 3)


def test_a_check_long_ago_is_taken_from_an_old_table(db_session, group):
    """An import brings along what was recorded, also a day the form refuses (#1183)."""
    report = run(db_session, group, values_sheet(("Letzte Prüfung", "1885-02-03")))
    assert only(report).errors == []

    write(db_session, group, report)

    stored = db_session.scalars(select(InventoryItem.last_checked_on)).all()
    assert stored == [date(1885, 2, 3)]


def test_a_purchase_date_in_the_future_is_an_error(db_session, group):
    """The purchase date must not lie in the future."""
    report = run(db_session, group, values_sheet(("Anschaffungsdatum", future_day())))

    item = only(report)
    assert item.action == "error"
    assert any("Zukunft" in e for e in item.errors)


def test_quantity_with_a_unit_is_read_and_text_is_an_error(db_session, group):
    """ "40 Stück" is 40; "abc" is an error."""
    good = only(run(db_session, group, values_sheet(("Anzahl", "40 Stück"))))
    bad = only(run(db_session, group, values_sheet(("Anzahl", "abc"))))

    assert good.values.quantity == 40
    assert bad.action == "error"
    assert any("Anzahl" in e for e in bad.errors)


def test_condition_is_read_and_an_unknown_one_only_warns(db_session, group):
    """ "Gebraucht" is ``used``; an unknown condition warns and is left empty."""
    good = only(run(db_session, group, values_sheet(("Zustand", "Gebraucht"))))
    odd = only(run(db_session, group, values_sheet(("Zustand", "Fantastisch"))))

    assert good.values.condition.value == "used"
    assert odd.action == "create"
    assert odd.values.condition is None
    assert any("Fantastisch" in w for w in odd.warnings)


def test_condition_retired_retires_the_item_on_apply(db_session, group):
    """ "Ausgemustert" sets ``retire`` and ``retired_on`` after apply."""
    report = run(db_session, group, values_sheet(("Zustand", "Ausgemustert")))

    item = only(report)
    assert item.retire is True
    outcome = write(db_session, group, report)
    stored = db_session.scalars(
        select(InventoryItem).where(InventoryItem.number == "IN-0001")
    ).one()
    assert outcome.retired == 1
    assert stored.retired_on == today()


def test_a_missing_name_is_an_error_but_the_kind_can_replace_it(db_session, group):
    """No name is an error; an area with the field "Art" (Büromaterial) takes the kind instead."""
    missing = only(run(db_session, group, instrument_sheet(["IN-0001", "Instrumente", "", ""])))
    office = only(
        run(
            db_session,
            group,
            {"Büromaterial": [["Inventar-Nr.", "Art"], ["BM-0001", "Laminiergerät"]]},
        )
    )

    assert missing.action == "error"
    assert any("Bezeichnung" in e for e in missing.errors)
    assert office.action == "create"
    assert office.name == "Laminiergerät"


def test_a_sheet_of_the_former_area_noten_lands_in_office_supplies(db_session, group):
    """Lists made for the former area "Noten & Zubehör" still import, into "Büromaterial" (#466)."""
    row = only(
        run(
            db_session,
            group,
            {"Noten & Zubehör": [["Inventar-Nr.", "Bezeichnung"], ["NO-0001", "Notenmappe"]]},
        )
    )

    assert row.action == "create"
    assert row.area == "office"


def test_the_title_column_of_the_former_area_becomes_the_name(db_session, group):
    """The column "Titel / Bezeichnung" of the former Noten template fills the name (#466)."""
    row = only(
        run(
            db_session,
            group,
            {
                "Noten & Zubehör": [
                    ["Inventar-Nr.", "Titel / Bezeichnung", "Komponist / Verlag"],
                    ["NO-0001", "Notenpult", "Beispielverlag"],
                ]
            },
        )
    )

    assert row.action == "create"
    assert row.name == "Notenpult"


# --- update -------------------------------------------------------------------------------------


def test_a_second_import_of_the_same_file_changes_nothing(db_session, group):
    """The same file again: every item ``unchanged``, nothing created twice, no second loan."""
    sheets = {
        "Gesamtinventar": [
            ["Inventar-Nr.", "Kategorie", "Gegenstand", "Zugeordnet an", "Ausgabedatum"],
            ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01"],
            ["IN-0002", "Instrumente", "Horn", "", ""],
        ]
    }
    write(db_session, group, run(db_session, group, sheets))

    again = run(db_session, group, sheets)
    outcome = write(db_session, group, again)

    assert [i.action for i in again.items] == ["unchanged", "unchanged"]
    assert (outcome.created, outcome.updated, outcome.loans) == (0, 0, 0)
    assert count_group_items(db_session, group) == 2
    assert len(db_session.scalars(select(Loan)).all()) == 1


def test_a_changed_value_is_an_update_with_old_and_new_value(db_session, group):
    """A different manufacturer becomes ``update`` with ``changes`` and is written."""
    first = ["Inventar-Nr.", "Kategorie", "Gegenstand", "Hersteller"]
    write(
        db_session,
        group,
        run(db_session, group, {"G": [first, ["IN-0001", "Instrumente", "Pauke", "Alt GmbH"]]}),
    )

    report = run(db_session, group, {"G": [first, ["IN-0001", "Instrumente", "Pauke", "Neu AG"]]})

    item = only(report)
    assert item.action == "update"
    assert item.changes == {"Hersteller": ("Alt GmbH", "Neu AG")}
    assert write(db_session, group, report).updated == 1
    stored = db_session.scalars(
        select(InventoryItem).where(InventoryItem.number == "IN-0001")
    ).one()
    assert stored.manufacturer == "Neu AG"


def test_an_empty_cell_does_not_clear_an_existing_value(db_session, group):
    """A blank manufacturer in the file keeps the stored one."""
    head = ["Inventar-Nr.", "Kategorie", "Gegenstand", "Hersteller"]
    write(
        db_session,
        group,
        run(db_session, group, {"G": [head, ["IN-0001", "Instrumente", "Pauke", "Alt GmbH"]]}),
    )

    report = run(db_session, group, {"G": [head, ["IN-0001", "Instrumente", "Pauke", ""]]})

    assert only(report).action == "unchanged"
    write(db_session, group, report)
    stored = db_session.scalars(
        select(InventoryItem).where(InventoryItem.number == "IN-0001")
    ).one()
    assert stored.manufacturer == "Alt GmbH"


# --- loans from "Zugeordnet an" -----------------------------------------------------------------

ASSIGN_HEAD = ["Inventar-Nr.", "Kategorie", "Gegenstand", "Zugeordnet an", "Ausgabedatum"]


def test_assignment_becomes_an_open_text_loan_with_events(db_session, group):
    """A name "Muster, Erika" with an issue date is an open text loan and logs ``loaned``."""
    report = run(
        db_session,
        group,
        {
            "G": [
                ASSIGN_HEAD,
                ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01"],
            ]
        },
    )

    assert report.open_loans == 1
    outcome = write(db_session, group, report)

    loan = db_session.scalars(select(Loan)).one()
    item = db_session.scalars(select(InventoryItem)).one()
    assert outcome.loans == 1
    assert (loan.kind, loan.recipient_name, loan.recipient_kind) == (
        "inventar.item",
        "Erika Muster",
        RecipientKind.TEXT,
    )
    assert (loan.object_id, loan.issued_on, loan.returned_on) == (item.id, date(2026, 1, 1), None)
    events = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == item.id, ObjectEvent.event == "loaned")
    ).all()
    assert len(events) == 1


def test_assignment_to_a_member_links_the_membership_and_drops_the_location_musiker(
    db_session, group
):
    """An exact name match links the member; the location "Musiker" is not taken over."""
    member = add_member(db_session, group, make_user(db_session, "Erika Muster"), Role.MEMBER)
    report = run(
        db_session,
        group,
        {
            "G": [
                [*ASSIGN_HEAD, "Standort"],
                ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01", "Musiker"],
            ]
        },
    )
    write(db_session, group, report)

    loan = db_session.scalars(select(Loan)).one()
    item = db_session.scalars(select(InventoryItem)).one()
    assert loan.recipient_kind == RecipientKind.MEMBER
    assert loan.recipient_membership_id == member.id
    assert loan.recipient_name == "Erika Muster"
    assert item.location is None


def test_assignment_of_several_pieces_warns_and_creates_no_loan(db_session, group):
    """A quantity above 1 cannot be issued: warning, no loan."""
    report = run(
        db_session,
        group,
        {
            "G": [
                [*ASSIGN_HEAD, "Anzahl"],
                ["U-0001", "Uniformen", "Jacke", "Muster, Erika", "2026-01-01", "5"],
            ]
        },
    )

    item = only(report)
    assert item.loans == []
    assert any("Einzelstücke" in w for w in item.warnings)
    write(db_session, group, report)
    assert db_session.scalars(select(Loan)).all() == []


def test_without_the_right_to_issue_no_loan_is_planned(db_session, group):
    """``may_issue=False``: warning, no loan, and the rows of the loan sheet are skipped."""
    report = run(
        db_session,
        group,
        {
            "Gesamtinventar": [
                ASSIGN_HEAD,
                ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01"],
                ["IN-0002", "Instrumente", "Horn", "", ""],
            ],
            "Ausgabe-Rückgabe": [
                LOAN_HEAD,
                ["IN-0002", "Muster, Max", "2026-01-01", "", "", "", ""],
            ],
        },
        may_issue=False,
    )

    assert report.items[0].loans == []
    assert any("Recht" in w for w in report.items[0].warnings)
    assert [row.action for row in report.loans] == ["skip"]
    write(db_session, group, report)
    assert db_session.scalars(select(Loan)).all() == []


# --- loan sheet ---------------------------------------------------------------------------------


def loan_book(*loan_rows: list[object]) -> dict[str, list[list[object]]]:
    """Builds a workbook with item IN-0001 and a loan sheet.

    :param loan_rows: Rows with the columns of ``LOAN_HEAD``.
    :return: Sheets for ``run``.
    """
    return {
        "Gesamtinventar": [HEAD, ["IN-0001", "Instrumente", "", "Pauke"]],
        "Ausgabe-Rückgabe": [LOAN_HEAD, *loan_rows],
    }


def test_returned_loan_keeps_condition_and_the_checker_in_the_note(db_session, group):
    """A row with "Tatsächliche Rückgabe" is a returned loan with condition and note."""
    report = run(
        db_session,
        group,
        loan_book(
            [
                "IN-0001",
                "Muster, Erika",
                "2026-01-01",
                "2026-02-01",
                "2026-01-20",
                "Beispiel, Hans",
                "gut",
            ]
        ),
    )

    assert report.returned_loans == 1
    assert report.errors == 0
    write(db_session, group, report)

    loan = db_session.scalars(select(Loan)).one()
    item = db_session.scalars(select(InventoryItem)).one()
    assert (loan.issued_on, loan.returned_on, loan.condition_in) == (
        date(2026, 1, 1),
        date(2026, 1, 20),
        "good",
    )
    assert loan.note == "Rückgabe geprüft von Beispiel, Hans"
    events = db_session.scalars(
        select(ObjectEvent.event).where(ObjectEvent.object_id == item.id)
    ).all()
    assert "loaned" in events
    assert "returned" in events


def test_returned_loan_with_a_condition_outside_the_list_is_kept_without_it(db_session, group):
    """A condition that names nothing of the list (#492) is left empty, the loan still counts."""
    report = run(
        db_session,
        group,
        loan_book(
            [
                "IN-0001",
                "Muster, Erika",
                "2026-01-01",
                "2026-02-01",
                "2026-01-20",
                "",
                "Kratzer am Gehäuse",
            ]
        ),
    )

    assert (report.returned_loans, report.errors) == (1, 0)
    write(db_session, group, report)

    loan = db_session.scalars(select(Loan)).one()
    assert loan.returned_on == date(2026, 1, 20)
    assert loan.condition_in is None


def test_a_return_before_the_issue_is_an_error(db_session, group):
    """The return day must not precede the issue day."""
    report = run(
        db_session,
        group,
        loan_book(["IN-0001", "Muster, Erika", "2026-02-01", "", "2026-01-01", "", ""]),
    )

    assert [r.action for r in report.loans] == ["error"]
    assert any("vor der Ausgabe" in m for m in report.loans[0].messages)
    assert report.errors == 1


def test_a_loan_for_an_unknown_inventory_number_is_an_error(db_session, group):
    """A number in neither file nor Tutti is an error."""
    report = run(
        db_session,
        group,
        loan_book(["IN-9999", "Muster, Erika", "2026-01-01", "", "", "", ""]),
    )

    assert [r.action for r in report.loans] == ["error"]
    assert any("weder in der Datei noch in Tutti" in m for m in report.loans[0].messages)


def test_a_loan_row_for_an_item_only_in_tutti_still_creates_the_loan(db_session, group):
    """The item need not be in the file: the loan hangs on the item that exists in Tutti."""
    existing = make_inventory_item(db_session, group, "Posaune", number="IN-0500")
    sheets = {
        "Gesamtinventar": [HEAD, ["IN-0001", "Instrumente", "", "Pauke"]],
        "Ausgabe-Rückgabe": [LOAN_HEAD, ["IN-0500", "Muster, Erika", "2026-01-01", "", "", "", ""]],
    }

    report = run(db_session, group, sheets)
    outcome = write(db_session, group, report)

    loan = db_session.scalars(select(Loan)).one()
    assert outcome.loans == 1
    assert loan.object_id == existing.id
    assert loan.returned_on is None


def test_repeating_the_import_skips_loan_rows_that_exist_in_tutti(db_session, group):
    """A loan row again: ``skip`` with "gibt es in Tutti schon", no second loan."""
    sheets = loan_book(["IN-0001", "Muster, Erika", "2026-01-01", "", "", "", ""])
    write(db_session, group, run(db_session, group, sheets))

    again = run(db_session, group, sheets)
    write(db_session, group, again)

    assert [r.action for r in again.loans] == ["skip"]
    assert any("gibt es in Tutti schon" in m for m in again.loans[0].messages)
    assert len(db_session.scalars(select(Loan)).all()) == 1


# --- other groups -------------------------------------------------------------------------------


def test_items_of_other_groups_with_the_same_number_are_never_changed(db_session, group):
    """The same number in another group (also a shared one) is left alone; a new item is created."""
    other = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    foreign = make_inventory_item(db_session, other, "Fremdes Horn", number="IN-0001")
    set_grant(db_session, other, group.id, ShareLevel.WRITE)
    db_session.commit()

    report = run(
        db_session,
        group,
        instrument_sheet(["IN-0001", "Instrumente", "", "Eigenes Horn"]),
    )
    write(db_session, group, report)

    assert only(report).action == "create"
    db_session.expire_all()
    assert db_session.get(InventoryItem, foreign.id).name == "Fremdes Horn"
    own = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)).one()
    assert own.name == "Eigenes Horn"


# --- reading workbooks --------------------------------------------------------------------------


def test_parse_workbook_reads_csv_as_one_sheet():
    """A CSV file becomes a single sheet."""
    sheets = parse_workbook("liste.csv", b"Inventar-Nr.;Gegenstand\nIN-1;Pauke\n")

    assert len(sheets) == 1
    assert sheets[0].table.headers == ("Inventar-Nr.", "Gegenstand")
    assert sheets[0].table.rows == (("IN-1", "Pauke"),)


def test_parse_workbook_drops_sheets_without_a_header_row():
    """An empty sheet falls away, a sheet with a header only is kept."""
    sheets = parse_workbook(
        "x.xlsx",
        xlsx(
            {"Leer": [], "Nur Kopf": [["Nr", "Name"]], "Voll": [["Nr", "Name"], ["IN-1", "Pauke"]]}
        ),
    )

    assert [s.name for s in sheets] == ["Nur Kopf", "Voll"]


def test_parse_workbook_limits_the_rows_of_all_sheets_together():
    """More than MAX_ROWS rows across sheets is an ``ImportFileError``."""
    half = MAX_ROWS // 2 + 1
    rows = [["Nr", "Name"], *([f"IN-{i}", "Ding"] for i in range(half))]

    with pytest.raises(ImportFileError, match="Zeilen"):
        parse_workbook("x.xlsx", xlsx({"A": rows, "B": rows}))


def test_parse_workbook_rejects_xls():
    """The old ``.xls`` format is refused with a hint."""
    with pytest.raises(ImportFileError, match="xlsx"):
        parse_workbook("alt.xls", b"irgendwas")


def test_parse_workbook_rejects_a_broken_xlsx():
    """Bytes that are no workbook raise ``ImportFileError``."""
    with pytest.raises(ImportFileError):
        parse_workbook("kaputt.xlsx", b"kein excel")


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        "text",
        [{"name": 5, "headers": ["A"], "rows": []}],
        [{"name": "A", "rows": []}],
        ["kein Objekt"],
        [{"name": "A", "headers": ["A"], "rows": []}] * 31,
        [{"name": "A", "headers": [], "rows": []}],
    ],
)
def test_sheets_from_json_rejects_tampered_data(data):
    """Manipulated JSON of the web steps raises ``ImportFileError``."""
    with pytest.raises(ImportFileError):
        sheets_from_json(data)


def test_sheets_from_json_restores_sheets_from_their_json_form():
    """The JSON form of the sheets round-trips."""
    sheets = book({"Voll": [["Nr", "Name"], ["IN-1", "Pauke"]]})

    restored = sheets_from_json([sheet.to_json() for sheet in sheets])

    assert restored == sheets


# --- retired and deleted items ------------------------------------------------------------------


def test_loan_rows_of_a_retired_item_are_skipped_even_when_returned(db_session, group):
    """A loan row for an item retired in the file is ``skip``, also a returned loan."""
    sheets = {
        "Gesamtinventar": [
            [*HEAD, "Zustand"],
            ["IN-0001", "Instrumente", "", "Pauke", "Ausgemustert"],
        ],
        "Ausgabe-Rückgabe": [
            LOAN_HEAD,
            ["IN-0001", "Muster, Erika", "2026-01-01", "", "2026-01-20", "", ""],
        ],
    }

    report = run(db_session, group, sheets)
    write(db_session, group, report)

    assert [r.action for r in report.loans] == ["skip"]
    assert db_session.scalars(select(Loan)).all() == []


def test_loan_rows_of_an_item_retired_in_tutti_are_skipped(db_session, group):
    """An item already retired in Tutti takes no loans from the loan sheet."""
    item = make_inventory_item(db_session, group, "Posaune", number="IN-0500")
    retire_item(db_session, item, today(), "defekt")
    db_session.commit()

    report = run(
        db_session,
        group,
        {
            "Gesamtinventar": [HEAD, ["IN-0001", "Instrumente", "", "Pauke"]],
            "Ausgabe-Rückgabe": [
                LOAN_HEAD,
                ["IN-0500", "Muster, Erika", "2026-01-01", "", "2026-01-20", "", ""],
            ],
        },
    )

    assert [r.action for r in report.loans] == ["skip"]


def imported_loan(db: Session, group: Group) -> tuple[InventoryItem, Loan]:
    """Imports one item with an open loan to a free-text recipient.

    :param db: Database session.
    :param group: The group.
    :return: The item and its loan.
    """
    report = run(
        db,
        group,
        {
            "G": [
                ASSIGN_HEAD,
                ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01"],
            ]
        },
    )
    write(db, group, report)
    return db.scalars(select(InventoryItem)).one(), db.scalars(select(Loan)).one()


def test_retiring_an_imported_item_anonymises_the_free_text_recipient(db_session, group):
    """After the return, ``retire_item`` removes the name from the loan and the ``loaned`` event."""
    item, loan = imported_loan(db_session, group)
    assert loan.recipient_name == "Erika Muster"
    loan.returned_on = today()
    db_session.commit()

    retire_item(db_session, item, today(), "defekt")
    db_session.commit()

    db_session.expire_all()
    assert db_session.scalars(select(Loan)).one().recipient_name == ANONYMOUS
    loaned = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == item.id, ObjectEvent.event == "loaned")
    ).one()
    assert loaned.data["recipient_name"] == ANONYMOUS


def test_deleting_an_imported_item_removes_its_loans(db_session, group):
    """After ``delete_item`` no loan is left and the ``loaned`` event holds no name."""
    item, loan = imported_loan(db_session, group)
    item_id = item.id
    loan.returned_on = today()
    db_session.commit()

    delete_item(db_session, item)
    db_session.commit()

    assert db_session.scalars(select(Loan)).all() == []
    loaned = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == item_id, ObjectEvent.event == "loaned")
    ).one()
    assert loaned.data["recipient_name"] == ANONYMOUS


# --- reading numbers and days (review fixes) ----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.200 € (brutto)", "1200.00"),
        ("1.234,50 €", "1234.50"),
        ("12.500", "12500"),
        ("12.50", "12.50"),
        ("0.500", "0.50"),
        # Other text behind the amount, also with dots
        ("547,00.", "547.00"),
        ("547,00 01.02.2024", "547.00"),
        ("49,-", "49.00"),
        # How a number cell with three decimals arrives, see table_import
        ("53.3930", "53.39"),
    ],
)
def test_amount_reads_a_dot_before_three_digits_as_thousands(text, expected):
    """A dot between groups of three digits is a thousands separator, "12.50" are cents."""
    assert _amount(text, "Betrag") == Decimal(expected)


def test_amount_refuses_the_english_notation():
    """ "1,234.50" is refused instead of being stored as 1.23."""
    with pytest.raises(ValueError, match="kein Betrag"):
        _amount("1,234.50", "Betrag")


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1.000", 1000), ("2.500 Stück", 2500), ("2,0", 2), ("40 Stück", 40), ("", 1)],
)
def test_quantity_reads_thousands_and_a_zero_fraction(text, expected):
    """ "1.000" is a thousand, "2,0" is two, a unit behind the number is ignored."""
    assert _quantity(text) == expected


@pytest.mark.parametrize("text", ["1,5", "2.500,5", "3.5"])
def test_quantity_with_a_real_fraction_is_an_error(text):
    """Half pieces are no quantity."""
    with pytest.raises(_ValueError, match="Anzahl"):
        _quantity(text)


def test_two_digit_years_up_to_this_year_are_20xx_and_later_ones_19xx():
    """ "1.1.99" is 1999; this year's two digits are 20xx, the next ones are 19xx."""
    this_year = today().year % 100
    assert _day("1.1.99", "Datum") == date(1999, 1, 1)
    assert _day("1.1.00", "Datum") == date(2000, 1, 1)
    assert _day(f"1.1.{this_year:02d}", "Datum", past=False) == date(today().year, 1, 1)
    assert _day(f"1.1.{this_year + 1:02d}", "Datum") == date(today().year - 99, 1, 1)


# --- location "Musiker" and faulty assignments (review fixes) -----------------------------------


def musiker_sheet(name: str = "Muster, Erika", issued: str = "2026-01-01", quantity: str = "1"):
    """Builds a workbook with one item at the location "Musiker" that is assigned to a person.

    :param name: Value of "Zugeordnet an".
    :param issued: Value of "Ausgabedatum".
    :param quantity: Value of "Anzahl".
    :return: Sheets for ``run``.
    """
    return {
        "G": [
            [*ASSIGN_HEAD, "Standort", "Anzahl"],
            ["IN-0001", "Instrumente", "Pauke", name, issued, "Musiker", quantity],
        ]
    }


def issue_in_tutti(db: Session, group: Group, location: str | None = None) -> InventoryItem:
    """Creates IN-0001 in Tutti, issued to "Erika Muster".

    :param db: Database session, committed.
    :param group: The group.
    :param location: Location of the item.
    :return: The item.
    """
    existing = make_inventory_item(db, group, "Pauke", number="IN-0001")
    existing.location = location
    record_loan(
        db,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=existing.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db.commit()
    return existing


def test_the_location_musiker_stays_without_the_right_to_issue(db_session, group):
    """Without a planned loan "Musiker" is the only hint who has the item, so it stays."""
    item = only(run(db_session, group, musiker_sheet(), may_issue=False))

    assert item.loans == []
    assert item.values.location == "Musiker"


def test_the_location_musiker_stays_for_several_pieces(db_session, group):
    """A quantity above 1 gets no loan, so the location stays."""
    item = only(run(db_session, group, musiker_sheet(quantity="5")))

    assert item.loans == []
    assert item.values.location == "Musiker"


def test_the_location_musiker_stays_for_a_faulty_name(db_session, group):
    """A name that cannot be taken over (too long) plans no loan, the location stays."""
    item = only(run(db_session, group, musiker_sheet(name="A" * 250)))

    assert item.loans == []
    assert item.values.location == "Musiker"


def test_the_location_musiker_falls_away_when_a_loan_is_planned(db_session, group):
    """With a planned loan the loan says "issued", the item has no location."""
    item = only(run(db_session, group, musiker_sheet()))

    assert len(item.loans) == 1
    assert item.values.location is None


def test_an_item_issued_in_tutti_to_the_same_person_keeps_its_location(db_session, group):
    """Already issued to the same person: no second loan, the old location stays."""
    issue_in_tutti(db_session, group, "Probenraum")

    item = only(run(db_session, group, musiker_sheet()))

    assert item.loans == []
    assert item.values.location == "Probenraum"


@pytest.mark.parametrize("make_issued", [lambda: "morgen", future_day], ids=["text", "future-day"])
def test_a_faulty_issue_date_of_an_assignment_only_warns(db_session, group, make_issued):
    """ "morgen" or a future day: the item is created, without a loan, with a warning."""
    report = run(db_session, group, musiker_sheet(issued=make_issued()))

    item = only(report)
    assert item.errors == []
    assert item.action == "create"
    assert item.loans == []
    assert any("Zugeordnet an" in w for w in item.warnings)
    write(db_session, group, report)
    assert db_session.scalars(select(InventoryItem)).one().name == "Pauke"
    assert db_session.scalars(select(Loan)).all() == []


def test_condition_retired_of_an_item_issued_in_tutti_warns_and_does_not_retire(db_session, group):
    """ "Ausgemustert" for an item that is issued in Tutti: warning, the item stays in use."""
    existing = issue_in_tutti(db_session, group)

    report = run(db_session, group, values_sheet(("Zustand", "Ausgemustert")))
    write(db_session, group, report)

    item = only(report)
    assert item.retire is False
    assert any("ausgegeben" in w for w in item.warnings)
    db_session.expire_all()
    assert db_session.get(InventoryItem, existing.id).retired_on is None


# --- columns without a header (review fixes) ----------------------------------------------------


def wide_xlsx(extra_value: str | None = None, headed_columns: int = 0) -> bytes:
    """Builds a sheet with two columns, 50 formatted but empty ones to the right.

    :param extra_value: Value in the third column of the data row, which has no header.
    :param headed_columns: Number of further columns that get a header.
    :return: Content of the xlsx file.
    """
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Inventar-Nr.", "Gegenstand"])
    sheet.append(["IN-1", "Pauke"])
    if extra_value is not None:
        sheet.cell(row=2, column=3, value=extra_value)
    for index in range(headed_columns):
        sheet.cell(row=1, column=3 + index, value=f"Spalte {index}")
    for column in range(4, 54):
        for row in (1, 2):
            sheet.cell(row=row, column=column).number_format = "0.00"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_formatted_empty_columns_on_the_right_are_dropped():
    """50 formatted columns without header and value do not count as columns."""
    sheets = parse_workbook("x.xlsx", wide_xlsx())

    assert sheets[0].table.headers == ("Inventar-Nr.", "Gegenstand")
    assert sheets[0].table.rows == (("IN-1", "Pauke"),)


def test_a_column_without_header_but_with_values_is_kept():
    """A value below an empty header keeps its column, the empty ones behind it still fall away."""
    sheets = parse_workbook("x.xlsx", wide_xlsx(extra_value="Notiz"))

    assert sheets[0].table.headers == ("Inventar-Nr.", "Gegenstand", "")
    assert sheets[0].table.rows == (("IN-1", "Pauke", "Notiz"),)


def test_more_than_forty_columns_with_a_header_are_refused():
    """41 headed columns are an ``ImportFileError``, however many are empty."""
    with pytest.raises(ImportFileError, match="Spalten"):
        parse_workbook("x.xlsx", wide_xlsx(headed_columns=40))
