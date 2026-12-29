# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web pages of the inventory import below ``/g/{slug}/inventory/import`` (#204).

Rights (404, 403), the upload page with its hint on issuing, the review page after an upload
(sheets, roles, column selects, report, nothing written), bad files, checking again with a changed
column or role, confirming (items, categories, loans, redirect, flash, idempotence) and tampered
forms. Workbooks are built with openpyxl and hold invented data only.
"""

from html import unescape
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import large_csv, log_in
from tests.test_inventar_import import LOAN_HEAD, xlsx
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.models import Group, InventoryCategory, InventoryItem, Loan, Role, User
from tutti.modules.inventar.service import ensure_default_categories

BASE = "/g/stadt/inventory/import"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

HEAD = ["Inventar-Nr.", "Kategorie", "Gegenstand", "Zugeordnet an", "Ausgabedatum"]
BOOK: dict[str, list[list[object]]] = {
    "Start": [["Hinweis"], ["Willkommen"]],
    "Gesamtinventar": [
        HEAD,
        ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01"],
        ["IN-0002", "Instrumente", "Horn", "", ""],
    ],
    "Uniformen": [
        ["Inventar-Nr.", "Gegenstand", "Größe"],
        ["UN-0001", "Jacke Beispielstadt", "L"],
    ],
    "Ausgabe-Rückgabe": [
        LOAN_HEAD,
        ["UN-0001", "Muster, Erika", "2026-02-01", "", "2026-03-01", "", ""],
    ],
}


class FormReader(HTMLParser):
    """Collects the forms of a page with the values a browser would submit."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[tuple[str, dict[str, str]]] = []
        self._select: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Records forms, hidden inputs, checked boxes and selected options.

        :param tag: Tag name.
        :param attrs: Attributes of the tag.
        """
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self.forms.append((a.get("action", ""), {}))
        elif not self.forms:
            return
        elif tag == "input" and a.get("name"):
            kind = a.get("type", "text")
            if kind == "hidden" or (kind == "checkbox" and "checked" in a):
                self.forms[-1][1][a["name"]] = a.get("value", "")
        elif tag == "select":
            self._select = a.get("name")
        elif tag == "option" and self._select and "selected" in a:
            self.forms[-1][1][self._select] = a.get("value", "")


def form_of(html: str, action_suffix: str) -> dict[str, str]:
    """Reads the fields of the form whose action ends with the suffix.

    :param html: Page body.
    :param action_suffix: ``/check`` or ``/confirm``.
    :return: Field values as the browser submits them (CSRF field left out).
    """
    reader = FormReader()
    reader.feed(html)
    return next(fields for action, fields in reader.forms if action.endswith(action_suffix))


def select_of(html: str, name: str) -> str:
    """Returns the selected option of the review form's select.

    :param html: Page body.
    :param name: Select name, e.g. ``role_1``.
    :return: The selected value, ``<none>`` when no option is selected.
    """
    return form_of(html, "/check").get(name, "<none>")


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


def upload(content: bytes | None = None, name: str = "inventar.xlsx") -> dict:
    """Builds the ``files`` argument of an upload.

    :param content: File content, the default workbook when left out.
    :param name: File name.
    :return: Argument for the test client.
    """
    return {"file": (name, xlsx(BOOK) if content is None else content, XLSX)}


def review(client: TestClient, content: bytes | None = None):
    """Uploads a workbook and returns the review response.

    :param client: Logged-in test client.
    :param content: Workbook content, the default workbook when left out.
    :return: The response of the upload.
    """
    return client.post(BASE, files=upload(content))


def stored(db: Session) -> tuple[int, int, int]:
    """Counts items, loans and categories in the database.

    :param db: Database session.
    :return: Number of items, loans and categories.
    """
    db.expire_all()
    return (
        len(db.scalars(select(InventoryItem)).all()),
        len(db.scalars(select(Loan)).all()),
        len(db.scalars(select(InventoryCategory)).all()),
    )


# --- rights and upload page ---------------------------------------------------------------------


@pytest.mark.parametrize("method", ["get", "post"])
def test_a_non_member_gets_404(client, settings, db_session, group, method):
    """Someone outside the group does not learn that the pages exist."""
    log_in(client, make_user(db_session, "Fremd"), settings)

    response = client.request(method, BASE, files=upload() if method == "post" else None)

    assert response.status_code == 404
    assert stored(db_session)[:2] == (0, 0)


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", ""), ("post", ""), ("post", "/check"), ("post", "/confirm")],
)
def test_a_member_without_write_permission_gets_403(
    client, settings, db_session, group, method, path
):
    """Reading the inventory is not enough for any step of the import."""
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lena"), settings)

    response = client.request(method, BASE + path, files=upload() if method == "post" else None)

    assert response.status_code == 403
    assert stored(db_session)[:2] == (0, 0)


def test_the_keeper_sees_the_upload_page_without_a_hint(client, group, keeper):
    """With every right the upload form shows and the hint on issuing does not."""
    response = client.get(BASE)

    assert response.status_code == 200
    assert "Import der Inventarliste" in response.text
    assert 'type="file"' in response.text
    assert "Dir fehlt das Recht" not in response.text


def test_without_the_right_to_issue_the_upload_page_warns(client, settings, db_session, group):
    """A writer who may not issue is told that loans are not taken over."""
    user = member_with(db_session, group, ["inventar.lesen", "inventar.schreiben"], "Willi")
    log_in(client, user, settings)

    response = client.get(BASE)

    assert response.status_code == 200
    assert "Dir fehlt das Recht" in response.text
    assert "Ausgaben" in response.text


# --- upload and review page ---------------------------------------------------------------------


def test_an_upload_shows_the_review_page_and_writes_nothing(client, db_session, group, keeper):
    """Sheets, guessed roles, column selects and the report show up, the database stays empty."""
    response = review(client)

    assert response.status_code == 200
    text = response.text
    for name in BOOK:
        assert name in text
    assert select_of(text, "role_0") == "skip"
    assert select_of(text, "role_1") == "items"
    assert select_of(text, "role_2") == "area:clothing"
    assert select_of(text, "role_3") == "loans"
    assert select_of(text, "map_1_0") == "number"
    assert select_of(text, "map_1_2") == "name"
    assert select_of(text, "map_2_1") == "name"
    assert 'name="map_1_3"' in text
    assert "Prüfbericht" in text
    assert "3 neu" in text
    assert "0 mit Fehler" in text
    assert "1 Rückgaben" in text
    assert "Hinweise der Vorlage" in text
    assert stored(db_session)[:2] == (0, 0)


@pytest.mark.parametrize(
    ("content", "name"),
    [(b"das ist keine Tabelle", "inventar.xlsx"), (b"\xd0\xcf\x11\xe0 alt", "inventar.xls")],
)
def test_an_unreadable_or_xls_file_shows_the_upload_page_with_an_error(
    client, db_session, group, keeper, content, name
):
    """A broken file and the old .xls format give 400 and the upload form again."""
    response = (
        review(client, content)
        if name.endswith("x")
        else client.post(BASE, files=upload(content, name))
    )

    assert response.status_code == 400
    assert 'type="file"' in response.text
    assert 'role="alert"' in response.text
    assert stored(db_session)[:2] == (0, 0)


# --- check ----------------------------------------------------------------------------------------


def test_check_takes_over_a_changed_column(client, group, keeper):
    """Choosing another field for a column shows up in the next review page."""
    first = review(client).text
    fields = form_of(first, "/check")
    assert fields["map_1_1"] == "area"
    fields["map_1_1"] = ""

    again = client.post(f"{BASE}/check", data=fields)

    assert again.status_code == 200
    assert "map_1_1" not in form_of(again.text, "/check")
    assert select_of(again.text, "map_1_2") == "name"


def test_check_guesses_the_columns_again_for_a_changed_role(client, group, keeper):
    """A sheet switched from "skip" to an area gets its column selects preselected."""
    fields = form_of(review(client).text, "/check")
    assert fields["role_0"] == "skip"
    assert 'name="map_0_0"' not in review(client).text
    fields["role_0"] = "area:clothing"
    fields["prev_role_0"] = "skip"

    again = client.post(f"{BASE}/check", data=fields)

    assert again.status_code == 200
    assert select_of(again.text, "role_0") == "area:clothing"
    assert 'name="map_0_0"' in again.text


def test_check_keeps_the_note_of_a_skipped_template_sheet(client, group, keeper):
    """The reason for skipping "Inventur" is shown again after checking."""
    content = xlsx({**BOOK, "Inventur": [["Inventar-Nr.", "Gegenstand"], ["IN-0001", "Pauke"]]})
    first = review(client, content)
    assert "Die Inventur wird nicht übernommen." in first.text

    again = client.post(f"{BASE}/check", data=form_of(first.text, "/check"))

    assert again.status_code == 200
    assert "Die Inventur wird nicht übernommen." in again.text


# --- confirm --------------------------------------------------------------------------------------


def test_confirm_writes_items_categories_and_loans_and_redirects(client, db_session, group, keeper):
    """Confirming creates items and loans, redirects to the inventory and flashes the outcome."""
    content = xlsx(
        {
            **BOOK,
            "Mobiliar": [
                ["Inventar-Nr.", "Unterkategorie", "Gegenstand"],
                ["MO-0001", "Biertisch", "Festtisch"],
            ],
        }
    )
    page = review(client, content).text
    assert "Neue Kategorien" in page

    response = client.post(
        f"{BASE}/confirm", data=form_of(page, "/confirm"), follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/g/stadt/inventory"
    db_session.expire_all()
    numbers = {i.number for i in db_session.scalars(select(InventoryItem))}
    assert numbers == {"IN-0001", "IN-0002", "UN-0001", "MO-0001"}
    assert len(db_session.scalars(select(Loan)).all()) == 2
    assert db_session.scalar(select(InventoryCategory).where(InventoryCategory.name == "Biertisch"))
    followed = client.get("/g/stadt/inventory")
    assert "Import abgeschlossen" in unescape(followed.text)


def test_a_second_confirm_creates_nothing_twice(client, db_session, group, keeper):
    """Confirming the same data again leaves items, loans and categories unchanged."""
    data = form_of(review(client).text, "/confirm")
    client.post(f"{BASE}/confirm", data=data, follow_redirects=False)
    counts = stored(db_session)
    assert counts[0] == 3

    again = client.post(f"{BASE}/confirm", data=data, follow_redirects=False)

    assert again.status_code in (303, 400)
    assert stored(db_session) == counts


def test_confirm_without_anything_importable_shows_the_review_with_400(
    client, db_session, group, keeper
):
    """A file with only rows without a name or number cannot be taken over."""
    content = xlsx({"Gesamtinventar": [HEAD, ["", "Instrumente", "", "", ""]]})
    page = review(client, content)
    assert page.status_code == 200

    response = client.post(f"{BASE}/check", data=form_of(page.text, "/check"))
    assert "Aus dieser Zuordnung entsteht nichts" in response.text
    confirm = {k: v for k, v in form_of(page.text, "/check").items() if k != "prev_role_0"}
    confirm.pop("prev_role_0", None)
    response = client.post(f"{BASE}/confirm", data=confirm, follow_redirects=False)

    assert response.status_code == 400
    assert "Es gibt nichts zu übernehmen" in response.text
    assert stored(db_session) == (0, 0, stored(db_session)[2])


@pytest.mark.parametrize("path", ["/check", "/confirm"])
def test_a_tampered_sheets_field_shows_the_upload_page_with_an_error(
    client, db_session, group, keeper, path
):
    """A broken hidden field gives 400, the upload form and writes nothing."""
    data = form_of(review(client).text, "/confirm")
    data["sheets"] = '[{"name": 1'

    response = client.post(BASE + path, data=data)

    assert response.status_code == 400
    assert "Bitte lade die Datei neu hoch" in response.text
    assert 'type="file"' in response.text
    assert stored(db_session)[:2] == (0, 0)


def test_without_create_categories_no_category_is_created(client, db_session, group, keeper):
    """Leaving out ``create_categories`` keeps unknown categories from being created."""
    content = xlsx(
        {
            "Gesamtinventar": [
                ["Inventar-Nr.", "Kategorie", "Unterkategorie", "Gegenstand"],
                ["MO-0001", "Mobiliar", "Biertisch", "Festtisch"],
            ]
        }
    )
    data = form_of(review(client, content).text, "/confirm")
    assert data.pop("create_categories") == "1"
    before = stored(db_session)[2]

    client.post(f"{BASE}/confirm", data=data, follow_redirects=False)

    assert stored(db_session)[2] == before
    assert not db_session.scalar(
        select(InventoryCategory).where(InventoryCategory.name == "Biertisch")
    )


def test_a_large_sheet_reaches_the_next_step(client: TestClient, keeper: User) -> None:
    """Its text is longer than a form field may be, packed it fits (#1384)."""
    content = large_csv(["Inventar-Nr.", "Gegenstand"], ["IN-{n}", "Pult {n}"]).encode("cp1252")
    review = client.post(BASE, files={"file": ("inventar.csv", content)})

    page = client.post(f"{BASE}/check", data=form_of(review.text, "/check"))

    assert page.status_code == 200 and "Pult 1" in page.text
