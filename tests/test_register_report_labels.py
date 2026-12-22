# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the report to the association and the address labels (#723, part 3).

The report counts by status, age group and gender (read off the form of address); labels need an
address and a valid format. All people are invented.
"""

from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import lists
from tutti.modules.mitglieder.label_pdf import address_lines
from tutti.modules.mitglieder.people import PeopleFilter

LISTS = "/g/beispiel/register/lists"
DAY = date(2027, 6, 1)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the member records on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    switch_modules(db_session, created, {"mitglieder"})
    db_session.commit()
    return created


def add_person(
    db: Session,
    group: Group,
    last: str,
    salutation: str,
    born: date | None,
    status: RegisterValue | None,
    **address: str,
) -> RegisterPerson:
    """Stores a person with a running status.

    :param db: Database session.
    :param group: A group of the club.
    :param last: Last name.
    :param salutation: Form of address.
    :param born: Date of birth.
    :param status: Status that runs since 2000, ``None`` for none.
    :param address: Address fields to set.
    :return: The person.
    """
    found = RegisterPerson(
        account_id=group.account_id,
        member_number=last,
        first_name="Erika",
        last_name=last,
        salutation=salutation,
        birth_date=born,
        **address,
    )
    db.add(found)
    db.flush()
    if status:
        db.add(
            RegisterStatusPeriod(
                person_id=found.id, value_id=status.id, valid_from=date(2000, 1, 1)
            )
        )
    db.commit()
    return found


def test_report_counts_by_status_age_and_gender(db_session: Session, group: Group) -> None:
    """Counts follow the status, the age group on the day and the form of address."""
    active = RegisterValue(account_id=group.account_id, kind=ValueKind.STATUS, name="Testaktiv")
    db_session.add(active)
    db_session.flush()
    add_person(db_session, group, "A", "Herr", date(2015, 1, 1), active)
    add_person(db_session, group, "B", "Frau Dr.", date(2015, 1, 1), active)
    add_person(db_session, group, "C", "", date(2000, 1, 1), active)
    add_person(db_session, group, "D", "Herr", date(1990, 1, 1), active)
    add_person(db_session, group, "E", "Frau", None, active)

    table = lists.build_list(
        db_session, group.account_id, lists.REPORT, PeopleFilter(sort="name", on=DAY)
    )

    rows = {(row[0], row[1]): row[2:] for row in table.rows}
    assert rows[("Testaktiv", "unter 18")] == ("1", "1", "0", "2")
    assert rows[("Testaktiv", "18 bis 27")] == ("0", "0", "1", "1")
    assert rows[("Testaktiv", "ab 28")] == ("1", "0", "0", "1")
    assert rows[("Testaktiv", "Alter unbekannt")] == ("0", "1", "0", "1")
    assert rows[("Gesamt", "")] == ("2", "2", "1", "5")


def test_address_lines_skip_people_without_address() -> None:
    """A label has name, street and town; without both street and town there is none."""
    full = RegisterPerson(
        first_name="Erika",
        last_name="Muster",
        street="Hauptstraße 1",
        postal_code="12345",
        city="Beispielstadt",
    )
    empty = RegisterPerson(first_name="Erika", last_name="Leer")

    assert address_lines(full) == ("Erika Muster", "Hauptstraße 1", "12345 Beispielstadt")
    assert address_lines(empty) == ()


def test_pages_and_label_download(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The report page works, labels come as PDF with a start position; bad input is refused."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    add_person(
        db_session,
        group,
        "Muster",
        "Herr",
        None,
        None,
        street="Hauptstraße 1",
        city="Beispielstadt",
    )
    add_person(db_session, group, "Ohne", "Herr", None, None)
    log_in(client, user, settings)

    report = client.get(f"{LISTS}/report")
    report_csv = client.get(f"{LISTS}/report.csv")
    page = client.get(f"{LISTS}/address")
    labels = client.get(f"{LISTS}/labels.pdf?start=4")
    bad_layout = client.get(f"{LISTS}/labels.pdf?layout=nonsense")
    bad_start = client.get(f"{LISTS}/labels.pdf?start=99")

    assert report.status_code == 200 and "Verbandsmeldung" in report.text
    assert report_csv.content.startswith(b"\xef\xbb\xbf")
    assert "Etiketten als PDF" in page.text
    assert labels.status_code == 200
    document = pymupdf.open("pdf", labels.content)
    assert "Muster" in document[0].get_text() and "Ohne" not in document[0].get_text()
    assert bad_layout.status_code == 404
    assert bad_start.status_code == 422


def test_plain_member_gets_no_labels(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Without the right to read the card index the labels are refused."""
    user = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    assert client.get(f"{LISTS}/labels.pdf").status_code == 403


def test_report_counts_everybody_and_names_nobody(
    db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report is not cut at the limit of the printed lists and shows no names."""
    for number in range(3):
        add_person(db_session, group, f"Geheim{number}", "Herr", None, None)
    monkeypatch.setattr(lists, "MAX_PEOPLE", 2)
    table = lists.build_list(db_session, group.account_id, lists.REPORT, PeopleFilter(on=DAY))

    assert table.rows[-1][-1] == "3"
    assert "Geheim" not in lists.to_csv(table) and "Erika" not in lists.to_csv(table)
    assert "ersten" not in table.note
