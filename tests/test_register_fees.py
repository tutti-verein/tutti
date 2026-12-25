# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of fee kinds, fees of people and bank data of the card index (#719): API and service.

Covers ``/api/v1/g/{slug}/register/fee-kinds``, ``…/fee-settings``, ``…/people/{id}/fees`` and
``…/people/{id}/bank`` and the services ``fees.py`` and ``data_crypto.py``. The rules that matter:
the IBAN is checked and stored only encrypted, never returned or logged, bank data and fees need
``mitglieder.beitraege`` (also for reading), without ``DATA_ENCRYPTION_KEY`` the bank data are
locked,
the mandate reference is made from the member number and unique, a mandate expires after 36 months
without use, a fee kind in use is only archived, another club answers 404. Only invented people,
clubs and test IBANs with a valid check digit; no test calls ``today()`` at import time.
"""

# ruff: noqa: F811
import uuid
from datetime import date

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from tests.helpers import without_ids
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti import data_crypto
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import ObjectEvent, RegisterBankAccount, RegisterPerson, RegisterPersonFee
from tutti.modules.mitglieder import fees

BASE = "/api/v1/g/beispiel/register"
KINDS = f"{BASE}/fee-kinds"
IBAN = "DE89370400440532013000"
IBAN_SPACED = "de89 3704 0044 0532 0130 00"
OTHER_IBAN = "AT611904300234573201"


@pytest.fixture(autouse=True)
def bank_key(settings: Settings) -> None:
    """Gives the app a key for the bank data, as a deployment has.

    :param settings: Settings of the test; the app of the test shares the instance.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())


def kind(env: Env, name: str = "Aktives Mitglied", amount: str = "30.00", **more) -> dict:  # noqa: ANN003
    """Creates a fee kind through the API.

    :param env: The test world.
    :param name: Its name.
    :param amount: Amount in euros.
    :param more: Further fields of the body.
    :return: The answer of the API.
    """
    answer = env.client.post(
        KINDS, json={"name": name, "amount": amount, **more}, headers=env.headers
    )
    assert answer.status_code == 201, answer.text
    return answer.json()


def test_iban_check_digits_and_countries() -> None:
    """Spaces and case do not matter, wrong check digits, lengths and shapes are refused."""
    assert fees.valid_iban(fees.normalize_iban(IBAN_SPACED))
    assert fees.valid_iban(OTHER_IBAN)
    assert not fees.valid_iban("DE89370400440532013001")
    assert not fees.valid_iban("DE8937040044053201300")
    assert not fees.valid_iban("1234")
    assert fees.iban_hint(IBAN) == "DE•• •••• 3000"
    assert fees.add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert fees.add_months(date(2026, 12, 15), 3) == date(2027, 3, 15)
    assert fees.add_months(date(9998, 6, 1), 36) == date.max
    assert fees.valid_creditor_id("DE98ZZZ09999999999")
    assert not fees.valid_creditor_id("123")


def test_fee_kinds_are_created_changed_archived_and_deleted(env: Env) -> None:
    """The setup right manages the kinds; a kind in use is only archived; names are unique."""
    created = kind(
        env, rhythm="quarterly", due_month=2, due_day=15, family=True, suggest_max_age=17
    )
    assert (
        created["amount"] == "30.00" and created["rhythm"] == "quarterly" and created["in_use"] == 0
    )
    assert env.client.post(
        KINDS, json={"name": "aktives mitglied", "amount": "1"}, headers=env.headers
    ).status_code in (201, 409)
    assert (
        env.client.post(
            KINDS, json={"name": created["name"], "amount": "1"}, headers=env.headers
        ).status_code
        == 409
    )
    assert (
        env.client.post(KINDS, json={"name": "X", "amount": "-1"}, headers=env.headers).status_code
        == 422
    )
    assert (
        env.client.post(
            KINDS, json={"name": "X", "amount": "1.234"}, headers=env.headers
        ).status_code
        == 422
    )

    changed = env.client.patch(
        f"{KINDS}/{created['id']}",
        json={"amount": "35.50", "suggest_max_age": None},
        headers=env.headers,
    ).json()
    assert changed["amount"] == "35.50" and changed["suggest_max_age"] is None
    # 0 is an age, not "no age" (#1071)
    newborn = env.client.patch(
        f"{KINDS}/{created['id']}", json={"suggest_max_age": 0}, headers=env.headers
    ).json()
    assert newborn["suggest_max_age"] == 0

    # The API sends numbers: three decimals are no thousands (#1013)
    for sent, stored in (("1.000", "1.00"), ("35.500", "35.50")):
        again = env.client.patch(
            f"{KINDS}/{created['id']}", json={"amount": sent}, headers=env.headers
        ).json()
        assert again["amount"] == stored

    anna = env.person("1", "Anna", "Treu")
    env.give(BOARD_KEY)
    own = env.client.post(
        f"{PEOPLE}/{anna.id}/fees",
        json={"fee_kind_id": created["id"], "valid_from": "2025-01-01", "amount": "1.000"},
        headers=env.headers,
    ).json()
    assert own["amount"] == "1.00"
    own = env.client.patch(
        f"{PEOPLE}/{anna.id}/fees/{own['id']}", json={"amount": "12.500"}, headers=env.headers
    ).json()
    assert own["amount"] == "12.50"
    env.client.delete(f"{PEOPLE}/{anna.id}/fees/{own['id']}", headers=env.headers)
    fee = env.client.post(
        f"{PEOPLE}/{anna.id}/fees",
        json={"fee_kind_id": created["id"], "valid_from": "2026-01-01"},
        headers=env.headers,
    )
    assert fee.status_code == 201 and fee.json()["amount"] == "35.50"
    env.give("mitglieder")
    assert env.client.delete(f"{KINDS}/{created['id']}", headers=env.headers).status_code == 409
    archived = env.client.patch(
        f"{KINDS}/{created['id']}", json={"archived": True}, headers=env.headers
    )
    assert archived.json()["archived"] is True and archived.json()["in_use"] == 1
    env.give(BOARD_KEY)
    assert (
        env.client.post(
            f"{PEOPLE}/{anna.id}/fees",
            json={"fee_kind_id": created["id"], "valid_from": "2027-01-01"},
            headers=env.headers,
        ).status_code
        == 409
    )
    env.give("mitglieder")
    spare = kind(env, "Gast", "5")
    assert env.client.delete(f"{KINDS}/{spare['id']}", headers=env.headers).status_code == 204


def test_somebody_whose_data_were_erased_pays_no_fee(env: Env) -> None:
    """The number stays as a chronicle, but the person cannot be chosen any more (#1152)."""
    gone, ben = env.person("1", "Anna", "Treu"), env.person("2", "Ben", "Treu")
    gone.erased_on = date(2026, 1, 1)
    env.db.commit()
    standard = kind(env, "Familie", "60", family=True)
    env.give(BOARD_KEY)

    path = f"{PEOPLE}/{ben.id}/fees"
    body = {"fee_kind_id": standard["id"], "valid_from": "2026-01-01"}
    payer = {"payer_person_id": str(gone.id)}

    refused = env.client.post(path, json={**body, **payer}, headers=env.headers)

    assert refused.status_code == 422 and "gelöscht" in refused.text
    # Whoever paid before the erasure does not hold up another change of the fee
    added = env.client.post(path, json=body, headers=env.headers).json()
    env.db.get_one(RegisterPersonFee, uuid.UUID(added["id"])).payer_person_id = gone.id
    env.db.commit()
    changed = env.client.patch(
        f"{path}/{added['id']}", json={**payer, "remark": "Neu"}, headers=env.headers
    )
    assert changed.status_code == 200


def test_fees_of_a_person_with_own_amount_exempt_and_family_payer(env: Env) -> None:
    """The amount is the own one, 0 when exempt; a family fee names the payer; bad days are 422."""
    anna = env.person("1", "Anna", "Treu")
    ben = env.person("2", "Ben", "Treu")
    standard = kind(env, "Familie", "60", family=True)
    env.give(BOARD_KEY)
    path = f"{PEOPLE}/{ben.id}/fees"

    added = env.client.post(
        path,
        json={
            "fee_kind_id": standard["id"],
            "valid_from": "2026-01-01",
            "payer_person_id": str(anna.id),
        },
        headers=env.headers,
    ).json()
    assert added["amount"] == "60.00" and added["payer_name"] == "Anna Treu"
    own = env.client.patch(
        f"{path}/{added['id']}", json={"amount": "20"}, headers=env.headers
    ).json()
    assert own["amount"] == "20.00" and own["own_amount"] == "20.00"
    reset = env.client.patch(
        f"{path}/{added['id']}", json={"amount": None}, headers=env.headers
    ).json()
    assert reset["amount"] == "60.00" and reset["own_amount"] is None
    env.client.patch(f"{path}/{added['id']}", json={"amount": "20"}, headers=env.headers)
    free = env.client.patch(
        f"{path}/{added['id']}", json={"exempt": True}, headers=env.headers
    ).json()
    assert free["amount"] == "0.00" and free["exempt"] is True
    assert (
        env.client.patch(
            f"{path}/{added['id']}", json={"valid_to": "2025-01-01"}, headers=env.headers
        ).status_code
        == 422
    )
    assert (
        env.client.post(
            path,
            json={
                "fee_kind_id": standard["id"],
                "valid_from": "2026-01-01",
                "payer_person_id": str(ben.id),
            },
            headers=env.headers,
        ).status_code
        == 422
    )
    assert len(env.client.get(path, headers=env.headers).json()) == 1
    assert env.client.delete(f"{path}/{added['id']}", headers=env.headers).status_code == 204
    assert env.client.get(path, headers=env.headers).json() == []
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == ben.id)).all()
    logged = str([e.data for e in events if "fees" in e.data])
    assert "Familie" in logged and "eigener Betrag" in logged
    assert "20.00" not in logged and "60.00" not in logged and "20,00" not in logged


def test_the_iban_is_stored_encrypted_shown_masked_and_never_logged(
    env: Env, settings: Settings
) -> None:
    """A valid IBAN is saved as a token, the answer and the history carry only the hint."""
    anna = env.person("1", "Anna", "Treu")
    env.give(BOARD_KEY)
    path = f"{PEOPLE}/{anna.id}/bank"
    assert env.client.get(path, headers=env.headers).json()["exists"] is False

    bad = env.client.patch(path, json={"iban": "DE89370400440532013001"}, headers=env.headers)
    assert bad.status_code == 422
    saved = env.client.patch(
        path,
        json={
            "iban": IBAN_SPACED,
            "payment_method": "direct_debit",
            "holder_name": "Anna Treu",
            "bic": "coba de ff",
        },
        headers=env.headers,
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["has_iban"] and body["iban_hint"] == "DE•• •••• 3000" and body["bic"] == "COBADEFF"
    assert IBAN not in saved.text and "89370400" not in saved.text
    row = env.db.get(RegisterBankAccount, anna.id)
    assert (
        row.iban_token
        and IBAN not in row.iban_token
        and data_crypto.decrypt(settings, row.iban_token) == IBAN
    )
    assert IBAN not in env.client.get(path, headers=env.headers).text

    kept = env.client.patch(path, json={"holder_name": "A. Treu"}, headers=env.headers).json()
    assert kept["has_iban"] and kept["holder_name"] == "A. Treu"
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == anna.id)).all()
    logged = str([e.data for e in events])
    assert (
        "Bankdaten geändert" in logged
        and IBAN not in logged
        and "3000" not in without_ids(logged)
        and "Treu" not in logged.replace("Anna", "")
    )
    cleared = env.client.patch(path, json={"iban": None}, headers=env.headers).json()
    assert cleared["has_iban"] is False and cleared["iban_hint"] is None
    assert env.client.delete(path, headers=env.headers).status_code == 204
    assert env.client.delete(path, headers=env.headers).status_code == 404


def test_without_a_key_the_bank_data_are_locked(env: Env, settings: Settings) -> None:
    """No key: an IBAN is refused with 409 and a hint, the other fields still work."""
    anna = env.person("1", "Anna", "Treu")
    env.give(BOARD_KEY)
    settings.data_encryption_key = SecretStr("")
    path = f"{PEOPLE}/{anna.id}/bank"

    locked = env.client.patch(path, json={"iban": IBAN}, headers=env.headers)
    assert locked.status_code == 409 and "DATA_ENCRYPTION_KEY" in locked.text
    assert env.client.get(path, headers=env.headers).json()["data_encryption_available"] is False
    other = env.client.patch(
        path, json={"payment_method": "cash", "holder_name": "Anna"}, headers=env.headers
    )
    assert other.status_code == 200 and other.json()["payment_method"] == "cash"
    assert env.db.get(RegisterBankAccount, anna.id).iban_token == ""
    assert (
        env.client.get(f"{BASE}/fee-settings", headers=env.headers).json()[
            "data_encryption_available"
        ]
        is False
    )


def test_mandate_reference_is_made_from_the_number_unique_and_expires(env: Env) -> None:
    """The reference is made from the member number and unique; 36 months unused expire it."""
    anna = env.person("A 17", "Anna", "Treu")
    ben = env.person("2", "Ben", "Treu")
    env.give(BOARD_KEY)

    first = env.client.patch(
        f"{PEOPLE}/{anna.id}/bank", json={"mandate_date": "2022-01-10"}, headers=env.headers
    ).json()
    assert first["mandate_reference"] == "MA17"
    taken = env.client.patch(
        f"{PEOPLE}/{ben.id}/bank", json={"mandate_reference": "MA17"}, headers=env.headers
    )
    assert taken.status_code == 409
    assert first["mandate_state"] in ("active", "expired")
    expired = env.client.patch(
        f"{PEOPLE}/{anna.id}/bank",
        json={"mandate_last_used": "2020-01-01", "mandate_date": "2019-01-01"},
        headers=env.headers,
    ).json()
    assert expired["mandate_state"] == "expired"
    row = env.db.get(RegisterBankAccount, anna.id)
    assert fees.mandate_state(row, date(2022, 12, 31)) == fees.MandateState.ACTIVE
    assert fees.mandate_state(None) == fees.MandateState.NONE
    assert (
        env.client.patch(
            f"{PEOPLE}/{anna.id}/bank", json={"mandate_reference": "bad ü"}, headers=env.headers
        ).status_code
        == 422
    )


def test_rights_without_the_fees_right_nothing_is_visible_and_other_clubs_are_404(env: Env) -> None:
    """The keeper (no fees right) gets 403 on fees and bank data; foreign people are 404."""
    anna = env.person("1", "Anna", "Treu")
    foreign_person = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(foreign_person)
    env.db.commit()
    created = kind(env)

    for method, path in (
        ("get", f"{PEOPLE}/{anna.id}/fees"),
        ("get", f"{PEOPLE}/{anna.id}/bank"),
        ("patch", f"{PEOPLE}/{anna.id}/bank"),
        ("delete", f"{PEOPLE}/{anna.id}/bank"),
    ):
        assert getattr(env.client, method)(path, headers=env.headers).status_code == 403, path
    assert env.client.get(KINDS, headers=env.headers).status_code == 200
    env.give("member")
    assert env.client.get(KINDS, headers=env.headers).status_code in (403, 404)

    env.give(BOARD_KEY)
    assert (
        env.client.get(f"{PEOPLE}/{foreign_person.id}/bank", headers=env.headers).status_code == 404
    )
    assert (
        env.client.post(
            f"{PEOPLE}/{foreign_person.id}/fees",
            json={"fee_kind_id": created["id"], "valid_from": "2026-01-01"},
            headers=env.headers,
        ).status_code
        == 404
    )


def test_creditor_id_and_the_rekey_command(env: Env, settings: Settings) -> None:
    """The creditor identifier is checked; rekey moves every IBAN to the new key."""
    anna = env.person("1", "Anna", "Treu")
    env.give(BOARD_KEY)
    env.client.patch(f"{PEOPLE}/{anna.id}/bank", json={"iban": IBAN}, headers=env.headers)
    env.give("mitglieder")
    ok = env.client.patch(
        f"{BASE}/fee-settings", json={"creditor_id": "de98 zzz09999999999"}, headers=env.headers
    )
    assert ok.status_code == 200 and ok.json()["creditor_id"] == "DE98ZZZ09999999999"
    assert (
        env.client.patch(
            f"{BASE}/fee-settings", json={"creditor_id": "12"}, headers=env.headers
        ).status_code
        == 422
    )

    old = settings.data_encryption_key
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    settings.data_encryption_key_previous = old
    assert data_crypto.rekey(env.db, settings) == 1
    env.db.commit()
    settings.data_encryption_key_previous = SecretStr("")
    row = env.db.get(RegisterBankAccount, anna.id)
    assert data_crypto.decrypt(settings, row.iban_token) == IBAN
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    with pytest.raises(data_crypto.DataLockedError):
        data_crypto.decrypt(settings, row.iban_token)


def test_review_rules_archived_kind_clear_without_key_no_noise_and_long_iban(
    env: Env, settings: Settings
) -> None:
    """A fee cannot move to an archived kind, clearing needs no key, an unchanged save is silent."""
    from tutti.modules.mitglieder.table_export import register_tables

    anna = env.person("1", "Anna", "Treu")
    env.give(BOARD_KEY)
    first = kind(env, "Alt")
    second = kind(env, "Neu", "20.00")
    fee = env.client.post(
        f"{PEOPLE}/{anna.id}/fees",
        json={"fee_kind_id": first["id"], "valid_from": "2026-01-01"},
        headers=env.headers,
    ).json()
    env.client.patch(f"{KINDS}/{second['id']}", json={"archived": True}, headers=env.headers)
    moved = env.client.patch(
        f"{PEOPLE}/{anna.id}/fees/{fee['id']}",
        json={"fee_kind_id": second["id"]},
        headers=env.headers,
    )
    assert moved.status_code == 409
    tables = {t.name: t for t in register_tables(env.db, env.group).tables}
    assert len(tables["register_person_fees"].rows) == 1

    env.client.patch(f"{PEOPLE}/{anna.id}/bank", json={"iban": IBAN}, headers=env.headers)
    events = env.db.scalars(select(ObjectEvent)).all()
    same = env.client.patch(
        f"{PEOPLE}/{anna.id}/bank", json={"payment_method": "cash"}, headers=env.headers
    )
    again = env.client.patch(
        f"{PEOPLE}/{anna.id}/bank", json={"payment_method": "cash"}, headers=env.headers
    )
    assert same.status_code == again.status_code == 200
    assert len(env.db.scalars(select(ObjectEvent)).all()) == len(events) + 1

    too_long = env.client.patch(
        f"{PEOPLE}/{anna.id}/bank", json={"iban": "DE" + "1" * 80}, headers=env.headers
    )
    assert too_long.status_code == 422 and "1111" not in too_long.text

    settings.data_encryption_key = SecretStr("")
    cleared = env.client.patch(f"{PEOPLE}/{anna.id}/bank", json={"iban": None}, headers=env.headers)
    assert cleared.status_code == 200 and cleared.json()["has_iban"] is False


def test_rekey_with_a_key_that_fits_no_row_fails_and_writes_nothing(
    env: Env, settings: Settings
) -> None:
    """A wrong key stops the rekey with an error instead of damaging the tokens."""
    anna = env.person("1", "Anna", "Treu")
    env.give(BOARD_KEY)
    env.client.patch(f"{PEOPLE}/{anna.id}/bank", json={"iban": IBAN}, headers=env.headers)
    token = env.db.get(RegisterBankAccount, anna.id).iban_token
    settings.data_encryption_key = SecretStr(data_crypto.new_key())

    with pytest.raises(data_crypto.DataLockedError):
        data_crypto.rekey(env.db, settings)

    env.db.rollback()
    assert env.db.get(RegisterBankAccount, anna.id).iban_token == token
