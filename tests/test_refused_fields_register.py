# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the fields that refused entries of the member records name (#1271).

A ``422`` says in ``detail.errors`` which field of the request is wrong, by the name the request
gives it and with the place inside a list (``ids.1``). ``test_refused_fields.py`` keeps the services
and routes complete, this file checks the names against the requests that lead there, also where a
``409`` belongs to one field. The forms of the web interface call some fields differently: they are
checked too, no message may get lost there. People, clubs and amounts are invented.
"""

# ruff: noqa: F811
import io
import json
import uuid
import zipfile
from datetime import date
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from sqlalchemy import select

from tests.fee_run_helpers import Club
from tests.helpers import log_in
from tests.markup import field_names
from tests.test_refused_fields import named
from tests.test_register_fee_runs_api import CHARGES, RUNS, club  # noqa: F401
from tests.test_register_fees import bank_key  # noqa: F401
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.config import Settings
from tutti.models import (
    HonourState,
    RegisterFeeCharge,
    RegisterHonour,
    RegisterPersonHonour,
    User,
    ValueKind,
)
from tutti.modules.mitglieder import fee_charges, honours
from tutti.modules.mitglieder.register_import import photos
from tutti.modules.mitglieder.register_import import service as register_import

API = "/api/v1/g/beispiel/register"
WEB = "/g/beispiel/register"
NOBODY = "00000000-0000-0000-0000-000000000000"
LONG = "x" * 200


def ask(env: Env, method: str, path: str, body: Any = None, **more: Any) -> httpx2.Response:
    """Sends a request to the API of the card index.

    :param env: The test world.
    :param method: HTTP method.
    :param path: Path below ``/register``.
    :param body: JSON body.
    :param more: Further arguments of the client.
    :return: The answer.
    """
    if body is not None:
        more["json"] = body
    return env.client.request(method, f"{API}{path}", headers=env.headers, **more)


def made(env: Env, path: str, body: Any = None) -> Any:
    """Creates something that has to work.

    :param env: The test world.
    :param path: Path below ``/register``.
    :param body: JSON body.
    :return: The JSON of the answer.
    """
    answer = ask(env, "POST", path, body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def form(env: Env, settings: Settings, path: str, **more: Any) -> str:
    """Sends a form of the web interface and shows the page after it.

    :param env: The test world.
    :param settings: Settings of the app, for the login.
    :param path: Path below ``/register``.
    :param more: Further arguments of the client.
    :return: The page.
    """
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)
    answer = env.client.post(f"{WEB}{path}", **more)
    assert answer.status_code == 200, answer.text
    return answer.text


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"kind": "area", "name": " "}, "name"),
        ({"kind": "status", "name": "Neu", "group_id": NOBODY}, "group_id"),
        ({"kind": "area", "name": "Neu", "role_id": NOBODY}, "role_id"),
        ({"kind": "area", "name": "Neu", "reverse_name": "Kind"}, "reverse_name"),
        ({"kind": "area", "name": "Neu", "guardian": True}, "guardian"),
        ({"kind": "area", "name": "Neu", "association_name": "Leiter"}, "association_name"),
        ({"kind": "area", "name": "Neu", "meaning": "active"}, "meaning"),
    ],
)
def test_a_refused_value_of_a_list_names_its_field(
    env: Env, body: dict[str, Any], field: str
) -> None:
    """New and stored values name the same field.

    :param body: The new value.
    :param field: The refused field.
    """
    stored = made(env, "/values", {"kind": body["kind"], "name": "Vorhanden"})
    change = {key: value for key, value in body.items() if key not in ("kind", "name")}

    assert named(ask(env, "POST", "/values", body)) == [field]
    if change:
        assert named(ask(env, "PATCH", f"/values/{stored['id']}", change)) == [field]


def test_a_taken_name_and_an_order_name_their_field(env: Env) -> None:
    """The name is a conflict, a value that stands twice in the order has a place."""
    value = {"kind": "area", "name": "Neu"}
    stored = made(env, "/values", value)["id"]
    order = {"kind": "area", "ids": [stored, stored]}

    assert named(ask(env, "POST", "/values", value), 409) == ["name"]
    assert named(ask(env, "PUT", "/values/order", order)) == ["ids.1"]


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"kind": "area", "name": " "}, "name"),
        ({"kind": "function", "name": "Neu", "association_name": LONG}, "association_name"),
        ({"kind": "relation", "name": "Neu", "reverse_name": LONG}, "reverse_name"),
    ],
)
def test_the_form_of_a_value_shows_the_message_at_its_field(
    env: Env, settings: Settings, data: dict[str, str], field: str
) -> None:
    """The dialog of the lists has the same names.

    :param settings: Settings of the app.
    :param data: The form.
    :param field: The refused field.
    """
    page = form(env, settings, "/values", data=data)

    assert f'data-field="{field}"' in page
    assert field in field_names(page)


def test_an_own_field_names_the_choice(env: Env, settings: Settings) -> None:
    """The choices have places; in the form they are one text."""
    body = {"name": "Größe", "kind": "choice", "choices": ["S", "M", "S"]}
    stored = made(env, "/fields", body | {"choices": ["S", "M"]})["id"]
    longer = {"choices": ["S", LONG]}
    page = form(env, settings, "/fields", data=body | {"name": "Neu", "choices": "S\nM\nS"})

    assert named(ask(env, "POST", "/fields", body | {"name": "Neu"})) == ["choices.2"]
    assert named(ask(env, "PATCH", f"/fields/{stored}", longer)) == ["choices.1"]
    assert named(ask(env, "PUT", "/fields/order", {"ids": [stored, stored]})) == ["ids.1"]
    assert 'data-field="choices"' in page


def test_a_value_of_an_own_field_names_the_field(env: Env) -> None:
    """The request has the values by the id of their field."""
    anna = env.person("1", "Anna", "Treu")
    number = made(env, "/fields", {"name": "Spind", "kind": "number"})["id"]
    day = made(env, "/fields", {"name": "Prüfung", "kind": "date"})["id"]

    for field, value in ((number, "drei"), (day, "gestern"), (day, "0001-01-01")):
        answer = ask(env, "PUT", f"/people/{anna.id}/fields", {"values": {field: value}})
        assert named(answer) == [f"values.{field}"]


def test_a_selection_of_honours_names_its_place(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Twice the same, nothing to get in that year, an honour nobody may be given any more.

    :param monkeypatch: Lets a pair count as due.
    """
    anna, berta = env.person("1", "Anna", "Treu"), env.person("2", "Berta", "Bunt")
    honour = made(env, "/honour-catalog", {"name": "Nadel"})["id"]
    pairs = [{"person_id": str(each.id), "honour_id": honour} for each in (anna, berta)]
    award = {"year": 2020, "awarded_on": "2020-05-01"}
    order = {"ids": [honour, honour]}

    assert named(ask(env, "PUT", "/honour-catalog/order", order)) == ["ids.1"]
    for path, body in (("/honours/plan", {"year": 2020}), ("/honours/award", award)):
        twice = body | {"items": [*pairs, pairs[0]]}
        assert named(ask(env, "POST", path, twice)) == ["items.2"]
        assert named(ask(env, "POST", path, body | {"items": pairs}), 409) == ["items.0"]

    ask(env, "PATCH", f"/honour-catalog/{honour}", {"archived": True})
    row = env.db.get_one(RegisterHonour, uuid.UUID(honour))
    due = [SimpleNamespace(person=each, honour=row) for each in (anna, berta)]
    monkeypatch.setattr(honours, "due_honours", lambda *_: SimpleNamespace(due=due))
    for path, body in (("/honours/plan", {"year": 2020}), ("/honours/award", award)):
        answer = ask(env, "POST", path, body | {"items": pairs})
        assert named(answer, 409) == ["items.0.honour_id"]


def test_taking_back_plans_names_the_entry(env: Env) -> None:
    """An awarded honour stays, wherever it stands in the selection."""
    anna = env.person("1", "Anna", "Treu")
    entries = []
    for name, state in (("Nadel", HonourState.PLANNED), ("Urkunde", HonourState.AWARDED)):
        honour = made(env, "/honour-catalog", {"name": name})["id"]
        when = {"year": 2020} if state == HonourState.PLANNED else {"awarded_on": "2020-05-01"}
        body = {"honour_id": honour, "state": state.value} | when
        entries.append(made(env, f"/people/{anna.id}/honours", body)["id"])
    twice = {"entry_ids": [entries[0], entries[0]]}

    assert named(ask(env, "POST", "/honours/unplan", twice)) == ["entry_ids.1"]
    assert named(ask(env, "POST", "/honours/unplan", {"entry_ids": entries}), 409) == [
        "entry_ids.1"
    ]
    assert len(env.db.scalars(select(RegisterPersonHonour)).all()) == 2


def test_certificate_and_proof_name_the_file(env: Env, settings: Settings) -> None:
    """The upload is ``file`` in the API; the forms call it by what it is."""
    anna = env.person("1", "Anna", "Treu")
    honour = made(env, "/honour-catalog", {"name": "Nadel"})["id"]
    planned = {"honour_id": honour, "state": "planned", "year": 2020}
    entry = made(env, f"/people/{anna.id}/honours", planned)["id"]
    kind = str(env.value(ValueKind.QUALIFICATION, "Erste Hilfe").id)
    course = {"kind_value_id": kind, "obtained_on": "2020-05-01"}
    proof = made(env, f"/people/{anna.id}/qualifications", course)["id"]
    second = made(env, "/honour-catalog", {"name": "Urkunde"})["id"]
    broken = ("x.pdf", b"kein pdf", "application/pdf")

    for path in (f"honours/{entry}/certificate", f"qualifications/{proof}/proof"):
        answer = ask(env, "POST", f"/people/{anna.id}/{path}", files={"file": broken})
        assert named(answer) == ["file"]
    for path, data, field in (
        ("honours", planned | {"honour_id": second, "year": "2020"}, "certificate"),
        ("qualifications", course, "proof"),
    ):
        page = form(env, settings, f"/people/{anna.id}/{path}", data=data, files={field: broken})
        assert f'data-field="{field}"' in page


def test_a_refused_relation_names_its_field(env: Env, settings: Settings) -> None:
    """The kind and the other person; the form has one select for the kind and its side."""
    anna, berta = env.person("1", "Anna", "Treu"), env.person("2", "Berta", "Bunt")
    kind = made(env, "/values", {"kind": "relation", "name": "Patin"})["id"]
    path = f"/people/{anna.id}/relations"
    body = {"kind_id": kind, "other_id": str(berta.id)}
    made(env, path, body)

    assert named(ask(env, "POST", path, body), 409) == ["other_id"]
    ask(env, "PATCH", f"/values/{kind}", {"archived": True})
    env.db.expire_all()
    carla = env.person("3", "Carla", "Klar")
    # An archived kind is a conflict in the API
    assert named(ask(env, "POST", path, body | {"other_id": str(carla.id)}), 409) == ["kind_id"]
    page = form(env, settings, path, data={"kind": f"{kind}:name", "other_id": str(carla.id)})
    assert 'data-field="kind"' in page


def test_a_login_that_cannot_be_linked_names_its_field(env: Env) -> None:
    """A login has only one person."""
    anna, berta = env.person("1", "Anna", "Treu"), env.person("2", "Berta", "Bunt")
    login = env.membership.user
    body = {"user_id": str(login.id)}
    assert ask(env, "PUT", f"/people/{anna.id}/user", body).status_code == 200

    assert named(ask(env, "PUT", f"/people/{berta.id}/user", body), 409) == ["user_id"]


def test_deleting_names_what_is_unknown_elsewhere(env: Env) -> None:
    """``remove`` is a list in the query."""
    anna = env.person("1", "Anna", "Treu")
    wrong = "?remove=helpers&remove=alles"

    assert named(ask(env, "DELETE", f"/people/{anna.id}{wrong}")) == ["remove.1"]


def test_a_blank_note_and_a_wrong_photo_name_their_field(env: Env) -> None:
    """Both only have the one field."""
    anna = env.person("1", "Anna", "Treu")
    photo = {"file": ("x.jpg", b"kein bild", "image/jpeg")}

    assert named(ask(env, "POST", f"/people/{anna.id}/events", {"note": "  "})) == ["note"]
    assert named(ask(env, "POST", f"/people/{anna.id}/photo", files=photo)) == ["file"]


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ("birthdays?starts_on=0999-01-01", "starts_on"),
        ("birthdays?on=0999-01-01", "on"),
        ("anniversaries?on=0999-01-01", "on"),
        ("round_birthdays?year=1899", "year"),
        ("round_birthdays?on=0999-01-01", "on"),
    ],
)
def test_a_list_names_the_day_that_is_out_of_reach(env: Env, query: str, field: str) -> None:
    """Without a first day the period comes from the reference day.

    :param query: Kind and parameters.
    :param field: The parameter that was sent.
    """
    assert named(ask(env, "GET", f"/lists/{query}")) == [field]


def charges_of(env: Env, club: Club, *names: str) -> list[str]:
    """Closes a run and returns its charges.

    :param env: The test world.
    :param club: The club.
    :param names: First names of the people; none of them pays by direct debit.
    :return: The ids of the charges, in the order of the names.
    """
    kind = club.kind()
    for name in names:
        club.assign(club.person(name), kind)
    club.closed(kind)
    club.db.commit()
    rows = {
        row.payer_name.split()[0]: str(row.id) for row in env.db.scalars(select(RegisterFeeCharge))
    }
    return [rows[name] for name in names]


def test_a_payment_names_the_charge_that_is_not_open(env: Env, club: Club) -> None:
    """One of several was paid already."""
    anna, bernd = charges_of(env, club, "Anna", "Bernd")
    path = f"{CHARGES}/payments".removeprefix(API)
    paid = {"paid_on": "2027-02-26", "method": "cash"}
    made(env, path, paid | {"fee_charge_ids": [bernd]})

    assert named(ask(env, "POST", path, paid | {"fee_charge_ids": [anna, bernd]}), 409) == [
        "fee_charge_ids.1"
    ]


def test_a_payment_names_the_transaction_that_does_not_fit(
    env: Env, club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The amount is another one; ``test_register_fee_charges.py`` has the used one.

    :param monkeypatch: Stands in for the bookkeeping.
    """
    (anna,) = charges_of(env, club, "Anna")
    path = f"{CHARGES}/payments".removeprefix(API)
    payment = SimpleNamespace(id=uuid.uuid4(), booked_on=date(2027, 2, 26), amount=29)
    monkeypatch.setattr(fee_charges, "incoming_payments", lambda *_, **_more: [payment])
    body = {"fee_charge_ids": [anna], "bank_transaction_id": str(payment.id)}

    assert named(ask(env, "POST", path, body)) == ["bank_transaction_id"]


def test_collecting_names_its_switch(env: Env, club: Club) -> None:
    """Whoever pays by transfer has no account to collect from."""
    (anna,) = charges_of(env, club, "Anna")
    path = f"{CHARGES}/{anna}".removeprefix(API)

    assert named(ask(env, "PATCH", path, {"to_collect": True}), 409) == ["to_collect"]


def test_a_run_without_a_kind_names_the_kinds(env: Env, club: Club) -> None:
    """The draft and its change."""
    kind = club.kind()
    club.db.commit()
    body = {"title": "Beiträge", "ends_on": "2027-03-31", "collect_on": "2027-04-01"}
    path = RUNS.removeprefix(API)
    draft = made(env, path, body | {"fee_kind_ids": [str(kind.id)]})["id"]

    assert named(ask(env, "POST", path, body | {"fee_kind_ids": []})) == ["fee_kind_ids"]
    assert named(ask(env, "PATCH", f"{path}/{draft}", {"fee_kind_ids": []})) == ["fee_kind_ids"]


def test_the_due_days_of_a_run_are_starts_on_and_ends_on(env: Env, club: Club) -> None:
    """A refusal names the day as the request does, the form of the page has other names (#1285)."""
    kind = club.kind()
    club.db.commit()
    path = RUNS.removeprefix(API)
    body = {
        "title": "Beiträge",
        "ends_on": "2027-03-31",
        "collect_on": "2027-04-01",
        "fee_kind_ids": [str(kind.id)],
    }
    draft = made(env, path, body)
    assert (draft["starts_on"], draft["ends_on"]) == ("2027-01-01", "2027-03-31")
    changed = f"{path}/{draft['id']}"

    assert named(ask(env, "POST", path, body | {"starts_on": "2027-04-01"})) == ["ends_on"]
    assert named(ask(env, "POST", path, body | {"starts_on": "2026-01-01"})) == ["starts_on"]
    assert named(ask(env, "PATCH", changed, {"starts_on": "2027-04-01"})) == ["ends_on"]
    assert named(ask(env, "PATCH", changed, {"ends_on": "0027-03-31"})) == ["ends_on"]
    # An app that still sends the old name is told so, nothing is ignored
    old_name = ask(env, "PATCH", changed, {"due_to": "2027-02-28"})
    assert old_name.status_code == 422
    assert [each["field"] for each in old_name.json()["detail"]["errors"]] == ["due_to"]
    assert ask(env, "GET", changed).json()["ends_on"] == "2027-03-31"


def sent(env: Env, files: list[tuple[str, bytes]], options: Any = None) -> httpx2.Response:
    """Sends files to the first step of the import.

    :param env: The test world.
    :param files: Name and content of each.
    :param options: The choices.
    :return: The answer.
    """
    uploads = [("files", (name, content, "text/csv")) for name, content in files]
    data = {} if options is None else {"options": json.dumps(options)}
    return ask(env, "POST", "/import/analyze", files=uploads, data=data)


def test_a_refused_import_names_file_or_choice(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Files have places, the choices are JSON in one field of the form.

    :param monkeypatch: Sets lower limits.
    """
    good = ("Aktive.csv", b"Nummer,Vorname,Name\r\n1,Anna,Treu\r\n")
    broken = ("Liste.xlsx", b"keine tabelle")
    sheet = next(iter(sent(env, [good]).json()["sheets"]))["name"]
    column = {"columns": {sheet: {"Vorname": "unsinn"}}}
    role = {"columns": {sheet: {"0": "unsinn"}}}

    assert named(sent(env, [good, broken])) == ["files.1"]
    assert named(sent(env, [good], {"columns": {"Nichts": {}}})) == ["options.columns.Nichts"]
    assert named(sent(env, [good], column)) == [f"options.columns.{sheet}.Vorname"]
    assert named(sent(env, [good], role)) == [f"options.columns.{sheet}.0"]
    assert named(sent(env, [good], {"unbekannt": 1})) == ["options.unbekannt"]
    monkeypatch.setattr(register_import, "MAX_FILES", 1)
    assert named(sent(env, [good, good])) == ["files"]


def test_refused_photos_of_an_import_name_the_file(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive is the only file, whatever is wrong with it.

    :param monkeypatch: Sets a lower limit.
    """
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("1.jpg", b"kein bild")
    many = {"file": ("fotos.zip", packed.getvalue(), "application/zip")}
    broken = {"file": ("fotos.zip", b"kein zip", "application/zip")}

    assert named(ask(env, "POST", "/import/photos", files=broken)) == ["file"]
    monkeypatch.setattr(photos, "MAX_PHOTOS", 0)
    assert named(ask(env, "POST", "/import/photos", files=many)) == ["file"]
