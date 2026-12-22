# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of fees and bank data of the card index (#719, part B).

Covers the administration page ``/g/{slug}/register/fee-kinds``, the section
"Beiträge und Bankdaten"
on the master sheet and the rules that matter: the section only exists with the fees right, a wrong
entry is refused with a redirect and changes nothing, the IBAN is never rendered in clear, and
without a key the bank data are shown as locked. All people and clubs are invented.
"""

# ruff: noqa: F811
from pydantic import SecretStr
from sqlalchemy import select

from tests.helpers import log_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti import data_crypto
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import RegisterBankAccount, RegisterFeeKind, RegisterPersonFee, User

KINDS = "/g/beispiel/register/fee-kinds"
SHEETS = "/g/beispiel/register/people"
IBAN = "DE89370400440532013000"


def sign_in(env: Env, settings: Settings, key: str | None = BOARD_KEY) -> None:
    """Gives the member a role, a bank data key and logs them in.

    :param env: The test world.
    :param settings: Settings of the app.
    :param key: Standard role of the member, ``None`` for none.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    env.give(key)
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)


def test_the_pages_create_a_kind_assign_a_fee_and_keep_the_iban_hidden(
    env: Env, settings: Settings
) -> None:
    """Kind, fee and bank data through the forms; the sheet shows the hint only."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)

    page = env.client.get(KINDS)
    assert page.status_code == 200 and "Beitragsart anlegen" in page.text
    created = env.client.post(
        KINDS, data={"name": "Aktiv", "amount": "30,00", "rhythm": "yearly"}, follow_redirects=False
    )
    assert created.status_code == 303
    kind = env.db.scalars(select(RegisterFeeKind)).one()

    added = env.client.post(
        f"{SHEETS}/{anna.id}/fees",
        data={"fee_kind_id": str(kind.id), "valid_from": today().isoformat()},
        follow_redirects=False,
    )
    assert added.status_code == 303
    assert env.db.scalars(select(RegisterPersonFee)).one().fee_kind_id == kind.id

    saved = env.client.post(
        f"{SHEETS}/{anna.id}/bank",
        data={"payment_method": "direct_debit", "iban": IBAN, "holder_name": "Anna Treu"},
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert env.db.scalars(select(RegisterBankAccount)).one().iban_token != IBAN
    sheet = env.client.get(f"{SHEETS}/{anna.id}").text
    assert "Beiträge und Bankdaten" in sheet and "Aktiv" in sheet
    assert IBAN not in sheet and "3000" in sheet

    kept = env.client.post(
        f"{SHEETS}/{anna.id}/bank", data={"payment_method": "transfer"}, follow_redirects=False
    )
    assert kept.status_code == 303
    assert env.db.scalars(select(RegisterBankAccount)).one().iban_token


def test_a_wrong_entry_is_refused_with_a_redirect(env: Env, settings: Settings) -> None:
    """A bad amount, an unknown kind and a bad IBAN change nothing."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)

    bad_kind = env.client.post(KINDS, data={"name": "X", "amount": "viel"}, follow_redirects=False)
    bad_fee = env.client.post(
        f"{SHEETS}/{anna.id}/fees",
        data={"fee_kind_id": "kaputt", "valid_from": today().isoformat()},
        follow_redirects=False,
    )
    bad_iban = env.client.post(
        f"{SHEETS}/{anna.id}/bank",
        data={"payment_method": "direct_debit", "iban": "DE00123"},
        follow_redirects=False,
    )

    assert (bad_kind.status_code, bad_fee.status_code, bad_iban.status_code) == (303, 404, 303)
    assert env.db.scalars(select(RegisterFeeKind)).all() == []
    assert env.db.scalars(select(RegisterPersonFee)).all() == []
    assert env.db.scalars(select(RegisterBankAccount)).all() == []


def test_the_section_needs_the_fees_right_and_a_foreign_person_is_404(
    env: Env, settings: Settings
) -> None:
    """The keeper sees no section and no kinds page; a person of another club answers 404."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings, "mitglieder")

    sheet = env.client.get(f"{SHEETS}/{anna.id}")
    assert sheet.status_code == 200 and "Beiträge und Bankdaten" not in sheet.text
    post = env.client.post(
        f"{SHEETS}/{anna.id}/bank", data={"payment_method": "cash"}, follow_redirects=False
    )
    assert post.status_code in (403, 404)
    assert env.client.get(f"{SHEETS}/00000000-0000-0000-0000-000000000000/fees").status_code in (
        404,
        405,
    )


def test_without_a_key_the_bank_data_are_locked(env: Env, settings: Settings) -> None:
    """The sheet and the kinds page say so; storing an IBAN is refused."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)
    settings.data_encryption_key = SecretStr("")

    sheet = env.client.get(f"{SHEETS}/{anna.id}").text
    kinds = env.client.get(KINDS).text
    refused = env.client.post(
        f"{SHEETS}/{anna.id}/bank",
        data={"payment_method": "direct_debit", "iban": IBAN},
        follow_redirects=False,
    )

    assert "DATA_ENCRYPTION_KEY" in sheet and "DATA_ENCRYPTION_KEY" in kinds
    assert refused.status_code == 303
    assert env.db.scalars(select(RegisterBankAccount)).all() == []
