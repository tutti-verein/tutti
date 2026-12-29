# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the stock import: CSV and Excel reading, mapping, report, creating, rights, API."""

import base64
import datetime
import io
import json
import zlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import large_csv, log_in
from tests.test_links import own_app
from tutti import table_import
from tutti.config import Settings
from tutti.models import Group, Piece, Role, ScoreSet, ScoreSetStatus, User
from tutti.modules.noten.stock_import import routes
from tutti.modules.noten.stock_import.service import (
    MAX_ROWS,
    ImportConflictError,
    ImportFileError,
    Table,
    analyze,
    parse_csv,
    parse_table,
    parse_xlsx,
    suggest_mapping,
)

BASE = "/g/beispiel/admin/stock-import"
CSV = (
    "Titel;Komponist;Arrangeur;Verlag;Genre;Archiv-Nr.;Lagerort;Dauer;GEMA-Werknummer\n"
    "Böhmischer Traum;Norbert Gälle;;Rundel;Polka;A-1;Schrank 1;3:30;W-1\n"
    "Egerländer Musikantenmarsch;Ernst Mosch;;;Marsch;A-2;Schrank 1;2:45;\n"
).encode()


def xlsx(rows: list[list[object]]) -> bytes:
    """Builds an Excel file with one sheet.

    :param rows: Rows including the header.
    :return: Content of the xlsx file.
    """
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


# --- reading ---------------------------------------------------------------------------------


@pytest.mark.parametrize("delimiter", [";", ",", "\t"])
def test_csv_with_any_common_delimiter(delimiter: str) -> None:
    text = f"Titel{delimiter}Komponist\nMarsch{delimiter}Müller\n"

    table = parse_csv(text.encode())

    assert table.headers == ("Titel", "Komponist")
    assert table.rows == (("Marsch", "Müller"),)


def test_csv_quotes_umlauts_and_bom() -> None:
    content = '﻿Titel;Komponist\n"Marsch; Op. 1";"Jörg ""Joe"" Müller"\n'.encode()

    table = parse_csv(content)

    assert table.rows == (("Marsch; Op. 1", 'Jörg "Joe" Müller'),)


def test_csv_in_windows_encoding() -> None:
    table = parse_csv("Titel;Komponist\nÄnderung;Müller\n".encode("cp1252"))

    assert table.rows == (("Änderung", "Müller"),)


def test_empty_rows_are_dropped_and_short_rows_padded() -> None:
    table = parse_csv(b"Titel;Komponist;Verlag\nA;B\n;;\n\nC;D;E\n")

    assert table.rows == (("A", "B", ""), ("C", "D", "E"))


def test_xlsx_with_numbers_times_and_umlauts() -> None:
    content = xlsx(
        [
            ["Titel", "Archivnummer", "Dauer"],
            ["Böhmischer Traum", 12.0, datetime.time(0, 3, 30)],
        ]
    )

    table = parse_xlsx(content)

    assert table.rows == (("Böhmischer Traum", "12", "3:30"),)


def test_parse_table_picks_by_file_ending() -> None:
    assert parse_table("bestand.XLSX", xlsx([["Titel"], ["A"]])).rows == (("A",),)
    assert parse_table("bestand.csv", b"Titel\nA\n").rows == (("A",),)
    with pytest.raises(ImportFileError, match="xlsx oder CSV"):
        parse_table("alt.xls", b"")


@pytest.mark.parametrize(
    "content",
    [b"", b"Titel\n", b";;;\n", b"not an excel file"],
)
def test_unusable_files_are_refused(content: bytes) -> None:
    for name in ("a.csv", "a.xlsx"):
        with pytest.raises(ImportFileError):
            parse_table(name, content)


def test_too_many_rows_are_refused() -> None:
    body = "Titel\n" + "x\n" * (MAX_ROWS + 1)

    with pytest.raises(ImportFileError, match="mehr als"):
        parse_csv(body.encode())


def test_mapping_is_guessed_from_headers() -> None:
    mapping = suggest_mapping(["Archiv-Nr.", "Titel", "Komp.", "Spieldauer", "Unbekannt"])

    assert mapping == {"archive_number": 0, "title": 1, "composer": 2, "duration": 3}


def test_table_from_tampered_json_is_checked() -> None:
    with pytest.raises(ImportFileError):
        Table.from_json({"headers": "x"})
    with pytest.raises(ImportFileError):
        Table.from_json({"headers": ["a"], "rows": [["x"]] * (MAX_ROWS + 1)})
    # Far over the limits it ends before the slow checks of a table
    for headers, rows in (([""] * 500_000, []), (["a"], [[""] * 500_000])):
        with pytest.raises(ImportFileError, match="nicht mehr lesbar"):
            Table.from_json({"headers": headers, "rows": rows}, whole=True)


# --- the report ------------------------------------------------------------------------------


def report_of(db: Session, group: Group, text: str):
    """Analyzes CSV text with the guessed mapping.

    :param db: Database session.
    :param group: Group of the import.
    :param text: CSV content.
    :return: The report.
    """
    table = parse_csv(text.encode())
    return analyze(db, group.id, group.account_id, table, suggest_mapping(table.headers))


def test_report_flags_missing_title_bad_duration_and_duplicates(
    db_session: Session, group: Group
) -> None:
    make_score_set(db_session, group, "Vorhanden", archive_number="A-9")

    report = report_of(
        db_session,
        group,
        "Titel;Archivnummer;Dauer\n"
        ";A-1;\n"  # no title
        "Marsch;A-2;abc\n"  # bad duration
        "Walzer;A-3;\n"  # fine
        "Polka;A-3;\n"  # number twice in the file
        "Tango;A-9;\n",  # number taken in the group
    )

    assert [r.action for r in report.rows] == ["error", "error", "create", "error", "error"]
    assert "Titel" in report.rows[0].messages[0]
    assert "Dauer" in report.rows[1].messages[0]
    assert "in der Datei" in report.rows[3].messages[0]
    assert "in der Gruppe" in report.rows[4].messages[0]
    assert [r.number for r in report.rows] == [2, 3, 4, 5, 6]


def test_known_piece_is_reused_instead_of_duplicated(db_session: Session, group: Group) -> None:
    other = make_score_set(
        db_session, make_group(db_session, "fremd"), "Böhmischer Traum", composer="Norbert Gälle"
    )

    report = report_of(
        db_session, group, "Titel;Komponist;Archivnummer\nBohmischer Traum;Norbert Galle;A-1\n"
    )

    assert report.rows[0].action == "reuse"
    assert report.rows[0].piece_id == other.piece_id


def test_piece_the_group_already_owns_is_skipped_without_archive_number(
    db_session: Session, group: Group
) -> None:
    make_score_set(db_session, group, "Marsch", composer="Müller")

    report = report_of(db_session, group, "Titel;Komponist\nMarsch;Müller\n")

    assert report.rows[0].action == "skip"


def test_same_piece_twice_in_the_file_is_skipped(db_session: Session, group: Group) -> None:
    report = report_of(db_session, group, "Titel\nMarsch\nMarsch\n")

    assert [r.action for r in report.rows] == ["create", "skip"]


def test_missing_title_mapping_is_an_error(db_session: Session, group: Group) -> None:
    table = parse_csv("Komponist\nMüller\n".encode())

    with pytest.raises(ImportFileError, match="Titel"):
        analyze(db_session, group.id, group.account_id, table, {"composer": 0})


# --- the web pages ---------------------------------------------------------------------------


def upload(client: TestClient, content: bytes, name: str = "bestand.csv"):
    """Uploads a file to step 1.

    :param client: Logged-in client.
    :param content: File content.
    :param name: File name.
    :return: The response.
    """
    return client.post(BASE, files={"file": (name, content, "application/octet-stream")})


def form_of(page: str) -> dict[str, str]:
    """Extracts the hidden table and the chosen mapping from the confirm form of a page.

    :param page: HTML of the review page.
    :return: Form fields of the confirm form.
    """
    import html
    import re

    confirm = page[page.index(f'action="{BASE}/confirm"') :]
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', confirm))
    return {k: html.unescape(v) for k, v in fields.items()}


def table_field(page: str) -> str:
    """Extracts the hidden table field of the first form on a review page.

    :param page: HTML of the review page.
    :return: The packed table.
    """
    import html
    import re

    match = re.search(r'name="table" value="([^"]*)"', page)
    return html.unescape(match[1])


def test_upload_shows_mapping_preview_and_report(
    client: TestClient, settings: Settings, editor: User
) -> None:
    log_in(client, editor, settings)

    page = upload(client, CSV).text

    assert "2 Zeilen, 9 Spalten" in page
    assert "Böhmischer Traum" in page  # preview
    assert "2 neu" in page and "0 mit Fehler" in page
    assert 'name="map_title"' in page and "2 Notensätze anlegen" in page


def test_confirm_creates_score_sets_in_one_go(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    log_in(client, editor, settings)
    fields = form_of(upload(client, CSV).text)

    response = client.post(f"{BASE}/confirm", data=fields, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/scores"
    score_sets = db_session.scalars(
        select(ScoreSet).where(ScoreSet.group_id == group.id).order_by(ScoreSet.archive_number)
    ).all()
    assert [s.archive_number for s in score_sets] == ["A-1", "A-2"]
    first = score_sets[0]
    assert (first.piece.title, first.piece.composer, first.piece.publisher) == (
        "Böhmischer Traum",
        "Norbert Gälle",
        "Rundel",
    )
    assert first.piece.duration_seconds == 210 and first.piece.gema_work_number == "W-1"
    assert first.storage_location == "Schrank 1" and first.status is ScoreSetStatus.MISSING


def test_rows_with_errors_are_left_out_on_confirm(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    log_in(client, editor, settings)
    page = upload(client, b"Titel;Archivnummer\nMarsch;A-1\n;A-2\nWalzer;A-3\n").text
    assert "1 mit Fehler" in page

    client.post(f"{BASE}/confirm", data=form_of(page))

    titles = db_session.scalars(
        select(Piece.title)
        .join(ScoreSet)
        .where(ScoreSet.group_id == group.id)
        .order_by(Piece.title)
    ).all()
    assert list(titles) == ["Marsch", "Walzer"]


def test_an_archive_number_somebody_else_took_is_named(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review comes back with the message, nothing is created (#1416)."""

    def taken(*_args: object) -> int:
        """Answers as when the number is given away during the import."""
        raise ImportConflictError

    monkeypatch.setattr(routes, "apply_import", taken)
    log_in(client, editor, settings)

    page = client.post(f"{BASE}/confirm", data=form_of(upload(client, CSV).text))

    assert "Eine Archivnummer wurde inzwischen vergeben." in page.text


def test_changing_the_mapping_checks_again(
    client: TestClient, settings: Settings, editor: User
) -> None:
    log_in(client, editor, settings)
    page = upload(client, "Name der Nummer;Wer\nMarsch;Müller\n".encode()).text
    assert "Aus dieser Zuordnung entsteht nichts" not in page  # no report without a title mapping
    check = {"table": table_field(page), "map_title": "0", "map_composer": "1"}

    page = client.post(f"{BASE}/check", data=check).text

    assert "1 neu" in page


def test_a_large_table_reaches_the_next_step(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """Its text is longer than a form field may be, packed it fits (#1384)."""
    log_in(client, editor, settings)
    fields = form_of(upload(client, large_csv(["Titel"], ["Marsch {n}"]).encode("cp1252")).text)

    page = client.post(f"{BASE}/check", data=fields)

    assert page.status_code == 200 and "250 neu" in page.text


def test_a_table_too_large_even_packed_is_refused_at_the_upload(
    client: TestClient, settings: Settings, editor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The form of the next step could not carry it, so the message comes at once."""
    monkeypatch.setattr(table_import, "MAX_PACKED", 20)
    log_in(client, editor, settings)

    page = upload(client, CSV)

    assert page.status_code == 400 and "Teile sie in mehrere Dateien auf" in page.text


def test_a_packed_table_comes_back_and_a_broken_one_is_refused() -> None:
    """The field is text of the browser: cut off, nested without end or endless it is an error."""
    data = {"headers": ["Titel"], "rows": [["Müller – Marsch"]]}
    packed = table_import.pack_field(data)
    assert table_import.unpack_field(packed) == data
    endless = zlib.compress(b" " * (table_import.MAX_UNPACKED + 1))
    nested = zlib.compress(b"[" * 200_000)
    broken = [base64.urlsafe_b64encode(each).decode() for each in (endless, nested, b"abc")]
    for text in ("", "abc", "ä", json.dumps(data), packed[:-5], *broken):
        with pytest.raises(ImportFileError, match="nicht mehr lesbar"):
            table_import.unpack_field(text)


def test_a_column_that_is_no_number_counts_as_not_chosen(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """ "²" passes ``str.isdigit`` but is no number; the form never sends it (#1085)."""
    log_in(client, editor, settings)
    fields = form_of(upload(client, CSV).text)

    response = client.post(f"{BASE}/check", data={"table": fields["table"], "map_title": "²"})

    assert response.status_code == 400 and "Titel" in response.text


def test_missing_title_mapping_shows_an_error(
    client: TestClient, settings: Settings, editor: User
) -> None:
    log_in(client, editor, settings)
    fields = form_of(upload(client, CSV).text)

    response = client.post(f"{BASE}/check", data={"table": fields["table"]})

    assert response.status_code == 400 and "Titel" in response.text


def test_tampered_table_is_refused(client: TestClient, settings: Settings, editor: User) -> None:
    log_in(client, editor, settings)

    response = client.post(f"{BASE}/confirm", data={"table": "{kaputt", "map_title": "0"})

    assert response.status_code == 400 and "lade die Datei neu hoch" in response.text
    form = {"table": "{kaputt", "map_title": "0"}
    english = client.post(f"{BASE}/confirm", data=form, headers={"Accept-Language": "en"})
    assert english.status_code == 400 and "Please upload the file again" in english.text


def test_bad_upload_shows_the_form_with_a_message(
    client: TestClient, settings: Settings, editor: User
) -> None:
    log_in(client, editor, settings)

    response = upload(client, b"", "leer.csv")

    assert response.status_code == 400 and "leer" in response.text


def test_nothing_to_import_creates_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    log_in(client, editor, settings)
    fields = form_of(upload(client, b"Titel\nMarsch\n").text)
    make_score_set(db_session, group, "Marsch")

    response = client.post(f"{BASE}/confirm", data=fields)

    assert response.status_code == 400 and "nichts anzulegen" in response.text


def test_members_and_outsiders_cannot_import(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    member = make_user(db_session, "Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)
    assert client.get(BASE).status_code == 403
    assert upload(client, CSV).status_code == 403

    log_in(client, make_user(db_session, "Fremd"), settings)
    assert client.get(BASE).status_code == 404


def test_admin_navigation_has_the_import(
    client: TestClient, settings: Settings, editor: User
) -> None:
    log_in(client, editor, settings)

    assert "Bestandsimport" in client.get("/g/beispiel/admin/settings").text


def test_file_is_not_kept(client: TestClient, settings: Settings, editor: User) -> None:
    log_in(client, editor, settings)
    upload(client, CSV)

    assert not settings.data_dir.exists() or not any(settings.data_dir.rglob("*"))


# --- the API ---------------------------------------------------------------------------------


@pytest.fixture
def api_headers(app: FastAPI, settings: Settings, editor: User) -> dict[str, str]:
    """Connects the app to a fake IdP and returns the token header of the editor.

    :param app: App under test.
    :param settings: Settings of the app.
    :param editor: Editor of the group.
    :return: Authorization header.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    return bearer(idp.token(sub=editor.oidc_subject, email=editor.email))


def test_api_dry_run_is_the_default_and_creates_nothing(
    client: TestClient, db_session: Session, group: Group, api_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/g/beispiel/stock-import",
        files={"file": ("bestand.csv", CSV, "text/csv")},
        headers=api_headers,
    )

    body = response.json()
    assert response.status_code == 200
    assert body["importable"] == 2 and body["created"] == 0 and body["errors"] == 0
    assert body["mapping"]["title"] == 0 and body["headers"][0] == "Titel"
    assert db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id)) is None


def test_api_creates_with_explicit_mapping_by_header_name(
    client: TestClient, db_session: Session, group: Group, api_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/g/beispiel/stock-import",
        data={"dry_run": "false", "mapping": json.dumps({"title": "Name", "composer": 1})},
        files={"file": ("x.xlsx", xlsx([["Name", "Wer"], ["Marsch", "Müller"]]), "application/x")},
        headers=api_headers,
    )

    assert response.json()["created"] == 1
    piece = db_session.scalar(select(Piece).where(Piece.title == "Marsch"))
    assert piece.composer == "Müller"


@pytest.mark.parametrize(
    "mapping",
    ["kein json", "[1]", json.dumps({"unbekannt": 0}), json.dumps({"title": "Gibt es nicht"})],
)
def test_api_rejects_bad_mappings(
    client: TestClient, group: Group, api_headers: dict[str, str], mapping: str
) -> None:
    response = client.post(
        "/api/v1/g/beispiel/stock-import",
        data={"mapping": mapping},
        files={"file": ("a.csv", b"Titel\nA\n", "text/csv")},
        headers=api_headers,
    )

    assert response.status_code == 422


def test_api_rejects_unreadable_files(
    client: TestClient, group: Group, api_headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/g/beispiel/stock-import",
        files={"file": ("a.xlsx", b"kein excel", "application/x")},
        headers=api_headers,
    )

    assert response.status_code == 422 and "Excel" in response.json()["detail"]["message"]


def test_parse_table_drops_formatted_empty_columns_on_the_right() -> None:
    """The Noten stock import reads a sheet with 50 formatted, empty columns without an error."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Titel", "Komponist"])
    sheet.append(["A", "B"])
    for column in range(3, 53):
        for row in (1, 2):
            sheet.cell(row=row, column=column).number_format = "0.00"
    buffer = io.BytesIO()
    workbook.save(buffer)

    table = parse_table("bestand.xlsx", buffer.getvalue())

    assert table.headers == ("Titel", "Komponist")
    assert table.rows == (("A", "B"),)


def test_parse_table_keeps_a_column_without_header_that_has_values() -> None:
    """A value below an empty header keeps its column."""
    table = parse_table("bestand.csv", b"Titel;Komponist;\nA;B;Notiz\n")

    assert table.headers == ("Titel", "Komponist", "")
    assert table.rows == (("A", "B", "Notiz"),)


def test_parse_table_refuses_more_than_forty_columns_with_a_header() -> None:
    """41 columns with a header are an ``ImportFileError``."""
    header = ";".join(f"Spalte {i}" for i in range(41))

    with pytest.raises(ImportFileError, match="Spalten"):
        parse_table("bestand.csv", f"{header}\n{';'.join('x' for _ in range(41))}\n".encode())


def test_upload_counts_against_the_upload_limit_on_web_and_api(
    settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """With ``upload=2/60`` the third table of a user answers 429, the API shares the count."""
    idp = FakeIdp()
    application = own_app(
        settings, db_session, idp, rate_limits_enabled=True, rate_limits="upload=2/60"
    )
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))

    with TestClient(application) as limited:
        log_in(limited, editor, settings)
        web = upload(limited, CSV).status_code
        api = limited.post(
            "/api/v1/g/beispiel/stock-import",
            files={"file": ("bestand.csv", CSV, "text/csv")},
            headers=headers,
        ).status_code
        refused = upload(limited, CSV)

    assert [web, api, refused.status_code] == [200, 200, 429]
    assert refused.headers["Retry-After"] == "60"
