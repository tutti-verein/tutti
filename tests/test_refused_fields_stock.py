# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that refusals of the inventory name their field (#1271).

Wrong requests go to the API and the path of the field is compared. The forms of the web read the
same errors: a message whose field has no place of its own on the page still has to be shown. That
no refusal of the module is left out is checked by ``test_refused_fields.py`` in the source. All
people, groups and items are invented.
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_damage_report import issue
from tests.test_inventar_attachments_routes import jpeg_bytes
from tests.test_refused_fields import named
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, InventoryItem, Role, User

WEB = "/g/beispiel/inventory"
API = f"/api/v1{WEB}"
GONE = str(uuid.uuid4())
# A fixed day, as one computed here would be stale after midnight (#807)
IN_FUTURE = "2090-01-01"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    created = make_group(db_session, "beispiel", "Musikverein Beispiel")
    created.enabled_modules = ["inventar"]
    db_session.commit()
    return created


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates a member with every right.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Nora Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings, editor: User) -> TestClient:
    """Signs the editor in, on the web and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param settings: Settings of the app.
    :param editor: The editor.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    log_in(client, editor, settings)
    client.headers.update(bearer(idp.token(sub=editor.oidc_subject, email=editor.email)))
    return client


@pytest.fixture
def tuba(db_session: Session, group: Group) -> InventoryItem:
    """Creates a single item.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Tuba", number="BL-1")


@pytest.fixture
def ties(db_session: Session, group: Group) -> InventoryItem:
    """Creates a stock of 20 ties.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Krawatte", area="clothing", quantity=20)


# --- items and categories --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"area": "keller"}, "area"),
        ({"name": "  "}, "name"),
        ({"details": {"farbton": "rot"}}, "details.farbton"),
        ({"purchase": {"purchase_date": IN_FUTURE}}, "purchase.purchase_date"),
        ({"manufacturer": "Nicht gelistet"}, "manufacturer"),
        ({"parent_id": GONE}, "parent_id"),
        ({"last_checked_on": IN_FUTURE}, "last_checked_on"),
    ],
)
def test_a_wrong_entry_of_an_item_names_its_field(
    api: TestClient, tuba: InventoryItem, changes: dict[str, Any], field: str
) -> None:
    """Creating and changing an item name the same field."""
    body = {"area": "instrument", "name": "Horn"} | changes

    assert named(api.post(f"{API}/items", json=body)) == [field]
    if "area" not in changes:
        assert named(api.patch(f"{API}/items/{tuba.id}", json=changes)) == [field]


def test_a_taken_number_names_its_field(api: TestClient, tuba: InventoryItem) -> None:
    """The conflict is about the number."""
    body = {"area": "instrument", "name": "Horn", "number": "bl-1"}

    assert named(api.post(f"{API}/items", json=body), 409) == ["number"]


def test_a_refused_set_names_the_main_item_of_the_request(
    api: TestClient, db_session: Session, tuba: InventoryItem, ties: InventoryItem
) -> None:
    """The page types the number of the part, the API names the main item or the new parts."""
    db_session.refresh(ties)
    parts = {"item_ids": [str(tuba.id), GONE]}

    stock = api.patch(f"{API}/items/{tuba.id}", json={"parent_id": str(ties.id)})
    itself = api.post(f"{API}/items/{tuba.id}/parts", json=parts)
    page = api.post(f"{WEB}/instruments/{tuba.id}/parts", data={"part_number": "Gibt-es-nicht"})

    assert named(stock) == ["parent_id"]
    assert named(itself) == ["item_ids.0", "item_ids.1"]
    assert [each["object_id"] for each in itself.json()["detail"]["problems"]] == parts["item_ids"]
    assert "Die Inventarnummer Gibt-es-nicht gibt es in dieser Gruppe nicht." in page.text


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"area": "keller"}, "area"),
        ({"name": " "}, "name"),
        ({"number_prefix": "1!"}, "number_prefix"),
        ({"size_options": ["S"]}, "size_options"),
        ({"free_fields": ["farbton"]}, "free_fields"),
        ({"value_options": {"farbton": ["rot"]}}, "value_options"),
    ],
)
def test_a_wrong_entry_of_a_category_names_its_field(
    api: TestClient, changes: dict[str, Any], field: str
) -> None:
    """The prefix has another name on the page, an area without sizes takes none."""
    body = {"area": "instrument", "name": "Blech"} | changes

    assert named(api.post(f"{API}/categories", json=body)) == [field]


def test_the_form_of_a_category_shows_a_refused_prefix(api: TestClient) -> None:
    """Only the prefix is marked, and its help text stays announced (#1264)."""
    page = api.post(
        f"{WEB}/categories", data={"area": "instrument", "name": "Blech", "prefix": "1!"}
    )

    shown = refused_fields(page.text)
    assert list(shown) == ["prefix"]
    assert "beginnt mit einem Buchstaben" in shown["prefix"]


def test_a_wrong_day_of_retiring_and_a_blank_note_name_their_field(
    api: TestClient, tuba: InventoryItem
) -> None:
    """What the routes check themselves."""
    item = f"{API}/items/{tuba.id}"

    assert named(api.post(f"{item}/retire", json={"retired_on": IN_FUTURE})) == ["retired_on"]
    assert named(api.post(f"{item}/events", json={"note": "  "})) == ["note"]


# --- lists, labels and files -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "fields"),
    [
        ("items?area=keller", ["area"]),
        ("sizes?area=instrument", ["area"]),
        ("export?format=pdf", ["format"]),
        ("export?area=keller", ["area"]),
        ("export?category_id=x", ["category_id"]),
        ("export?status=weg&sort=laut", ["status", "sort"]),
    ],
)
def test_a_wrong_filter_names_its_parameter(api: TestClient, path: str, fields: list[str]) -> None:
    """The parameters of a list are fields as well."""
    assert named(api.get(f"{API}/{path}")) == fields


def test_a_wrong_area_of_the_parts_to_choose_names_its_parameter(
    api: TestClient, tuba: InventoryItem
) -> None:
    """The picker of a set has the filters of the list."""
    assert named(api.get(f"{API}/items/{tuba.id}/part-candidates?area=keller")) == ["area"]


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"layout": "Serviette"}, ["layout"]),
        ({"start": 99}, ["start"]),
        ({"area": "keller"}, ["area"]),
        ({"item_ids": [GONE]}, ["item_ids"]),
        ({"q": "Gibt es nicht"}, []),
    ],
)
def test_wrong_labels_name_their_field(
    api: TestClient, tuba: InventoryItem, body: dict[str, Any], fields: list[str]
) -> None:
    """Filters that find nothing together are no single field."""
    assert named(api.post(f"{API}/labels", json=body)) == fields


@pytest.mark.parametrize(
    ("kind", "body", "field"),
    [
        ("location", {"area": "instrument"}, "area"),
        ("location", {"manufacturer": "Beispiel"}, "manufacturer"),
        ("manufacturer", {}, "area"),
        ("manufacturer", {"area": "instrument", "manufacturer": "Beispiel"}, "manufacturer"),
        ("model", {"area": "instrument", "manufacturer": "Beispiel"}, "manufacturer"),
        ("location", {"values": ["x" * 201]}, "values"),
    ],
)
def test_a_wrong_value_list_names_its_field(
    api: TestClient, kind: str, body: dict[str, Any], field: str
) -> None:
    """Area and maker where the kind has none, or the other way round."""
    answer = api.put(f"{API}/value-lists/{kind}", json={"values": []} | body)

    assert named(answer)[0].split(".")[0] == field


@pytest.mark.parametrize(
    ("content", "plan", "field"),
    [
        (b"kein excel", None, "file"),
        (b"", "kein json", "plan"),
        (b"", {"Gibt es nicht": {}}, "plan"),
    ],
)
def test_a_refused_import_names_file_or_plan(
    api: TestClient, content: bytes, plan: Any, field: str
) -> None:
    """An unreadable workbook is the file, a wrong choice of columns the plan."""
    name = "a.xlsx" if content else "a.csv"
    data = {"plan": plan if isinstance(plan, str) else json.dumps(plan)} if plan else {}

    answer = api.post(
        f"{API}/import/analyze",
        data=data,
        files={"file": (name, content or b"Bezeichnung\nTuba\n", "application/x")},
    )

    assert named(answer) == [field]


def test_a_refused_attachment_names_its_field(api: TestClient, tuba: InventoryItem) -> None:
    """The upload itself, and the marks only one kind of file can have."""
    url = f"{API}/items/{tuba.id}/attachments"
    pdf = {"file": ("a.pdf", b"kein PDF", "application/pdf")}
    photo = {"kind": "photo", "purchase_receipt": "true"}
    empty = {"file": ("a.pdf", b"", "application/pdf")}
    # Above ``MAX_UPLOAD_MB`` of the tests, below the limit of the whole request
    large = {"file": ("a.pdf", b"x" * (1024**2 + 1), "application/pdf")}

    assert named(api.post(url, data={"kind": "document"}, files=pdf)) == ["file"]
    assert named(api.post(url, data={"kind": "document"}, files=empty)) == ["file"]
    assert named(api.post(url, data={"kind": "document"}, files=large)) == ["file"]
    assert named(api.post(url, data=photo, files=pdf)) == ["purchase_receipt"]


def test_a_mark_the_kind_cannot_have_names_its_field(api: TestClient, tuba: InventoryItem) -> None:
    """A document is no cover, a photo no invoice."""
    url = f"{API}/items/{tuba.id}/attachments"
    document = api.post(
        url, data={"kind": "document"}, files={"file": ("a.jpg", jpeg_bytes())}
    ).json()
    photo = api.post(url, data={"kind": "photo"}, files={"file": ("a.jpg", jpeg_bytes())}).json()

    assert named(api.patch(f"{url}/{document['id']}", json={"is_cover": True})) == ["is_cover"]
    assert named(api.patch(f"{url}/{photo['id']}", json={"purchase_receipt": True})) == [
        "purchase_receipt"
    ]


def test_a_share_with_an_unknown_group_names_the_group(api: TestClient) -> None:
    """The API names the group, the page shows the message above its form."""
    body = {"recipient_group_id": GONE, "level": "read"}
    message = "Diese Gruppe gibt es in diesem Konto nicht."

    page = api.post(
        f"{WEB}/shares", data={"recipient_id": GONE, "category_id": "all", "level": "read"}
    )

    assert named(api.put(f"{API}/shares", json=body)) == ["recipient_group_id"]
    assert message in page.text


# --- own items, counts and loans ---------------------------------------------------------------


def test_a_report_of_damage_names_photo_and_text(
    api: TestClient, db_session: Session, group: Group, tuba: InventoryItem, editor: User
) -> None:
    """The upload is called ``photo`` there; the page shows the message at its field too."""
    issue(db_session, group, tuba, editor)
    url = f"{API}/mine/{tuba.id}/reports"
    broken = {"photo": ("a.png", b"kein Bild", "image/png")}
    good = {"kind": "damage", "description": "Ventil klemmt"}

    page = api.post(
        f"{WEB}/mine/{tuba.id}/report",
        data={"report_kind": "damage", "description": "Ventil klemmt"},
        files=broken,
    )

    assert named(api.post(url, data=good, files=broken)) == ["photo"]
    assert named(api.post(url, data=good | {"description": "  "})) == ["description"]
    assert "Bitte ein Foto (JPEG, PNG, WebP, HEIC)" in page.text


def test_a_count_names_the_number_and_the_entries(api: TestClient, tuba: InventoryItem) -> None:
    """The scanned number has a longer name in the API; only missing entries are retired."""
    started = api.post(f"{API}/counts", json={"area": "instrument"})
    assert started.status_code == 201, started.text
    count = f"{API}/counts/{started.json()['id']}"

    assert named(api.post(f"{API}/counts", json={"area": "keller"})) == ["area"]
    assert named(api.post(f"{count}/scan", json={"inventory_number": "Z-9"})) == [
        "inventory_number"
    ]
    assert api.post(f"{count}/finish").status_code == 200
    # Closed: about the count in the path, not about what was scanned
    assert named(api.post(f"{count}/scan", json={"inventory_number": "Z-9"}), 409) == []
    assert named(api.post(f"{count}/retire", json={"entry_ids": [GONE]})) == ["entry_ids"]


def batch(api: TestClient, action: str, items: list[dict[str, Any]], **more: Any) -> Any:
    """Sends a batch of loans.

    :param api: Client of the editor.
    :param action: ``issue`` or ``return``.
    :param items: The lines.
    :param more: Shared fields.
    :return: The answer.
    """
    body = {"action": action, "recipient": "Paul Gast", "items": items} | more
    return api.post(f"{API}/loans/batch", json=body)


def test_a_refused_batch_names_the_lines_beside_the_problems(
    api: TestClient, ties: InventoryItem, tuba: InventoryItem
) -> None:
    """``errors`` points at the lines of the request, ``problems`` stays as it was."""
    line = {"item_id": str(ties.id)}

    answer = batch(api, "issue", [{"item_id": str(tuba.id)}, line | {"quantity": 21}, GONE_LINE])

    assert sorted(named(answer)) == ["items.1.quantity", "items.2.item_id"]
    problems = answer.json()["detail"]["problems"]
    assert {problem["object_id"] for problem in problems} == {str(ties.id), GONE}
    assert set(problems[0]) == {"object_id", "label", "error", "reserved"}


def test_a_refused_return_names_the_line(
    api: TestClient, ties: InventoryItem, tuba: InventoryItem
) -> None:
    """More units than are out, and an item that is not out; of two lines the last counts."""
    line = {"item_id": str(ties.id)}
    assert batch(api, "issue", [line | {"quantity": 3}]).status_code == 201

    more = batch(api, "return", [{"item_id": str(tuba.id)}, line | {"quantity": 4}])
    twice = batch(api, "return", [line | {"quantity": 1}, line | {"quantity": 4}])

    assert sorted(named(more)) == ["items.0.item_id", "items.1.quantity"]
    assert named(twice) == ["items.1.quantity"]


def test_what_every_line_shares_is_named_once(
    api: TestClient, ties: InventoryItem, tuba: InventoryItem
) -> None:
    """The recipient stands once in the request, so two refused lines name it once."""
    lines = [{"item_id": str(tuba.id)}, {"item_id": str(ties.id)}]

    answer = batch(api, "issue", lines, due_on=(today() - timedelta(days=3)).isoformat())

    assert named(answer) == ["due_on"]


GONE_LINE = {"item_id": GONE}
