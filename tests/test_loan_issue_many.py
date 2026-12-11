# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the issue of several objects at once (#435): service, page and API.

Every object gets a loan of its own with its own state; together they form one handover, one
slip. An object that cannot go out (lent already, retired, of another group) is skipped and named,
the others still go; only wrong shared data or a list where nothing goes out refuse the whole
issue. A member chosen on the page of a person stays apart from a member of the same name. Groups
and people are invented (Beispielstadt).
"""

import re
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import log_in
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.i18n import LANGUAGE_COOKIE
from tutti.loans.many import (
    NOT_FOUND,
    NOT_FOUND_LABEL,
    IssueLine,
    SharedDataError,
    blocked_reasons,
    issue_many,
)
from tutti.loans.service import UNKNOWN_MEMBER, LoanError, loan_kind_for
from tutti.loans.slip import open_handover
from tutti.models import Group, InventoryItem, Loan, Membership, RecipientKind, Role, User
from tutti.models.inventory import ShareLevel
from tutti.modules.inventar.loans import find_items
from tutti.modules.inventar.service import retire_item
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import set_grant
from tutti.modules.noten.loans import find_score_sets

ITEM = "inventar.item"
SCORES = "noten.score_set"
WEB = "/g/beispiel/loans/batch"
API = "/api/v1/g/beispiel/loans/batch"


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
    """Creates the group ``beispiel`` with scores and inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def other(db_session: Session) -> Group:
    """Creates a group of another account with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group ``musterhausen``.
    """
    created = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates a member with every standard role, who issues items and lends scores.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def plain(db_session: Session, group: Group) -> User:
    """Creates a plain member who may lend nothing.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Mia Mitglied")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    return user


@pytest.fixture
def erika(db_session: Session, group: Group) -> Membership:
    """Creates the member Erika, who gets the uniform.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: Her membership.
    """
    return add_member(db_session, group, make_user(db_session, "Erika Muster"), Role.MEMBER)


@pytest.fixture
def uniform(db_session: Session, group: Group) -> list[InventoryItem]:
    """Creates three uniform parts of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: Jacket, trousers and cap.
    """
    return [
        make_inventory_item(db_session, group, name, area="clothing")
        for name in ("Uniformjacke", "Uniformhose", "Uniformmütze")
    ]


def lines(*items: InventoryItem, condition: str | None = None) -> list[IssueLine]:
    """Builds the lines of an issue.

    :param items: Items to issue.
    :param condition: State for every line.
    :return: The lines.
    """
    return [IssueLine(entry.id, condition) for entry in items]


def open_loans(db: Session) -> list[Loan]:
    """Lists every open loan.

    :param db: Database session.
    :return: The loans.
    """
    return list(db.scalars(select(Loan).where(Loan.returned_on.is_(None))))


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


# Service


def test_each_object_gets_its_own_loan_with_its_state_and_all_form_one_handover(
    db_session: Session, group: Group, keeper: User, erika: Membership, uniform: list
) -> None:
    """Three uniform parts to Erika: three loans, each with its state, one slip for all."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    jacket, trousers, cap = uniform

    result = issue_many(
        db_session,
        ctx,
        kind,
        [IssueLine(jacket.id, "gut"), IssueLine(trousers.id, "defective"), IssueLine(cap.id)],
        recipient="Erika Muster",
        due_on=today() + timedelta(days=30),
        note="Saisonbeginn",
    )
    db_session.commit()

    assert [loan.object_id for loan in result.loans] == [jacket.id, trousers.id, cap.id]
    assert [loan.condition_out for loan in result.loans] == ["good", "defective", None]
    assert result.skipped == []
    assert {loan.recipient_membership_id for loan in result.loans} == {erika.id}
    assert {loan.issued_by_id for loan in result.loans} == {keeper.id}
    assert {loan.note for loan in result.loans} == {"Saisonbeginn"}
    assert len(open_handover(db_session, ctx, result.loans[0])) == 3


def test_an_object_that_cannot_go_out_is_skipped_and_the_others_go(
    db_session: Session, group: Group, keeper: User, uniform: list
) -> None:
    """A lent and a retired item are named with their reason, the third goes out."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    jacket, trousers, cap = uniform
    issue_many(db_session, ctx, kind, lines(jacket), recipient="Paul Gast")
    retire_item(db_session, cap, today(), "verloren")
    db_session.commit()

    result = issue_many(db_session, ctx, kind, lines(jacket, trousers, cap), recipient="Lea Gast")
    db_session.commit()

    assert [loan.object_id for loan in result.loans] == [trousers.id]
    reasons = {line.object_id: (line.label, line.reason) for line in result.skipped}
    assert reasons[jacket.id] == (f"{jacket.number} Uniformjacke", "Das ist schon ausgegeben.")
    assert reasons[cap.id][1] == "Der Gegenstand ist ausgesondert."
    assert len(open_loans(db_session)) == 2


def test_an_object_of_another_group_is_skipped_like_an_unknown_id(
    db_session: Session, group: Group, other: Group, keeper: User, uniform: list
) -> None:
    """A foreign item and a made-up id get the same neutral words, nothing about the group."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    foreign = make_inventory_item(db_session, other, "Fremde Tuba")
    made_up = uuid.uuid4()

    result = issue_many(
        db_session,
        ctx,
        kind,
        [IssueLine(foreign.id), IssueLine(made_up), IssueLine(uniform[0].id)],
        recipient="Paul Gast",
    )

    assert [loan.object_id for loan in result.loans] == [uniform[0].id]
    assert {(line.label, line.reason) for line in result.skipped} == {(NOT_FOUND_LABEL, NOT_FOUND)}
    assert {line.object_id for line in result.skipped} == {foreign.id, made_up}


def test_a_chosen_part_goes_out_once_with_its_main_item_and_keeps_its_state(
    db_session: Session, group: Group, keeper: User
) -> None:
    """Main item and its part chosen, with parts: two loans, none of them twice."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    drums = make_inventory_item(db_session, group, "Trommelset")
    case = make_inventory_item(db_session, group, "Trommelkoffer")
    add_part(db_session, drums, case)
    db_session.commit()

    result = issue_many(
        db_session,
        ctx,
        kind,
        [IssueLine(case.id, "Reparaturbedürftig"), IssueLine(drums.id)],
        recipient="Paul Gast",
        with_parts=True,
    )

    assert [loan.object_id for loan in result.loans] == [drums.id, case.id]
    assert result.loans[1].condition_out == "needs_repair"
    assert result.parts == []
    assert result.skipped == []


def test_parts_not_chosen_go_along_with_their_main_item(
    db_session: Session, group: Group, keeper: User
) -> None:
    """Only the main item chosen, with parts: the part goes too and is reported as a part."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    drums = make_inventory_item(db_session, group, "Trommelset")
    case = make_inventory_item(db_session, group, "Trommelkoffer")
    add_part(db_session, drums, case)
    db_session.commit()

    result = issue_many(db_session, ctx, kind, lines(drums), recipient="Paul", with_parts=True)

    assert [loan.object_id for loan in result.loans] == [drums.id]
    assert [loan.object_id for loan in result.parts] == [case.id]


def test_a_chosen_part_goes_out_alone_when_its_main_item_stays(
    db_session: Session, group: Group, keeper: User
) -> None:
    """The main item is lent already: the chosen part still goes, the main item is skipped."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    drums = make_inventory_item(db_session, group, "Trommelset")
    case = make_inventory_item(db_session, group, "Trommelkoffer")
    add_part(db_session, drums, case)
    issue_many(db_session, ctx, kind, lines(drums), recipient="Paul Gast")
    db_session.commit()

    result = issue_many(
        db_session, ctx, kind, lines(drums, case), recipient="Lea Gast", with_parts=True
    )

    assert [loan.object_id for loan in result.loans] == [case.id]
    assert [line.object_id for line in result.skipped] == [drums.id]


def test_a_membership_of_another_group_fails_before_anything_is_written(
    db_session: Session, group: Group, other: Group, keeper: User, uniform: list
) -> None:
    """A foreign membership is a mistake of the shared data, one neutral message."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    stranger = add_member(db_session, other, make_user(db_session, "Erika Muster"), Role.MEMBER)

    with pytest.raises(LoanError, match=UNKNOWN_MEMBER):
        issue_many(
            db_session, ctx, kind, lines(*uniform), recipient=None, membership_id=stranger.id
        )

    assert open_loans(db_session) == []


def test_a_chosen_member_stays_apart_from_a_member_of_the_same_name(
    db_session: Session, group: Group, keeper: User, uniform: list
) -> None:
    """Two members named alike: the typed name is free text, the membership finds the one."""
    add_member(db_session, group, make_user(db_session, "Max Muster"), Role.MEMBER)
    second = add_member(db_session, group, make_user(db_session, "Max Muster"), Role.MEMBER)
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)

    typed = issue_many(db_session, ctx, kind, lines(uniform[0]), recipient="Max Muster")
    chosen = issue_many(
        db_session, ctx, kind, lines(uniform[1]), recipient="egal", membership_id=second.id
    )

    assert typed.loans[0].recipient_kind == RecipientKind.TEXT
    assert chosen.loans[0].recipient_kind == RecipientKind.MEMBER
    assert chosen.loans[0].recipient_membership_id == second.id
    assert chosen.loans[0].recipient_name == "Max Muster"


@pytest.mark.parametrize(
    ("recipient", "days", "message", "field"),
    [
        ("", 5, "Bitte angeben, wer es bekommt.", "recipient"),
        ("Paul Gast", -1, "Die Rückgabe kann nicht vor der Ausgabe liegen.", "due_on"),
    ],
)
def test_wrong_shared_data_fail_before_anything_is_written(
    db_session: Session,
    group: Group,
    keeper: User,
    uniform: list,
    recipient: str,
    days: int,
    message: str,
    field: str,
) -> None:
    """Missing recipient or a return before the issue refuse the whole list, at their field."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)

    with pytest.raises(SharedDataError, match=message) as raised:
        issue_many(
            db_session,
            ctx,
            kind,
            lines(*uniform),
            recipient=recipient,
            due_on=today() + timedelta(days=days),
        )

    assert raised.value.field == field
    assert open_loans(db_session) == []


def test_score_sets_go_out_the_same_way(db_session: Session, group: Group, keeper: User) -> None:
    """The service is the same for every kind: two score sets, one handover."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, SCORES)
    polka = make_score_set(db_session, group, "Polka im Park", archive_number="A-1")
    waltz = make_score_set(db_session, group, "Walzer am Weiher", archive_number="A-2")

    result = issue_many(
        db_session,
        ctx,
        kind,
        [IssueLine(polka.id), IssueLine(waltz.id)],
        recipient="Jugendkapelle Musterhausen",
        contact="0123 456",
    )

    assert len(result.loans) == 2
    assert {loan.recipient_contact for loan in result.loans} == {"0123 456"}
    assert len(open_handover(db_session, ctx, result.loans[0])) == 2


def test_blocked_reasons_tell_in_advance_what_will_be_skipped(
    db_session: Session, group: Group, keeper: User, uniform: list
) -> None:
    """The page marks lent and retired items before saving."""
    ctx = load_group_context(group.slug, keeper, db_session)
    kind = loan_kind_for(ctx, ITEM)
    jacket, trousers, cap = uniform
    issue_many(db_session, ctx, kind, lines(jacket), recipient="Paul Gast")
    retire_item(db_session, cap, today(), "verloren")
    db_session.commit()

    reasons = blocked_reasons(db_session, ctx, kind, [jacket.id, trousers.id, cap.id])

    assert set(reasons) == {jacket.id, cap.id}


def test_searches_find_items_by_number_and_scores_by_archive_number_and_title(
    db_session: Session, group: Group, other: Group
) -> None:
    """Inventory by number or name, scores by archive number or title; other groups never."""
    tuba = make_inventory_item(db_session, group, "Tuba", number="IN-0042")
    make_inventory_item(db_session, other, "Tuba", number="IN-0042")
    polka = make_score_set(db_session, group, "Polka im Park", archive_number="B-17")
    make_score_set(db_session, other, "Polka im Park", archive_number="B-17")

    assert list(find_items(db_session, group.id, "in-0042", 10)) == [tuba.id]
    assert list(find_items(db_session, group.id, "tuba", 10)) == [tuba.id]
    assert list(find_score_sets(db_session, group.id, "b-1", 10)) == [polka.id]
    assert list(find_score_sets(db_session, group.id, "Polka", 10)) == [polka.id]


@pytest.mark.parametrize(("level", "found"), [(ShareLevel.READ, False), (ShareLevel.ISSUE, True)])
def test_item_search_names_shared_items_only_with_a_grant_to_issue(
    db_session: Session, group: Group, level: ShareLevel, found: bool
) -> None:
    """A partner group finds a shared item only when its grant lets it issue the item."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    tuba = make_inventory_item(db_session, group, "Tuba", number="IN-0042")
    set_grant(db_session, group, youth.id, level)
    db_session.commit()

    assert (tuba.id in find_items(db_session, youth.id, "tuba", 10)) is found


# Page


def test_page_takes_the_rows_chosen_in_the_list(
    client: TestClient, settings: Settings, keeper: User, uniform: list
) -> None:
    """The checkboxes of the inventory list send ``id``; the page lists those items."""
    log_in(client, keeper, settings)
    query = "&".join(f"id={entry.id}" for entry in uniform[:2])

    response = client.get(f"{WEB}?kind={ITEM}&{query}&q=egal&area=clothing")

    assert response.status_code == 200
    assert "Uniformjacke" in response.text
    assert "Uniformhose" in response.text
    assert "Uniformmütze" not in response.text
    assert response.text.count('name="object_id"') == 2


def test_skip_reason_badge_may_wrap_on_a_phone(
    client: TestClient, db_session: Session, settings: Settings, keeper: User, uniform: list
) -> None:
    """The long "Wird übersprungen: …" badge carries the wrapping class (#501)."""
    ctx = load_group_context("beispiel", keeper, db_session)
    issue_many(db_session, ctx, loan_kind_for(ctx, ITEM), lines(uniform[0]), recipient="Paul")
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}?kind={ITEM}&id={uniform[0].id}")

    assert response.status_code == 200
    assert 'nw-badge-warn nw-badge-wrap">Wird übersprungen' in response.text


def test_page_from_a_person_has_the_member_filled_in(
    client: TestClient, settings: Settings, keeper: User, erika: Membership
) -> None:
    """``membership_id`` fixes the recipient; the button of the person page leads here."""
    log_in(client, keeper, settings)

    person = client.get(f"/g/beispiel/loans/people/members/{erika.id}")
    response = client.get(f"{WEB}?kind={ITEM}&membership_id={erika.id}")

    assert f"/loans/batch?kind={ITEM}&membership_id={erika.id}" in person.text
    assert response.status_code == 200
    assert "Erika Muster" in response.text
    assert f'value="{erika.id}"' in response.text


def test_page_from_a_person_without_account_takes_name_and_contact_of_the_anchor(
    client: TestClient, db_session: Session, settings: Settings, group: Group, keeper: User
) -> None:
    """The anchor loan of a free-text person gives name and contact, never in the address."""
    ctx = load_group_context(group.slug, keeper, db_session)
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue_many(
        db_session,
        ctx,
        loan_kind_for(ctx, ITEM),
        lines(tuba),
        recipient="Paul Gast",
        contact="0171 000",
    ).loans[0]
    db_session.commit()
    log_in(client, keeper, settings)

    person = client.get(f"/g/beispiel/loans/people/loans/{loan.id}")
    response = client.get(f"{WEB}?kind={SCORES}&anchor={loan.id}")

    assert f"/loans/batch?kind={SCORES}&anchor={loan.id}" in person.text
    assert response.status_code == 200
    assert 'value="Paul Gast"' in response.text
    assert 'value="0171 000"' in response.text


@pytest.mark.parametrize("stored", ["anonymised", "Anonymisiert"])
def test_page_from_an_anonymised_anchor_leaves_name_and_contact_empty(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    keeper: User,
    stored: str,
) -> None:
    """An anonymised recipient (new key or old German text) is no name to fill in (#586)."""
    ctx = load_group_context(group.slug, keeper, db_session)
    tuba = make_inventory_item(db_session, group, "Tuba")
    loan = issue_many(
        db_session, ctx, loan_kind_for(ctx, ITEM), lines(tuba), recipient="Paul Gast"
    ).loans[0]
    loan.recipient_name = stored
    loan.recipient_contact = None
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}?kind={SCORES}&anchor={loan.id}")

    assert response.status_code == 200
    assert f'value="{stored}"' not in response.text
    assert re.search(r'name="recipient" value=""', response.text)


def test_page_answers_404_for_a_membership_or_anchor_of_another_group(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    other: Group,
    keeper: User,
) -> None:
    """Ids of another group in the address look like ids that do not exist."""
    stranger = add_member(db_session, other, make_user(db_session, "Fremd"), Role.MEMBER)
    log_in(client, keeper, settings)

    member = client.get(f"{WEB}?kind={ITEM}&membership_id={stranger.id}")
    anchor = client.get(f"{WEB}?kind={ITEM}&anchor={uuid.uuid4()}")

    assert member.status_code == 404
    assert anchor.status_code == 404


def test_page_answers_404_for_a_real_loan_of_another_group_as_anchor(
    client: TestClient, db_session: Session, settings: Settings, other: Group, keeper: User
) -> None:
    """An anchor that exists in another group looks like one that does not exist."""
    stranger = make_user(db_session, "Otto Außen")
    add_member(db_session, other, stranger, Role.EDITOR)
    other_ctx = load_group_context(other.slug, stranger, db_session)
    polka = make_score_set(db_session, other, "Polka im Park")
    scores = loan_kind_for(other_ctx, SCORES)
    foreign = issue_many(
        db_session, other_ctx, scores, [IssueLine(polka.id)], recipient="Paul"
    ).loans[0]
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}?kind={ITEM}&anchor={foreign.id}")

    assert response.status_code == 404
    assert "Paul" not in response.text


def test_page_answers_403_for_an_anchor_of_a_kind_the_user_may_not_lend(
    client: TestClient, db_session: Session, settings: Settings, group: Group, keeper: User
) -> None:
    """As on the page of a person: the anchor's kind needs its permission too."""
    ctx = load_group_context(group.slug, keeper, db_session)
    polka = make_score_set(db_session, group, "Polka im Park")
    anchor = issue_many(
        db_session, ctx, loan_kind_for(ctx, SCORES), [IssueLine(polka.id)], recipient="Paul Gast"
    ).loans[0]
    issuer = make_user(db_session, "Ina Inventar")
    add_member(db_session, group, issuer, Role.MEMBER, extra_roles=("inventar",))
    log_in(client, issuer, settings)

    allowed = client.get(f"{WEB}?kind={ITEM}")
    response = client.get(f"{WEB}?kind={ITEM}&anchor={anchor.id}")

    assert allowed.status_code == 200
    assert response.status_code == 403


def test_saving_issues_everything_and_leads_to_the_slip(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    keeper: User,
    erika: Membership,
    uniform: list,
) -> None:
    """A post with the rows writes one loan each and offers the slip of the handover."""
    log_in(client, keeper, settings)
    jacket, trousers, cap = uniform

    response = client.post(
        WEB,
        data={
            "kind": ITEM,
            "step": "confirm",
            "membership_id": str(erika.id),
            "object_id": [str(jacket.id), str(trousers.id), str(cap.id)],
            "condition": ["good", "", "new"],
            "issued_on": today().isoformat(),
            "with_parts": "1",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(f"{WEB}?kind={ITEM}&slip=")
    loans = {loan.object_id: loan for loan in open_loans(db_session)}
    assert loans[jacket.id].condition_out == "good"
    assert loans[trousers.id].condition_out is None
    assert loans[cap.id].condition_out == "new"
    page = client.get(location)
    assert "slip.pdf" in page.text
    assert f"/loans/people/members/{erika.id}" in page.text


def test_saving_names_skipped_objects_in_the_message(
    client: TestClient, db_session: Session, settings: Settings, keeper: User, uniform: list
) -> None:
    """A lent item is skipped; the toast names it, the rest goes out."""
    ctx = load_group_context("beispiel", keeper, db_session)
    issue_many(db_session, ctx, loan_kind_for(ctx, ITEM), lines(uniform[0]), recipient="Paul")
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.post(
        WEB,
        data={
            "kind": ITEM,
            "step": "confirm",
            "recipient": "Lea Gast",
            "object_id": [str(entry.id) for entry in uniform],
        },
    )

    assert response.status_code == 200
    assert "2 Gegenstände an Lea Gast ausgegeben" in response.text
    assert "Nicht ausgegeben" in response.text
    assert len(open_loans(db_session)) == 3


def test_a_mistake_in_the_shared_data_keeps_every_row(
    client: TestClient, db_session: Session, settings: Settings, keeper: User, uniform: list
) -> None:
    """Without recipient: 422, nothing written, rows and states still on the page."""
    log_in(client, keeper, settings)

    response = client.post(
        WEB,
        data={
            "kind": ITEM,
            "step": "confirm",
            "object_id": [str(entry.id) for entry in uniform],
            "condition": ["good", "used", ""],
        },
    )

    assert response.status_code == 422
    assert 'class="form-control is-invalid" id="recipient"' in response.text
    assert 'aria-describedby="recipient-help recipient-error" aria-invalid="true"' in response.text
    assert (
        '<div class="invalid-feedback" id="recipient-error">Bitte angeben, wer es bekommt.</div>'
        in response.text
    )
    assert response.text.count('name="object_id"') == 3
    assert '<option value="used" selected>Gebraucht</option>' in response.text
    assert open_loans(db_session) == []


@pytest.mark.parametrize(
    ("issued_on", "due_on", "field"),
    [("kein Datum", "", "issued_on"), ("2026-12-02", "2026-12-01", "due_on")],
)
def test_wrong_dates_stand_at_their_field(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    keeper: User,
    uniform: list,
    issued_on: str,
    due_on: str,
    field: str,
) -> None:
    """A date that is no date or a return before the issue: 422, the error at that field."""
    log_in(client, keeper, settings)

    response = client.post(
        WEB,
        data={
            "kind": ITEM,
            "step": "confirm",
            "recipient": "Paul Gast",
            "issued_on": issued_on,
            "due_on": due_on,
            "object_id": [str(uniform[0].id)],
        },
    )

    assert response.status_code == 422
    assert f'aria-describedby="{field}-error" aria-invalid="true"' in response.text
    assert f'<div class="invalid-feedback" id="{field}-error">' in response.text
    assert open_loans(db_session) == []


def test_nothing_to_issue_is_refused_with_the_reasons_at_the_rows(
    client: TestClient, db_session: Session, settings: Settings, keeper: User, uniform: list
) -> None:
    """Every item lent already: 422 with each reason, nothing written."""
    ctx = load_group_context("beispiel", keeper, db_session)
    issue_many(db_session, ctx, loan_kind_for(ctx, ITEM), lines(*uniform), recipient="Paul")
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.post(
        WEB,
        data={
            "kind": ITEM,
            "step": "confirm",
            "recipient": "Lea Gast",
            "object_id": [str(entry.id) for entry in uniform],
        },
    )

    assert response.status_code == 422
    assert "Nichts ausgegeben" in response.text
    assert response.text.count("Das ist schon ausgegeben.") >= 3
    assert len(open_loans(db_session)) == 3


def test_search_adds_and_drop_removes_a_row(
    client: TestClient, settings: Settings, keeper: User, uniform: list
) -> None:
    """Searching offers items, ``add`` puts one into the list, ``drop`` takes one out."""
    log_in(client, keeper, settings)
    jacket, trousers, _cap = uniform

    found = client.post(WEB, data={"kind": ITEM, "q": "uniformhose"})
    added = client.post(
        WEB, data={"kind": ITEM, "object_id": [str(jacket.id)], "add": str(trousers.id)}
    )
    dropped = client.post(
        WEB,
        data={
            "kind": ITEM,
            "object_id": [str(jacket.id), str(trousers.id)],
            "drop": str(jacket.id),
        },
    )

    assert found.status_code == 200
    assert f'name="add" value="{trousers.id}"' in found.text
    assert added.text.count('name="object_id"') == 2
    assert re.findall(r'name="object_id" value="([^"]+)"', dropped.text) == [str(trousers.id)]


def swapped(html: str) -> str:
    """Cuts out the part htmx swaps (``#batch-pick``), the rest of an answer is thrown away.

    :param html: The page.
    :return: Everything from the opening tag of ``#batch-pick`` to the end of the form.
    """
    return html.split('id="batch-pick"', 1)[1].split("</form>", 1)[0]


def test_saving_unlocks_with_the_first_row_added_by_htmx(
    client: TestClient, settings: Settings, keeper: User, uniform: list
) -> None:
    """Opened empty, the save button is locked; the swap that adds a row brings it unlocked."""
    log_in(client, keeper, settings)

    empty = client.get(f"{WEB}?kind={ITEM}")
    added = client.post(WEB, data={"kind": ITEM, "add": str(uniform[0].id)})

    assert 'value="confirm" disabled' in swapped(empty.text)
    assert 'value="confirm" >' in swapped(added.text)


def test_an_object_that_cannot_be_added_is_named_inside_the_swapped_part(
    client: TestClient, settings: Settings, keeper: User, uniform: list
) -> None:
    """Adding a row twice tells why in the part htmx swaps, not above the form."""
    log_in(client, keeper, settings)

    response = client.post(
        WEB, data={"kind": ITEM, "object_id": [str(uniform[0].id)], "add": str(uniform[0].id)}
    )

    assert response.status_code == 200
    assert "Uniformjacke: Steht schon in der Liste." in swapped(response.text)


def test_post_without_csrf_token_is_refused(
    client: TestClient, db_session: Session, settings: Settings, keeper: User, uniform: list
) -> None:
    """The page is a form like every other: no token, no loan."""
    log_in(client, keeper, settings)
    del client.headers["X-CSRF-Token"]

    response = client.post(
        WEB,
        data={
            "kind": ITEM,
            "step": "confirm",
            "recipient": "Paul Gast",
            "object_id": [str(uniform[0].id)],
        },
    )

    assert response.status_code == 403
    assert open_loans(db_session) == []


def test_page_is_404_for_outsiders_and_403_without_the_permission(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    plain: User,
    other: Group,
) -> None:
    """Non-members get 404, members who may read but not lend scores 403."""
    outsider = make_user(db_session, "Otto Außen")
    add_member(db_session, other, outsider, Role.EDITOR)

    log_in(client, outsider, settings)
    unknown = client.get(f"{WEB}?kind={ITEM}")
    log_in(client, plain, settings)
    forbidden = client.get(f"{WEB}?kind={SCORES}")

    assert unknown.status_code == 404
    assert forbidden.status_code == 403


def test_inventory_list_offers_the_selection_to_issue(
    client: TestClient, settings: Settings, keeper: User, uniform: list
) -> None:
    """Rows and phone cards have checkboxes and the list a button that sends them to the page."""
    log_in(client, keeper, settings)

    response = client.get("/g/beispiel/inventory/clothing")

    assert 'formaction="/g/beispiel/loans/batch"' in response.text
    assert response.text.count(f'name="id" value="{uniform[0].id}"') == 2
    assert 'class="nw-list-pick"' in response.text


def test_score_list_offers_the_selection_to_lend(
    client: TestClient, db_session: Session, settings: Settings, group: Group, keeper: User
) -> None:
    """Score sets get checkboxes for those who lend and a button to the page."""
    polka = make_score_set(db_session, group, "Polka im Park")
    log_in(client, keeper, settings)

    response = client.get("/g/beispiel/scores")

    assert 'formaction="/g/beispiel/loans/batch"' in response.text
    assert response.text.count(f'name="id" value="{polka.id}"') == 2


def test_score_list_has_a_selection_bar_and_no_lend_button_in_the_filter_row(
    client: TestClient, db_session: Session, settings: Settings, group: Group, keeper: User
) -> None:
    """The bar lends and prints labels for the selection, the filter row only prints (#730)."""
    make_score_set(db_session, group, "Polka im Park")
    log_in(client, keeper, settings)

    html = client.get("/g/beispiel/scores").text

    bar = html[html.index('id="score-selbar"') : html.index('id="score-results"')]
    assert html.count('formaction="/g/beispiel/loans/batch"') == 1
    assert 'formaction="/g/beispiel/loans/batch"' in bar and 'form="score-filters"' in bar
    assert 'formaction="/g/beispiel/scores/labels"' in bar
    assert "nw-selbar-clear" in bar
    assert 'data-count-text="{n} ausgewählt"' in bar
    assert html.count('formaction="/g/beispiel/scores/labels"') == 2
    assert "data-select-all" in html and "js/score-selection.js" in html


def test_score_list_of_a_plain_member_has_no_selection_bar(
    client: TestClient, db_session: Session, settings: Settings, group: Group, plain: User
) -> None:
    """Without the right to lend there are no boxes, no bar and no script."""
    make_score_set(db_session, group, "Polka im Park")
    log_in(client, plain, settings)

    html = client.get("/g/beispiel/scores").text

    assert "score-selbar" not in html
    assert "data-select-all" not in html
    assert "score-selection.js" not in html


# API


def test_api_issues_and_reports_skipped_objects(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    erika: Membership,
    uniform: list,
) -> None:
    """201 with the loans, an unknown id in ``skipped``."""
    made_up = uuid.uuid4()
    body = {
        "kind": ITEM,
        "membership_id": str(erika.id),
        "items": [
            {"object_id": str(uniform[0].id), "condition": "Gut"},
            {"object_id": str(made_up)},
            {"object_id": str(uniform[1].id)},
        ],
    }

    response = client.post(API, json=body, headers=auth(idp, keeper))

    assert response.status_code == 201
    data = response.json()
    assert [loan["object_id"] for loan in data["loans"]] == [
        str(uniform[0].id),
        str(uniform[1].id),
    ]
    assert data["loans"][0]["condition_out"] == "good"
    assert data["loans"][0]["recipient_membership_id"] == str(erika.id)
    assert data["loans"][0]["object_label"].endswith("Uniformjacke")
    assert data["parts"] == []
    assert data["skipped"] == [
        {
            "object_id": str(made_up),
            "label": NOT_FOUND_LABEL,
            "reason": NOT_FOUND,
            "reserved": False,
        }
    ]


def test_api_refuses_when_nothing_could_go_out(
    client: TestClient, db_session: Session, idp: FakeIdp, keeper: User, uniform: list
) -> None:
    """422 with ``skipped`` in the detail, nothing written."""
    body = {"kind": ITEM, "recipient": "Paul Gast", "items": [{"object_id": str(uuid.uuid4())}]}

    response = client.post(API, json=body, headers=auth(idp, keeper))

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["message"].startswith("Nichts ausgegeben")
    assert detail["skipped"][0]["reason"] == NOT_FOUND
    assert open_loans(db_session) == []


@pytest.mark.parametrize(
    "body",
    [
        {"kind": ITEM, "items": [{"object_id": str(uuid.uuid4())}]},
        {"kind": ITEM, "recipient": "Paul", "items": []},
        {
            "kind": ITEM,
            "recipient": "Paul",
            "items": [{"object_id": str(uuid.uuid4())} for _ in range(201)],
        },
        {
            "kind": ITEM,
            "recipient": "Paul",
            "items": [{"object_id": str(uuid.uuid4()), "condition": "Knopf fehlt"}],
        },
    ],
    ids=["no recipient", "no items", "too many", "unknown condition"],
)
def test_api_validates_the_input(
    client: TestClient, idp: FakeIdp, keeper: User, body: dict[str, object]
) -> None:
    """Recipient or membership, 1 to 200 items, conditions only from the list (#492)."""
    response = client.post(API, json=body, headers=auth(idp, keeper))

    assert response.status_code == 422


def test_api_refuses_a_membership_of_another_group(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    other: Group,
    keeper: User,
    uniform: list,
) -> None:
    """A foreign membership is wrong shared data: 422 with the neutral message."""
    stranger = add_member(db_session, other, make_user(db_session, "Fremd"), Role.MEMBER)
    body = {
        "kind": ITEM,
        "membership_id": str(stranger.id),
        "items": [{"object_id": str(uniform[0].id)}],
    }

    response = client.post(API, json=body, headers=auth(idp, keeper))

    assert response.status_code == 422
    assert response.json()["detail"] == UNKNOWN_MEMBER
    assert open_loans(db_session) == []


def test_api_is_403_without_the_permission_and_404_for_outsiders_and_unknown_kinds(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    plain: User,
    keeper: User,
    other: Group,
    uniform: list,
) -> None:
    """Rights come from the kind, membership from the group of the path."""
    outsider = make_user(db_session, "Otto Außen")
    add_member(db_session, other, outsider, Role.EDITOR)
    body = {"kind": ITEM, "recipient": "Paul", "items": [{"object_id": str(uniform[0].id)}]}

    forbidden = client.post(API, json=body | {"kind": SCORES}, headers=auth(idp, plain))
    outside = client.post(API, json=body, headers=auth(idp, outsider))
    unknown = client.post(API, json=body | {"kind": "noten.gibts_nicht"}, headers=auth(idp, keeper))

    assert forbidden.status_code == 403
    assert outside.status_code == 404
    assert unknown.status_code == 404
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


@pytest.mark.parametrize(
    ("language", "items", "scores"),
    [
        ("de", "Gegenstände ausgeben", "Notensätze ausleihen"),
        ("en", "Issue items", "Lend score sets"),
    ],
)
def test_batch_heading_and_person_buttons_are_whole_phrases(
    client: TestClient,
    settings: Settings,
    keeper: User,
    erika: Membership,
    language: str,
    items: str,
    scores: str,
) -> None:
    """English shows "Issue items", never "issue Gegenstände" or "Items issue" (#580)."""
    log_in(client, keeper, settings)
    client.cookies.set(LANGUAGE_COOKIE, language)

    batch = client.get(f"{WEB}?kind={ITEM}&membership_id={erika.id}")
    person = client.get(f"/g/beispiel/loans/people/members/{erika.id}")

    assert batch.status_code == 200
    assert f"<h1>{items}</h1>" in batch.text
    assert person.status_code == 200
    page = " ".join(person.text.split())
    assert f'aria-hidden="true"></i> {items}</a>' in page
    assert f'aria-hidden="true"></i> {scores}</a>' in page
