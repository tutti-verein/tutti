# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the own bank data on "Meine Daten" (#1240).

A member sees the payment method, the masked IBAN, the account holder and the SEPA mandate of
their own record on the page, through ``/register/me`` and through the MCP tool, read only. The
full IBAN, the mandate reference and the id of an account holder never leave the server, the sheet
of a child names no bank data at all, and a look at the own data is not written to the access log
of the treasurer. All people are invented.
"""

# ruff: noqa: F811
import logging
import re
from datetime import date

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in, without_ids
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_register_relations import _kind, make
from tests.test_mcp_server import call_tool, error_text, idp, mcp_client, token  # noqa: F401
from tests.test_register_people_api import Env, env  # noqa: F401
from tests.test_register_relations import family, relate, web, years_ago
from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.iban import iban_hint
from tutti.models import (
    Membership,
    ObjectEvent,
    PaymentMethod,
    RegisterAccessLink,
    RegisterBankAccess,
    RegisterBankAccount,
    RegisterPerson,
    RegisterRelation,
    Role,
    User,
)
from tutti.modules import switch_modules

ME = "/api/v1/g/beispiel/register/me"
PAGE = "/g/beispiel/register/me"
IBAN = "DE89370400440532013000"
OTHER_IBAN = "AT611904300234573201"
HINT = "DE•• •••• 3000"


def give_bank(
    db: Session,
    settings: Settings,
    person: RegisterPerson,
    iban: str = IBAN,
    **fields,  # noqa: ANN003
) -> RegisterBankAccount:
    """Stores bank data with an encrypted IBAN and a mandate for a person.

    :param db: Database session.
    :param settings: Settings of the app, they get a key.
    :param person: The person.
    :param iban: The IBAN in clear.
    :param fields: Columns that differ from a direct debit signed today.
    :return: The row.
    """
    if not data_crypto.available(settings):
        settings.data_encryption_key = SecretStr(data_crypto.new_key())
    row = RegisterBankAccount(
        person_id=person.id,
        account_id=person.account_id,
        **{
            "payment_method": PaymentMethod.DIRECT_DEBIT,
            "iban_token": data_crypto.encrypt(settings, iban),
            "iban_hint": iban_hint(iban),
            "holder_name": f"{person.first_name} {person.last_name}",
            "mandate_reference": f"REF-{person.member_number}-GEHEIM",
            "mandate_date": today(),
            **fields,
        },
    )
    db.add(row)
    db.commit()
    return row


def bank_section(page: str) -> str:
    """Cuts the section "Bankdaten" out of a page.

    :param page: The page.
    :return: The section, empty without one.
    """
    found = re.search(r'<section[^>]*id="bankdaten".*?</section>', page, re.DOTALL)
    return found.group(0) if found else ""


def test_a_member_reads_their_own_bank_data_masked(
    env: Env, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """The API answers the masked data and nothing else: no IBAN, reference, BIC, log or event."""
    caplog.set_level(logging.DEBUG)
    mother, _child = family(env)
    give_bank(env.db, settings, mother, bic="COBADEFFXXX")

    answer = env.client.get(ME, headers=env.headers)

    assert answer.status_code == 200, answer.text
    assert answer.json()["bank"] == {
        "payment_method": "direct_debit",
        "iban_hint": HINT,
        "holder_name": "Maria Beispiel",
        "mandate_date": today().isoformat(),
        "mandate_state": "active",
        "mandates": [],
    }
    changed = env.client.patch(ME, json={"city": "Beispielstadt"}, headers=env.headers)
    same = env.client.get(f"{ME}/people/{mother.id}", headers=env.headers)
    assert changed.json()["bank"] == same.json()["bank"] == answer.json()["bank"]
    for text in (answer.text, changed.text, same.text, caplog.text):
        assert IBAN not in text and "GEHEIM" not in text and "COBADEFF" not in text
    events = env.db.scalars(select(ObjectEvent)).all()
    assert events and all("3000" not in without_ids(str(event.data)) for event in events)


def test_without_bank_data_the_field_is_null(env: Env, settings: Settings) -> None:
    """Nothing stored answers ``null``, and the page says so."""
    family(env)

    assert env.client.get(ME, headers=env.headers).json()["bank"] is None
    web(env, settings)
    page = env.client.get(PAGE)
    assert page.status_code == 200 and "Keine Bankdaten gespeichert." in page.text


def test_bank_data_without_iban_and_mandate(env: Env, settings: Settings) -> None:
    """Somebody who pays in cash has a payment method and nothing else."""
    mother, _child = family(env)
    give_bank(
        env.db,
        settings,
        mother,
        payment_method=PaymentMethod.CASH,
        iban_token="",
        iban_hint="",
        holder_name="",
        mandate_reference=None,
        mandate_date=None,
    )

    assert env.client.get(ME, headers=env.headers).json()["bank"] == {
        "payment_method": "cash",
        "iban_hint": None,
        "holder_name": None,
        "mandate_date": None,
        "mandate_state": "none",
        "mandates": [],
    }
    web(env, settings)
    page = env.client.get(PAGE).text
    section = bank_section(page)
    assert ">bar</dd>" in section and "IBAN" not in section
    # A mandate only means something for the direct debit
    assert "Mandat" not in section


def test_the_page_shows_the_masked_data_read_only(env: Env, settings: Settings) -> None:
    """The page names method, hint, holder and mandate, and has no form for them."""
    mother, _child = family(env)
    give_bank(env.db, settings, mother, mandate_date=date(2015, 5, 4))
    web(env, settings)

    answer = env.client.get(PAGE)

    assert answer.status_code == 200
    page = answer.text
    assert "Lastschrift" in page and HINT in page and "04.05.2015" in page
    assert "Mandat verfallen" in page
    assert IBAN not in page and "GEHEIM" not in page
    assert "bank-modal" not in page and "/bank" not in page


def test_a_guardian_sees_no_bank_data_of_the_child(env: Env, settings: Settings) -> None:
    """The other parent may pay for the child: its sheet never shows the account, nor that one is
    stored."""
    mother, child = family(env)
    father = env.person("3", "Paul", "Anderswo")
    relate(env, father, "Erziehungsberechtigte(r)", child)
    give_bank(
        env.db,
        settings,
        child,
        OTHER_IBAN,
        holder_name="Paul Anderswo",
        holder_person_id=father.id,
    )

    answer = env.client.get(f"{ME}/people/{child.id}", headers=env.headers)

    assert answer.status_code == 200 and answer.json()["bank"] is None
    web(env, settings)
    page = env.client.get(f"{PAGE}/people/{child.id}")
    assert page.status_code == 200 and "bank-heading" not in page.text
    for text in (answer.text, page.text):
        assert (
            "3201" not in without_ids(text)
            and "Anderswo" not in text
            and str(father.id) not in text
        )
    changed = env.client.patch(
        f"{ME}/people/{child.id}", json={"city": "Musterhausen"}, headers=env.headers
    )
    assert changed.json()["bank"] is None


@pytest.mark.parametrize(
    ("born", "shown"),
    [(years_ago(17), False), (years_ago(19), True), (None, True)],
    ids=["minor", "adult", "unknown birthday"],
)
def test_the_sheet_of_a_minor_with_a_login_names_no_bank_data(
    env: Env, settings: Settings, born: date | None, shown: bool
) -> None:
    """A minor usually sees the account of a parent, so their own sheet says nothing about it."""
    env.give("member")
    lena = env.person("1", "Lena", "Beispiel", user_id=env.membership.user_id, birth_date=born)
    web(env, settings)
    without = env.client.get(PAGE).text
    give_bank(env.db, settings, lena, OTHER_IBAN, holder_name="Paul Anderswo")

    answer = env.client.get(ME, headers=env.headers)
    page = env.client.get(PAGE)

    assert answer.status_code == page.status_code == 200
    assert (answer.json()["bank"] is not None) is shown
    # Without a section on both pages nobody learns from its absence that something is stored
    assert bool(bank_section(without)) is bool(bank_section(page.text)) is shown
    for text in (answer.text, page.text):
        assert ("Anderswo" in text) is shown and ("3201" in text) is shown


def test_an_account_holder_who_is_another_person_stays_a_name(env: Env, settings: Settings) -> None:
    """The own sheet shows the holder as entered and nothing of the record of that person."""
    mother, _child = family(env)
    payer = env.person("3", "Paul", "Zahler", street="Geheimgasse 3")
    give_bank(env.db, settings, mother, holder_name="P. Zahler (Konto)", holder_person_id=payer.id)

    answer = env.client.get(ME, headers=env.headers)
    assert answer.json()["bank"]["holder_name"] == "P. Zahler (Konto)"
    web(env, settings)
    page = env.client.get(PAGE).text
    assert "P. Zahler (Konto)" in page
    for text in (answer.text, page):
        assert str(payer.id) not in text and "Geheimgasse" not in text

    env.db.get(RegisterBankAccount, mother.id).holder_name = ""
    env.db.commit()
    answer = env.client.get(ME, headers=env.headers)
    assert answer.json()["bank"]["holder_name"] is None and "Zahler" not in answer.text


def test_nobody_reaches_the_bank_data_of_a_stranger(env: Env, settings: Settings) -> None:
    """Another member answers 404 below "Meine Daten" and 403 on the route of the treasurer."""
    family(env)
    stranger = env.person("3", "Max", "Fremd", birth_date=years_ago(8, 40))
    give_bank(env.db, settings, stranger, OTHER_IBAN)

    assert env.client.get(f"{ME}/people/{stranger.id}", headers=env.headers).status_code == 404
    treasurer = env.client.get(
        f"/api/v1/g/beispiel/register/people/{stranger.id}/bank", headers=env.headers
    )
    assert treasurer.status_code == 403
    assert env.client.get(ME, headers=env.headers).json()["bank"] is None
    web(env, settings)
    assert env.client.get(f"{PAGE}/people/{stranger.id}").status_code == 404


def test_without_a_key_the_own_sheet_still_answers(env: Env, settings: Settings) -> None:
    """The hint is stored in clear, so a missing or wrong key neither fails nor hides it."""
    mother, _child = family(env)
    give_bank(env.db, settings, mother)
    web(env, settings)

    for key in ("", data_crypto.new_key(), "kein-schluessel"):
        settings.data_encryption_key = SecretStr(key)
        answer = env.client.get(ME, headers=env.headers)
        assert answer.status_code == 200 and answer.json()["bank"]["iban_hint"] == HINT
        page = env.client.get(PAGE)
        assert page.status_code == 200 and HINT in page.text
        # The variable of the server is nothing a member could set
        assert "DATA_ENCRYPTION_KEY" not in page.text


def test_a_look_at_the_own_data_is_not_logged(env: Env, settings: Settings) -> None:
    """The log names who looked at the data of others; the own sheet leaves no entry."""
    mother, _child = family(env)
    give_bank(env.db, settings, mother)
    web(env, settings)

    env.client.get(ME, headers=env.headers)
    env.client.get(PAGE)

    assert env.db.scalars(select(RegisterBankAccess)).all() == []


def test_a_member_cannot_change_the_bank_data(env: Env, settings: Settings) -> None:
    """``PATCH`` refuses the field, the stored data stay."""
    mother, _child = family(env)
    give_bank(env.db, settings, mother)

    refused = env.client.patch(ME, json={"bank": {"payment_method": "cash"}}, headers=env.headers)

    assert refused.status_code == 422
    env.db.expire_all()
    stored = env.db.get(RegisterBankAccount, mother.id)
    assert stored.payment_method is PaymentMethod.DIRECT_DEBIT


def test_the_assistant_reads_the_own_masked_data_and_none_of_the_child(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``get_my_register_entry`` follows the API: masked for oneself, nothing for the child."""
    keeper_setup(db_session)
    user_id = db_session.scalars(select(Membership.user_id)).first()
    mother = make(db_session, "1", "Maria", user_id=user_id)
    child = make(db_session, "2", "Lena", birth_date=years_ago(9, 40))
    other = make(db_session, "3", "Max", birth_date=years_ago(9, 40))
    db_session.add(
        RegisterRelation(
            account_id=mother.account_id,
            person_a_id=mother.id,
            kind_value_id=_kind(db_session),
            person_b_id=child.id,
        )
    )
    give_bank(db_session, settings, mother)
    give_bank(db_session, settings, child, OTHER_IBAN)
    with mcp_client(app, settings, db_session, idp) as client:
        entry = run(client, idp, "get_my_register_entry", GROUP)
        assert entry["bank"]["iban_hint"] == HINT and entry["bank"]["mandate_state"] == "active"
        assert IBAN not in str(entry) and "GEHEIM" not in str(entry)
        of_child = run(client, idp, "get_my_register_entry", {**GROUP, "person": str(child.id)})
        assert of_child["bank"] is None and "3201" not in without_ids(str(of_child))
        stranger = {**GROUP, "person": str(other.id)}
        refused = call_tool(client, token(idp), "get_my_register_entry", stranger)
        assert "404" in error_text(refused)


# --- the own login on a record with bank data ---------------------------------------------------


def link_path(person: RegisterPerson) -> str:
    """Builds the API path that links a login to a person.

    :param person: The person.
    :return: The path.
    """
    return f"/api/v1/g/beispiel/register/people/{person.id}/user"


def test_a_keeper_without_the_fees_right_cannot_link_the_own_login(
    env: Env, settings: Settings
) -> None:
    """Bank data are not for the keeper, so linking oneself to a record that has some is refused
    in the API and on the page; the login of somebody else and a record without any go through."""
    owner = env.person("1", "Maria", "Beispiel")
    empty = env.person("2", "Paul", "Leer")
    give_bank(env.db, settings, owner)
    me = {"user_id": str(env.membership.user_id)}

    refused = env.client.put(link_path(owner), json=me, headers=env.headers)

    assert refused.status_code == 403
    assert "Bankdaten gespeichert" in refused.text
    web(env, settings)
    page = f"/g/beispiel/register/people/{owner.id}"
    sent = env.client.post(f"{page}/user", data=me, follow_redirects=False)
    assert sent.status_code == 303 and "Bankdaten gespeichert" in env.client.get(page).text
    env.db.refresh(owner)
    assert owner.user_id is None
    assert env.client.get(ME, headers=env.headers).status_code == 404

    other = make_user(env.db, "Maria Login")
    add_member(env.db, env.group, other)
    env.db.commit()
    theirs = env.client.put(link_path(owner), json={"user_id": str(other.id)}, headers=env.headers)
    assert theirs.status_code == 200
    assert env.client.put(link_path(empty), json=me, headers=env.headers).status_code == 200


def test_bank_data_stored_after_linking_change_nothing(env: Env, settings: Settings) -> None:
    """Whoever is linked already stays linked, sending the same login again is still fine."""
    person = env.person("1", "Maria", "Beispiel")
    me = {"user_id": str(env.membership.user_id)}
    assert env.client.put(link_path(person), json=me, headers=env.headers).status_code == 200
    give_bank(env.db, settings, person)

    assert env.client.put(link_path(person), json=me, headers=env.headers).status_code == 200
    assert env.client.get(ME, headers=env.headers).json()["bank"]["iban_hint"] == HINT
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == person.id)).all()
    assert {"login": [False, True]} in [event.data for event in events]


@pytest.mark.parametrize("elsewhere", [False, True], ids=["this group", "another group"])
def test_with_the_fees_right_the_own_login_may_be_linked(
    env: Env, settings: Settings, elsewhere: bool
) -> None:
    """The card index belongs to the club, so the right counts from any group with the module."""
    if elsewhere:
        choir = make_group(env.db, "chor", account=env.group.account)
        switch_modules(env.db, choir, {"mitglieder"})
        user = env.db.get(User, env.membership.user_id)
        add_member(env.db, choir, user, Role.MEMBER, extra_roles=("kassier",))
        env.db.commit()
    else:
        env.give("board")
    person = env.person("1", "Maria", "Beispiel")
    give_bank(env.db, settings, person)

    linked = env.client.put(
        link_path(person), json={"user_id": str(env.membership.user_id)}, headers=env.headers
    )

    assert linked.status_code == 200, linked.text
    assert linked.json()["linked_user"]["id"] == str(env.membership.user_id)


def test_a_keeper_cannot_claim_the_access_link_they_made(env: Env, settings: Settings) -> None:
    """The way around the button: the own link is refused and stays open for its person."""
    person = env.person("1", "Maria", "Beispiel")
    give_bank(env.db, settings, person)
    made = env.client.post(
        f"/api/v1/g/beispiel/register/people/{person.id}/access-link", headers=env.headers
    )
    claim = f"/register/link/{made.json()['url'].rsplit('/', 1)[1]}"
    web(env, settings)

    refused = env.client.post(claim, follow_redirects=False)

    assert refused.status_code == 403 and "Bankdaten gespeichert" in refused.text
    env.db.refresh(person)
    assert person.user_id is None
    owner = make_user(env.db, "Maria Login")
    env.db.commit()
    log_in(env.client, owner, settings)
    assert env.client.post(claim, follow_redirects=False).status_code == 303
    env.db.refresh(person)
    assert person.user_id == owner.id


def test_a_keeper_claims_a_link_somebody_else_made(env: Env, settings: Settings) -> None:
    """A link from another keeper is the normal way for a keeper who is a member themselves."""
    person = env.person("1", "Maria", "Beispiel")
    give_bank(env.db, settings, person)
    made = env.client.post(
        f"/api/v1/g/beispiel/register/people/{person.id}/access-link", headers=env.headers
    )
    colleague = make_user(env.db, "Karl Kollege")
    env.db.scalars(select(RegisterAccessLink)).one().created_by_id = colleague.id
    env.db.commit()
    web(env, settings)

    secret = made.json()["url"].rsplit("/", 1)[1]
    claimed = env.client.post(f"/register/link/{secret}", follow_redirects=False)

    assert claimed.status_code == 303
    env.db.refresh(person)
    assert person.user_id == env.membership.user_id


def test_the_assistant_cannot_link_the_own_login_either(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """``link_register_user`` answers the refusal of the API."""
    keeper_setup(db_session)
    person = make(db_session, "1", "Maria")
    give_bank(db_session, settings, person)
    user_id = db_session.scalars(select(Membership.user_id)).first()
    args = {**GROUP, "person": "1", "user": str(user_id), "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as client:
        refused = call_tool(client, token(idp), "link_register_user", args)
        assert "403" in error_text(refused) and "Bankdaten" in error_text(refused)
    db_session.refresh(person)
    assert person.user_id is None
