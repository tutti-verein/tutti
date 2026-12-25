# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the inventory import below ``/api/v1/g/{slug}/inventory/import`` (#204).

Rights (401, 404, 403), that ``analyze`` writes nothing and ``apply`` does, bad files and plans
(422), a plan with columns by header and by index, and loans only with ``inventar.ausgeben``.
"""

import io
import json

import pytest
from fastapi import FastAPI
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.models import Group, InventoryItem, Loan, Role
from tutti.modules.inventar.service import ensure_default_categories

ANALYZE = "/api/v1/g/stadt/inventory/import/analyze"
APPLY = "/api/v1/g/stadt/inventory/import/apply"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

HEAD = ["Inventar-Nr.", "Kategorie", "Gegenstand", "Zugeordnet an", "Ausgabedatum"]
ROWS = [
    ["IN-0001", "Instrumente", "Pauke", "Muster, Erika", "2026-01-01"],
    ["IN-0002", "Instrumente", "Horn", "", ""],
]


def xlsx(sheets: dict[str, list[list[object]]] | None = None) -> bytes:
    """Builds an Excel file; by default one sheet "Gesamtinventar" with two items.

    :param sheets: Rows (header first) by sheet name.
    :return: Content of the xlsx file.
    """
    sheets = sheets or {"Gesamtinventar": [HEAD, *ROWS]}
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def upload(content: bytes | None = None, name: str = "inventar.xlsx") -> dict:
    """Builds the ``files`` argument of an upload.

    :param content: File content, the default workbook when left out.
    :param name: File name.
    :return: Argument for the test client.
    """
    return {"file": (name, xlsx() if content is None else content, XLSX)}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    ensure_default_categories(db_session, created)
    db_session.commit()
    return created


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
    """Makes the user of the default token a member with every right in ``stadt``.

    :param db_session: Database session of the test.
    :param group: The group.
    :param api: Ensures the fake IdP is in place.
    """
    api_member(db_session, group, Role.EDITOR)


def stored_items(db: Session) -> list[InventoryItem]:
    """Reads all items from the database.

    :param db: Database session.
    :return: The items.
    """
    db.expire_all()
    return list(db.scalars(select(InventoryItem)))


# --- rights -------------------------------------------------------------------------------------


@pytest.mark.parametrize("url", [ANALYZE, APPLY])
def test_without_a_token_the_import_answers_401(client, group, url):
    """No Authorization header: 401."""
    assert client.post(url, files=upload()).status_code == 401


@pytest.mark.parametrize("url", [ANALYZE, APPLY])
def test_a_non_member_gets_404_and_nothing_is_written(client, db_session, group, api, url):
    """Someone outside the group does not learn it exists."""
    assert client.post(url, files=upload(), headers=api).status_code == 404
    assert stored_items(db_session) == []


@pytest.mark.parametrize("url", [ANALYZE, APPLY])
def test_a_member_without_write_permission_gets_403(client, db_session, group, idp, url):
    """Reading the inventory is not enough to import."""
    user = member_with(db_session, group, ["inventar.lesen"], "Lena")
    header = bearer(idp.token(sub=user.oidc_subject))

    assert client.post(url, files=upload(), headers=header).status_code == 403
    assert stored_items(db_session) == []


# --- analyze and apply --------------------------------------------------------------------------


def test_analyze_reports_and_changes_nothing(client, db_session, group, keeper, api):
    """``analyze`` lists what would happen, has no outcome and writes nothing."""
    response = client.post(ANALYZE, files=upload(), headers=api)

    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] is None
    assert [(i["number"], i["action"]) for i in body["items"]] == [
        ("IN-0001", "create"),
        ("IN-0002", "create"),
    ]
    assert body["sheets"][0]["role"] == "items"
    assert body["importable"] == 2
    assert body["errors"] == 0
    assert stored_items(db_session) == []
    assert db_session.scalars(select(Loan)).all() == []


def test_apply_writes_items_and_the_loan_and_returns_the_outcome(
    client, db_session, group, keeper, api
):
    """``apply`` creates the items and the open loan and reports what it wrote."""
    response = client.post(APPLY, files=upload(), headers=api)

    assert response.status_code == 200
    outcome = response.json()["outcome"]
    assert (outcome["created"], outcome["updated"], outcome["loans"]) == (2, 0, 1)
    assert sorted(i.number for i in stored_items(db_session)) == ["IN-0001", "IN-0002"]
    loan = db_session.scalars(select(Loan)).one()
    assert loan.recipient_name == "Erika Muster"


def test_apply_twice_leaves_the_inventory_unchanged(client, db_session, group, keeper, api):
    """A second ``apply`` of the same file creates and updates nothing."""
    client.post(APPLY, files=upload(), headers=api)

    again = client.post(APPLY, files=upload(), headers=api).json()

    assert [i["action"] for i in again["items"]] == ["unchanged", "unchanged"]
    assert (again["outcome"]["created"], again["outcome"]["loans"]) == (0, 0)
    assert len(stored_items(db_session)) == 2
    assert len(db_session.scalars(select(Loan)).all()) == 1


def test_create_categories_false_leaves_new_categories_out(client, db_session, group, keeper, api):
    """With ``create_categories=false`` an unknown category is not created."""
    content = xlsx(
        {
            "Gesamtinventar": [
                ["Inventar-Nr.", "Kategorie", "Unterkategorie", "Gegenstand"],
                ["MO-0001", "Mobiliar", "Biertisch", "Festtisch"],
            ]
        }
    )

    kept = client.post(
        ANALYZE, files=upload(content), data={"create_categories": "false"}, headers=api
    ).json()
    created = client.post(ANALYZE, files=upload(content), headers=api).json()

    assert kept["new_categories"] == []
    assert [(c["name"], c["prefix"]) for c in created["new_categories"]] == [("Biertisch", "MO")]


def test_an_unreadable_file_answers_422(client, group, keeper, api):
    """Bytes that are no workbook give 422."""
    response = client.post(ANALYZE, files=upload(b"kein excel"), headers=api)

    assert response.status_code == 422


def test_an_xls_file_answers_422(client, group, keeper, api):
    """The old ``.xls`` format is refused."""
    response = client.post(ANALYZE, files=upload(b"x", "alt.xls"), headers=api)

    assert response.status_code == 422


# --- plan ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "plan",
    [
        "kein json",
        "[1, 2]",
        json.dumps({"Gibt es nicht": {"role": "skip"}}),
        json.dumps({"Gesamtinventar": {"role": "unbekannt"}}),
        json.dumps({"Gesamtinventar": {"columns": {"Unbekannte Spalte": "name"}}}),
        json.dumps({"Gesamtinventar": {"columns": {"99": "name"}}}),
        json.dumps({"Gesamtinventar": {"columns": {"²": "name"}}}),
        json.dumps({"Gesamtinventar": "skip"}),
    ],
)
def test_a_bad_plan_answers_422_and_writes_nothing(client, db_session, group, keeper, api, plan):
    """A plan that is no JSON object or names unknown sheets, roles or columns gives 422."""
    response = client.post(APPLY, files=upload(), data={"plan": plan}, headers=api)

    assert response.status_code == 422
    assert stored_items(db_session) == []


def test_a_plan_can_name_columns_by_header_and_by_index(client, db_session, group, keeper, api):
    """Columns given by header text and by index both map to their fields."""
    content = xlsx(
        {
            "Liste": [
                ["Nummer des Dings", "Bereich", "Bezeichnung des Dings"],
                ["IN-0007", "Instrumente", "Tuba"],
            ]
        }
    )
    plan = {
        "Liste": {
            "role": "items",
            "columns": {"Nummer des Dings": "number", "1": "area", "2": "name"},
        }
    }

    response = client.post(
        APPLY, files=upload(content), data={"plan": json.dumps(plan)}, headers=api
    )

    assert response.status_code == 200
    body = response.json()
    assert body["sheets"][0]["columns"] == {"0": "number", "1": "area", "2": "name"}
    assert body["outcome"]["created"] == 1
    assert [i.number for i in stored_items(db_session)] == ["IN-0007"]


def test_a_plan_can_skip_a_sheet(client, db_session, group, keeper, api):
    """A sheet set to ``skip`` is not imported."""
    plan = {"Gesamtinventar": {"role": "skip"}}

    response = client.post(ANALYZE, files=upload(), data={"plan": json.dumps(plan)}, headers=api)

    assert response.status_code == 200
    assert response.json()["items"] == []


# --- issuing ------------------------------------------------------------------------------------


def test_without_the_right_to_issue_no_loan_is_created(client, db_session, group, idp):
    """With ``inventar.lesen`` and ``inventar.schreiben`` only, items are written, loans are not."""
    user = member_with(db_session, group, ["inventar.lesen", "inventar.schreiben"], "Hans")
    header = bearer(idp.token(sub=user.oidc_subject))

    response = client.post(APPLY, files=upload(), headers=header)

    assert response.status_code == 200
    body = response.json()
    assert body["outcome"]["created"] == 2
    assert body["outcome"]["loans"] == 0
    assert any("Recht" in w for w in body["items"][0]["warnings"])
    assert db_session.scalars(select(Loan)).all() == []
