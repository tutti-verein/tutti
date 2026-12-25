# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the master sheet PDF (#723): one person, a collection by the list filters, rights.

The memo goes on the page only for a keeper, a person of another club answers 404, and the file is
a real PDF that carries the name. All people are invented, no test calls ``today()`` at import.
"""

from dataclasses import replace
from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti import i18n
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Group, RegisterContact, RegisterPerson, Role
from tutti.models.register import ContactKind, Sharing
from tutti.modules import switch_modules
from tutti.modules.mitglieder.active_years import ActiveYears
from tutti.modules.mitglieder.people import person_sheet
from tutti.modules.mitglieder.person_pdf import page_for

PEOPLE = "/g/beispiel/register/people"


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


def person(db: Session, group: Group, last: str, number: str, memo: str = "") -> RegisterPerson:
    """Stores a person with a phone contact.

    :param db: Database session.
    :param group: A group of the club.
    :param last: Last name.
    :param number: Member number.
    :param memo: Memo text.
    :return: The person.
    """
    found = RegisterPerson(
        account_id=group.account_id,
        member_number=number,
        first_name="Erika",
        last_name=last,
        city="Beispielstadt",
        memo=memo,
    )
    db.add(found)
    db.flush()
    db.add(
        RegisterContact(
            person_id=found.id, kind=ContactKind.PHONE, value="0123 456", sharing=Sharing.INTERN
        )
    )
    db.commit()
    return found


def text_of(data: bytes) -> str:
    """Reads the text of all pages of a PDF.

    :param data: The file.
    :return: The text.
    """
    document = pymupdf.open(stream=data, filetype="pdf")
    return "\n".join(page.get_text() for page in document)


def test_memo_only_for_keepers_and_no_bank_data(db_session: Session, group: Group) -> None:
    """The memo is on the page only with ``with_memo``; no section is about bank data."""
    found = person(db_session, group, "Muster", "1", memo="Geheime Notiz")
    sheet = person_sheet(db_session, group.account_id, found.id)

    plain = page_for(sheet, with_memo=False)
    keeper = page_for(sheet, with_memo=True)

    assert "Geheime Notiz" not in repr(plain)
    assert "Geheime Notiz" in repr(keeper)
    assert not any("IBAN" in title or "Bank" in title for title, _facts in keeper.sections)


@pytest.mark.parametrize(
    ("language", "active"),
    [("de", "seit 01.07.2014, 12,5 Jahre"), ("en", "since Jul 1, 2014, 12.5 years")],
)
def test_the_active_years_follow_the_language(
    db_session: Session, group: Group, language: i18n.Language, active: str
) -> None:
    """The years stand on the page with the decimal sign of the language (#1103)."""
    found = person(db_session, group, "Muster", "1")
    sheet = replace(
        person_sheet(db_session, group.account_id, found.id),
        active_years=ActiveYears(since=date(2014, 7, 1), total_days=4566),
    )

    token = i18n.set_language(language)
    try:
        page = page_for(sheet, with_memo=False)
    finally:
        i18n.reset_language(token)

    assert active in repr(page)


def test_pdf_routes_send_pdfs_and_hide_other_clubs(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """One sheet and a filtered collection are PDFs with the names; a foreign person is 404."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    first = person(db_session, group, "Muster", "1")
    person(db_session, group, "Zweiter", "2")
    other = make_group(
        db_session,
        "anderer",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    foreign = person(db_session, other, "Fremd", "9")
    log_in(client, user, settings)

    one = client.get(f"{PEOPLE}/{first.id}/sheet.pdf")
    many = client.get(f"{PEOPLE}/sheets.pdf?q=Zweiter")
    nobody = client.get(f"{PEOPLE}/{foreign.id}/sheet.pdf")
    listing = client.get(PEOPLE)

    assert one.status_code == 200 and one.content.startswith(b"%PDF")
    assert "Muster" in text_of(one.content) and "0123 456" in text_of(one.content)
    assert many.status_code == 200
    assert "Zweiter" in text_of(many.content) and "Muster" not in text_of(many.content)
    assert nobody.status_code == 404
    assert "sheets.pdf" in listing.text


def test_a_plain_member_gets_no_sheet(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Without ``mitglieder.lesen`` the downloads are refused."""
    user = make_user(db_session, "Otto Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    found = person(db_session, group, "Muster", "1")
    log_in(client, user, settings)

    assert client.get(f"{PEOPLE}/{found.id}/sheet.pdf").status_code == 403
    assert client.get(f"{PEOPLE}/sheets.pdf").status_code == 403


def test_a_very_long_memo_runs_over_pages_and_the_name_is_safe(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A memo taller than a page continues on the next page; an odd number gives a valid header."""
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    memo = "\n".join(f"Zeile {n} der Notiz" for n in range(150))
    found = person(db_session, group, "Muster", 'A"B/ü', memo=memo)
    log_in(client, user, settings)

    response = client.get(f"{PEOPLE}/{found.id}/sheet.pdf")
    document = pymupdf.open(stream=response.content, filetype="pdf")

    assert response.status_code == 200 and document.page_count >= 3
    text = text_of(response.content)
    assert "Zeile 0 der Notiz" in text and "Zeile 149 der Notiz" in text
    for page in document:
        assert all(block[3] <= page.rect.height for block in page.get_text("blocks"))
