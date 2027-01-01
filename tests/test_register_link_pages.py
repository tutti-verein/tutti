# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the web pages that link the card index to logins (#713).

Covers the section "Zugang" of the master sheet (keeper and reader), creating an access link (shown
once with a QR code, the database holds the hash), revoking it, linking and unlinking by hand, and
the claim flow ``/register/link/<token>``: sign in, confirm, land in the group of the area; a second
use, an expired link and a refused claim. All names are invented.
"""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.register_link_helpers import give_area, make_club, make_person, membership_of
from tutti.clock import now, today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    Group,
    MembershipSource,
    ObjectEvent,
    PlanningPerson,
    RegisterAccessLink,
    RegisterPerson,
    Role,
    User,
)
from tutti.modules.mitglieder.access_links import hash_token
from tutti.modules.mitglieder.link_routes import claim_context

SHEET = "/g/kapelle/register/people"
CLAIM = "/register/link"


@pytest.fixture
def kapelle(db_session: Session) -> Group:
    """Creates the group ``kapelle`` of a club with the module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    (group,) = make_club(db_session, "kapelle")
    return group


def sign_in(db: Session, group: Group, client: TestClient, settings: Settings, *roles: str) -> User:
    """Creates a member with module roles and signs them in.

    :param db: Database session.
    :param group: The group to join.
    :param client: Test client.
    :param settings: Settings of the app.
    :param roles: Keys of standard roles.
    :return: The member.
    """
    user = make_user(db, "Mia Wart")
    add_member(db, group, user, Role.MEMBER, extra_roles=roles)
    log_in(client, user, settings)
    return user


def create_token(client: TestClient, person: RegisterPerson) -> str:
    """Creates an access link on the sheet and reads the token from the page.

    :param client: Test client of a keeper.
    :param person: The person.
    :return: The token of the link.
    """
    page = client.post(f"{SHEET}/{person.id}/access-link")
    assert page.status_code == 200
    return re.search(r"/register/link/([\w-]+)", page.text).group(1)


def test_sheet_section_for_keeper_and_reader(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The keeper sees the buttons, a reader only the linked name, or nothing."""
    anna = make_person(db_session, kapelle.account, "1")
    linked_user = make_user(db_session, "Berta Konto")
    berta = make_person(db_session, kapelle.account, "2", "Probe", user=linked_user)
    make_user(db_session, "Clara Wartend")
    db_session.commit()

    sign_in(db_session, kapelle, client, settings, "mitglieder")
    free = client.get(f"{SHEET}/{anna.id}").text
    assert 'id="zugang"' in free and "Zugangslink erzeugen" in free
    assert 'id="link-user-modal"' in free and "Es wird nie automatisch verbunden" in free
    assert "Clara Wartend" in free  # a candidate of the dialog
    assert "Berta Konto" not in free  # linked already
    bound = client.get(f"{SHEET}/{berta.id}").text
    assert "Verbunden mit Berta Konto." in bound
    assert 'id="unlink-modal"' in bound and "Verbindung lösen" in bound

    sign_in(db_session, kapelle, client, settings, COMMITTEE_KEY)
    assert 'id="zugang"' not in client.get(f"{SHEET}/{anna.id}").text
    reader = client.get(f"{SHEET}/{berta.id}").text
    assert "Verbunden mit Berta Konto." in reader
    assert "Verbindung lösen" not in reader and "Zugangslink erzeugen" not in reader
    assert "link-user-modal" not in reader


def test_candidate_search_matches_the_name_only(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The search narrows the list by name and never by e-mail address."""
    anna = make_person(db_session, kapelle.account, "1")
    other = make_user(db_session, "Clara Suche")
    sign_in(db_session, kapelle, client, settings, "mitglieder")

    by_name = client.get(f"{SHEET}/{anna.id}", params={"user_q": "suche"}).text
    assert f'value="{other.id}"' in by_name and 'data-open-on-search="1"' in by_name
    by_mail = client.get(f"{SHEET}/{anna.id}", params={"user_q": other.email}).text
    assert f'value="{other.id}"' not in by_mail and "Kein passender Benutzer" in by_mail


def test_create_link_shows_it_once_and_stores_only_the_hash(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The new link page holds URL, expiry and an inline QR code; the sheet never the token."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")

    page = client.post(f"{SHEET}/{anna.id}/access-link")

    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    token = re.search(r"/register/link/([\w-]+)", page.text).group(1)
    assert len(token) >= 43
    assert "<svg" in page.text and 'data-copy-target="access-url"' in page.text
    expiry = (now() + timedelta(days=14)).strftime("%d.%m.%Y")
    assert expiry in page.text
    (stored,) = db_session.scalars(select(RegisterAccessLink)).all()
    assert stored.token_hash == hash_token(token) and token not in stored.token_hash
    sheet = client.get(f"{SHEET}/{anna.id}").text
    assert token not in sheet and "Neuer Link" in sheet and "Widerrufen" in sheet


def test_revoke_ends_the_link(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A revoked link no longer opens and the sheet offers a new one again."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)

    sent = client.post(f"{SHEET}/{anna.id}/access-link/revoke", follow_redirects=False)

    assert sent.status_code == 303 and sent.headers["location"].endswith("#zugang")
    assert "Neuer Link" not in client.get(f"{SHEET}/{anna.id}").text
    assert client.get(f"{CLAIM}/{token}").status_code == 404
    link = db_session.scalars(select(RegisterAccessLink)).one()
    db_session.refresh(link)
    assert link.revoked_at is not None


def test_link_and_unlink_by_hand(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The keeper picks a login, it joins the group of the area, unlinking removes it again."""
    anna = make_person(db_session, kapelle.account, "1")
    give_area(db_session, anna, kapelle, today() - timedelta(days=30))
    waiting = make_user(db_session, "Berta Wartend")
    sign_in(db_session, kapelle, client, settings, "mitglieder")

    sent = client.post(
        f"{SHEET}/{anna.id}/user", data={"user_id": str(waiting.id)}, follow_redirects=False
    )

    assert sent.status_code == 303
    db_session.refresh(anna)
    assert anna.user_id == waiting.id
    membership = membership_of(db_session, kapelle, waiting)
    assert membership is not None and membership.source == MembershipSource.REGISTER

    sent = client.post(f"{SHEET}/{anna.id}/user/unlink", follow_redirects=False)

    assert sent.status_code == 303
    db_session.refresh(anna)
    assert anna.user_id is None and membership_of(db_session, kapelle, waiting) is None
    # Nothing to unlink any more: a red toast, no error page
    again = client.post(f"{SHEET}/{anna.id}/user/unlink", follow_redirects=False)
    assert again.status_code == 303
    # An unknown login answers 404 without text
    unknown = client.post(f"{SHEET}/{anna.id}/user", data={"user_id": str(anna.id)})
    assert unknown.status_code == 404


@pytest.mark.parametrize("wrong", [False, True], ids=["left", "wrong"])
def test_the_dialog_asks_whether_the_link_was_wrong(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings, wrong: bool
) -> None:
    """The checkbox is off; when set, the helper card of the login is not noted as theirs."""
    berta = make_user(db_session, "Berta Beispiel")
    anna = make_person(db_session, kapelle.account, "1", user=berta)
    membership = add_member(db_session, kapelle, berta)
    card = PlanningPerson(group_id=kapelle.id, last_name="Beispiel", membership_id=membership.id)
    db_session.add(card)
    db_session.commit()
    sign_in(db_session, kapelle, client, settings, "mitglieder")

    page = client.get(f"{SHEET}/{anna.id}").text
    box = re.search(r'<input[^>]*name="wrong_link"[^>]*>', page)
    assert box is not None and "checked" not in box[0]
    assert "Die Verknüpfung war falsch" in page

    client.post(f"{SHEET}/{anna.id}/user/unlink", data={"wrong_link": "true"} if wrong else {})

    db_session.expire_all()
    assert anna.user_id is None
    assert card.former_register_person_id == (None if wrong else anna.id)


def test_with_several_clubs_the_dialog_points_to_the_access_link(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """Waiting users are missing in the dialog, which then says how they get in (#1125)."""
    anna = make_person(db_session, kapelle.account, "1")
    make_user(db_session, "Berta Wartend")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    hint = "Erzeuge für diese Person einen Zugangslink."

    alone = client.get(f"{SHEET}/{anna.id}").text
    create_account(db_session, "Anderer Verein", [make_user(db_session, "Chefin")])
    db_session.commit()
    several = client.get(f"{SHEET}/{anna.id}").text

    assert "Berta Wartend" in alone and hint not in alone
    assert "Berta Wartend" not in several and hint in several


def test_write_routes_need_the_right_to_edit(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A reader gets 403 on every write route of the section."""
    anna = make_person(db_session, kapelle.account, "1")
    waiting = make_user(db_session, "Berta Wartend")
    sign_in(db_session, kapelle, client, settings, COMMITTEE_KEY)

    for tail, data in (
        ("access-link", {}),
        ("access-link/revoke", {}),
        ("access-link/sheet.pdf", {"token": "x"}),
        ("user", {"user_id": str(waiting.id)}),
        ("user/unlink", {}),
    ):
        assert client.post(f"{SHEET}/{anna.id}/{tail}", data=data).status_code == 403
    assert db_session.scalars(select(RegisterAccessLink)).all() == []


def test_claim_flow_lands_in_the_group_of_the_area(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A new user confirms the link and lands in the group of the pre-assigned area; once only."""
    anna = make_person(db_session, kapelle.account, "17")
    give_area(db_session, anna, kapelle, today() - timedelta(days=30))
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)

    newcomer = make_user(db_session, "Neu Angemeldet")
    log_in(client, newcomer, settings)
    page = client.get(f"{CLAIM}/{token}")
    assert page.status_code == 200
    assert "Bist du Erika Muster, Mitglied Nr. 17 bei" in page.text
    assert "Ja, das bin ich" in page.text
    # Opening the page links nothing
    db_session.refresh(anna)
    assert anna.user_id is None

    done = client.post(f"{CLAIM}/{token}", follow_redirects=False)

    assert done.status_code == 303 and done.headers["location"] == "/g/kapelle"
    db_session.refresh(anna)
    assert anna.user_id == newcomer.id
    assert membership_of(db_session, kapelle, newcomer) is not None
    link = db_session.scalars(select(RegisterAccessLink)).one()
    assert link.used_at is not None and link.used_by_id == newcomer.id
    # The history of the record names who used it (#1458)
    events = db_session.scalars(select(ObjectEvent).where(ObjectEvent.object_id == anna.id)).all()
    assert newcomer.id in {event.actor_id for event in events}
    # The same link a second time, as GET and as POST, is the normal 404 page
    assert client.get(f"{CLAIM}/{token}").status_code == 404
    assert client.post(f"{CLAIM}/{token}").status_code == 404


def test_expired_and_unknown_links_answer_404(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """An expired link and a made-up token look the same: the normal 404 page."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    link = db_session.scalars(select(RegisterAccessLink)).one()
    link.expires_at = now() - timedelta(minutes=1)
    db_session.commit()

    log_in(client, make_user(db_session, "Neu"), settings)

    assert client.get(f"{CLAIM}/{token}").status_code == 404
    assert client.post(f"{CLAIM}/{token}").status_code == 404
    assert client.get(f"{CLAIM}/not-a-token").status_code == 404


def test_claim_is_refused_when_the_user_is_linked_already(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A login with a record of its own is refused without naming anybody; the link stays open."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    taken = make_user(db_session, "Dora Vergeben")
    make_person(db_session, kapelle.account, "2", "Geheim", user=taken)
    db_session.commit()
    log_in(client, taken, settings)

    refused = client.post(f"{CLAIM}/{token}")

    assert refused.status_code == 409
    assert "schon mit einer anderen Person verknüpft" in refused.text
    assert "Geheim" not in refused.text
    db_session.refresh(anna)
    assert anna.user_id is None
    assert db_session.scalars(select(RegisterAccessLink)).one().used_at is None


def test_claim_without_login_leads_to_the_login_and_back(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """Without a session the page forwards to the login with the claim path as the way back."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)

    page = client.get(f"{CLAIM}/{token}")

    assert page.status_code == 200 and "Ja, das bin ich" not in page.text
    assert f"/auth/login?next=%2Fregister%2Flink%2F{token}" in page.text


def test_group_members_page_points_to_the_card_index(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """With the module on the member list says where members come from and links the list."""
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)

    page = client.get("/g/kapelle/admin/members").text

    assert "In dieser Gruppe kommen Mitglieder über die Mitgliederverwaltung." in page
    assert 'href="/g/kapelle/register/people"' in page
    # Who signed in already can be taken in right there (#1375)
    assert "lässt sich unten in einem Schritt aufnehmen" in page


def test_claim_page_names_the_club_by_the_group_of_the_area(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The club is the group of the running area, not the raw account name (#714)."""
    anna = make_person(db_session, kapelle.account, "17")
    give_area(db_session, anna, kapelle, today() - timedelta(days=30))
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    kapelle.account.name = "Kontoname-Intern"
    db_session.commit()
    log_in(client, make_user(db_session, "Neu Angemeldet"), settings)

    page = client.get(f"{CLAIM}/{token}")

    assert f"Mitglied Nr. 17 bei {kapelle.name}?" in page.text
    assert "Kontoname-Intern" not in page.text


def test_claim_page_names_the_first_group_with_the_module_without_a_running_area(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """Nobody runs an area: the first group with the module, never the raw account name (#714)."""
    anna = make_person(db_session, kapelle.account, "17")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    kapelle.account.name = "Kontoname-Intern"
    db_session.commit()
    log_in(client, make_user(db_session, "Neu Angemeldet"), settings)

    page = client.get(f"{CLAIM}/{token}")

    assert f"Mitglied Nr. 17 bei {kapelle.name}?" in page.text
    assert "Kontoname-Intern" not in page.text


def test_claim_context_falls_back_to_the_account_name_without_a_group_with_the_module(
    db_session: Session, kapelle: Group
) -> None:
    """Only when no group has the module any more, the account name is all that can be named."""
    anna = make_person(db_session, kapelle.account, "17")
    kapelle.account.name = "Kontoname-Intern"
    kapelle.enabled_modules = []
    db_session.commit()

    assert claim_context(db_session, anna, "t")["club"] == "Kontoname-Intern"


def test_a_refused_claim_hides_the_confirm_button(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """After a refusal the page keeps its text and offers no second try (#714)."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    taken = make_user(db_session, "Dora Vergeben")
    make_person(db_session, kapelle.account, "2", "Geheim", user=taken)
    db_session.commit()
    log_in(client, taken, settings)

    refused = client.post(f"{CLAIM}/{token}")

    assert refused.status_code == 409
    assert "schon mit einer anderen Person verknüpft" in refused.text
    assert "Ja, das bin ich" not in refused.text


def test_print_sheet_carries_the_link_and_needs_the_token(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The sheet is drawn from the token of the open link of this person only."""
    import pymupdf

    anna = make_person(db_session, kapelle.account, "1")
    berta = make_person(db_session, kapelle.account, "2", "Probe")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    page = client.post(f"{SHEET}/{anna.id}/access-link")
    token = re.search(r"/register/link/([\w-]+)", page.text).group(1)
    assert "Druckblatt als PDF" in page.text and f'value="{token}"' in page.text

    sheet = client.post(f"{SHEET}/{anna.id}/access-link/sheet.pdf", data={"token": token})
    other_person = client.post(f"{SHEET}/{berta.id}/access-link/sheet.pdf", data={"token": token})
    wrong = client.post(f"{SHEET}/{anna.id}/access-link/sheet.pdf", data={"token": "x" * 43})

    assert sheet.status_code == 200 and sheet.headers["content-type"] == "application/pdf"
    assert sheet.headers["cache-control"] == "no-store"
    text = "".join(part.get_text() for part in pymupdf.open("pdf", sheet.content))
    assert "Mitglied Nr. 1" in text and token in text.replace("\n", "")
    assert other_person.status_code == 404 and wrong.status_code == 404
    client.post(f"{SHEET}/{anna.id}/access-link/revoke")
    revoked = client.post(f"{SHEET}/{anna.id}/access-link/sheet.pdf", data={"token": token})
    assert revoked.status_code == 404


def test_committee_gets_no_bank_data_in_any_export(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """Master sheet, collection, every list, labels and the CSV never carry bank data (#723)."""
    import pymupdf

    from tutti.models import PaymentMethod, RegisterBankAccount

    anna = make_person(db_session, kapelle.account, "1")
    db_session.add(
        RegisterBankAccount(
            person_id=anna.id,
            account_id=anna.account_id,
            payment_method=PaymentMethod.DIRECT_DEBIT,
            iban_token="geheimtoken",
            iban_hint="DE****QX7Z",
            bic="GENODEF1XYZ",
            holder_name="Kontoinhaber Geheim",
            mandate_reference="MANDAT-GEHEIM-1",
        )
    )
    db_session.commit()
    sign_in(db_session, kapelle, client, settings, COMMITTEE_KEY)
    base = f"/g/{kapelle.slug}/register"
    paths = [
        f"{base}/people/{anna.id}/sheet.pdf",
        f"{base}/people/sheets.pdf",
        f"{base}/lists/labels.pdf",
    ]
    for kind in ("address", "phone", "birthdays", "anniversaries", "areas", "report"):
        paths += [f"{base}/lists/{kind}.csv", f"{base}/lists/{kind}.pdf", f"{base}/lists/{kind}"]

    seen = 0
    for path in paths:
        response = client.get(path)
        if response.status_code != 200:
            continue
        seen += 1
        body = response.content
        if response.headers["content-type"].startswith("application/pdf"):
            body = "".join(part.get_text() for part in pymupdf.open("pdf", body)).encode()
        # No hex digits only: the ids on the pages could contain such a text by chance (#1036)
        for secret in (b"QX7Z", b"GENODEF1XYZ", b"Geheim", b"MANDAT", b"geheimtoken"):
            assert secret not in body, path
    assert seen >= 10
