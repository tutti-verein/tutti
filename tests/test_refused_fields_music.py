# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that refusals of the sheet music, the loans and the import name their field (#1271).

Wrong requests go to the API and the path of the field is compared. The forms of the web read the
same errors: a message whose field has no place of its own on the page still has to be shown. That
no refusal of these modules is left out is checked by ``test_refused_fields.py`` in the source.
All people, groups and pieces are invented.
"""

# ruff: noqa: F811
import json
import uuid
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    make_group,
    make_inventory_item,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_forscore_sync import STADT, backup
from tests.test_import_review import prepared  # noqa: F401
from tests.test_refused_fields import named
from tests.test_score_files import instrument_named, make_pdf
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.loans import batch_routes
from tutti.loans.many import SharedDataError
from tutti.loans.service import LoanError, write_off_loan
from tutti.loans.slip import MAX_LINES
from tutti.loans.terms import MAX_LENGTH
from tutti.models import Group, InventoryItem, Loan, Role, ScoreSet, User
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.noten.setlists import recordings, templates
from tutti.modules.noten.setlists.service import InvalidEntryError

WEB = "/g/beispiel"
API = f"/api/v1{WEB}"
ITEM = "inventar.item"
GONE = str(uuid.uuid4())


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group, named like the library of the forScore backup.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    created = make_group(db_session, "beispiel", STADT)
    created.enabled_modules = ["noten", "import", "inventar"]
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
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Beispielmarsch")


@pytest.fixture
def ties(db_session: Session, group: Group) -> InventoryItem:
    """Creates a stock of 20 ties.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Krawatte", area="clothing", quantity=20)


# --- sheet music -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        ("scores", {"title": "  "}, "title"),
        ("setlist-types", {"name": " "}, "name"),
        ("scores/labels", {"score_set_ids": [GONE]}, "score_set_ids"),
        ("scores/labels", {"score_set_ids": [GONE], "start": 99}, "start"),
    ],
)
def test_a_wrong_entry_of_the_music_names_its_field(
    api: TestClient, path: str, body: dict[str, Any], field: str
) -> None:
    """A score set, a type and labels are refused at the field of the request."""
    assert named(api.post(f"{API}/{path}", json=body)) == [field]


def test_labels_of_filters_that_find_nothing_name_no_field(api: TestClient) -> None:
    """The filters find nothing only together, so none of them is the wrong one."""
    assert named(api.post(f"{API}/scores/labels", json={"q": "Gibt es nicht"})) == []


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [("comments", {"body": "  "}, "body"), ("events", {"note": "  "}, "note")],
)
def test_a_blank_text_on_a_score_set_names_its_field(
    api: TestClient, score_set: ScoreSet, path: str, body: dict[str, Any], field: str
) -> None:
    """A comment and a correction need a text."""
    assert named(api.post(f"{API}/scores/{score_set.id}/{path}", json=body)) == [field]


def test_a_refused_file_names_the_upload(api: TestClient, score_set: ScoreSet) -> None:
    """A file that is no PDF (422) and one that is there already (409) are both ``file``."""
    url = f"{API}/scores/{score_set.id}/files"
    pdf = make_pdf(1)

    broken = api.post(url, files={"file": ("a.pdf", b"kein PDF", "application/pdf")})
    first = api.post(url, files={"file": ("a.pdf", pdf, "application/pdf")})
    again = api.post(url, files={"file": ("b.pdf", pdf, "application/pdf")})

    assert named(broken) == ["file"]
    assert first.status_code == 201, first.text
    assert named(again, 409) == ["file"]


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ({"instrument_id": GONE}, "lines.1.instrument_id"),
        ({}, "lines.1.instrument_id"),
    ],
    ids=["unknown", "twice"],
)
def test_a_wrong_line_of_the_lineup_names_its_place(
    api: TestClient,
    db_session: Session,
    score_set: ScoreSet,
    line: dict[str, Any],
    field: str,
) -> None:
    """The second line is refused at the second place."""
    clarinet = {"instrument_id": str(instrument_named(db_session, "Klarinette").id)}
    url = f"{API}/scores/{score_set.id}"
    body = {"lines": [clarinet, clarinet | line], **seen(api, url, {})}

    assert named(api.put(f"{url}/lineup", json=body)) == [field]


def entry(score_set: ScoreSet | str) -> dict[str, Any]:
    """Builds the line of a piece.

    :param score_set: The score set or its id.
    :return: The entry of the request.
    """
    return {"kind": "piece", "score_set_id": str(getattr(score_set, "id", score_set))}


@pytest.mark.parametrize(
    ("second", "field"),
    [
        ({"kind": "heading", "text": " "}, "entries.1.text"),
        ({"kind": "piece"}, "entries.1.score_set_id"),
        (entry(GONE), "entries.1.score_set_id"),
    ],
    ids=["heading", "none", "unknown"],
)
def test_a_wrong_entry_of_a_setlist_names_its_place(
    api: TestClient,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    second: dict[str, Any],
    field: str,
) -> None:
    """Creating and changing a setlist name the same place among the entries sent."""
    fields = {"name": "Konzert", "kind": "event", "entries": [entry(score_set), second]}
    url = f"{API}/setlists/{make_setlist(db_session, group).id}"

    assert named(api.post(f"{API}/setlists", json=fields)) == [field]
    assert named(api.put(url, json=fields | seen(api, url, {}))) == [field]


def test_a_piece_twice_in_a_folder_names_the_second(api: TestClient, score_set: ScoreSet) -> None:
    """The heading before counts: the place is the one in the request."""
    entries = [entry(score_set), {"kind": "heading", "text": "Zugaben"}, entry(score_set)]
    body = {"name": "Mappe", "kind": "repertoire", "entries": entries}

    assert named(api.post(f"{API}/setlists", json=body)) == ["entries.2.score_set_id"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"type_id": GONE}, "type_id"),
        ({"template_id": GONE}, "template_id"),
        ({"template_id": GONE, "entries": []}, "template_id"),
        ({"kind": "repertoire", "recordings": [{"url": "https://example.org/a"}]}, "recordings"),
        (
            {"recordings": [{"url": "https://example.org/a"}, {"url": "ftp://example.org"}]},
            "recordings.1.url",
        ),
    ],
)
def test_wrong_details_of_a_setlist_name_their_field(
    api: TestClient, changes: dict[str, Any], field: str
) -> None:
    """Type, template and recordings, checked after or with the model."""
    body = {"name": "Konzert", "kind": "event"} | changes

    assert named(api.post(f"{API}/setlists", json=body)) == [field]


def test_a_recording_in_a_bare_list_names_its_line(
    api: TestClient, db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The body is the list: the model and the service name the line, a folder no field."""
    url = f"{API}/setlists/{make_setlist(db_session, group).id}/recordings"
    folder = api.post(f"{API}/setlists", json={"name": "Mappe", "kind": "repertoire"}).json()
    good = {"url": "https://example.org/a"}
    long = good | {"label": "Zugabe"}

    assert named(api.put(url, json=[good, {"url": "ftp://example.org"}])) == ["1.url"]
    assert named(api.put(f"{API}/setlists/{folder['id']}/recordings", json=[good])) == []
    # The model lets nothing through that the service refuses in a line, so its limit is lowered
    monkeypatch.setattr(recordings, "MAX_LABEL_LENGTH", 3)
    assert named(api.put(url, json=[good, long])) == ["1.label"]
    body = {"name": "Konzert", "kind": "event", "recordings": [good, long]}
    assert named(api.post(f"{API}/setlists", json=body)) == ["recordings.1.label"]


def test_a_template_of_the_other_kind_names_its_field(
    api: TestClient, db_session: Session, group: Group
) -> None:
    """A template of a setlist starts no folder; its name is refused at ``name``."""
    setlist = make_setlist(db_session, group)
    add_heading_entry(db_session, setlist, "Teil 1")
    url = f"{API}/setlists/{setlist.id}/template"
    saved = api.post(url, json={"name": "Konzert"})
    assert saved.status_code == 201, saved.text
    folder = {"name": "Mappe", "kind": "repertoire", "template_id": saved.json()["id"]}

    assert named(api.post(f"{API}/setlists", json=folder)) == ["template_id"]
    assert named(api.post(url, json={"name": "konzert"}), 409) == ["name"]
    assert named(api.post(url, json={"name": "  "})) == ["name"]


def test_a_setlist_that_becomes_a_folder_names_the_kind(
    api: TestClient, db_session: Session, group: Group
) -> None:
    """The kind is fixed once the setlist exists."""
    url = f"{API}/setlists/{make_setlist(db_session, group).id}"
    body = {"name": "Mappe", "kind": "repertoire", **seen(api, url, {})}

    assert named(api.put(url, json=body)) == ["kind"]


def test_a_piece_that_vanished_while_copying_names_no_field(
    api: TestClient,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The copy takes the entries of the original, its request has none to point at."""
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, score_set)

    def gone(*_args: Any, **_values: Any) -> None:
        """Acts as if the piece was deleted a moment ago.

        :raises InvalidEntryError: Always.
        """
        raise InvalidEntryError("Weg", "entries.0.score_set_id")

    monkeypatch.setattr(templates, "replace_entries", gone)

    assert named(api.post(f"{API}/setlists/{setlist.id}/copy", json={})) == []


@pytest.mark.parametrize(
    ("content", "mapping", "field"),
    [
        (b"kein excel", None, "file"),
        (b"", "kein json", "mapping"),
        (b"", {"unbekannt": 0}, "mapping"),
        (b"", {"title": "Gibt es nicht"}, "mapping"),
    ],
)
def test_a_refused_stock_import_names_file_or_mapping(
    api: TestClient, content: bytes, mapping: Any, field: str
) -> None:
    """An unreadable table is the file, a wrong column the mapping."""
    name = "a.xlsx" if content else "a.csv"
    data = {"mapping": mapping if isinstance(mapping, str) else json.dumps(mapping)}

    answer = api.post(
        f"{API}/stock-import",
        data=data if mapping else {},
        files={"file": (name, content or b"Titel\nA\n", "application/x")},
    )

    assert named(answer) == [field]


def test_the_comparison_with_forscore_names_its_field(
    api: TestClient, db_session: Session, score_set: ScoreSet
) -> None:
    """A broken file, an unknown library, a foreign setlist and a foreign score set."""
    url = f"{API}/forscore-sync"
    foreign = make_score_set(db_session, make_group(db_session, "fremd", "Fremd"), "Marsch")
    broken = api.post(f"{url}/read", files={"file": ("a.4sb", b"nichts", "application/x")})
    read = api.post(f"{url}/read", files={"file": ("a.4sb", backup(), "application/x")}).json()
    body = {"source": read["source"], "library": STADT, "setlists": [0]}
    key = api.post(url, json=body).json()["works"][0]["key"]
    decisions = {key: {"score_set_id": str(foreign.id)}}

    assert named(broken) == ["file"]
    assert named(api.post(url, json=body | {"library": "Gibt es nicht"})) == ["library"]
    assert named(api.post(url, json=body | {"setlists": [0, 1]})) == ["setlists.1"]
    assert named(api.post(url, json=body | {"decisions": decisions})) == [
        f"decisions.{key}.score_set_id"
    ]


# --- loans -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"quantity": 21}, "quantity"),
        ({"recipient": " "}, "recipient"),
        ({"register_person_id": GONE}, "register_person_id"),
        ({"condition": "Knopf fehlt"}, "condition"),
    ],
)
def test_a_refused_loan_names_its_field(
    api: TestClient, ties: InventoryItem, changes: dict[str, Any], field: str
) -> None:
    """The route for every kind of object and the one of the inventory name the same field."""
    body = {"recipient": "Frieda Muster"} | changes
    item = {"kind": ITEM, "object_id": str(ties.id)}

    assert named(api.post(f"{API}/loans", json=item | body)) == [field]
    assert named(api.post(f"{API}/inventory/items/{ties.id}/loans", json=body)) == [field]


def lent(api: TestClient, kind: str, object_id: uuid.UUID, units: int = 1) -> str:
    """Lends something.

    :param api: Client of the editor.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param units: Units of a stock.
    :return: Id of the loan.
    """
    body = {"kind": kind, "object_id": str(object_id), "recipient": "Paul Gast", "quantity": units}
    answer = api.post(f"{API}/loans", json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def test_a_refused_return_or_loss_names_the_units(
    api: TestClient, ties: InventoryItem, score_set: ScoreSet
) -> None:
    """More units than are out; that a single object is no stock is about the loan itself."""
    stock = f"{API}/loans/{lent(api, ITEM, ties.id, 3)}"
    single = f"{API}/loans/{lent(api, 'noten.score_set', score_set.id)}"

    assert named(api.post(f"{stock}/return", json={"quantity": 4})) == ["quantity"]
    assert named(api.post(f"{stock}/write-off", json={"quantity": 4})) == ["quantity"]
    assert named(api.post(f"{single}/write-off", json={}), 422) == []


def test_a_loss_the_stock_refuses_names_the_units_unless_the_item_is_gone(
    api: TestClient, db_session: Session, group: Group, editor: User, ties: InventoryItem
) -> None:
    """Fewer units than lost are about the quantity, a deleted item is not."""
    loan_id = lent(api, ITEM, ties.id, 3)
    ties.quantity = 1
    db_session.commit()

    assert named(api.post(f"{API}/loans/{loan_id}/write-off", json={})) == ["quantity"]

    # Deleted between the check of the right and the write, so the right is not asked for again
    loan = db_session.get_one(Loan, uuid.UUID(loan_id))
    ctx = load_group_context(group.slug, editor, db_session)
    db_session.execute(delete(InventoryItem).where(InventoryItem.id == ties.id))
    with pytest.raises(LoanError, match="nicht mehr") as refused:
        write_off_loan(db_session, ctx, replace(LOAN_KIND, may_write_off=None), loan)
    assert refused.value.field is None


def test_a_refused_batch_names_the_lines_beside_the_problems(
    api: TestClient, ties: InventoryItem, score_set: ScoreSet
) -> None:
    """``errors`` points at the lines of the request, ``problems`` stays as it was."""
    body = {
        "kind": ITEM,
        "recipient": "Paul Gast",
        "items": [
            {"object_id": str(ties.id), "quantity": 21},
            {"object_id": GONE},
        ],
    }

    answer = api.post(f"{API}/loans/batch", json=body)

    assert sorted(named(answer)) == ["items.0.quantity", "items.1.object_id"]
    problems = answer.json()["detail"]["problems"]
    assert {problem["object_id"] for problem in problems} == {str(ties.id), GONE}


def test_an_unknown_member_of_a_batch_names_the_membership(
    api: TestClient, ties: InventoryItem
) -> None:
    """The name of the request, not the one of the service."""
    body = {"kind": ITEM, "membership_id": GONE, "items": [{"object_id": str(ties.id)}]}

    assert named(api.post(f"{API}/loans/batch", json=body)) == ["membership_id"]


def test_a_refused_handover_names_its_line(api: TestClient, ties: InventoryItem) -> None:
    """The line with too many units, or the list when nothing of it is open."""
    loan = lent(api, ITEM, ties.id, 3)
    url = f"{API}/loans/{loan}/handover"
    other = {"loan_id": GONE}

    wrong = api.post(url, json={"lines": [other, {"loan_id": loan, "quantity": 4}]})

    assert named(wrong) == ["lines.1.quantity"]
    assert named(api.post(url, json={"lines": []})) == ["lines"]
    assert named(api.post(url, json={"lines": [other]})) == ["lines"]
    assert named(api.post(url, json={"lines": [other] * (MAX_LINES + 1)})) == ["lines"]


def test_loan_terms_that_are_too_long_name_the_text(api: TestClient) -> None:
    """The text of a scope is the only field."""
    scope = api.get(f"{API}/loan-terms").json()[0]["key"]

    answer = api.put(f"{API}/loan-terms/{scope}", json={"text": "a" * (MAX_LENGTH + 1)})

    assert named(answer) == ["text"]


# --- import ----------------------------------------------------------------------------------


def test_the_second_file_of_an_upload_names_its_place(api: TestClient) -> None:
    """The first file is fine, the second is no PDF."""
    files = [
        ("files", ("a.pdf", make_pdf(1), "application/pdf")),
        ("files", ("b.pdf", b"kein PDF", "application/pdf")),
    ]

    assert named(api.post(f"{API}/imports", files=files)) == ["files.1"]


def test_a_taken_archive_number_names_its_field(
    api: TestClient, db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    """A new score set and a changed one say the same."""
    score_set.archive_number = "A-1"
    other = make_score_set(db_session, group, "Beispielwalzer")
    db_session.commit()
    detail = api.get(f"{API}/scores/{other.id}").json()
    taken = {"title": "Beispielwalzer", "archive_number": "A-1"}

    assert named(api.post(f"{API}/scores", json=taken), 409) == ["archive_number"]
    changed = taken | {"version": detail["version"]}
    assert named(api.put(f"{API}/scores/{other.id}", json=changed), 409) == ["archive_number"]


def test_a_refused_confirmation_names_its_field(
    api: TestClient, db_session: Session, score_set: ScoreSet, prepared: Any
) -> None:
    """Places count the parts as sent, a discarded one before included."""
    url = f"{API}/imports/{prepared().id}/confirm"
    good = {"instrument_id": str(instrument_named(db_session, "Tuba").id), "pages": [1]}
    left_out = {"pages": [2], "discard": True}
    score_set.archive_number = "A-1"
    db_session.commit()

    def refused(status: int = 422, **changes: Any) -> list[str]:
        """Sends a confirmation with something wrong.

        :param status: Expected status.
        :param changes: What differs from a good one.
        :return: Paths of the fields named.
        """
        return named(api.post(url, json={"title": "Marsch", "parts": [good]} | changes), status)

    assert refused(title=" ") == ["title"]
    assert refused(parts=[left_out]) == ["parts"]
    assert refused(parts=[left_out, {"pages": [1]}]) == ["parts.1.instrument_id"]
    assert refused(parts=[left_out, good | {"pages": []}]) == ["parts.1.pages"]
    assert refused(parts=[good | {"pages": [99]}]) == ["parts.0.pages"]
    assert refused(parts=[good, good | {"part": "2"}]) == ["parts.1.pages"]
    assert refused(piece_id=GONE) == ["piece_id"]
    assert refused(target_score_set_id=GONE) == ["target_score_set_id"]
    assert refused(409, archive_number="A-1") == ["archive_number"]


# --- forms -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"quantity": "21"}, "nur noch 20"),
        ({"recipient": " "}, "Bitte angeben, wer es bekommt."),
        ({"condition": "Knopf fehlt"}, "Unbekannter Zustand"),
    ],
)
def test_the_loan_form_shows_the_message_on_top_and_at_its_field(
    api: TestClient, ties: InventoryItem, changes: dict[str, str], text: str
) -> None:
    """Units, recipient and condition; ``modal-retry.js`` takes the one on top away."""
    form = {"kind": ITEM, "object_id": str(ties.id), "recipient": "Frieda Muster"} | changes

    page = api.post(f"{WEB}/loans", data=form)

    (field,) = changes
    assert page.status_code == 422
    assert page.text.count(text) == 2
    assert f'data-nw-refusal="{field}-error"' in page.text
    shown = refused_fields(page.text)
    assert list(shown) == [field]
    assert text in shown[field]


def test_the_return_forms_show_a_message_without_a_place(
    api: TestClient, ties: InventoryItem
) -> None:
    """Too many units and an unknown condition, on the return and on the handover page."""
    loan = lent(api, ITEM, ties.id, 3)
    row = {"row": [loan], "take": [loan], "condition": ["Knopf fehlt"]}

    units = api.post(f"{WEB}/loans/{loan}/return", data={"quantity": "4"})
    condition = api.post(f"{WEB}/loans/{loan}/return", data={"condition": "Knopf fehlt"})
    handover = api.post(f"{WEB}/loans/{loan}/handover", data=row)

    assert [page.status_code for page in (units, condition, handover)] == [422] * 3
    assert "Es sind nur 3 Einheiten ausgegeben." in units.text
    assert "Unbekannter Zustand" in condition.text
    assert "Unbekannter Zustand" in handover.text


def test_the_form_for_several_shows_a_gone_member_at_the_recipient(
    api: TestClient, ties: InventoryItem, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page has no field ``membership_id``; the message stands where the member stood."""
    form = {"kind": ITEM, "step": "confirm", "object_id": [str(ties.id)], "recipient": "Paul"}

    def gone(*_args: Any, **_values: Any) -> None:
        """Acts as if the member left between showing and saving the page.

        :raises SharedDataError: Always.
        """
        raise SharedDataError("Mitglied fort", "membership_id")

    monkeypatch.setattr(batch_routes, "issue_many", gone)

    page = api.post(f"{WEB}/loans/batch", data=form)

    assert page.status_code == 422
    note = '<div class="invalid-feedback d-block" id="recipient-error">Mitglied fort</div>'
    assert note in page.text


def test_the_scan_page_shows_a_message_without_a_place(
    api: TestClient, ties: InventoryItem
) -> None:
    """The scan page of the inventory shows the errors of the loans the same way."""
    form = {
        "mode": "issue",
        "step": "confirm",
        "item": [str(ties.id)],
        "line_quantity": ["viele"],
        "recipient": "Paul Gast",
    }

    page = api.post(f"{WEB}/inventory/scan", data=form)

    assert page.status_code == 422
    assert "Die Menge muss eine ganze Zahl sein." in page.text
