# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the access log of the bank data (#724, part 4).

Looking at, changing and taking bank data into an information file is logged with user and
member number, never with a value; the log is read with ``mitglieder.protokoll`` (the board).
All people are invented.
"""

# ruff: noqa: F811
import re

from sqlalchemy import select

from tests.test_register_fees_pages import IBAN, SHEETS, sign_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.config import Settings
from tutti.models import RegisterBankAccess

LOG = "/g/beispiel/register/bank-log"


def test_the_log_records_change_view_and_information_without_values(
    env: Env, settings: Settings
) -> None:
    """Every kind of access appears once, the page lists them and shows no IBAN."""
    anna = env.person("7", "Anna", "Treu")
    sign_in(env, settings)
    env.client.post(
        f"{SHEETS}/{anna.id}/bank",
        data={"payment_method": "direct_debit", "iban": IBAN, "holder_name": "Anna Treu"},
    )
    env.client.get(f"{SHEETS}/{anna.id}")
    env.client.get(f"{SHEETS}/{anna.id}")
    env.client.get(f"{SHEETS}/{anna.id}/disclosure.json")

    actions = [r.action for r in env.db.scalars(select(RegisterBankAccess).order_by("at"))]
    assert actions == ["change", "view", "information"]
    page = env.client.get(LOG)
    assert page.status_code == 200
    assert "Nr. 7" in page.text
    assert IBAN not in page.text
    # As a number of its own, the digits also turn up in an id
    assert not re.search(r"\b3000\b", page.text)


def test_the_log_needs_its_own_right(env: Env, settings: Settings) -> None:
    """The keeper (without the right) gets 403, a sheet without bank data writes nothing."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings, "mitglieder")
    assert env.client.get(LOG).status_code == 403
    assert env.client.get(f"{SHEETS}/{anna.id}").status_code == 200
    assert env.db.scalars(select(RegisterBankAccess)).all() == []


def test_delete_and_api_view_are_logged_and_a_new_look_after_the_window_counts(
    env: Env, settings: Settings
) -> None:
    """Deleting writes ``delete``; the API read writes ``view``; old looks do not hide a new one."""
    from datetime import timedelta

    from tutti.clock import now

    anna = env.person("7", "Anna", "Treu")
    sign_in(env, settings)
    env.client.post(
        f"{SHEETS}/{anna.id}/bank", data={"payment_method": "direct_debit", "iban": IBAN}
    )
    env.client.get(f"{SHEETS}/{anna.id}")
    for row in env.db.scalars(select(RegisterBankAccess)):
        row.at = now() - timedelta(minutes=30)
    env.db.commit()
    env.client.get(f"{SHEETS}/{anna.id}")
    env.client.post(f"{SHEETS}/{anna.id}/bank/delete")

    actions = sorted(r.action for r in env.db.scalars(select(RegisterBankAccess)))
    assert actions == ["change", "delete", "view", "view"]


def test_a_change_without_a_change_counts_as_a_look(env: Env, settings: Settings) -> None:
    """The answer of an empty ``PATCH`` shows the bank data, so the log says so (#1068)."""
    anna = env.person("7", "Anna", "Treu")
    sign_in(env, settings)
    env.client.post(
        f"{SHEETS}/{anna.id}/bank",
        data={"payment_method": "direct_debit", "iban": IBAN},
        # The sheet behind the redirect would count as a look itself
        follow_redirects=False,
    )
    answer = env.client.patch(
        f"/api/v1/g/beispiel/register/people/{anna.id}/bank", json={}, headers=env.headers
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["has_iban"]
    actions = sorted(r.action for r in env.db.scalars(select(RegisterBankAccess)))
    assert actions == ["change", "view"]
