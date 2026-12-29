# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the table export core (#728): writers, schemas and the part "allgemein"."""

import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import make_two_books
from tests.factories import add_member, make_group, make_user
from tutti.clock import to_local
from tutti.config import Settings
from tutti.groups.account_export import EXPORT_VERSION, build_archive
from tutti.groups.core_tables import CORE_TABLE_SCHEMAS, core_tables
from tutti.groups.table_export import (
    CUT_MARK,
    MAX_CELL,
    ColumnKind,
    ExportColumn,
    ExportTable,
    ModuleTables,
    TableSchema,
    write_csv,
    write_module,
    write_xlsx,
)
from tutti.models import Role

SCHEMA = TableSchema(
    "things",
    "Dinge: Übersicht [lang] mit einem sehr langen Titel",
    (
        ExportColumn("id", "ID", ColumnKind.ID),
        ExportColumn("name", "Name", ColumnKind.TEXT),
        ExportColumn("bought_on", "Gekauft", ColumnKind.DATE),
        ExportColumn("price", "Preis", ColumnKind.DECIMAL),
        ExportColumn("count", "Anzahl", ColumnKind.INT),
        ExportColumn("active", "Aktiv", ColumnKind.BOOL),
        ExportColumn("seen_at", "Gesehen", ColumnKind.DATETIME),
    ),
)


def sample_table() -> ExportTable:
    """Builds a table with one row of every column kind.

    :return: The table.
    """
    return ExportTable.from_schema(
        SCHEMA,
        [
            {
                "id": "0012",
                "name": "=SUM(A1)\x07",
                "bought_on": date(2026, 3, 7),
                "price": Decimal("12.50"),
                "count": 3,
                "active": True,
                "seen_at": datetime(2026, 3, 7, 12, 0, tzinfo=UTC),
            },
            {
                "id": "2",
                "name": None,
                "bought_on": None,
                "price": None,
                "count": None,
                "active": False,
                "seen_at": None,
            },
        ],
    )


def test_csv_format() -> None:
    raw = write_csv(sample_table())

    assert raw.startswith(b"\xef\xbb\xbf")
    lines = raw[3:].decode().splitlines()
    assert lines[0] == ("ID;Name;Gekauft;Gekauft (deutsch);Preis;Anzahl;Aktiv;Gesehen")
    # The time is written in the local time of the instance, whatever TZ the test runs with
    local = to_local(datetime(2026, 3, 7, 12, 0, tzinfo=UTC)).strftime("%Y-%m-%d %H:%M:%S")
    assert lines[1] == f"0012;'=SUM(A1);2026-03-07;07.03.2026;12.50;3;ja;{local}"
    assert lines[2] == "2;;;;;;nein;"


def test_xlsx_has_typed_cells() -> None:
    sheet = load_workbook(io.BytesIO(write_xlsx([sample_table()]))).active

    assert len(sheet.title) <= 31 and not set(sheet.title) & set("[]:*?/\\")
    assert [c.value for c in sheet[1]][:4] == ["ID", "Name", "Gekauft", "Gekauft (deutsch)"]
    assert sheet[1][0].font.bold and sheet.freeze_panes == "A2"
    row = sheet[2]
    assert row[0].value == "0012" and row[0].data_type == "s"
    assert row[1].value == "'=SUM(A1)"
    assert row[2].value == datetime(2026, 3, 7) and row[2].number_format == "yyyy-mm-dd"
    assert row[3].value == "07.03.2026"
    assert float(row[4].value) == 12.5 and row[5].value == 3 and row[6].value == "ja"
    assert sheet[3][2].value is None


def test_a_text_over_the_cell_limit_is_cut_in_the_xlsx_only() -> None:
    long_text = "x" * 33_000
    table = _formula_table(long_text)

    sheet = load_workbook(io.BytesIO(write_xlsx([table]))).active
    cut = sheet[2][1].value
    csv_text = write_csv(table)[3:].decode().splitlines()[1]

    assert len(cut) == MAX_CELL + len(CUT_MARK) <= 32_767 and cut.endswith(CUT_MARK)
    assert csv_text == f"1;{long_text}"


def _formula_table(value: str) -> ExportTable:
    """Builds a table whose only text cell holds ``value``.

    :param value: Text of the cell.
    :return: The table.
    """
    schema = TableSchema(
        "x",
        "X",
        (ExportColumn("id", "ID", ColumnKind.ID), ExportColumn("t", "Text", ColumnKind.TEXT)),
    )
    return ExportTable.from_schema(schema, [{"id": "1", "t": value}])


@pytest.mark.parametrize("prefix", ["", "\x01", "\x00\x07", "\t"])
def test_formulas_are_defused_even_behind_control_characters(prefix: str) -> None:
    table = _formula_table(prefix + "=1+1")

    sheet = load_workbook(io.BytesIO(write_xlsx([table]))).active
    assert all(cell.data_type != "f" for row in sheet.iter_rows() for cell in row)
    assert sheet[2][1].value.startswith("'")
    csv_cell = write_csv(table)[3:].decode().splitlines()[1].split(";", 1)[1]
    assert csv_cell.startswith("'") and "\x01" not in csv_cell


def test_aware_datetime_in_a_date_column_uses_the_local_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    from tutti.groups.table_export import _as_date

    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        # 23:30 UTC is already the next day in Berlin
        assert _as_date(datetime(2026, 3, 7, 23, 30, tzinfo=UTC)) == date(2026, 3, 8)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_sheet_title_edge_cases() -> None:
    from tutti.groups.table_export import _sheet_title

    used: set[str] = set()
    cut = _sheet_title("a" * 30 + "' tail", used)
    assert not cut.endswith("'") and len(cut) <= 31
    first, second = _sheet_title("History", used), _sheet_title("history", used)
    assert first.lower() != "history" and second.lower() != "history" and first != second


def test_file_paths_in_cells_are_the_archive_paths(db_session: Session, settings: Settings) -> None:
    from tutti.groups.account_export import group_folders
    from tutti.groups.table_export import archive_file_path, resolve_file_paths

    group = make_group(db_session, "orchester", "Orchester Beispielstadt")
    group.logo_path = "logo.png"
    db_session.commit()
    result = core_tables(db_session, group)
    folder = group_folders([group])[group.id]

    resolve_file_paths(result, folder)

    row = {t.name: t for t in result.tables}["group"].rows[0]
    assert row["logo_file"] == archive_file_path(folder, "allgemein/logo.png")
    assert row["logo_file"] == f"files/{folder}/allgemein/logo.png"
    assert row["heading_font_file"] == ""


def test_group_folders_compare_case_insensitively(db_session: Session) -> None:
    from tutti.groups.account_export import group_folders

    first = make_group(db_session, "eins", "Orchester")
    second = make_group(db_session, "zwei", "orchester")

    folders = group_folders([first, second])

    assert folders[first.id] == "Orchester" and folders[second.id] == "orchester [zwei]"


def test_sheet_titles_are_unique() -> None:
    table = sample_table()
    book = load_workbook(io.BytesIO(write_xlsx([table, table, table])))

    assert len(set(name.lower() for name in book.sheetnames)) == 3


def test_from_schema_rejects_wrong_keys() -> None:
    with pytest.raises(ValueError):
        ExportTable.from_schema(SCHEMA, [{"id": "1"}])
    row = {column.key: None for column in SCHEMA.columns} | {"extra": 1}
    with pytest.raises(ValueError):
        ExportTable.from_schema(SCHEMA, [row])


def test_write_module_paths() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        write_module(archive, "tables/Orchester", "demo", ModuleTables([sample_table()]))
        names = archive.namelist()

    assert names == ["tables/Orchester/demo.xlsx", "tables/Orchester/demo/things.csv"]


def test_core_tables_of_a_group(db_session: Session) -> None:
    group = make_group(db_session, "orchester", "Orchester Beispielstadt")
    user = make_user(db_session, "Erika Beispiel")
    add_member(db_session, group, user, Role.EDITOR)

    result = core_tables(db_session, group)
    tables = {table.name: table for table in result.tables}

    assert [t.name for t in result.tables] == [s.name for s in CORE_TABLE_SCHEMAS]
    assert all(t.columns[0].key == "id" for t in result.tables)
    assert tables["group"].rows[0]["slug"] == "orchester"
    assert tables["group"].rows[0]["accounting_books_id"] is None
    assert tables["members"].rows[0]["display_name"] == "Erika Beispiel"
    assert tables["roles"].rows and tables["member_roles"].rows
    text = repr([t.rows for t in result.tables])
    assert user.oidc_subject not in text and user.email not in text
    for table in result.tables:
        write_csv(table)
    write_xlsx(result.tables)


def test_the_group_table_names_further_books(db_session: Session, settings: Settings) -> None:
    """Only a group that does not share the main books names the legal entity of its own."""
    club, friends = make_two_books(db_session, settings)

    rows = [
        next(t for t in core_tables(db_session, books.group).tables if t.name == "group").rows[0]
        for books in (club, friends)
    ]

    assert [row["accounting_books_name"] for row in rows] == [None, "Förderverein Beispielstadt"]
    assert [row["accounting_books_id"] for row in rows] == [None, friends.group.books_id]


def test_account_export_contains_the_tables(db_session: Session, settings: Settings) -> None:
    from tests.test_accounts import build_world
    from tutti.models import Account

    build_world(db_session, settings)
    account = db_session.scalars(select(Account).where(Account.name.like("Musikverein%"))).one()
    target = settings.data_dir / "export-test.zip"

    build_archive(db_session, settings, account, target)

    names = zipfile.ZipFile(target).namelist()
    assert EXPORT_VERSION == 5
    assert "tables/Orchester/allgemein.xlsx" in names
    assert "tables/Orchester/allgemein/members.csv" in names


def test_core_tables_loans_links_lists_and_audit(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time
    import uuid

    from tutti.models import (
        GroupSlugAlias,
        Loan,
        LoanTerms,
        ObjectEvent,
        ObjectLink,
        RecipientKind,
        RoleAuditEntry,
        ValueList,
    )

    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        group = make_group(db_session, "orchester", "Orchester Beispielstadt")
        loan = Loan(
            group_id=group.id,
            kind="noten.score_set",
            object_id=uuid.uuid4(),
            recipient_kind=RecipientKind.TEXT,
            recipient_name="Frieda Muster",
            issued_on=date(2026, 3, 7),
            confirmed_at=datetime(2026, 3, 7, 12, 0, tzinfo=UTC),
        )
        db_session.add_all(
            [
                loan,
                LoanTerms(group_id=group.id, scope="noten", text="Pfleglich behandeln"),
                ObjectLink(
                    group_id=group.id,
                    code="ABC234",
                    kind="noten.score_set",
                    object_id=loan.object_id,
                ),
                ValueList(
                    group_id=group.id, kind="location", scope="", values=["Probenraum", "Lager"]
                ),
                RoleAuditEntry(
                    group_id=group.id,
                    actor_name="Erika Beispiel",
                    action="role_created",
                    subject="Notenwart",
                    detail_data={"permissions": ["noten.lesen"]},
                ),
            ]
        )
        # The same kinds of records in a second group must not appear in the first one
        other = make_group(db_session, "jugend", "Jugend Musterhausen")
        other_loan = Loan(
            group_id=other.id,
            kind="noten.score_set",
            object_id=uuid.uuid4(),
            recipient_kind=RecipientKind.TEXT,
            recipient_name="Fremder Empfaenger",
            issued_on=date(2026, 3, 8),
        )
        db_session.add(GroupSlugAlias(group_id=group.id, slug="alter-name"))
        db_session.add_all(
            [
                other_loan,
                GroupSlugAlias(group_id=other.id, slug="fremder-alter-name"),
                LoanTerms(group_id=other.id, scope="noten", text="Fremde Bedingungen"),
                ObjectLink(
                    group_id=other.id,
                    code="ZZZ999",
                    kind="noten.score_set",
                    object_id=other_loan.object_id,
                ),
                ValueList(group_id=other.id, kind="location", scope="", values=["Fremdlager"]),
                RoleAuditEntry(
                    group_id=other.id,
                    actor_name="Fremd Person",
                    action="role_created",
                    subject="Fremdrolle",
                ),
                ObjectEvent(
                    group_id=other.id,
                    kind="noten.score_set",
                    object_id=other_loan.object_id,
                    event="created",
                    actor_name="Fremd Person",
                ),
            ]
        )
        db_session.commit()

        tables = {t.name: t for t in core_tables(db_session, group).tables}
        text = repr([t.rows for t in tables.values()])
        assert not any(
            word in text for word in ("Fremd", "ZZZ999", str(other.id), str(other_loan.object_id))
        )
        # Times are written in local time of the instance: 12:00 UTC is 13:00 in Berlin in March
        sheet = load_workbook(io.BytesIO(write_xlsx([tables["loans"]]))).active
        headings = [c.value for c in sheet[1]]
        confirmed = sheet[2][headings.index("Empfang bestätigt am")].value
    finally:
        monkeypatch.undo()
        time.tzset()

    assert tables["loans"].rows[0]["recipient_name"] == "Frieda Muster"
    assert tables["loans"].rows[0]["quantity"] == 1
    assert tables["loan_terms"].rows[0]["text"] == "Pfleglich behandeln"
    assert tables["object_links"].rows[0]["code"] == "ABC234"
    assert [r["value"] for r in tables["value_lists"].rows] == ["Probenraum", "Lager"]
    assert [r["slug"] for r in tables["slug_aliases"].rows] == ["alter-name"]
    assert tables["role_audit"].rows[0]["detail_data"] == '{"permissions": ["noten.lesen"]}'
    assert confirmed == datetime(2026, 3, 7, 13, 0)
