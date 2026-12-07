# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the confirmation of receipt and loan terms by the member in the app (#421).

A member with ``inventar.eigene`` confirms items issued to them under "Meine Ausrüstung", on the
page and through the API. The loan keeps the time and a copy of the terms text that applied then;
a second confirmation changes nothing, terms changed after reading are refused, items not issued
to the member confirm nothing (the page leads back to the list, the API answers 404), outsiders
get 404, a read-only account 403. Who issues sees the state in the list of
issued items and on the page of the item, the history records the event. Groups and people are
invented (Beispielstadt).
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import log_in
from tests.test_account_inventory import import_groups, item_entry, new_groups
from tests.test_accounts import exported_archive, second_account
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.account_export import _loan_data
from tutti.groups.account_import import AccountImportError, import_archive
from tutti.history.actor import ACTOR_KEY, anonymous_actor, set_actor
from tutti.history.service import record_event
from tutti.history.views import visible_event
from tutti.loans.service import forget_object, record_confirmation, record_loan
from tutti.loans.terms import clean_text, store_terms, terms_digest
from tutti.models import (
    AccountState,
    Group,
    InventoryItem,
    Loan,
    Membership,
    ObjectEvent,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar.access import ISSUE, OWN, READ, WRITE
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import set_grant

WEB = "/g/beispiel/inventory"
MINE = f"{WEB}/mine"
CONFIRM = f"{MINE}/confirm"
API = "/api/v1/g/beispiel/inventory/mine"
API_CONFIRM = f"{API}/confirm"
INSTRUMENT_TERMS = "# Pflege\nBitte nach dem Spielen trocknen."
NO_TERMS = terms_digest(None)


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def holder(db_session: Session, group: Group) -> User:
    """Creates a member whose only permission is ``inventar.eigene``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [OWN], "Erika Eigene")


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates an Inventarwart who reads, writes and issues.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [READ, WRITE, ISSUE], "Ines Inventar")


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def issue(
    db: Session,
    group: Group,
    item: InventoryItem,
    user: User | None,
    due_on: date | None = None,
) -> Loan:
    """Issues an item to a member, or to a free-text recipient when no user is given.

    :param db: Database session, committed at the end.
    :param group: Group that issues.
    :param item: The item.
    :param user: Member who gets it, ``None`` for a free-text recipient.
    :param due_on: Agreed return day, ``None`` for none.
    :return: The open loan.
    """
    membership_id = None
    name = "Erika Muster"
    if user is not None:
        membership_id = db.scalars(
            select(Membership.id).where(
                Membership.group_id == group.id, Membership.user_id == user.id
            )
        ).one()
        name = user.display_name
    loan = record_loan(
        db,
        group_id=group.id,
        kind=ITEM_LOAN_KIND,
        object_id=item.id,
        recipient=name,
        membership_id=membership_id,
        issued_on=today() - timedelta(days=3),
        due_on=due_on,
    )
    db.commit()
    return loan


def with_terms(db: Session, group: Group, text: str = INSTRUMENT_TERMS) -> None:
    """Stores loan terms for the instruments of the group.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param text: The text.
    """
    store_terms(db, group, "inventar.instrument", clean_text(text), None, "Test")
    db.commit()


def confirmed_events(db: Session, item: InventoryItem) -> list[ObjectEvent]:
    """Loads the confirmation events of an item.

    :param db: Database session.
    :param item: The item.
    :return: Events ``confirmed`` of the item.
    """
    return list(
        db.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == item.id, ObjectEvent.event == "confirmed"
            )
        )
    )


# --- web --------------------------------------------------------------------------------------


def test_page_shows_terms_and_confirms_them_with_one_click(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """The list shows the terms and the button; the click stores time, text and an event."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    loans = [issue(db_session, group, tuba, holder), issue(db_session, group, horn, holder)]
    log_in(client, holder, settings)

    page = client.get(MINE)
    digest = terms_digest(INSTRUMENT_TERMS)
    response = client.post(
        CONFIRM,
        data={"item": [str(tuba.id), str(horn.id)], "terms": [digest, digest]},
        follow_redirects=False,
    )

    assert "Bitte nach dem Spielen trocknen." in page.text
    assert '<p class="nw-terms-heading">Pflege</p>' in page.text
    assert "nicht bestätigt" in page.text
    assert "Empfang und Leihbedingungen bestätigen" in page.text
    assert response.status_code == 303
    assert response.headers["location"] == MINE
    for loan in loans:
        db_session.refresh(loan)
        assert loan.confirmed_at is not None
        assert loan.confirmed_terms == INSTRUMENT_TERMS
    events = confirmed_events(db_session, tuba)
    assert len(events) == 1
    assert events[0].actor_name == "Erika Eigene"
    assert events[0].data["terms"] == "inventar.instrument"
    assert "nicht bestätigt" not in client.get(MINE).text


def test_detail_confirms_one_item_and_shows_the_confirmed_text(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """The detail page confirms its item only and later shows the text as confirmed."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    tuba_loan = issue(db_session, group, tuba, holder)
    horn_loan = issue(db_session, group, horn, holder)
    log_in(client, holder, settings)

    response = client.post(
        CONFIRM,
        data={"item": str(tuba.id), "terms": terms_digest(INSTRUMENT_TERMS), "back": "item"},
        follow_redirects=False,
    )
    with_terms(db_session, group, "# Neu\nGeänderter Text.")
    page = client.get(f"{MINE}/{tuba.id}")

    assert response.headers["location"] == f"{MINE}/{tuba.id}"
    db_session.refresh(tuba_loan)
    db_session.refresh(horn_loan)
    assert tuba_loan.confirmed_at is not None
    assert horn_loan.confirmed_at is None
    assert "Leihbedingungen, wie du sie bestätigt hast" in page.text
    assert "Bitte nach dem Spielen trocknen." in page.text
    assert "Geänderter Text." not in page.text
    waiting = client.get(f"{MINE}/{horn.id}").text
    assert '<p class="nw-terms-heading">Neu</p><p>Geänderter Text.</p>' in waiting


def test_page_shows_headings_and_paragraphs_of_the_terms_like_the_slip(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """``# `` lines become headings without the sign, blank lines paragraphs, HTML stays text."""
    with_terms(
        db_session,
        group,
        "# Haftung\nWer <b>etwas</b> verliert,\nersetzt es.\n\nZweiter Absatz.",
    )
    tuba = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)

    page = client.get(MINE).text

    assert '<p class="nw-terms-heading">Haftung</p>' in page
    assert "# Haftung" not in page
    assert "<p>Wer &lt;b&gt;etwas&lt;/b&gt; verliert,<br>ersetzt es.</p>" in page
    assert '<p class="nw-terms-gap">Zweiter Absatz.</p>' in page
    assert "<b>etwas</b>" not in page


def test_without_terms_only_the_receipt_is_confirmed(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """Without terms the button names the receipt only and no text is stored."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)

    page = client.get(MINE)
    client.post(CONFIRM, data={"item": str(tuba.id), "terms": NO_TERMS})

    assert "Empfang bestätigen" in page.text
    assert "Leihbedingungen bestätigen" not in page.text
    db_session.refresh(loan)
    assert loan.confirmed_at is not None
    assert loan.confirmed_terms is None
    assert confirmed_events(db_session, tuba)[0].data["terms"] is None


def test_confirming_twice_keeps_the_first_confirmation(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """A second confirmation changes neither time nor text and writes no second event."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)
    form = {"item": str(tuba.id), "terms": terms_digest(INSTRUMENT_TERMS)}
    client.post(CONFIRM, data=form)
    db_session.refresh(loan)
    first = loan.confirmed_at

    with_terms(db_session, group, "# Neu\nGeänderter Text.")
    again = client.post(CONFIRM, data=form, follow_redirects=False)

    assert again.status_code == 303
    db_session.refresh(loan)
    assert loan.confirmed_at == first
    assert loan.confirmed_terms == INSTRUMENT_TERMS
    assert len(confirmed_events(db_session, tuba)) == 1


def test_changed_terms_are_not_confirmed_unread(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """Terms changed after the page was shown are refused, the loan stays unconfirmed."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    log_in(client, holder, settings)
    shown = terms_digest(INSTRUMENT_TERMS)

    with_terms(db_session, group, "# Neu\nGeänderter Text.")
    response = client.post(CONFIRM, data={"item": str(tuba.id), "terms": shown})

    assert response.status_code == 200
    assert "inzwischen geändert" in response.text
    db_session.refresh(loan)
    assert loan.confirmed_at is None
    assert confirmed_events(db_session, tuba) == []


def test_foreign_returned_and_free_text_loans_confirm_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """Items of another member, a free-text recipient or already returned lead back to the list."""
    other = member_with(db_session, group, [OWN], "Otto Anderer")
    foreign = make_inventory_item(db_session, group, "Posaune")
    free = make_inventory_item(db_session, group, "Horn")
    back = make_inventory_item(db_session, group, "Flöte")
    foreign_loan = issue(db_session, group, foreign, other)
    free_loan = issue(db_session, group, free, None)
    returned = issue(db_session, group, back, holder)
    returned.returned_on = today()
    db_session.commit()
    log_in(client, holder, settings)

    answers = [
        client.post(
            CONFIRM,
            data={"item": str(item.id), "terms": NO_TERMS, "back": "item"},
            follow_redirects=False,
        )
        for item in (foreign, free, back)
    ]

    assert [answer.status_code for answer in answers] == [303, 303, 303]
    assert {answer.headers["location"] for answer in answers} == {MINE}
    assert "nicht mehr an dich ausgegeben" in client.get(MINE).text
    for loan in (foreign_loan, free_loan, returned):
        db_session.refresh(loan)
        assert loan.confirmed_at is None


def test_one_foreign_item_confirms_none(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """All or nothing: a foreign item among own ones leaves the own ones unconfirmed."""
    other = member_with(db_session, group, [OWN], "Otto Anderer")
    own = make_inventory_item(db_session, group, "Tuba")
    foreign = make_inventory_item(db_session, group, "Posaune")
    own_loan = issue(db_session, group, own, holder)
    issue(db_session, group, foreign, other)
    log_in(client, holder, settings)

    response = client.post(
        CONFIRM, data={"item": [str(own.id), str(foreign.id)], "terms": [NO_TERMS, NO_TERMS]}
    )

    assert response.status_code == 200
    assert "nicht mehr an dich ausgegeben" in response.text
    db_session.refresh(own_loan)
    assert own_loan.confirmed_at is None
    assert confirmed_events(db_session, own) == []


def test_item_taken_back_meanwhile_confirms_none_of_the_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """An item returned after the list was shown leaves the others unconfirmed, with a warning."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    tuba_loan = issue(db_session, group, tuba, holder)
    horn_loan = issue(db_session, group, horn, holder)
    log_in(client, holder, settings)
    page = client.get(MINE)
    digest = terms_digest(INSTRUMENT_TERMS)

    horn_loan.returned_on = today()
    db_session.commit()
    response = client.post(
        CONFIRM,
        data={"item": [str(tuba.id), str(horn.id)], "terms": [digest, digest]},
        follow_redirects=False,
    )
    shown = client.get(MINE)

    assert "Empfang und Leihbedingungen bestätigen" in page.text
    assert response.status_code == 303
    assert response.headers["location"] == MINE
    assert "Ein Gegenstand ist nicht mehr an dich ausgegeben, bitte prüf die Liste." in shown.text
    assert "nicht bestätigt" in shown.text
    db_session.refresh(tuba_loan)
    assert tuba_loan.confirmed_at is None
    assert confirmed_events(db_session, tuba) == []


def test_non_member_and_app_admin_without_membership_get_404(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """Outsiders and an app admin outside the group cannot confirm, on the page or the API."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    outsider = make_user(db_session, "Fritz Fremd")
    admin = make_user(db_session, "Anna Admin", is_admin=True)
    body = {"items": [{"item_id": str(tuba.id), "terms_digest": NO_TERMS}]}

    codes = []
    for user in (outsider, admin):
        log_in(client, user, settings)
        codes.append(
            client.post(CONFIRM, data={"item": str(tuba.id), "terms": NO_TERMS}).status_code
        )
        codes.append(client.post(API_CONFIRM, json=body, headers=auth(idp, user)).status_code)

    assert codes == [404, 404, 404, 404]
    db_session.refresh(loan)
    assert loan.confirmed_at is None


def test_member_without_eigene_gets_403(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
) -> None:
    """A plain member without ``inventar.eigene`` may not confirm."""
    plain = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, plain, Role.MEMBER, extra_roles=())
    tuba = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, tuba, plain)
    log_in(client, plain, settings)
    body = {"items": [{"item_id": str(tuba.id), "terms_digest": NO_TERMS}]}

    web = client.post(CONFIRM, data={"item": str(tuba.id), "terms": NO_TERMS})
    api = client.post(API_CONFIRM, json=body, headers=auth(idp, plain))

    assert (web.status_code, api.status_code) == (403, 403)


def test_read_only_account_cannot_confirm(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """A read-only account answers 403 and keeps the loan unconfirmed."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, holder, settings)
    body = {"items": [{"item_id": str(tuba.id), "terms_digest": NO_TERMS}]}

    web = client.post(CONFIRM, data={"item": str(tuba.id), "terms": NO_TERMS})
    api = client.post(API_CONFIRM, json=body, headers=auth(idp, holder))

    assert (web.status_code, api.status_code) == (403, 403)
    db_session.refresh(loan)
    assert loan.confirmed_at is None


def test_switched_off_module_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """Without the inventory module the route does not exist for the group."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, tuba, holder)
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()
    log_in(client, holder, settings)

    response = client.post(CONFIRM, data={"item": str(tuba.id), "terms": NO_TERMS})

    assert response.status_code == 404


# --- who issues -------------------------------------------------------------------------------


def test_keeper_sees_the_state_in_the_list_and_on_the_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
) -> None:
    """The list of issued items marks confirmed and unconfirmed loans, the item page says when."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    issue(db_session, group, tuba, holder)
    issue(db_session, group, horn, holder)
    log_in(client, holder, settings)
    client.post(CONFIRM, data={"item": str(tuba.id), "terms": terms_digest(INSTRUMENT_TERMS)})

    log_in(client, keeper, settings)
    listing = client.get("/g/beispiel/loans?module=inventar")
    confirmed = client.get(f"{WEB}/instruments/{tuba.id}")
    waiting = client.get(f"{WEB}/instruments/{horn.id}")

    assert listing.status_code == 200
    assert "nicht bestätigt" in listing.text
    assert "nw-badge-ok" in listing.text
    assert "mit Leihbedingungen" in confirmed.text
    assert "Bestätigte Leihbedingungen" in confirmed.text
    assert '<p class="nw-terms-heading">Pflege</p>' in confirmed.text
    assert "# Pflege" not in confirmed.text
    assert "noch nicht bestätigt" in waiting.text


def test_score_loans_show_no_confirmation_state(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Kinds members do not confirm (scores) carry no badge in the list."""
    editor = make_user(db_session, "Nora Notenwart")
    add_member(db_session, group, editor, Role.EDITOR)
    score_set = make_score_set(db_session, group)
    record_loan(
        db_session,
        group_id=group.id,
        kind="noten.score_set",
        object_id=score_set.id,
        recipient=editor.display_name,
        membership_id=db_session.scalars(
            select(Membership.id).where(Membership.user_id == editor.id)
        ).one(),
        issued_on=today(),
    )
    db_session.commit()
    log_in(client, editor, settings)

    listing = client.get("/g/beispiel/loans?module=noten")

    assert listing.status_code == 200
    assert "nicht bestätigt" not in listing.text
    assert "nw-badge-ok" not in listing.text


def test_history_hides_the_recipient_from_who_may_not_issue(
    db_session: Session, group: Group, holder: User
) -> None:
    """Without the permission to issue, a confirmation keeps only its dates and terms."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    due_on = today() + timedelta(days=30)
    loan = issue(db_session, group, tuba, holder, due_on=due_on)
    record_confirmation(db_session, loan, ("Instrumente", INSTRUMENT_TERMS))
    db_session.commit()
    event = confirmed_events(db_session, tuba)[0]

    shown = visible_event(event, show_recipients=False)

    assert shown.data == {"due_on": due_on.isoformat(), "terms": "inventar.instrument"}


def test_partner_member_confirms_without_their_name_in_the_owners_history(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member of a partner group confirms a shared item; the owner's history shows no actor."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    player = member_with(db_session, youth, [OWN], "Paul Partner")
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, youth, tuba, player)
    log_in(client, player, settings)

    response = client.post(
        "/g/jugend/inventory/mine/confirm",
        data={"item": str(tuba.id), "terms": NO_TERMS},
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.refresh(loan)
    assert loan.confirmed_at is not None
    [event] = confirmed_events(db_session, tuba)
    assert event.group_id == group.id
    assert (event.actor_id, event.actor_name) == (None, None)
    assert event.data["lending_group"] == "Jugendkapelle Beispielstadt"
    assert "recipient_name" not in event.data


def test_anonymous_actor_hides_the_actor_for_the_block_only(
    db_session: Session, group: Group, holder: User
) -> None:
    """Events inside the block have no actor, the actor of the session comes back afterwards."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    set_actor(db_session, holder)
    fields = {"group_id": group.id, "kind": ITEM_LOAN_KIND, "object_id": tuba.id}

    with anonymous_actor(db_session):
        hidden = record_event(db_session, event="confirmed", **fields)
    shown = record_event(db_session, event="confirmed", **fields)

    assert (hidden.actor_id, hidden.actor_name) == (None, None)
    assert (shown.actor_id, shown.actor_name) == (holder.id, "Erika Eigene")
    db_session.info.pop(ACTOR_KEY, None)


# --- API --------------------------------------------------------------------------------------


def test_api_lists_terms_and_confirms_with_the_digest(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """The list carries terms and digest, the confirmation returns the item as confirmed."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, tuba, holder)
    headers = auth(idp, holder)

    before = client.get(API, headers=headers).json()[0]
    response = client.post(
        API_CONFIRM,
        json={"items": [{"item_id": before["item_id"], "terms_digest": before["terms_digest"]}]},
        headers=headers,
    )
    again = client.post(
        API_CONFIRM,
        json={"items": [{"item_id": before["item_id"], "terms_digest": before["terms_digest"]}]},
        headers=headers,
    )

    assert before["confirmed_at"] is None
    assert before["confirmed_terms"] is None
    assert before["terms"] == {"label": "Instrumente", "text": INSTRUMENT_TERMS}
    assert before["terms_digest"] == terms_digest(INSTRUMENT_TERMS)
    assert response.status_code == 200
    body = response.json()
    assert [entry["item_id"] for entry in body] == [str(tuba.id)]
    assert body[0]["confirmed_at"] is not None
    assert body[0]["confirmed_terms"] == INSTRUMENT_TERMS
    assert again.status_code == 200
    assert again.json()[0]["confirmed_at"] == body[0]["confirmed_at"]
    assert len(confirmed_events(db_session, tuba)) == 1


def test_api_refuses_changed_terms_with_409(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """A digest of terms that no longer apply answers 409 ``terms_changed``."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    headers = auth(idp, holder)
    shown = client.get(API, headers=headers).json()[0]["terms_digest"]
    with_terms(db_session, group, "# Neu\nGeänderter Text.")

    response = client.post(
        API_CONFIRM,
        json={"items": [{"item_id": str(tuba.id), "terms_digest": shown}]},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "terms_changed"
    db_session.refresh(loan)
    assert loan.confirmed_at is None


def test_api_foreign_item_is_404_and_bad_digest_422(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """An item of another member answers 404, a malformed digest 422."""
    other = member_with(db_session, group, [OWN], "Otto Anderer")
    foreign = make_inventory_item(db_session, group, "Posaune")
    issue(db_session, group, foreign, other)
    headers = auth(idp, holder)

    missing = client.post(
        API_CONFIRM,
        json={"items": [{"item_id": str(foreign.id), "terms_digest": NO_TERMS}]},
        headers=headers,
    )
    malformed = client.post(
        API_CONFIRM,
        json={"items": [{"item_id": str(foreign.id), "terms_digest": "abc"}]},
        headers=headers,
    )

    assert missing.status_code == 404
    assert malformed.status_code == 422


def test_issuer_api_shows_the_confirmation(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
    keeper: User,
) -> None:
    """The loans of the inventory API carry time and text of the confirmation."""
    with_terms(db_session, group)
    tuba = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, tuba, holder)
    client.post(
        API_CONFIRM,
        json={"items": [{"item_id": str(tuba.id), "terms_digest": terms_digest(INSTRUMENT_TERMS)}]},
        headers=auth(idp, holder),
    )

    loans = client.get("/api/v1/g/beispiel/inventory/loans", headers=auth(idp, keeper)).json()[
        "items"
    ]

    assert loans[0]["confirmed_at"] is not None
    assert loans[0]["confirmed_terms"] == INSTRUMENT_TERMS


# --- export -----------------------------------------------------------------------------------


def test_account_export_carries_the_confirmation(
    db_session: Session, group: Group, holder: User
) -> None:
    """The loans of the export name time and text of the confirmation."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    record_confirmation(db_session, loan, ("Instrumente", INSTRUMENT_TERMS))
    db_session.commit()

    exported = _loan_data(db_session, group)

    assert exported[0]["confirmed_terms"] == INSTRUMENT_TERMS
    assert exported[0]["confirmed_at"] is not None


def test_confirmation_round_trips_through_export_and_import(
    db_session: Session, settings: Settings
) -> None:
    """Time and text of a confirmation arrive unchanged in the imported account."""
    owner = make_user(db_session, "Olga Owner")
    account = second_account(db_session, owner)
    source = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt", account=account)
    source.enabled_modules = [*source.enabled_modules, "inventar"]
    db_session.commit()
    holder = member_with(db_session, source, [OWN], "Erika Eigene")
    tuba = make_inventory_item(db_session, source, "Tuba")
    horn = make_inventory_item(db_session, source, "Tenorhorn")
    confirmed = issue(db_session, source, tuba, holder)
    issue(db_session, source, horn, holder)
    when = datetime(2026, 11, 20, 18, 30, tzinfo=UTC)
    record_confirmation(db_session, confirmed, ("Instrumente", INSTRUMENT_TERMS), confirmed_at=when)
    db_session.commit()
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    group = new_groups(db_session, new_account)["Stadtkapelle Beispielstadt"]
    loans = db_session.scalars(select(Loan).where(Loan.group_id == group.id)).all()
    arrived = [(loan.confirmed_at, loan.confirmed_terms) for loan in loans]
    assert notes == []
    assert sorted(arrived, key=lambda pair: pair[0] is None) == [
        (when, INSTRUMENT_TERMS),
        (None, None),
    ]


def confirmed_loan_entry(**fields: object) -> dict:
    """Builds a hand-made group with one item and one open loan carrying the given fields.

    :param fields: Fields of the loan entry, e.g. ``confirmed_at``.
    :return: The group entry of ``export.json``.
    """
    loan = {
        "kind": ITEM_LOAN_KIND,
        "object": "i1",
        "issued_on": "2026-11-01",
        "returned_on": None,
        "recipient_name": "Erika Beispiel",
        **fields,
    }
    return {
        "slug": "beispiel",
        "name": "Stadtkapelle Beispielstadt",
        "modules": {"inventar": {"items": [item_entry("I-1", "Tuba", id="i1")]}},
        "loans": [loan],
    }


def test_import_reads_a_confirmation_time_without_zone_as_utc(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A timestamp without zone counts as UTC, like every stored time."""
    group = confirmed_loan_entry(
        confirmed_at="2026-11-20T18:30:00", confirmed_terms=INSTRUMENT_TERMS
    )

    import_groups(db_session, settings, tmp_path, [group])

    loan = db_session.scalars(select(Loan).where(Loan.recipient_name == "Erika Beispiel")).one()
    assert loan.confirmed_at == datetime(2026, 11, 20, 18, 30, tzinfo=UTC)
    assert loan.confirmed_terms == INSTRUMENT_TERMS


def test_import_takes_no_confirmed_text_without_its_time(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A copy of the terms without the time of the confirmation was never confirmed."""
    group = confirmed_loan_entry(confirmed_at=None, confirmed_terms=INSTRUMENT_TERMS)

    import_groups(db_session, settings, tmp_path, [group])

    loan = db_session.scalars(select(Loan).where(Loan.recipient_name == "Erika Beispiel")).one()
    assert (loan.confirmed_at, loan.confirmed_terms) == (None, None)


def test_import_refuses_a_broken_confirmation_time_like_a_broken_loan_date(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An invalid timestamp fails the import with a clear text, as a wrong loan date does."""
    group = confirmed_loan_entry(confirmed_at="gestern abend", confirmed_terms=INSTRUMENT_TERMS)

    with pytest.raises(AccountImportError, match="ungültige Angaben"):
        import_groups(db_session, settings, tmp_path, [group])


def test_deleting_the_item_removes_the_confirmation_with_the_loan(
    db_session: Session, group: Group, holder: User
) -> None:
    """``forget_object`` drops the loan and with it time and copy of the confirmed terms."""
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue(db_session, group, tuba, holder)
    record_confirmation(db_session, loan, ("Instrumente", INSTRUMENT_TERMS))
    db_session.commit()

    forget_object(db_session.connection(), ITEM_LOAN_KIND, tuba.id)
    db_session.commit()

    assert db_session.scalars(select(Loan).where(Loan.object_id == tuba.id)).all() == []
