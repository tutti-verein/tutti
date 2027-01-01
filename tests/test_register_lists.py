# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the lists of the card index (#723): address, phone, birthdays, anniversaries, areas.

Sharing levels and consents decide what a list shows, the CSV is safe for spreadsheets, and a
plain member gets nothing. All people are invented, no test calls ``today()`` at import time.
"""

import re
from datetime import date, timedelta

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    ConsentKind,
    ContactKind,
    Group,
    RegisterConsent,
    RegisterContact,
    RegisterPerson,
    Role,
    Sharing,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import lists
from tutti.modules.mitglieder.people import PeopleFilter

LISTS = "/g/beispiel/register/lists"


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


def person(
    db: Session,
    group: Group,
    last: str,
    number: str,
    *,
    born: date | None = None,
    consent: bool = False,
    phone: tuple[str, Sharing] | None = None,
) -> RegisterPerson:
    """Stores a person, optionally with consent, birth date and a phone contact.

    :param db: Database session.
    :param group: A group of the club.
    :param last: Last name.
    :param number: Member number.
    :param born: Date of birth.
    :param consent: Whether the consent "Geburtstag" is given.
    :param phone: Number and sharing level of a mobile contact.
    :return: The person.
    """
    found = RegisterPerson(
        account_id=group.account_id,
        member_number=number,
        first_name="Erika",
        last_name=last,
        street="Hauptstraße 1",
        postal_code="12345",
        city="Beispielstadt",
        birth_date=born,
    )
    db.add(found)
    db.flush()
    if consent:
        db.add(RegisterConsent(person_id=found.id, kind=ConsentKind.BIRTHDAY, granted=True))
    if phone:
        db.add(
            RegisterContact(
                person_id=found.id, kind=ContactKind.MOBILE, value=phone[0], sharing=phone[1]
            )
        )
    db.commit()
    return found


def build(db: Session, group: Group, kind: str, **more) -> lists.ListTable:  # noqa: ANN003
    """Builds a list for the whole club.

    :param db: Database session.
    :param group: A group of the club.
    :param kind: Kind of list.
    :param more: ``first`` and ``last`` of a period.
    :return: The table.
    """
    return lists.build_list(db, group.account_id, kind, PeopleFilter(sort="name"), **more)


def test_phone_list_shows_only_shared_numbers(db_session: Session, group: Group) -> None:
    """A number "Nur Vorstand" never appears; club and association numbers do."""
    person(db_session, group, "Intern", "1", phone=("0111 INTERN", Sharing.INTERN))
    person(db_session, group, "Verein", "2", phone=("0222 VEREIN", Sharing.CLUB))
    person(db_session, group, "Verband", "3", phone=("0333 VERBAND", Sharing.ASSOCIATION))

    table = build(db_session, group, lists.PHONE)

    texts = {cell for row in table.rows for cell in row}
    assert "0222 VEREIN" in texts and "0333 VERBAND" in texts and "0111 INTERN" not in texts
    assert len(table.rows) == 2


def test_birthdays_need_consent_and_follow_the_period(db_session: Session, group: Group) -> None:
    """Only people with consent are listed, by day, with the age they turn."""
    soon = today() + timedelta(days=5)
    person(
        db_session, group, "Mit", "1", born=date(soon.year - 41, soon.month, soon.day), consent=True
    )
    person(db_session, group, "Ohne", "2", born=date(soon.year - 30, soon.month, soon.day))
    person(
        db_session,
        group,
        "Spaet",
        "3",
        born=date(soon.year - 20, soon.month, soon.day),
        consent=True,
    )

    inside = build(
        db_session, group, lists.BIRTHDAYS, first=today(), last=today() + timedelta(days=10)
    )
    outside = build(
        db_session,
        group,
        lists.BIRTHDAYS,
        first=today() + timedelta(days=20),
        last=today() + timedelta(days=30),
    )

    assert [row[1] for row in inside.rows] == ["Erika Mit", "Erika Spaet"]
    assert [row[2] for row in inside.rows] == ["41", "20"]
    assert outside.rows == ()


def test_anniversaries_round_birthday_and_wedding(db_session: Session, group: Group) -> None:
    """A 60th birthday and a 25th wedding day in the period are listed with consent only."""
    day = date(2027, 5, 10)
    found = person(db_session, group, "Jubel", "1", born=date(1967, 5, 10), consent=True)
    found.wedding_date = date(2002, 5, 10)
    quiet = person(db_session, group, "Still", "2", born=date(1967, 5, 10))
    quiet.wedding_date = date(2002, 5, 10)
    db_session.commit()

    table = build(db_session, group, lists.ANNIVERSARIES, first=day, last=day)

    assert sorted(row[2] for row in table.rows) == ["60. Geburtstag", "Hochzeitstag, 25 Jahre"]
    assert {row[1] for row in table.rows} == {"Erika Jubel"}


def test_round_birthdays_of_a_year(db_session: Session, group: Group) -> None:
    """50, 60, 70 and then every fifth year are listed by day, with consent only (#1438)."""
    born = {"Fuenfzig": 1977, "Fuenfundfuenfzig": 1972, "Siebzig": 1957, "Fuenfundsiebzig": 1952}
    for number, (name, year) in enumerate(born.items()):
        person(db_session, group, name, str(number), born=date(year, 12 - number, 3), consent=True)
    person(db_session, group, "Jung", "7", born=date(1997, 6, 1), consent=True)
    person(db_session, group, "Ohne", "8", born=date(1977, 6, 1))
    person(db_session, group, "Neujahr", "9", born=date(1937, 1, 1), consent=True)
    person(db_session, group, "Silvester", "10", born=date(1947, 12, 31), consent=True)
    person(db_session, group, "Schalt", "11", born=date(1952, 2, 29), consent=True)

    table = build(db_session, group, lists.ROUND_BIRTHDAYS, year=2027)

    assert table.rows == (
        ("01.01.2027", "Erika Neujahr", "90"),
        ("28.02.2027", "Erika Schalt", "75"),
        ("03.09.2027", "Erika Fuenfundsiebzig", "75"),
        ("03.10.2027", "Erika Siebzig", "70"),
        ("03.12.2027", "Erika Fuenfzig", "50"),
        ("31.12.2027", "Erika Silvester", "80"),
    )
    assert (table.first, table.last) == (date(2027, 1, 1), date(2027, 12, 31))
    assert "zugestimmt" in table.note


def test_the_year_of_the_round_birthdays_on_page_and_downloads(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The page starts with this year, steps keep the filters, the files name the year."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    person(db_session, group, "Rund", "1", born=date(1967, 5, 10), consent=True)
    person(db_session, group, "Still", "2", born=date(1967, 5, 10))
    log_in(client, user, settings)
    url = f"{LISTS}/round_birthdays"

    this_year = client.get(url)
    page = client.get(f"{url}?q=Rund&year=2027")
    csv_file = client.get(f"{url}.csv?year=2027")
    pdf = pymupdf.open(stream=client.get(f"{url}.pdf?year=2027").content, filetype="pdf")

    assert f"Runde Geburtstage {today().year}</h1>" in this_year.text
    assert "Erika Rund" in page.text and 'href="?q=Rund&amp;year=2028"' in page.text
    assert "Rund" in csv_file.text and "Still" not in csv_file.text
    assert "Runde Geburtstage 2027" in pdf[0].get_text() and "Still" not in pdf[0].get_text()
    assert 'href="?year=2199"' in (last := client.get(f"{url}?year=2200").text)
    assert "year=2201" not in last


def test_lists_have_a_menu_entry(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """ "Listen" follows "Mitglieder" and stays marked on a list (#1437)."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    log_in(client, user, settings)

    for path in (LISTS, f"{LISTS}/address"):
        marked = re.findall(r'<a[^>]*aria-current="page"[^>]*>', client.get(path).text)
        assert any(f'href="{LISTS}"' in link for link in marked), path
    menu = client.get("/g/beispiel/register/people").text
    assert menu.index('href="/g/beispiel/register/people"') < menu.index(f'href="{LISTS}"')


def test_csv_is_excel_ready_and_formulas_are_defused() -> None:
    """The CSV has a byte order mark and semicolons; formulas get a quote, phone numbers stay."""
    table = lists.ListTable(
        kind=lists.PHONE,
        title="x",
        columns=("Name", "Telefon"),
        rows=(("=SUM(A1)", "+49 123 456"), ("@cmd", "-+evil"), ("-1+HYPERLINK(x)", "+ cmd|x")),
    )

    text = lists.to_csv(table)

    assert text.startswith("\ufeffName;Telefon\r\n")
    assert "'=SUM(A1);+49 123 456" in text
    assert "'@cmd;'-+evil" in text
    assert "'-1+HYPERLINK(x);'+ cmd|x" in text


def test_pages_and_downloads(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Index, page, CSV and PDF work; an unknown kind is 404; a plain member gets 403."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    person(db_session, group, "Muster", "1")
    log_in(client, user, settings)

    index = client.get(LISTS)
    page = client.get(f"{LISTS}/address")
    csv_file = client.get(f"{LISTS}/address.csv")
    pdf = client.get(f"{LISTS}/address.pdf")
    unknown = client.get(f"{LISTS}/nonsense")
    period = client.get(f"{LISTS}/birthdays?first=2027-01-01&last=2027-03-31")

    assert "Telefonliste" in index.text and "Muster" in page.text
    assert csv_file.content.startswith(b"\xef\xbb\xbf") and b"Muster" in csv_file.content
    assert pdf.content.startswith(b"%PDF")
    assert "Muster" in pymupdf.open(stream=pdf.content, filetype="pdf")[0].get_text()
    assert unknown.status_code == 404 and period.status_code == 200
    assert "lists" in client.get("/g/beispiel/register/people").text


def test_plain_member_gets_no_list(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Without ``mitglieder.lesen`` every list route is refused."""
    user = make_user(db_session, "Otto Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)

    assert client.get(LISTS).status_code == 403
    assert client.get(f"{LISTS}/address.csv").status_code == 403


def test_leap_day_year_change_and_member_years(db_session: Session, group: Group) -> None:
    """29 February falls on 28 February, New Year is crossed, member years need a running status."""
    from tutti.models import RegisterStatusPeriod, RegisterValue, ValueKind

    person(db_session, group, "Schalt", "1", born=date(1968, 2, 29), consent=True)
    person(db_session, group, "Silvester", "2", born=date(1976, 12, 31), consent=True)
    member = person(db_session, group, "Treu", "3", born=date(1990, 7, 7), consent=True)
    gone = person(db_session, group, "Weg", "4", born=date(1990, 7, 7), consent=True)
    value = RegisterValue(account_id=group.account_id, kind=ValueKind.STATUS, name="Testaktiv")
    db_session.add(value)
    db_session.flush()
    for who, end in ((member, None), (gone, date(2020, 1, 1))):
        db_session.add(
            RegisterStatusPeriod(
                person_id=who.id,
                value_id=value.id,
                valid_from=date(2007, 6, 1),
                valid_to=end,
                counts_for_honours=True,
            )
        )
    db_session.commit()

    in_leap = build(
        db_session, group, lists.BIRTHDAYS, first=date(2029, 2, 1), last=date(2029, 3, 1)
    )
    over = build(
        db_session, group, lists.BIRTHDAYS, first=date(2026, 12, 20), last=date(2027, 1, 10)
    )
    years = build(
        db_session, group, lists.ANNIVERSARIES, first=date(2027, 6, 1), last=date(2027, 6, 1)
    )
    leap_year = build(
        db_session, group, lists.ANNIVERSARIES, first=date(2028, 2, 1), last=date(2028, 3, 1)
    )

    assert [row[0] for row in in_leap.rows] == ["28.02.2029"] and in_leap.rows[0][
        1
    ] == "Erika Schalt"
    assert [row[1] for row in over.rows] == ["Erika Silvester"]
    assert [(row[1], row[2]) for row in years.rows] == [("Erika Treu", "20 Jahre Mitglied")]
    assert [row[0] for row in leap_year.rows] == ["29.02.2028"]


def test_areas_list_and_foreign_people_and_the_cut(
    db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The area list sorts by area, people of another club never show, and a cut list says so."""
    from tests.factories import make_group as other_group
    from tutti.groups.accounts import create_account

    person(db_session, group, "Eins", "1", phone=("0222 VEREIN", Sharing.CLUB))
    person(db_session, group, "Zwei", "2", phone=("0333 VEREIN", Sharing.CLUB))
    foreign_group = other_group(
        db_session,
        "anderer",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    person(db_session, foreign_group, "Fremd", "9", phone=("0999 FREMD", Sharing.CLUB))

    areas = build(db_session, group, lists.AREAS)
    phone = build(db_session, group, lists.PHONE)
    monkeypatch.setattr(lists, "MAX_PEOPLE", 1)
    cut = build(db_session, group, lists.ADDRESS)

    assert {row[0] for row in areas.rows} == {"Ohne Bereich"}
    assert not any("FREMD" in cell or "Fremd" in cell for row in phone.rows for cell in row)
    assert len(cut.rows) == 1 and "ersten 1 Personen" in cut.note


@pytest.mark.parametrize(
    "query",
    [
        "birthdays?first=9999-12-01",
        "birthdays?first=9998-01-01",
        "birthdays?on=9999-12-31",
        "anniversaries?first=9998-01-01",
        "anniversaries.csv?on=9999-12-31",
        "birthdays?first=0001-01-01",
        "round_birthdays?year=1899",
        "round_birthdays.pdf?year=99999999999",
        "round_birthdays?on=9999-12-31",
    ],
)
def test_a_year_out_of_reach_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group, query: str
) -> None:
    """A period needs a year people live in (#1071)."""
    keeper = make_user(db_session, "Warti")
    add_member(db_session, group, keeper, Role.EDITOR)
    db_session.commit()
    log_in(client, keeper, settings)

    answer = client.get(f"{LISTS}/{query}")

    assert answer.status_code == 422
    assert "zwischen 1900 und 2200" in answer.text


def test_a_year_that_is_no_number_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The year of the round birthdays is a number, an empty one is this year."""
    keeper = make_user(db_session, "Warti")
    add_member(db_session, group, keeper, Role.EDITOR)
    db_session.commit()
    log_in(client, keeper, settings)

    assert client.get(f"{LISTS}/round_birthdays?year=bald").status_code == 422
    assert client.get(f"{LISTS}/round_birthdays?year=").status_code == 200


def test_the_last_year_allowed_has_a_full_list(db_session: Session, group: Group) -> None:
    """The edge of the range is not cut, and a list without a period takes any day."""
    born = date(2150, 3, 1)
    person(db_session, group, "Spaet", "1", born=born, consent=True)

    table = build(
        db_session, group, lists.BIRTHDAYS, first=date(2200, 1, 1), last=date(9999, 12, 31)
    )

    assert len(table.rows) == 3
    assert build(db_session, group, lists.ADDRESS, first=date(9999, 1, 1)).rows
