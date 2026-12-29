# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the list and the master sheet of the people of the card index (#711).

Covers ``/g/{slug}/register/people`` and ``/people/{id}``: the list with search, filters that hold
on a day and paging, the master sheet with its sections (empty ones are left out), the memo only
for whoever may edit, and the rights (403 without reading, 404 for a module that is off or a
person of another club). All people are invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import HTMX, log_in
from tests.register_link_helpers import lend_to
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY
from tutti.history.service import record_event
from tutti.models import (
    ContactKind,
    Group,
    Instrument,
    ObjectEvent,
    RegisterAreaPeriod,
    RegisterContact,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    Sharing,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.history import PERSON_KIND

LIST = "/g/beispiel/register/people"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    made = make_group(db_session, "beispiel")
    switch_modules(db_session, made, {"mitglieder"})
    return made


def login(db: Session, group: Group, client: TestClient, settings: Settings, *roles: str) -> User:
    """Creates a member with module roles and logs them in.

    :param db: Database session.
    :param group: The group to join.
    :param client: Test client.
    :param settings: Settings of the app.
    :param roles: Keys of standard roles.
    :return: The member.
    """
    user = make_user(db, "Mia")
    add_member(db, group, user, Role.MEMBER, extra_roles=roles)
    log_in(client, user, settings)
    return user


def person(
    db: Session, group: Group, number: str, first: str, last: str, **fields
) -> RegisterPerson:  # noqa: ANN003
    """Stores a person of the club of the group.

    :param db: Database session.
    :param group: A group of the club.
    :param number: Member number.
    :param first: First name.
    :param last: Last name.
    :param fields: More columns.
    :return: The person.
    """
    made = RegisterPerson(
        account_id=group.account_id,
        member_number=number,
        first_name=first,
        last_name=last,
        **fields,
    )
    db.add(made)
    db.commit()
    return made


def value(db: Session, group: Group, kind: ValueKind, name: str) -> RegisterValue:
    """Loads a value of the club by name.

    :param db: Database session.
    :param group: A group of the club.
    :param kind: The list.
    :param name: Its name.
    :return: The value.
    """
    return db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == kind,
            RegisterValue.name == name,
        )
    ).one()


def test_empty_list_shows_the_empty_state(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Without people the list says so instead of showing an empty table."""
    login(db_session, group, client, settings, "mitglieder")
    page = client.get(LIST)
    assert page.status_code == 200
    assert "Keine Mitglieder gefunden." in page.text
    assert "<table" not in page.text


def test_list_search_and_columns(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Search matches name, number, city and phone; the column choice hides a column."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel", city="Musterhausen")
    person(db_session, group, "2", "Bernd", "Probe", city="Beispielstadt")
    db_session.add(RegisterContact(person_id=anna.id, kind=ContactKind.MOBILE, value="0151 99887"))
    db_session.commit()

    page = client.get(LIST)
    assert "Anna Beispiel" in page.text and "Bernd Probe" in page.text
    assert f"{LIST}/{anna.id}" in page.text
    assert "Musterhausen" in page.text

    assert "Bernd" not in client.get(LIST, params={"q": "Musterhausen"}).text
    assert "Bernd" not in client.get(LIST, params={"q": "99887"}).text
    assert "Anna" not in client.get(LIST, params={"q": "Probe"}).text
    assert "Anna" not in client.get(LIST, params={"q": "2"}).text

    narrow = client.get(LIST, params={"cols": "status"})
    assert "Musterhausen" not in narrow.text
    assert "Anna Beispiel" in narrow.text


def test_area_filter_holds_on_the_reference_day(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The area filter and the date show who was in the area on that day."""
    login(db_session, group, client, settings, "mitglieder")
    area = value(db_session, group, ValueKind.AREA, "Förderverein")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    person(db_session, group, "2", "Bernd", "Probe")
    db_session.add(
        RegisterAreaPeriod(
            person_id=anna.id,
            value_id=area.id,
            valid_from=date(2020, 1, 1),
            valid_to=date(2022, 12, 31),
        )
    )
    db_session.commit()
    params = {"area": str(area.id)}
    inside = client.get(LIST, params={**params, "on": "2021-06-01"})
    assert "Anna Beispiel" in inside.text and "Bernd" not in inside.text
    assert "Förderverein" in inside.text
    assert "Anna" not in client.get(LIST, params={**params, "on": "2024-06-01"}).text
    # A reset link appears with an applied filter; garbage in the query is ignored
    assert "Zurücksetzen" in inside.text
    assert client.get(LIST, params={"area": "x", "on": "gestern", "sort": "?"}).status_code == 200


def test_status_instrument_filters_and_sort(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Status and instrument filter, the main status shows as a badge, sort reverses."""
    login(db_session, group, client, settings, "mitglieder")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    anna = person(db_session, group, "1", "Anna", "Beispiel", birth_date=date(1990, 1, 1))
    person(db_session, group, "2", "Zora", "Probe")
    instrument = db_session.scalars(select(Instrument)).first()
    assert instrument is not None
    db_session.add_all(
        [
            RegisterStatusPeriod(
                person_id=anna.id, value_id=active.id, valid_from=date(2000, 1, 1)
            ),
            RegisterInstrument(person_id=anna.id, instrument_id=instrument.id, rank=1),
        ]
    )
    db_session.commit()
    both = client.get(LIST, params={"status": str(active.id), "instrument": str(instrument.id)})
    assert "Anna Beispiel" in both.text and "Zora" not in both.text
    assert "nw-badge-accent" in both.text
    ordered = client.get(LIST, params={"sort": "-number"}).text
    assert ordered.index("Zora Probe") < ordered.index("Anna Beispiel")


def test_paging(client: TestClient, db_session: Session, group: Group, settings: Settings) -> None:
    """More people than one page show the pager and the second page."""
    login(db_session, group, client, settings, "mitglieder")
    for number in range(1, 13):
        person(db_session, group, str(number), f"Vorname{number}", "Beispiel")
    first = client.get(LIST, params={"per_page": 10})
    assert "Seite 1 von 2" in first.text and "Vorname11" not in first.text
    second = client.get(LIST, params={"per_page": 10, "page": 2})
    assert "Vorname11" in second.text and "Vorname1<" not in second.text


def test_sheet_shows_filled_sections_only(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A reader sees what exists on the master sheet and not the empty sections."""
    login(db_session, group, client, settings, COMMITTEE_KEY)
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    anna = person(
        db_session,
        group,
        "7",
        "Anna",
        "Beispiel",
        birth_date=date(1990, 6, 15),
        city="Musterhausen",
        occupation="Gärtnerin",
        memo="Bringt Kuchen mit",
    )
    db_session.add_all(
        [
            RegisterContact(
                person_id=anna.id,
                kind=ContactKind.EMAIL,
                value="anna@beispiel.example",
                sharing=Sharing.CLUB,
            ),
            RegisterStatusPeriod(
                person_id=anna.id, value_id=active.id, valid_from=date(2000, 1, 1)
            ),
        ]
    )
    db_session.commit()
    sheet = client.get(f"{LIST}/{anna.id}")
    assert sheet.status_code == 200
    assert "anna@beispiel.example" in sheet.text and "Eigener Verein" in sheet.text
    assert "Gärtnerin" in sheet.text and "Musterhausen" in sheet.text
    assert 'id="status-heading"' in sheet.text
    for missing in ("areas-heading", "functions-heading", "instruments-heading"):
        assert missing not in sheet.text
    assert "<dt>Geburtsname</dt>" not in sheet.text

    bare = person(db_session, group, "8", "Bernd", "Probe")
    text = client.get(f"{LIST}/{bare.id}").text
    for missing in ("contact-heading", "personal-heading", "status-heading", "memo-heading"):
        assert missing not in text


def test_memo_only_with_the_right_to_edit(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A reader sees the sheet without memo and history, the keeper sees both."""
    anna = person(db_session, group, "7", "Anna", "Beispiel", memo="Bringt Kuchen mit")
    login(db_session, group, client, settings, COMMITTEE_KEY)
    sheet = client.get(f"{LIST}/{anna.id}")
    assert sheet.status_code == 200
    assert "Bringt Kuchen mit" not in sheet.text and 'id="verlauf"' not in sheet.text
    assert client.get(f"{LIST}/{anna.id}/history").status_code == 403

    login(db_session, group, client, settings, "mitglieder")
    keeper_sheet = client.get(f"{LIST}/{anna.id}")
    assert "Bringt Kuchen mit" in keeper_sheet.text
    assert 'id="verlauf"' in keeper_sheet.text
    assert client.get(f"{LIST}/{anna.id}/history", headers=HTMX).status_code == 200


def test_rights_module_switch_and_foreign_club(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Plain members get 403, a module that is off 404, a person of another club 404."""
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    other = person(db_session, foreign, "1", "Fritz", "Fremd")
    own = person(db_session, group, "1", "Anna", "Beispiel")

    plain = make_user(db_session, "Ben")
    add_member(db_session, group, plain, Role.MEMBER)
    log_in(client, plain, settings)
    assert client.get(LIST).status_code == 403
    assert client.get(f"{LIST}/{own.id}").status_code == 403

    login(db_session, group, client, settings, "mitglieder")
    assert client.get(f"{LIST}/{other.id}").status_code == 404
    assert client.get(f"{LIST}/{other.id}/history").status_code == 404
    assert client.get(f"{LIST}/00000000-0000-0000-0000-000000000000").status_code == 404
    group.enabled_modules = []
    db_session.commit()
    assert client.get(LIST).status_code == 404
    assert client.get(f"{LIST}/{own.id}").status_code == 404


def refusal(client: TestClient) -> str:
    """Returns the list page, where the toast of the last refused post stands.

    :param client: Test client; the post before must not have followed its redirect.
    :return: HTML of the list page.
    """
    return client.get(LIST).text


def post(client: TestClient, path: str, data: dict) -> None:
    """Posts a form without following the redirect, so the toast is left for the next page.

    :param client: Test client.
    :param path: Path to post to.
    :param data: Form fields.
    """
    assert client.post(path, data=data, follow_redirects=False).status_code == 303


def test_create_with_start_status_and_next_number(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The dialog proposes the next number and "Aktiv"; saving leads to the new sheet."""
    login(db_session, group, client, settings, "mitglieder")
    person(db_session, group, "7", "Anna", "Beispiel")
    page = client.get(LIST)
    assert 'id="create-modal"' in page.text and 'value="8"' in page.text
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")

    sent = client.post(
        LIST,
        data={
            "member_number": "8",
            "first_name": "Bernd",
            "last_name": "Probe",
            "birth_date": "1980-02-03",
            "city": "Musterhausen",
            "status_id": str(active.id),
            "status_from": "2026-01-01",
        },
        follow_redirects=False,
    )
    assert sent.status_code == 303
    made = db_session.scalars(
        select(RegisterPerson).where(RegisterPerson.last_name == "Probe")
    ).one()
    assert sent.headers["location"] == f"{LIST}/{made.id}"
    assert made.member_number == "8" and made.city == "Musterhausen"
    period = db_session.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == made.id)
    ).one()
    assert period.value_id == active.id and period.valid_from == date(2026, 1, 1)
    sheet = client.get(sent.headers["location"])
    assert "Bernd Probe" in sheet.text and "Mitglied angelegt." in sheet.text


def test_create_without_status_and_empty_number(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """No status and an empty number give the next free number and no period."""
    login(db_session, group, client, settings, "mitglieder")
    client.post(LIST, data={"last_name": "Probe", "status_id": ""})
    made = db_session.scalars(select(RegisterPerson)).one()
    assert made.member_number == "1"
    assert not db_session.scalars(select(RegisterStatusPeriod)).all()


def test_create_refusals_stand_at_their_field(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A taken number and a missing name come back as a toast naming the field."""
    login(db_session, group, client, settings, "mitglieder")
    person(db_session, group, "5", "Anna", "Beispiel")
    sent = client.post(
        LIST, data={"member_number": "5", "last_name": "Probe"}, follow_redirects=False
    )
    assert sent.status_code == 303 and sent.headers["location"] == LIST
    text = refusal(client)
    assert "Diese Mitgliedsnummer gibt es schon." in text
    assert 'data-field="member_number"' in text and "data-nw-refused" in text

    post(client, LIST, {"member_number": "6"})
    assert 'data-field="first_name"' in refusal(client)
    post(client, LIST, {"last_name": "X", "birth_date": "kaputt"})
    assert "Bitte ein gültiges Datum eingeben." in refusal(client)
    post(client, LIST, {"last_name": "X", "status_from": "kaputt"})
    text = refusal(client)
    assert "Bitte ein gültiges Datum eingeben." in text and 'data-field="status_from"' in text
    post(client, LIST, {"last_name": "X", "birth_date": "2999-01-01"})
    assert 'data-field="birth_date"' in refusal(client)
    # The dialog calls the first status differently from the service (#1260)
    gone = value(db_session, group, ValueKind.STATUS, "Aktiv")
    gone.archived = True
    db_session.commit()
    post(client, LIST, {"last_name": "X", "status_id": str(gone.id)})
    text = refusal(client)
    assert "Dieser Status ist archiviert." in text and 'data-field="status_id"' in text
    assert len(db_session.scalars(select(RegisterPerson)).all()) == 1


def test_a_wrong_year_of_the_status_stands_at_its_field(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The dialog calls the start of the status differently from the service (#1183)."""
    login(db_session, group, client, settings, "mitglieder")
    active = value(db_session, group, ValueKind.STATUS, "Aktiv")
    data = {"last_name": "Probe", "status_id": str(active.id), "status_from": "0026-01-01"}
    post(client, LIST, data)

    text = refusal(client)
    assert "Bitte prüfe das Jahr." in text and 'data-field="status_from"' in text
    assert 'name="status_from"' in text
    assert not db_session.scalars(select(RegisterPerson)).all()


def test_duplicate_hint_and_confirmation(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A person with the same name and birth date is refused with links, then added on request."""
    login(db_session, group, client, settings, "mitglieder")
    twin = person(db_session, group, "1", "Anna", "Beispiel", birth_date=date(1990, 5, 5))
    data = {"first_name": "Anna", "last_name": "Beispiel", "birth_date": "1990-05-05"}
    post(client, LIST, data)
    page = client.get(LIST)
    assert 'data-field="confirm_duplicate"' in page.text
    assert f'href="{LIST}/{twin.id}"' in page.text and "new-confirm_duplicate" in page.text
    assert len(db_session.scalars(select(RegisterPerson)).all()) == 1
    # The hint is shown once
    assert "new-confirm_duplicate" not in client.get(LIST).text

    client.post(LIST, data={**data, "confirm_duplicate": "1"})
    assert len(db_session.scalars(select(RegisterPerson)).all()) == 2


def test_edit_master_data_and_contacts(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The edit dialog changes master data, the contacts dialog replaces the lines in order."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    other = person(db_session, group, "2", "Bernd", "Probe")
    sheet = client.get(f"{LIST}/{anna.id}").text
    assert 'id="edit-modal"' in sheet and 'id="contacts-modal"' in sheet
    assert 'id="delete-modal"' in sheet and "register-contacts.js" in sheet

    path = f"{LIST}/{anna.id}"
    sent = client.post(
        f"{path}/edit",
        data={
            "member_number": "1",
            "first_name": "Anna",
            "last_name": "Muster",
            "birth_date": "1990-01-02",
            "wedding_date": "",
            "city": "Beispielstadt",
            "memo": "Bringt Kuchen mit",
            "gema_free": "1",
            "no_honours": "1",
        },
        follow_redirects=False,
    )
    assert sent.status_code == 303 and sent.headers["location"] == path
    db_session.refresh(anna)
    assert anna.last_name == "Muster" and anna.gema_free and anna.birth_date == date(1990, 1, 2)
    assert anna.memo == "Bringt Kuchen mit" and anna.no_honours
    sheet = client.get(path).text
    assert "Möchte keine weiteren Ehrungen." in sheet and 'id="edit-no_honours"' in sheet

    # A number of another person and a bad date are refused and the sheet stays as it was
    post(client, f"{path}/edit", {"member_number": "2", "last_name": "Zwei"})
    assert 'data-field="member_number"' in client.get(path).text
    client.post(f"{path}/edit", data={"member_number": "1", "last_name": "A", "birth_date": "x"})
    db_session.refresh(anna)
    assert anna.last_name == "Muster"
    # Unchecked boxes switch it off
    client.post(f"{path}/edit", data={"member_number": "1", "last_name": "Muster"})
    db_session.refresh(anna)
    assert not anna.gema_free and not anna.no_honours and other.member_number == "2"
    assert "Möchte keine weiteren Ehrungen." not in client.get(path).text

    client.post(
        f"{path}/contacts",
        data={
            "contact_kind": ["mobile", "email", "phone"],
            "contact_scope": ["private", "business", "private"],
            "contact_value": ["0151 99887", "anna@example.org", ""],
            "contact_remark": ["", "Büro", ""],
            "contact_sharing": ["intern", "verein", "intern"],
        },
    )
    rows = db_session.scalars(
        select(RegisterContact)
        .where(RegisterContact.person_id == anna.id)
        .order_by(RegisterContact.position)
    ).all()
    assert [r.value for r in rows] == ["0151 99887", "anna@example.org"]
    assert rows[1].sharing == Sharing.CLUB and rows[1].remark == "Büro"
    page = client.get(path).text
    assert (
        "anna@example.org" in page
        and 'name="contact_value" maxlength="255" value="anna@example.org"' in page
    )

    # The empty line counts for the dialog, so the toast names the second one (#1260)
    broken = {"contact_kind": ["phone", "email"], "contact_value": ["", "kaputt"]}
    post(client, f"{path}/contacts", broken)
    page = client.get(path).text
    assert "Das ist keine gültige E-Mail-Adresse." in page
    assert 'data-field="contact_value#1"' in page
    client.post(f"{path}/contacts", data={})
    assert not db_session.scalars(
        select(RegisterContact).where(RegisterContact.person_id == anna.id)
    ).all()


def test_delete_and_blocked_delete(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Delete removes the person; an open loan refuses it with the hint to the status."""
    login(db_session, group, client, settings, "mitglieder")
    anna = person(db_session, group, "1", "Anna", "Beispiel")
    bernd = person(db_session, group, "2", "Bernd", "Probe")
    lend_to(db_session, group, bernd)
    blocked = client.post(f"{LIST}/{bernd.id}/delete", follow_redirects=False)
    assert blocked.headers["location"] == f"{LIST}/{bernd.id}"
    text = client.get(blocked.headers["location"]).text
    assert "1 offene Ausleihe (Noten)" in text and "bekommt den Status „Ausgetreten“" in text
    assert "data-nw-refused" not in text

    gone = client.post(f"{LIST}/{anna.id}/delete", follow_redirects=False)
    assert gone.headers["location"] == LIST
    assert db_session.get(RegisterPerson, anna.id) is None
    assert "Mitglied gelöscht." in client.get(LIST).text


def test_writing_needs_the_right_and_the_own_club(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Without "bearbeiten" no button and 403; a person of another club is 404; module off 404."""
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    other = person(db_session, foreign, "1", "Fritz", "Fremd")
    own = person(db_session, group, "1", "Anna", "Beispiel")

    login(db_session, group, client, settings, COMMITTEE_KEY)
    assert "create-modal" not in client.get(LIST).text
    assert "edit-modal" not in client.get(f"{LIST}/{own.id}").text
    assert client.post(LIST, data={"last_name": "X"}).status_code == 403
    for tail in ("edit", "contacts", "delete"):
        assert client.post(f"{LIST}/{own.id}/{tail}", data={}).status_code == 403

    editor = make_user(db_session, "Eva")
    add_member(db_session, group, editor, Role.MEMBER, extra_roles=("mitglieder",))
    log_in(client, editor, settings)
    for tail in ("edit", "contacts", "delete"):
        assert client.post(f"{LIST}/{other.id}/{tail}", data={}).status_code == 404
    assert db_session.get(RegisterPerson, other.id) is not None
    group.enabled_modules = []
    db_session.commit()
    assert client.post(LIST, data={"last_name": "X"}).status_code == 404


def test_history_shows_the_events_of_every_group_of_the_club_but_no_foreign_one(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A change made in group B shows in the history seen from group A; another club's never."""
    second = make_group(db_session, "zweite", account=group.account)
    switch_modules(db_session, second, {"mitglieder"})
    foreign = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    anna = person(db_session, group, "7", "Anna", "Beispiel")
    for owner, note in ((second, "Notiz aus der zweiten Gruppe"), (foreign, "Notiz von Fremden")):
        record_event(
            db_session,
            group_id=owner.id,
            kind=PERSON_KIND,
            object_id=anna.id,
            event="correction",
            note=note,
        )
    db_session.flush()
    # Past the session: it hands an event of a person over to a group of their club (#1204), here
    # the page itself must keep the foreign one out
    db_session.execute(
        update(ObjectEvent)
        .where(ObjectEvent.note == "Notiz von Fremden")
        .values(group_id=foreign.id)
    )
    db_session.commit()

    login(db_session, group, client, settings, "mitglieder")
    text = client.get(f"{LIST}/{anna.id}/history", headers=HTMX).text
    assert "Notiz aus der zweiten Gruppe" in text
    assert "Notiz von Fremden" not in text
