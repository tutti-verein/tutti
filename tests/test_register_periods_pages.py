# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the histories on the master sheet and the bulk action of the list (#712).

Covers the tables with their dialogs on ``/g/{slug}/register/people/{id}``, the routes below
``/periods/{kind}`` (add, switch, change, delete), the sums "aktiv seit ... insgesamt ... Jahre",
the time line, the bulk action ``/g/{slug}/register/bulk`` and the rights: reading shows no button,
a plain member gets 403, a module that is off 404, a person or period of another club 404.
All people are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tests.test_register_people_pages import group, login, person, post, value  # noqa: F401
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    Group,
    Instrument,
    RegisterAreaPeriod,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.register import ensure_default_values

LIST = "/g/beispiel/register/people"
BULK = "/g/beispiel/register/bulk"


def area(db: Session, group: Group, name: str) -> RegisterValue:
    """Adds an area to the club of the group.

    :param db: Database session.
    :param group: A group of the club.
    :param name: Name of the area.
    :return: The area.
    """
    made = RegisterValue(account_id=group.account_id, kind=ValueKind.AREA, name=name, position=99)
    db.add(made)
    db.commit()
    return made


def periods_of(db: Session, model: type, owner: RegisterPerson) -> list:
    """Loads the periods of a person in the order of their start.

    :param db: Database session.
    :param model: Period model.
    :param owner: The person.
    :return: The rows.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(model).where(model.person_id == owner.id).order_by(model.valid_from, model.id)
        )
    )


def test_sheet_shows_tables_sums_and_timeline(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Keeper: a table per history with actions, the sum without the gap, the SVG time line."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    db_session.add_all(
        [
            RegisterStatusPeriod(
                person_id=anna.id,
                value_id=active.id,
                valid_from=date(2000, 1, 1),
                valid_to=date(2009, 12, 31),
                remark="Bläserin",
            ),
            RegisterStatusPeriod(
                person_id=anna.id,
                value_id=active.id,
                valid_from=date(2015, 1, 1),
                valid_to=date(2019, 12, 31),
            ),
        ]
    )
    db_session.commit()
    text = client.get(f"{LIST}/{anna.id}").text
    assert "aktiv seit 01.01.2000" in text and "insgesamt 15,0 Jahre" in text
    assert "Bläserin" in text and "<svg" in text and "nw-timeline-svg" in text
    assert f"/periods/status/{anna.id}" not in text
    assert 'data-mode="switch"' in text and 'data-mode="add"' in text
    # The sections without entries are there for the keeper, with "Hinzufügen" only
    assert 'id="areas-heading"' in text and "Noch keine Einträge." in text
    assert 'id="period-instruments-modal"' in text and 'id="period-delete-modal"' in text


def test_reader_sees_tables_without_actions(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A reader sees the sections with entries, no empty ones and no buttons."""
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    db_session.add(
        RegisterStatusPeriod(person_id=anna.id, value_id=active.id, valid_from=date(2001, 3, 1))
    )
    db_session.commit()
    login(db_session, group, client, settings, COMMITTEE_KEY)
    text = client.get(f"{LIST}/{anna.id}").text
    assert 'id="status-heading"' in text and "01.03.2001" in text and "läuft" in text
    for missing in ("areas-heading", "Hinzufügen", "period-status-modal", "#period-status-modal"):
        assert missing not in text


def test_add_period_and_overlap_warning(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Adding saves the period; a second one of the same value that overlaps warns."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    horn = area(db_session, group, "Blasorchester")
    path = f"{LIST}/{anna.id}/periods/areas"
    sent = client.post(
        path,
        data={"value_id": str(horn.id), "valid_from": "2020-01-01", "remark": "Probe"},
        follow_redirects=False,
    )
    assert sent.status_code == 303 and sent.headers["location"].endswith(f"{anna.id}#areas")
    rows = periods_of(db_session, RegisterAreaPeriod, anna)
    assert len(rows) == 1 and rows[0].valid_from == date(2020, 1, 1) and rows[0].remark == "Probe"
    assert "Eintrag hinzugefügt." in client.get(f"{LIST}/{anna.id}").text

    post(client, path, {"value_id": str(horn.id), "valid_from": "2020-06-01"})
    page = client.get(f"{LIST}/{anna.id}").text
    assert "Überschneidet sich" in page and "nw-toast-warning" in page
    assert len(periods_of(db_session, RegisterAreaPeriod, anna)) == 2


def test_add_instrument_without_start_and_status_honours_flag(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """An instrument may have no start day; the check box decides what counts for the honours."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    horn = db_session.scalars(select(Instrument).order_by(Instrument.sort_order)).first()
    assert horn is not None
    post(client, f"{LIST}/{anna.id}/periods/instruments", {"instrument_id": str(horn.id)})
    rows = periods_of(db_session, RegisterInstrument, anna)
    assert len(rows) == 1 and rows[0].valid_from is None and rows[0].rank == 1

    guest = value(db_session, group, ValueKind.STATUS, "Extern")
    post(
        client,
        f"{LIST}/{anna.id}/periods/status",
        {"value_id": str(guest.id), "valid_from": "2021-01-01"},
    )
    rows = periods_of(db_session, RegisterStatusPeriod, anna)
    assert rows[0].counts_for_honours is False


def test_switch_ends_the_running_period_the_day_before(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A switch leaves neither gap nor overlap; the same value is refused at its field."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    passive = value(db_session, group, ValueKind.STATUS, "Passiv/Fördernd")
    db_session.add(
        RegisterStatusPeriod(person_id=anna.id, value_id=active.id, valid_from=date(2010, 1, 1))
    )
    db_session.commit()
    path = f"{LIST}/{anna.id}/periods/status/switch"
    post(client, path, {"value_id": str(passive.id), "on": "2024-03-01"})
    old, new = periods_of(db_session, RegisterStatusPeriod, anna)
    assert old.valid_to == date(2024, 2, 29) and new.valid_from == date(2024, 3, 1)
    assert new.value_id == passive.id and new.valid_to is None
    assert "Wechsel eingetragen." in client.get(f"{LIST}/{anna.id}").text

    post(client, path, {"value_id": str(passive.id), "on": "2024-06-01"})
    text = client.get(f"{LIST}/{anna.id}").text
    assert "Der laufende Zeitraum hat schon diesen Wert." in text
    assert 'data-field="value_id"' in text and "data-nw-refused" in text
    assert len(periods_of(db_session, RegisterStatusPeriod, anna)) == 2


def test_a_late_exit_is_refused_at_its_field(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The dialog opens again with the day to enter, the later status stays (#1049)."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    left = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    db_session.add(
        RegisterStatusPeriod(person_id=anna.id, value_id=active.id, valid_from=date(2005, 1, 1))
    )
    db_session.commit()
    path = f"{LIST}/{anna.id}/periods/status"
    for target, day, field in ((path, "valid_from", "valid_to"), (f"{path}/switch", "on", "on")):
        post(client, target, {"value_id": str(left.id), day: "2000-01-01"})
        text = client.get(f"{LIST}/{anna.id}").text
        assert "31.12.2004" in text and f'data-field="{field}"' in text
        assert "data-nw-refused" in text
    (row,) = periods_of(db_session, RegisterStatusPeriod, anna)
    assert row.value_id == active.id and row.valid_to is None


def test_edit_and_delete_period(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Editing changes days and remark, a bad range is refused at its field, delete removes."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    row = RegisterStatusPeriod(person_id=anna.id, value_id=active.id, valid_from=date(2010, 1, 1))
    db_session.add(row)
    db_session.commit()
    path = f"{LIST}/{anna.id}/periods/status/{row.id}"
    post(
        client,
        f"{path}/edit",
        {
            "value_id": str(active.id),
            "valid_from": "2011-01-01",
            "valid_to": "2012-06-30",
            "remark": "Pause",
            "counts_for_honours": "1",
        },
    )
    (changed,) = periods_of(db_session, RegisterStatusPeriod, anna)
    assert changed.valid_from == date(2011, 1, 1) and changed.valid_to == date(2012, 6, 30)
    assert changed.remark == "Pause"
    # The check box left out means "does not count"
    post(client, f"{path}/edit", {"valid_from": "2011-01-01", "valid_to": "2011-05-01"})
    assert periods_of(db_session, RegisterStatusPeriod, anna)[0].counts_for_honours is False

    post(client, f"{path}/edit", {"valid_from": "2012-01-01", "valid_to": "2011-01-01"})
    text = client.get(f"{LIST}/{anna.id}").text
    assert 'data-field="valid_to"' in text
    assert periods_of(db_session, RegisterStatusPeriod, anna)[0].valid_from == date(2011, 1, 1)

    post(client, f"{path}/delete", {})
    assert periods_of(db_session, RegisterStatusPeriod, anna) == []
    assert "Eintrag gelöscht." in client.get(f"{LIST}/{anna.id}").text


def test_period_with_archived_value_can_be_ended_through_the_form(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A period with an archived value stays editable: the dialog lists it, the form keeps it."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    old = RegisterValue(
        account_id=group.account_id, kind=ValueKind.STATUS, name="Passiv", position=98
    )
    db_session.add(old)
    db_session.flush()
    row = RegisterStatusPeriod(person_id=anna.id, value_id=old.id, valid_from=date(2010, 1, 1))
    db_session.add(row)
    old.archived = True
    db_session.commit()
    page = client.get(f"{LIST}/{anna.id}").text
    assert (
        f'value="{old.id}" data-counts-default="1" data-archived disabled>Passiv (archiviert)'
        in page
    )

    path = f"{LIST}/{anna.id}/periods/status/{row.id}/edit"
    # The browser sends the archived value like any other (the script enables its option)
    post(
        client,
        path,
        {"value_id": str(old.id), "valid_from": "2010-01-01", "valid_to": "2012-12-31"},
    )
    (ended,) = periods_of(db_session, RegisterStatusPeriod, anna)
    assert ended.valid_to == date(2012, 12, 31) and ended.value_id == old.id
    # Leaving the value out keeps it as well
    post(client, path, {"valid_from": "2010-01-01", "valid_to": "2013-12-31"})
    (ended,) = periods_of(db_session, RegisterStatusPeriod, anna)
    assert ended.valid_to == date(2013, 12, 31) and ended.value_id == old.id


def test_overlap_warning_names_days_like_the_app(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The warning words the other period as TT.MM.JJJJ and marks an open end, no ISO days."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    horn = area(db_session, group, "Blasorchester")
    db_session.add(
        RegisterAreaPeriod(person_id=anna.id, value_id=horn.id, valid_from=date(2020, 1, 1))
    )
    db_session.commit()
    post(
        client,
        f"{LIST}/{anna.id}/periods/areas",
        {"value_id": str(horn.id), "valid_from": "2021-01-01"},
    )
    page = client.get(f"{LIST}/{anna.id}").text
    assert "seit 01.01.2020 (offen)" in page and "(2020-01-01" not in page


def test_bulk_assign_and_end_with_result_toasts(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The bulk action assigns an area, skips who has it, and ends it again."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    bernd = person(db_session, group, "2", "Bernd", "Probe")
    horn = area(db_session, group, "Blasorchester")
    db_session.add(
        RegisterAreaPeriod(person_id=anna.id, value_id=horn.id, valid_from=date(2020, 1, 1))
    )
    db_session.commit()
    page = client.get(LIST).text
    assert 'id="bulk-modal"' in page and f'value="{anna.id}"' in page and "Alle auswählen" in page

    data = {
        "action": "assign",
        "kind": "areas",
        "areas_value": str(horn.id),
        "day": "2024-01-01",
        "person_id": [str(anna.id), str(bernd.id)],
        "return_to": f"{LIST}?q=a",
    }
    sent = client.post(BULK, data=data, follow_redirects=False)
    assert sent.status_code == 303 and sent.headers["location"] == f"{LIST}?q=a"
    text = client.get(LIST).text
    assert "1 Person erledigt." in text and "1 Person übersprungen: 1× Hat den Wert schon." in text
    assert len(periods_of(db_session, RegisterAreaPeriod, bernd)) == 1

    post(client, BULK, {**data, "action": "end", "day": "2024-06-30"})
    assert all(
        row.valid_to == date(2024, 6, 30)
        for owner in (anna, bernd)
        for row in periods_of(db_session, RegisterAreaPeriod, owner)
        if row.valid_from == date(2024, 1, 1)
    )
    # The return address is only taken for the list of the group
    sent = client.post(
        BULK, data={**data, "return_to": "https://evil.example/"}, follow_redirects=False
    )
    assert sent.headers["location"] == LIST


def test_bulk_refusals_and_status_kind(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """No selection, no value or an unknown action come back as a toast; status works too."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    post(client, BULK, {"action": "assign", "kind": "status", "status_value": str(active.id)})
    assert "Wähle mindestens eine Person." in client.get(LIST).text
    post(client, BULK, {"action": "assign", "kind": "status", "person_id": [str(anna.id)]})
    text = client.get(LIST).text
    assert "Es fehlt der Wert." in text and 'data-field="status_value"' in text
    post(client, BULK, {"action": "x", "kind": "status"})
    assert 'data-field="action"' in client.get(LIST).text
    post(
        client,
        BULK,
        {
            "action": "assign",
            "kind": "status",
            "status_value": str(active.id),
            "person_id": [str(anna.id)],
            "day": "2024-01-01",
        },
    )
    (row,) = periods_of(db_session, RegisterStatusPeriod, anna)
    assert row.valid_from == date(2024, 1, 1) and row.value_id == active.id


@pytest.mark.parametrize("action", ["assign", "end"])
def test_a_wrong_year_for_several_people_stands_at_the_day(
    client: TestClient, db_session: Session, group: Group, settings: Settings, action: str
) -> None:
    """The dialog has one day for both actions, the service a start and an end (#1183)."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    data = {"kind": "status", "status_value": str(active.id), "person_id": [str(anna.id)]}
    post(client, BULK, {**data, "action": action, "day": "0026-01-01"})

    text = client.get(LIST).text
    assert "Bitte prüfe das Jahr." in text and 'data-field="day"' in text
    assert periods_of(db_session, RegisterStatusPeriod, anna) == []


def test_rights_module_switch_and_foreign_club(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A reader gets 403, a module that is off 404, a person or period of another club 404."""
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    ensure_default_values(db_session, foreign.account)
    other = person(db_session, foreign, "1", "Fritz", "Fremd")
    other_value = value(db_session, foreign, ValueKind.STATUS, "Aktiv")
    foreign_row = RegisterStatusPeriod(
        person_id=other.id, value_id=other_value.id, valid_from=date(2020, 1, 1)
    )
    db_session.add(foreign_row)
    own = person(db_session, group, "1", "Anna", "Beispiel")
    own_value = value(db_session, group, ValueKind.STATUS, "Aktiv")
    own_row = RegisterStatusPeriod(
        person_id=own.id, value_id=own_value.id, valid_from=date(2020, 1, 1)
    )
    db_session.add(own_row)
    db_session.commit()
    ours = f"{LIST}/{own.id}/periods/status"

    login(db_session, group, client, settings, COMMITTEE_KEY)
    for path in (
        ours,
        f"{ours}/switch",
        f"{ours}/{own_row.id}/edit",
        f"{ours}/{own_row.id}/delete",
        BULK,
    ):
        assert client.post(path, data={}, follow_redirects=False).status_code == 403

    login(db_session, group, client, settings, "mitglieder")
    form = {"value_id": str(own_value.id)}
    assert client.post(f"{LIST}/{other.id}/periods/status", data=form).status_code == 404
    theirs = f"{LIST}/{other.id}/periods/status/{foreign_row.id}"
    assert client.post(f"{theirs}/delete", data={}).status_code == 404
    assert client.post(f"{ours}/{foreign_row.id}/edit", data=form).status_code == 404
    assert client.post(f"{ours}/{foreign_row.id}/delete", data={}).status_code == 404
    assert client.post(f"{LIST}/{own.id}/periods/unknown", data=form).status_code == 404
    # A foreign person in a bulk action is skipped like an unknown one
    post(
        client,
        BULK,
        {
            "action": "assign",
            "kind": "status",
            "status_value": str(own_value.id),
            "person_id": [str(other.id)],
        },
    )
    assert periods_of(db_session, RegisterStatusPeriod, other) == [foreign_row]

    group.enabled_modules = []
    db_session.commit()
    assert client.post(ours, data=form).status_code == 404
    assert client.post(BULK, data={}).status_code == 404
