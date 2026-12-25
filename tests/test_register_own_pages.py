# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages "Meine Daten" and "Geänderte Daten" (#715).

Covers ``/g/{slug}/register/me`` (page, address, contacts, consents in modals), the page of the
keeper ``/register/changes`` with its "erledigt" button, the consents on the master sheet and the
column "Geburtstag" of the list. A member without a linked record gets 404, never sees another
person's data, and the notice list names parts, never values. All people are invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    ChangeGroup,
    ConsentKind,
    ContactKind,
    Group,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import changes, consents

ME = "/g/beispiel/register/me"
CHANGES = "/g/beispiel/register/changes"
PEOPLE = "/g/beispiel/register/people"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    made = make_group(db_session, "beispiel")
    switch_modules(db_session, made, {"mitglieder"})
    return made


def member(
    db: Session, group: Group, client: TestClient, settings: Settings, *roles: str, link: bool
) -> tuple[User, RegisterPerson | None]:
    """Creates a member, optionally linked to a record, and logs them in.

    :param db: Database session.
    :param group: The group to join.
    :param client: Test client.
    :param settings: Settings of the app.
    :param roles: Keys of standard roles.
    :param link: Whether to create a record linked to the login.
    :return: The user and their record, ``None`` without a link.
    """
    user = make_user(db, "Anna Beispiel")
    add_member(db, group, user, Role.MEMBER, extra_roles=roles)
    person = None
    if link:
        person = RegisterPerson(
            account_id=group.account_id,
            member_number="1",
            first_name="Anna",
            last_name="Beispiel",
            street="Gartenweg 1",
            memo="Interne Notiz",
            birth_date=date(1990, 3, 14),
            user_id=user.id,
        )
        db.add(person)
        db.commit()
    log_in(client, user, settings)
    return user, person


def other_person(db: Session, group: Group) -> RegisterPerson:
    """Stores a second person who is nobody's login.

    :param db: Database session.
    :param group: A group of the club.
    :return: The person, with a contact.
    """
    person = RegisterPerson(
        account_id=group.account_id,
        member_number="2",
        first_name="Bernd",
        last_name="Muster",
        street="Fremdweg 9",
    )
    db.add(person)
    db.flush()
    db.add(RegisterContact(person_id=person.id, kind=ContactKind.EMAIL, value="b@muster.example"))
    db.commit()
    return person


def test_the_page_shows_the_own_entry_and_nobody_elses(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The member sees their data and the dialogs, but no memo and nothing of another person."""
    member(db_session, group, client, settings, link=True)
    other_person(db_session, group)

    response = client.get(ME)

    assert response.status_code == 200
    page = response.text
    assert "Meine Daten" in page and "Gartenweg 1" in page
    assert "Foto auf der Website" in page and "Geburtstag in Listen" in page
    assert "own-address-modal" in page and "own-consents-modal" in page
    assert "Interne Notiz" not in page
    assert "Fremdweg" not in page and "b@muster.example" not in page and "Bernd" not in page


def test_without_a_linked_record_the_page_explains_and_every_post_is_404(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A login that belongs to no record reaches nothing, the page says who can link it (#1104)."""
    member(db_session, group, client, settings, link=False)
    other = other_person(db_session, group)
    contact = db_session.scalars(select(RegisterContact)).one()

    page = client.get(ME)
    assert page.status_code == 200
    assert "noch mit keinem Eintrag der Mitgliederkartei verbunden" in page.text
    assert "Fremdweg" not in page.text and "own-address-modal" not in page.text
    assert client.get(f"{ME}/people/{other.id}").status_code == 404
    assert client.post(f"{ME}/address", data={"street": "x"}).status_code == 404
    assert (
        client.post(f"{ME}/contacts", data={"kind": "email", "value": "a@b.example"}).status_code
        == 404
    )
    assert client.post(f"{ME}/consents", data={"consent": "birthday"}).status_code == 404
    assert client.post(f"{ME}/contacts/{contact.id}/delete").status_code == 404
    db_session.expire_all()
    assert db_session.get(RegisterContact, contact.id) is not None
    assert db_session.get(RegisterPerson, other.id).street == "Fremdweg 9"


def test_the_address_dialog_saves_and_opens_a_notice(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Saving the address changes it, and the keeper's notice names only the part."""
    _, person = member(db_session, group, client, settings, link=True)

    response = client.post(
        f"{ME}/address",
        data={"street": "Neuer Weg 3", "postal_code": "00000", "city": "Beispielstadt"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.expire_all()
    assert (person.street, person.city) == ("Neuer Weg 3", "Beispielstadt")
    notice = db_session.scalars(select(RegisterChangeNotice)).one()
    assert (notice.part, notice.person_id) == (ChangeGroup.ADDRESS, person.id)


def test_a_too_long_address_opens_the_dialog_again(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A refused entry redirects back with a red toast and changes nothing."""
    _, person = member(db_session, group, client, settings, link=True)

    response = client.post(f"{ME}/address", data={"street": "x" * 300}, follow_redirects=False)

    assert response.status_code in (303, 422)
    db_session.expire_all()
    assert person.street == "Gartenweg 1"
    assert db_session.scalars(select(RegisterChangeNotice)).all() == []


def test_contacts_are_added_edited_and_deleted_in_dialogs(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The three contact routes work on the own contacts and show on the page."""
    member(db_session, group, client, settings, link=True)

    added = client.post(
        f"{ME}/contacts",
        data={
            "kind": "email",
            "scope": "private",
            "value": "anna@beispiel.example",
            "sharing": "verein",
        },
        follow_redirects=False,
    )
    assert added.status_code == 303
    contact = db_session.scalars(select(RegisterContact)).one()
    assert "anna@beispiel.example" in client.get(ME).text

    edited = client.post(
        f"{ME}/contacts/{contact.id}/edit",
        data={
            "kind": "email",
            "scope": "business",
            "value": "anna@verein.example",
            "sharing": "intern",
        },
        follow_redirects=False,
    )
    assert edited.status_code == 303
    db_session.expire_all()
    assert (contact.value, contact.sharing.value) == ("anna@verein.example", "intern")
    parts = {n.part for n in db_session.scalars(select(RegisterChangeNotice))}
    assert parts == {ChangeGroup.CONTACT, ChangeGroup.SHARING}

    client.post(f"{ME}/contacts/{contact.id}/delete", follow_redirects=False)
    assert db_session.scalars(select(RegisterContact)).all() == []


def test_a_bad_contact_is_refused_and_another_persons_contact_is_404(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A wrong email address is refused, a foreign contact id answers 404 for edit and delete."""
    member(db_session, group, client, settings, link=True)
    other_person(db_session, group)
    foreign = db_session.scalars(select(RegisterContact)).one()

    bad = client.post(
        f"{ME}/contacts", data={"kind": "email", "value": "kein-mail"}, follow_redirects=False
    )
    edit = client.post(
        f"{ME}/contacts/{foreign.id}/edit", data={"kind": "email", "value": "x@y.example"}
    )
    delete = client.post(f"{ME}/contacts/{foreign.id}/delete")

    assert bad.status_code == 303
    assert (edit.status_code, delete.status_code) == (404, 404)
    db_session.expire_all()
    assert [c.value for c in db_session.scalars(select(RegisterContact))] == ["b@muster.example"]


def test_the_consent_dialog_sets_and_withdraws(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A checked box gives, an unchecked one withdraws; the page shows state and date."""
    _, person = member(db_session, group, client, settings, link=True)

    client.post(
        f"{ME}/consents", data={"consent": ["birthday", "photo_web"]}, follow_redirects=False
    )
    db_session.expire_all()
    assert consents.allows(db_session, person, ConsentKind.BIRTHDAY)
    assert consents.allows(db_session, person, ConsentKind.PHOTO_WEB)
    assert "erteilt" in client.get(ME).text

    client.post(f"{ME}/consents", data={"consent": ["birthday"]}, follow_redirects=False)
    db_session.expire_all()
    assert consents.allows(db_session, person, ConsentKind.BIRTHDAY)
    assert not consents.allows(db_session, person, ConsentKind.PHOTO_WEB)
    assert "widerrufen am" in client.get(ME).text
    assert {n.part for n in db_session.scalars(select(RegisterChangeNotice))} == {
        ChangeGroup.CONSENT
    }


def test_the_keeper_sees_notices_without_values_and_ticks_them_off(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The list names person and part, never the changed value; "Erledigt" closes the notice."""
    anna = make_user(db_session, "Anna Beispiel")
    add_member(db_session, group, anna, Role.MEMBER)
    person = RegisterPerson(
        account_id=group.account_id,
        member_number="1",
        first_name="Anna",
        last_name="Beispiel",
        street="Geheimweg 77",
        user_id=anna.id,
    )
    db_session.add(person)
    db_session.commit()
    notice = changes.note_change(db_session, person, ChangeGroup.ADDRESS, anna.id)
    db_session.commit()
    member(db_session, group, client, settings, "mitglieder", link=False)

    listed = client.get(CHANGES)

    assert listed.status_code == 200
    assert "Anna Beispiel" in listed.text and "Anschrift" in listed.text
    assert "Geheimweg" not in listed.text
    assert client.get("/g/beispiel/register").text.count("nw-badge-accent") >= 1
    done = client.post(f"{CHANGES}/{notice.id}/done", follow_redirects=False)
    assert done.status_code == 303
    assert "Keine offenen Änderungen" in client.get(CHANGES).text
    assert client.post(f"{CHANGES}/{'0' * 8}-0000-0000-0000-{'0' * 12}/done").status_code == 404


def test_a_reader_without_the_write_right_cannot_open_the_changes(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The list is for ``mitglieder.bearbeiten``; the committee role may only read."""
    member(db_session, group, client, settings, "committee", link=False)

    assert client.get(CHANGES).status_code == 403


def test_the_master_sheet_shows_the_consents_and_the_keeper_sets_them(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """Readers see the four consents, the keeper's dialog stores a paper consent in his name."""
    person = other_person(db_session, group)
    user, _ = member(db_session, group, client, settings, "mitglieder", link=False)

    sheet = client.get(f"{PEOPLE}/{person.id}")
    assert sheet.status_code == 200
    assert "Foto in Tutti" in sheet.text and "consents-modal" in sheet.text

    saved = client.post(
        f"{PEOPLE}/{person.id}/consents", data={"consent": ["association"]}, follow_redirects=False
    )
    assert saved.status_code == 303
    row = db_session.scalars(select(RegisterConsent)).one()
    assert (row.kind, row.granted, row.changed_by_id) == (ConsentKind.ASSOCIATION, True, user.id)
    assert db_session.scalars(select(RegisterChangeNotice)).all() == []
    assert "Anna Beispiel" in client.get(f"{PEOPLE}/{person.id}").text


def test_the_list_column_birthday_needs_the_consent(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The column "Geburtstag" is empty without the consent and shows day and month with it."""
    member(db_session, group, client, settings, "mitglieder", link=False)
    person = RegisterPerson(
        account_id=group.account_id,
        member_number="7",
        first_name="Clara",
        last_name="Probe",
        birth_date=date(1988, 11, 23),
    )
    db_session.add(person)
    db_session.commit()

    assert "23.11." not in client.get(PEOPLE).text

    db_session.add(RegisterConsent(person_id=person.id, kind=ConsentKind.BIRTHDAY, granted=True))
    db_session.commit()

    assert "23.11." in client.get(PEOPLE).text


def test_a_member_with_only_the_notenwart_role_reaches_the_own_sheet(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The editor replaces "Mitglied" but, like every standard role, keeps ``mitglieder.selbst``."""
    user = make_user(db_session, "Clara Probe")
    add_member(db_session, group, user, Role.EDITOR, extra_roles=())
    db_session.add(
        RegisterPerson(
            account_id=group.account_id,
            member_number="7",
            first_name="Clara",
            last_name="Probe",
            user_id=user.id,
        )
    )
    db_session.commit()
    log_in(client, user, settings)

    response = client.get(ME)

    assert response.status_code == 200
    assert "Meine Daten" in response.text


def test_without_membership_data_the_section_says_so(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A hint instead of an empty card without any entry; with a status there is none (#1248)."""
    _, person = member(db_session, group, client, settings, link=True)
    hint = "Noch keine Angaben zur Mitgliedschaft eingetragen."

    def section() -> str:
        """Reads the section "Mitgliedschaft".

        :return: Its HTML.
        """
        return client.get(ME).text.split('id="membership-heading"')[1].split("</section>")[0]

    assert hint in section() and "<dl" not in section()
    active = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.name == "Aktiv",
        )
    ).one()
    # Ended with an unknown start: no running entry, but the hint on the start says there was one
    period = RegisterStatusPeriod(
        person_id=person.id, value_id=active.id, valid_from=None, valid_to=date(2020, 1, 1)
    )
    db_session.add(period)
    db_session.commit()
    ended = section()
    assert "ist der Beginn nicht bekannt" in ended
    assert hint not in ended and "<dl" not in ended
    period.valid_from, period.valid_to = date(2015, 1, 1), None
    db_session.commit()
    assert hint not in section() and "<dd>Aktiv</dd>" in section()
