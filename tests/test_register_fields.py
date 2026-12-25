# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the custom fields of the card index (#716, part A): definitions, values and visibility.

Covers ``/api/v1/g/{slug}/register/fields``, the values of a person (``PUT …/people/{id}/fields``),
the list filter, the admin page and the modal on the sheet, and the service ``fields.py``. The rule
that matters: a field with the visibility ``bearbeiten`` does not exist for a reader who only holds
``mitglieder.lesen``, not in the list of fields, on the sheet, in the list filter, in the export,
and not on "Meine Daten". All people are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.config import Settings
from tutti.date_limits import any_day
from tutti.groups.roles import COMMITTEE_KEY
from tutti.groups.table_export import restrict
from tutti.models import (
    FieldKind,
    FieldVisibility,
    ObjectEvent,
    RegisterField,
    RegisterFieldValue,
    Role,
)
from tutti.modules.mitglieder import fields
from tutti.modules.mitglieder.access import WRITE
from tutti.modules.mitglieder.table_export import register_tables

FIELDS = "/api/v1/g/beispiel/register/fields"
ME = "/api/v1/g/beispiel/register/me"


def day() -> date:
    """Returns a fixed day for values of a date field (no call of ``today()`` at import time).

    :return: A day in 2026.
    """
    return date(2026, 3, 14)


def make_field(
    env: Env,
    name: str,
    kind: FieldKind = FieldKind.TEXT,
    visibility: FieldVisibility = FieldVisibility.READ,
    choices: tuple[str, ...] = (),
) -> RegisterField:
    """Stores a field of the club through the service.

    :param env: The test world.
    :param name: Name of the field.
    :param kind: Kind of the values.
    :param visibility: Who sees the values.
    :param choices: Options of a choice field.
    :return: The field.
    """
    field = fields.create_field(
        env.db, env.group.account_id, name, kind, choices=choices, visibility=visibility
    )
    env.db.commit()
    return field


def test_fields_are_created_changed_ordered_and_deleted(env: Env) -> None:
    """The keeper of the setup right runs the whole life of a field through the API."""
    made = env.client.post(
        FIELDS,
        json={"name": "Konfektionsgröße", "kind": "choice", "choices": ["S", "M", " L ", ""]},
        headers=env.headers,
    )
    assert made.status_code == 201
    body = made.json()
    assert body["choices"] == ["S", "M", "L"] and body["visibility"] == "lesen"
    assert body["position"] == 0 and body["usage"] == 0
    second = env.client.post(
        FIELDS, json={"name": "Schlüssel", "kind": "text"}, headers=env.headers
    ).json()
    assert second["position"] == 1 and second["choices"] == []

    renamed = env.client.patch(
        f"{FIELDS}/{body['id']}",
        json={"name": "Größe", "visibility": "bearbeiten", "choices": ["S", "M", "L", "XL"]},
        headers=env.headers,
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Größe" and renamed.json()["visibility"] == "bearbeiten"

    ordered = env.client.put(
        f"{FIELDS}/order", json={"ids": [second["id"], body["id"]]}, headers=env.headers
    )
    assert [row["name"] for row in ordered.json()] == ["Schlüssel", "Größe"]
    listed = env.client.get(FIELDS, headers=env.headers).json()
    assert [row["position"] for row in listed] == [0, 1]

    assert env.client.delete(f"{FIELDS}/{second['id']}", headers=env.headers).status_code == 204
    assert [row["name"] for row in env.client.get(FIELDS, headers=env.headers).json()] == ["Größe"]


def test_a_field_name_is_unique_and_input_is_checked(env: Env) -> None:
    """A name used twice (ignoring case), a choice field without options, bad input: refused."""
    make_field(env, "Schlüssel")

    twice = env.client.post(FIELDS, json={"name": "schlüssel", "kind": "text"}, headers=env.headers)
    assert twice.status_code == 409
    no_options = env.client.post(
        FIELDS, json={"name": "Größe", "kind": "choice", "choices": []}, headers=env.headers
    )
    assert no_options.status_code == 422
    blank = env.client.post(FIELDS, json={"name": "  ", "kind": "text"}, headers=env.headers)
    assert blank.status_code == 422
    doubled = env.client.post(
        FIELDS,
        json={"name": "Größe", "kind": "choice", "choices": ["S", "s"]},
        headers=env.headers,
    )
    assert doubled.status_code == 422
    unknown = env.client.post(FIELDS, json={"name": "X", "kind": "color"}, headers=env.headers)
    assert unknown.status_code == 422


def test_the_kind_cannot_change_and_a_used_option_cannot_go(env: Env) -> None:
    """Changing the kind is 422, removing an option that a value uses is 409."""
    size = make_field(env, "Größe", FieldKind.CHOICE, choices=("S", "M"))
    person = env.person("1", "Anna", "Beispiel")
    fields.set_field_value(env.db, person, size, "M")
    env.db.commit()

    kind = env.client.patch(f"{FIELDS}/{size.id}", json={"kind": "text"}, headers=env.headers)
    assert kind.status_code == 422
    same = env.client.patch(f"{FIELDS}/{size.id}", json={"kind": "choice"}, headers=env.headers)
    assert same.status_code == 200
    used = env.client.patch(f"{FIELDS}/{size.id}", json={"choices": ["S"]}, headers=env.headers)
    assert used.status_code == 409
    free = env.client.patch(
        f"{FIELDS}/{size.id}", json={"choices": ["M", "L"]}, headers=env.headers
    )
    assert free.status_code == 200 and free.json()["choices"] == ["M", "L"]


def test_deleting_a_field_deletes_its_values(env: Env) -> None:
    """The values go with the field; the list shows how many there were."""
    key = make_field(env, "Schlüssel")
    people = [env.person(str(n), f"P{n}", "Beispiel") for n in range(1, 4)]
    for person in people:
        fields.set_field_value(env.db, person, key, f"K{person.member_number}")
    env.db.commit()
    assert env.client.get(FIELDS, headers=env.headers).json()[0]["usage"] == 3

    assert env.client.delete(f"{FIELDS}/{key.id}", headers=env.headers).status_code == 204

    env.db.expire_all()
    assert env.db.scalars(select(RegisterFieldValue)).all() == []


def test_values_are_checked_and_stored_in_a_fixed_notation(env: Env) -> None:
    """Numbers, dates, yes/no and choices are parsed; nothing is written when one value is wrong."""
    person = env.person("1", "Anna", "Beispiel")
    number = make_field(env, "Beitrag", FieldKind.NUMBER)
    date_field = make_field(env, "Uniform", FieldKind.DATE)
    flag = make_field(env, "Eigenes Instrument", FieldKind.BOOL)
    size = make_field(env, "Größe", FieldKind.CHOICE, choices=("S", "M"))
    text = make_field(env, "Notiz", FieldKind.TEXT)
    path = f"{PEOPLE}/{person.id}/fields"

    ok = env.client.put(
        path,
        json={
            "values": {
                str(number.id): "12,50",
                str(date_field.id): "2026-03-14",
                str(flag.id): True,
                str(size.id): "m",
                str(text.id): "  Hallo  ",
            }
        },
        headers=env.headers,
    )

    assert ok.status_code == 200
    stored = {row["name"]: row["value"] for row in ok.json()}
    assert stored == {
        "Beitrag": "12.5",
        "Uniform": "2026-03-14",
        "Eigenes Instrument": "1",
        "Größe": "M",
        "Notiz": "Hallo",
    }
    wrong = env.client.put(
        path,
        json={"values": {str(number.id): "viel", str(text.id): "Neu"}},
        headers=env.headers,
    )
    assert wrong.status_code == 422
    sheet = env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers).json()
    assert {row["name"]: row["value"] for row in sheet["fields"]}["Notiz"] == "Hallo"
    for bad in (
        {str(date_field.id): "14.03.2026"},
        {str(flag.id): "vielleicht"},
        {str(size.id): "XXL"},
        {str(text.id): "x" * 501},
    ):
        assert env.client.put(path, json={"values": bad}, headers=env.headers).status_code == 422


def test_a_wrong_year_is_refused_at_its_field(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """API and dialog name the field; an old slip comes back unchanged and holds up nobody."""
    anna = env.person("1", "Anna", "Beispiel")
    since = make_field(env, "Schlüssel seit", FieldKind.DATE)
    note = make_field(env, "Hinweis")
    count = make_field(env, "Schlüssel", FieldKind.NUMBER)
    path = f"{PEOPLE}/{anna.id}/fields"

    def put(values: dict) -> list[str]:
        """Sends values and lists the fields of the refusal, none when they were stored."""
        answer = env.client.put(path, json={"values": values}, headers=env.headers)
        if answer.status_code == 200:
            return []
        assert answer.status_code == 422, answer.text
        return [error["field"] for error in answer.json()["detail"]["errors"]]

    slip = {str(since.id): "0026-05-10"}
    assert put(slip) == [f"values.{since.id}"]
    assert put({str(count.id): "viele"}) == [f"values.{count.id}"]
    # Days of old books are fine
    assert put({str(since.id): "1885-05-10"}) == []

    with any_day():
        fields.set_field_value(env.db, anna, since, "0026-05-10")
        env.db.commit()
    assert put({**slip, str(note.id): "am Haken"}) == []
    assert put({str(since.id): "0025-05-10"}) == [f"values.{since.id}"]
    env.db.expire_all()
    stored = {v.field_id: v.value for v in env.db.scalars(select(RegisterFieldValue))}
    assert stored == {since.id: "0026-05-10", note.id: "am Haken"}

    login(env, client, settings, "mitglieder")
    page = client.post(
        f"/g/beispiel/register/people/{anna.id}/fields", data={f"field_{since.id}": "0025-05-10"}
    ).text
    assert "Bitte prüfe das Jahr." in page
    assert f'data-field="field_{since.id}"' in page and f'name="field_{since.id}"' in page


def test_an_empty_value_removes_it_and_the_history_names_no_value(env: Env) -> None:
    """``null`` deletes the value; the history says that fields changed, never to what."""
    person = env.person("1", "Anna", "Beispiel")
    note = make_field(env, "Notiz")
    path = f"{PEOPLE}/{person.id}/fields"
    env.client.put(path, json={"values": {str(note.id): "Geheimer Wert 4711"}}, headers=env.headers)
    cleared = env.client.put(path, json={"values": {str(note.id): None}}, headers=env.headers)

    assert [row["value"] for row in cleared.json()] == [None]
    env.db.expire_all()
    assert env.db.scalars(select(RegisterFieldValue)).all() == []
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == person.id)).all()
    assert "Geheimer Wert 4711" not in str([event.data for event in events])
    assert any("fields" in event.data for event in events)


def test_a_field_of_another_club_is_not_found(env: Env) -> None:
    """A field or person of another club answers 404 on every route."""
    foreign = fields.create_field(env.db, env.foreign.account_id, "Fremd", FieldKind.TEXT)
    person = env.person("1", "Anna", "Beispiel")
    env.db.commit()

    assert (
        env.client.patch(
            f"{FIELDS}/{foreign.id}", json={"name": "X"}, headers=env.headers
        ).status_code
        == 404
    )
    assert env.client.delete(f"{FIELDS}/{foreign.id}", headers=env.headers).status_code == 404
    put = env.client.put(
        f"{PEOPLE}/{person.id}/fields", json={"values": {str(foreign.id): "x"}}, headers=env.headers
    )
    assert put.status_code == 404
    assert (
        env.client.put(
            f"{FIELDS}/order", json={"ids": [str(foreign.id)]}, headers=env.headers
        ).status_code
        == 404
    )
    assert (
        env.client.get(
            f"{PEOPLE}?field_id={foreign.id}&field_value=x", headers=env.headers
        ).status_code
        == 404
    )


def test_a_field_visible_to_editors_only_is_missing_for_a_reader(env: Env) -> None:
    """Acceptance: a field with the visibility ``bearbeiten`` is missing in the list of fields, on
    the sheet, in the list filter and in the export for a holder of ``mitglieder.lesen`` only."""
    anna = env.person("1", "Anna", "Beispiel")
    open_field = make_field(env, "Schlüssel")
    secret = make_field(env, "Beitragsgruppe intern", FieldKind.NUMBER, FieldVisibility.EDIT)
    fields.set_field_value(env.db, anna, open_field, "K-7")
    fields.set_field_value(env.db, anna, secret, 3)
    env.db.commit()

    env.give(COMMITTEE_KEY)

    listed = env.client.get(FIELDS, headers=env.headers).json()
    assert [row["name"] for row in listed] == ["Schlüssel"]
    sheet = env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers)
    assert sheet.status_code == 200
    assert [row["name"] for row in sheet.json()["fields"]] == ["Schlüssel"]
    assert "Beitragsgruppe" not in sheet.text and secret.id.hex not in sheet.text.replace("-", "")
    refused = env.client.get(f"{PEOPLE}?field_id={secret.id}&field_value=3", headers=env.headers)
    assert refused.status_code == 404
    allowed = env.client.get(
        f"{PEOPLE}?field_id={open_field.id}&field_value=k-7", headers=env.headers
    )
    assert allowed.status_code == 200 and allowed.json()["total"] == 1
    # The reader may not write values, whatever the field
    put = env.client.put(
        f"{PEOPLE}/{anna.id}/fields",
        json={"values": {str(open_field.id): "x"}},
        headers=env.headers,
    )
    assert put.status_code == 403
    # The export of the module without the right to edit leaves the restricted values out
    tables = register_tables(env.db, env.group)
    cut = restrict(tables, lambda right: right != WRITE)
    by_name = {table.name: table for table in cut.tables}
    assert [row["value"] for row in by_name["register_field_values"].rows] == ["K-7"]
    assert "register_field_values_restricted" not in by_name
    full = restrict(tables, lambda right: True)
    restricted = {t.name: t for t in full.tables}["register_field_values_restricted"]
    assert [row["value"] for row in restricted.rows] == ["3"]

    env.give("mitglieder")
    keeper = env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()
    assert [row["name"] for row in keeper["fields"]] == ["Schlüssel", "Beitragsgruppe intern"]
    assert len(env.client.get(FIELDS, headers=env.headers).json()) == 2
    assert (
        env.client.get(f"{PEOPLE}?field_id={secret.id}&field_value=3", headers=env.headers).json()[
            "total"
        ]
        == 1
    )


@pytest.mark.parametrize(
    ("kind", "choices", "stored", "wanted", "other"),
    [
        (FieldKind.TEXT, (), "Alpha", "alpha", "beta"),
        (FieldKind.NUMBER, (), "2.5", "2,50", "3"),
        (FieldKind.DATE, (), "2026-03-14", "2026-03-14", "2026-03-15"),
        (FieldKind.BOOL, (), "1", "1", "0"),
        (FieldKind.CHOICE, ("S", "M"), "M", "m", "S"),
    ],
)
def test_the_list_filters_by_a_field_of_each_kind(
    env: Env, kind: FieldKind, choices: tuple[str, ...], stored: str, wanted: str, other: str
) -> None:
    """The filter finds the people whose value equals the wanted one, for every kind."""
    field = make_field(env, "Merkmal", kind, choices=choices)
    anna = env.person("1", "Anna", "Beispiel")
    env.person("2", "Bernd", "Muster")
    fields.set_field_value(env.db, anna, field, stored)
    env.db.commit()

    hit = env.client.get(f"{PEOPLE}?field_id={field.id}&field_value={wanted}", headers=env.headers)
    miss = env.client.get(f"{PEOPLE}?field_id={field.id}&field_value={other}", headers=env.headers)

    assert hit.status_code == 200 and [r["member_number"] for r in hit.json()["items"]] == ["1"]
    if kind == FieldKind.BOOL:
        assert [r["member_number"] for r in miss.json()["items"]] == ["2"]
    else:
        assert miss.json()["total"] == 0


def test_the_filter_needs_a_value_that_fits(env: Env) -> None:
    """A filter without a value or with one that does not fit the field is 422."""
    number = make_field(env, "Beitrag", FieldKind.NUMBER)

    assert env.client.get(f"{PEOPLE}?field_id={number.id}", headers=env.headers).status_code == 422
    bad = env.client.get(f"{PEOPLE}?field_id={number.id}&field_value=viel", headers=env.headers)
    assert bad.status_code == 422


def test_set_field_value_is_the_one_door_for_a_value(env: Env) -> None:
    """The service function reports whether anything changed and refuses a foreign field."""
    person = env.person("1", "Anna", "Beispiel")
    field = make_field(env, "Schlüssel")
    foreign = fields.create_field(env.db, env.foreign.account_id, "Fremd", FieldKind.TEXT)

    assert fields.set_field_value(env.db, person, field, "A") is True
    assert fields.set_field_value(env.db, person, field, "A") is False
    assert fields.set_field_value(env.db, person, field, "B") is True
    assert fields.set_field_value(env.db, person, field, "") is True
    assert fields.set_field_value(env.db, person, field, None) is False
    with pytest.raises(fields.RegisterFieldError) as error:
        fields.set_field_value(env.db, person, foreign, "x")
    assert error.value.status == 404


def test_deleting_a_person_deletes_the_values(env: Env) -> None:
    """The values of a deleted person are gone, those of others stay."""
    key = make_field(env, "Schlüssel")
    anna = env.person("1", "Anna", "Beispiel")
    bernd = env.person("2", "Bernd", "Muster")
    fields.set_field_value(env.db, anna, key, "A")
    fields.set_field_value(env.db, bernd, key, "B")
    env.db.commit()

    assert env.client.delete(f"{PEOPLE}/{anna.id}", headers=env.headers).status_code == 204

    env.db.expire_all()
    assert [v.value for v in env.db.scalars(select(RegisterFieldValue))] == ["B"]


# --- Pages ---------------------------------------------------------------------------------


def login(env: Env, client: TestClient, settings: Settings, *roles: str) -> None:
    """Logs a new member with the given standard roles in on the web client.

    :param env: The test world.
    :param client: The test client.
    :param settings: Settings of the app.
    :param roles: Keys of standard roles.
    """
    user = make_user(env.db, f"Web {'-'.join(roles) or 'plain'}")
    add_member(env.db, env.group, user, Role.MEMBER, extra_roles=roles)
    log_in(client, user, settings)


def test_the_admin_page_creates_moves_and_deletes_fields(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """The page "Eigene Felder" lists the fields and its forms run the whole life of a field."""
    login(env, client, settings, "mitglieder")
    base = "/g/beispiel/register/fields"

    created = client.post(
        base,
        data={
            "name": "Größe",
            "kind": "choice",
            "choices": "S\nM\n\nL",
            "visibility": "bearbeiten",
        },
    )
    assert created.status_code in (200, 303)
    client.post(base, data={"name": "Schlüssel", "kind": "text", "visibility": "lesen"})
    page = client.get(base)
    assert page.status_code == 200
    assert "Größe" in page.text and "Schlüssel" in page.text and "Nur Bearbeiter" in page.text
    rows = env.db.scalars(select(RegisterField).order_by(RegisterField.position)).all()
    assert [r.name for r in rows] == ["Größe", "Schlüssel"] and rows[0].choices == ["S", "M", "L"]

    client.post(f"{base}/{rows[1].id}/move", data={"direction": "up"})
    env.db.expire_all()
    assert [
        r.name for r in env.db.scalars(select(RegisterField).order_by(RegisterField.position))
    ] == [
        "Schlüssel",
        "Größe",
    ]
    client.post(
        f"{base}/{rows[0].id}",
        data={"name": "Konfektion", "visibility": "lesen", "choices": "S\nM"},
    )
    env.db.expire_all()
    assert env.db.get(RegisterField, rows[0].id).name == "Konfektion"
    client.post(f"{base}/{rows[1].id}/delete")
    env.db.expire_all()
    assert env.db.get(RegisterField, rows[1].id) is None
    # A refused name comes back as a toast, nothing is stored
    client.post(base, data={"name": "konfektion", "kind": "text"})
    env.db.expire_all()
    assert len(env.db.scalars(select(RegisterField)).all()) == 1


def test_the_admin_page_needs_the_setup_right(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """A reader gets 403 on the page and on every form, and the foreign field answers 404."""
    foreign = fields.create_field(env.db, env.foreign.account_id, "Fremd", FieldKind.TEXT)
    env.db.commit()
    login(env, client, settings, COMMITTEE_KEY)
    base = "/g/beispiel/register/fields"

    assert client.get(base).status_code == 403
    assert client.post(base, data={"name": "X", "kind": "text"}).status_code == 403
    assert client.post(f"{base}/{foreign.id}/delete").status_code == 403
    env.db.expire_all()
    assert env.db.get(RegisterField, foreign.id) is not None
    login(env, client, settings, "mitglieder")
    assert client.post(f"{base}/{foreign.id}/delete").status_code == 404
    assert client.post(f"{base}/{uuid.uuid4()}/move", data={"direction": "up"}).status_code == 404


def test_the_sheet_shows_and_saves_the_fields(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """The keeper edits the values in the modal; a reader sees the filled visible fields only."""
    anna = env.person("1", "Anna", "Beispiel")
    key = make_field(env, "Schlüssel")
    secret = make_field(env, "Interner Vermerk", FieldKind.TEXT, FieldVisibility.EDIT)
    flag = make_field(env, "Eigenes Instrument", FieldKind.BOOL)
    login(env, client, settings, "mitglieder")
    path = f"/g/beispiel/register/people/{anna.id}"

    saved = client.post(
        f"{path}/fields",
        data={
            f"field_{key.id}": "K-9",
            f"field_{secret.id}": "nur intern",
            f"field_{flag.id}": "1",
        },
    )
    assert saved.status_code in (200, 303)
    page = client.get(path)
    assert "K-9" in page.text and "nur intern" in page.text and "ja" in page.text
    assert 'id="fields-modal"' in page.text
    refused = client.post(f"{path}/fields", data={f"field_{flag.id}": "vielleicht"})
    assert refused.status_code in (200, 303)
    env.db.expire_all()
    stored = {v.field_id: v.value for v in env.db.scalars(select(RegisterFieldValue))}
    assert stored[flag.id] == "1" and stored[key.id] == "K-9"

    login(env, client, settings, COMMITTEE_KEY)
    reader = client.get(path)
    assert reader.status_code == 200
    assert "K-9" in reader.text and "nur intern" not in reader.text
    assert 'id="fields-modal"' not in reader.text
    assert client.post(f"{path}/fields", data={f"field_{key.id}": "x"}).status_code == 403
    assert client.post(
        f"/g/beispiel/register/people/{uuid.uuid4()}/fields", data={}
    ).status_code in (403, 404)


def test_the_list_page_filters_by_a_field(env: Env, client: TestClient, settings: Settings) -> None:
    """The list offers the visible fields and filters by one; a restricted one is not offered."""
    anna = env.person("1", "Anna", "Beispiel")
    env.person("2", "Bernd", "Muster")
    size = make_field(env, "Größe", FieldKind.CHOICE, choices=("S", "M"))
    secret = make_field(env, "Interner Vermerk", FieldKind.TEXT, FieldVisibility.EDIT)
    fields.set_field_value(env.db, anna, size, "M")
    env.db.commit()
    login(env, client, settings, COMMITTEE_KEY)
    base = "/g/beispiel/register/people"

    page = client.get(f"{base}?field={size.id}&field_value=M")
    assert page.status_code == 200
    assert "Anna" in page.text and "Bernd" not in page.text
    assert "Größe" in page.text and "Interner Vermerk" not in page.text
    hidden = client.get(f"{base}?field={secret.id}&field_value=x")
    assert hidden.status_code == 200
    assert "Anna" in hidden.text and "Bernd" in hidden.text
    bad = client.get(f"{base}?field={size.id}&field_value=XXL", follow_redirects=False)
    assert bad.status_code == 303


def test_a_setup_only_role_does_not_see_restricted_fields_in_list_or_filter(env: Env) -> None:
    """Seeing a restricted field means ``mitglieder.bearbeiten``: list and filter agree (#716)."""
    from tutti.models import GroupRole, RolePermission

    anna = env.person("1", "Anna", "Beispiel")
    secret = make_field(env, "Beitragsgruppe intern", FieldKind.NUMBER, FieldVisibility.EDIT)
    fields.set_field_value(env.db, anna, secret, 3)
    role = GroupRole(group_id=env.group.id, name="Einrichter")
    role.permissions = [
        RolePermission(permission="mitglieder.lesen"),
        RolePermission(permission="mitglieder.einrichten"),
    ]
    env.db.add(role)
    env.membership.roles = [role]
    env.db.commit()

    assert env.client.get(FIELDS, headers=env.headers).json() == []
    refused = env.client.get(f"{PEOPLE}?field_id={secret.id}&field_value=3", headers=env.headers)
    assert refused.status_code == 404
