# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the lists a club makes for itself (#1439), ``/register/lists/own``.

Covers the form with its columns and filters, what comes back after a refusal, page, CSV and PDF of
a list, copying and deleting, and who may do what. What a list shows is tested in
``test_register_own_lists.py``. All people are invented.
"""

# ruff: noqa: F811
import re
import uuid

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tests.test_register_people_pages import group, login, person, value  # noqa: F401
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import FieldKind, Group, ListColumnKind, RegisterOwnList, ValueKind
from tutti.modules import switch_modules
from tutti.modules.mitglieder import fields, own_lists, values
from tutti.modules.mitglieder.own_lists import ColumnSpec, ListViewer

LISTS = "/g/beispiel/register/lists"
OWN = f"{LISTS}/own"
KEEPER = ListViewer(restricted=True, fees=True)


@pytest.fixture
def keeper(client: TestClient, db_session: Session, group: Group, settings: Settings) -> TestClient:
    """Logs a member in who keeps the member records.

    :param client: Test client.
    :param db_session: Database session of the test.
    :param group: The group.
    :param settings: Settings of the app.
    :return: The client.
    """
    login(db_session, group, client, settings, "mitglieder")
    return client


def make(db: Session, group: Group, name: str = "Freizeit", **more) -> RegisterOwnList:  # noqa: ANN003
    """Stores a list with number and name.

    :param db: Database session.
    :param group: A group of the club.
    :param name: Name of the list.
    :param more: Changes as ``own_lists.update_list`` takes them.
    :return: The list.
    """
    columns = [ColumnSpec(ListColumnKind.NUMBER), ColumnSpec(ListColumnKind.NAME)]
    own = own_lists.create_list(
        db, group.account_id, {"name": name, "columns": columns, **more}, KEEPER
    )
    db.commit()
    return own


def stored(db: Session) -> list[RegisterOwnList]:
    """Reads the stored lists.

    :param db: Database session.
    :return: The lists as they are in the database.
    """
    db.expire_all()
    return list(db.scalars(select(RegisterOwnList).order_by(RegisterOwnList.name)))


def test_form_makes_a_list_and_opens_it(
    keeper: TestClient, db_session: Session, group: Group
) -> None:
    """Lines nobody filled in are skipped, the list opens with the people of today."""
    person(db_session, group, "1", "Anna", "Beispiel")
    form = keeper.get(f"{OWN}/new").text
    assert 'value="number" selected' in form and 'value="name" selected' in form

    sent = keeper.post(
        OWN,
        data={
            "name": "Teilnehmer",
            "description": "Für die Freizeit",
            "column": ["", "name", "blank", ""],
            "column_label": ["", "", "Unterschrift", ""],
            "age_from": "",
            "sort": "-name",
            "landscape": "1",
        },
        follow_redirects=False,
    )

    (own,) = stored(db_session)
    assert sent.status_code == 303 and sent.headers["location"] == f"{OWN}/{own.id}"
    assert [(column.kind, column.label) for column in own.columns] == [
        ("name", ""),
        ("blank", "Unterschrift"),
    ]
    assert (own.sort, own.landscape, own.former) == ("-name", True, False)
    page = keeper.get(sent.headers["location"]).text
    assert "Anna Beispiel" in page and "Unterschrift" in page and "Für die Freizeit" in page
    index = keeper.get(LISTS).text
    assert f"{OWN}/{own.id}" in index and "Teilnehmer" in index and "Fertige Listen" in index


def test_refused_form_comes_back_filled_in(
    keeper: TestClient, db_session: Session, group: Group
) -> None:
    """What was typed stays, and the message stands at its line, counting the empty ones too."""
    data = {
        "name": "Teilnehmer",
        "column": ["name", "", "blank"],
        "column_label": ["", "", ""],
        "age_from": "12",
    }
    page = keeper.post(OWN, data=data)
    assert page.status_code == 422 and stored(db_session) == []
    assert 'value="Teilnehmer"' in page.text and 'value="12"' in page.text
    lines = page.text.split("data-own-column>")[1:]
    assert "braucht eine Überschrift" in lines[2]
    assert "braucht eine Überschrift" not in lines[0] + lines[1]

    for wrong, message in (
        ({"age_from": "alt"}, "Bitte eine ganze Zahl eingeben."),
        ({"column": ["name", "", "iban"]}, "Diese Auswahl gibt es nicht."),
        ({"column": []}, "Bitte mindestens eine Spalte wählen."),
        ({"name": ""}, "Bitte einen Namen eingeben."),
    ):
        page = keeper.post(OWN, data={**data, "column_label": ["", "", "x"], **wrong})
        assert page.status_code == 422 and message in page.text, wrong
    make(db_session, group, "Teilnehmer")
    page = keeper.post(OWN, data={**data, "column_label": ["", "", "x"]})
    assert page.status_code == 409 and "gibt es schon" in page.text


def test_edit_form_saves_what_it_shows(
    keeper: TestClient, db_session: Session, group: Group
) -> None:
    """Sending the opened form back changes nothing, with every kind of filter and column."""
    field = fields.create_field(
        db_session, group.account_id, "Größe", FieldKind.CHOICE, choices=("S", "M")
    )
    make(
        db_session,
        group,
        description="Text",
        query="Bei",
        status_id=value(db_session, group, ValueKind.STATUS, "Aktiv").id,
        area_id=value(db_session, group, ValueKind.AREA, "Pausiert").id,
        field_id=field.id,
        field_value="M",
        age_from=0,
        age_to=30,
        birth_month=5,
        unguarded=True,
        former=True,
        incomplete="contacts",
        sort="-age",
        group_by="area",
        landscape=True,
        columns=[
            ColumnSpec(ListColumnKind.FIELD, field.id),
            ColumnSpec(ListColumnKind.BLANK, None, "Bezahlt"),
        ],
    )

    def state() -> dict:
        """Reads the list as plain values.

        :return: The columns of the row and its lines.
        """
        (own,) = stored(db_session)
        plain = {column.key: getattr(own, column.key) for column in own.__table__.columns}
        plain.pop("updated_at", None)
        return plain | {"lines": [(line.kind, line.field_id, line.label) for line in own.columns]}

    before = state()
    path = f"{OWN}/{before['id']}/edit"
    sent = keeper.post(path, data=form_data(keeper.get(path).text), follow_redirects=False)
    assert sent.status_code == 303
    assert state() == before


def form_data(page: str) -> dict[str, list[str]]:
    """Reads what a browser would send of the form of a list.

    :param page: The page with the form.
    :return: The values by name.
    """
    form = re.sub(
        r"<template.*?</template>", "", page.split('<form class="nw-form"')[1], flags=re.S
    )
    form = form.split("</form>")[0]
    found: dict[str, list[str]] = {}
    for tag, attributes, body in re.findall(
        r"<(input|select)\b([^>]*)>(?:((?:(?!</select>|<input|<select).)*)</select>)?", form, re.S
    ):
        name = re.search(r'\bname="([^"]+)"', attributes)
        if name is None or re.search(r"\bdisabled\b", attributes):
            continue
        if tag == "select":
            chosen = re.search(r'<option value="([^"]*)" selected', body)
            first = re.search(r'<option value="([^"]*)"', body)
            sent = (chosen or first).group(1)  # type: ignore[union-attr]
        elif "checkbox" in attributes and "checked" not in attributes:
            continue
        else:
            text = re.search(r'\bvalue="([^"]*)"', attributes)
            sent = text.group(1) if text else ""
        found.setdefault(name.group(1), []).append(sent)
    return found


def test_a_filter_that_is_gone_stays_until_somebody_changes_it(
    keeper: TestClient, db_session: Session, group: Group
) -> None:
    """The form offers the lost value, saving keeps it, choosing "Alle" takes it away."""
    area = value(db_session, group, ValueKind.AREA, "Pausiert")
    field = fields.create_field(db_session, group.account_id, "Größe", FieldKind.TEXT)
    person(db_session, group, "1", "Anna", "Beispiel")
    own = make(db_session, group, area_id=area.id, field_id=field.id, field_value="M")
    values.delete_value(db_session, area)
    fields.delete_field(db_session, field)
    db_session.commit()
    db_session.expire_all()
    path = f"{OWN}/{own.id}"

    page = keeper.get(path)
    assert page.status_code == 200 and "Anna Beispiel" not in page.text
    assert (
        "„Pausiert“ gibt es nicht mehr" in page.text and "„Größe“ gibt es nicht mehr" in page.text
    )
    form = form_data(keeper.get(f"{path}/edit").text)
    assert form["area_id"] == ["keep"] and form["field_id"] == ["keep"]

    keeper.post(f"{path}/edit", data={**form, "name": "Neu"})
    (own,) = stored(db_session)
    assert (own.name, own.area_name, own.field_name) == ("Neu", "Pausiert", "Größe")
    keeper.post(f"{path}/edit", data={**form, "area_id": "", "field_id": ""})
    assert "Anna Beispiel" in keeper.get(path).text


def test_downloads_show_the_same_as_the_page(
    keeper: TestClient, db_session: Session, group: Group
) -> None:
    """Page, CSV and PDF have the same columns and people; a formula in a name stays text."""
    person(db_session, group, "1", "Anna", "Beispiel")
    person(db_session, group, "2", "", "=1+1")
    own = make(db_session, group)

    page = keeper.get(f"{OWN}/{own.id}").text
    csv = keeper.get(f"{OWN}/{own.id}.csv")
    pdf = keeper.get(f"{OWN}/{own.id}.pdf")

    assert "attachment" in csv.headers["content-disposition"]
    assert "Freizeit.csv" in csv.headers["content-disposition"]
    assert "Nummer;Name" in csv.text and "1;Anna Beispiel" in csv.text and "2;=1" not in csv.text
    assert '<th scope="col">Nummer</th><th scope="col">Name</th>' in page
    assert pdf.headers["content-type"] == "application/pdf"
    with pymupdf.open(stream=pdf.content, filetype="pdf") as document:
        text = document[0].get_text()
    for shown in ("Nummer", "Name", "Anna Beispiel", "=1+1"):
        assert shown in text and shown in page


def test_copy_opens_its_form_and_delete_asks(
    keeper: TestClient, db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy is there to be changed, deleting goes back to the overview."""
    own = make(db_session, group)
    page = keeper.get(f"{OWN}/{own.id}").text
    assert 'data-confirm="Liste „Freizeit“ wirklich löschen?' in page
    sent = keeper.post(f"{OWN}/{own.id}/copy", follow_redirects=False)
    copy = stored(db_session)[1]
    assert sent.headers["location"] == f"{OWN}/{copy.id}/edit"
    monkeypatch.setattr(own_lists, "MAX_LISTS", 2)
    assert "Höchstens 2 eigene Listen." in keeper.post(f"{OWN}/{own.id}/copy").text
    sent = keeper.post(f"{OWN}/{own.id}/delete", follow_redirects=False)
    assert sent.headers["location"] == LISTS
    assert [each.name for each in stored(db_session)] == ["Kopie von Freizeit"]


def test_readers_open_but_do_not_change(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A reader gets the list without buttons to change it; every other route answers 403."""
    own = make(db_session, group)
    login(db_session, group, client, settings, "committee")
    path = f"{OWN}/{own.id}"
    page = client.get(path)
    assert page.status_code == 200 and f"{path}/edit" not in page.text
    assert f"{OWN}/new" not in client.get(LISTS).text
    assert client.get(f"{path}.csv").status_code == client.get(f"{path}.pdf").status_code == 200
    assert {client.get(f"{OWN}/new").status_code, client.get(f"{path}/edit").status_code} == {403}
    posts = [OWN, f"{path}/edit", f"{path}/copy", f"{path}/delete"]
    assert {client.post(each, data={"name": "x"}).status_code for each in posts} == {403}


def test_foreign_unknown_and_switched_off_answer_404(
    keeper: TestClient, db_session: Session, group: Group
) -> None:
    """A list of another club does not exist, and none does without the module."""
    other = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    own, foreign = make(db_session, group), make(db_session, other)
    for wrong in (foreign.id, uuid.uuid4()):
        path = f"{OWN}/{wrong}"
        gets = [path, f"{path}.csv", f"{path}.pdf", f"{path}/edit"]
        assert {keeper.get(each).status_code for each in gets} == {404}
        posts = [f"{path}/edit", f"{path}/copy", f"{path}/delete"]
        assert {keeper.post(each, data={"name": "x"}).status_code for each in posts} == {404}
    switch_modules(db_session, group, set())
    db_session.commit()
    assert keeper.get(f"{OWN}/{own.id}").status_code == 404
    assert len(stored(db_session)) == 2
