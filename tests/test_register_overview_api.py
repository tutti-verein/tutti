# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes for the upcoming dates and the lists of the card index (#727).

``GET /api/v1/g/{slug}/register/upcoming`` and ``…/lists/{kind}`` read what the start page and the
list pages read: consents decide, the right to read is needed, an unknown kind answers 404. All
people are invented.
"""

# ruff: noqa: F811
import pytest

from tests.test_register_people_api import Env, env  # noqa: F401

pytestmark = pytest.mark.xdist_group("mitglieder")

BASE = "/api/v1/g/beispiel/register"


def test_upcoming_has_every_part(env: Env) -> None:
    """The answer names all parts; the ones needing other rights are empty for a reader."""
    env.person("1", "Anna", "Treu")
    page = env.client.get(f"{BASE}/upcoming", headers=env.headers)
    assert page.status_code == 200
    body = page.json()
    assert set(body) == {
        "occasions",
        "honours_due",
        "qualifications",
        "mandates",
        "open_changes",
        "erasures_due",
    }


def test_a_list_is_a_table_and_an_unknown_kind_is_404(env: Env) -> None:
    """The address list names the person; the report is a table; a bad kind answers 404."""
    env.person("1", "Anna", "Treu")
    address = env.client.get(f"{BASE}/lists/address", headers=env.headers).json()
    assert address["kind"] == "address" and len(address["columns"]) > 1
    assert any("Treu" in " ".join(row) for row in address["rows"])
    assert env.client.get(f"{BASE}/lists/report", headers=env.headers).status_code == 200
    assert env.client.get(f"{BASE}/lists/bank", headers=env.headers).status_code == 404
    assert (
        env.client.get(f"{BASE}/lists/address?on=nonsense", headers=env.headers).status_code == 422
    )


def test_without_the_read_right_both_routes_answer_403(env: Env) -> None:
    """A member without ``mitglieder.lesen`` reads neither."""
    env.give(None)
    assert env.client.get(f"{BASE}/upcoming", headers=env.headers).status_code == 403
    assert env.client.get(f"{BASE}/lists/address", headers=env.headers).status_code == 403


def test_consent_and_the_foreign_club_decide_what_the_lists_show(env: Env) -> None:
    """A birthday appears only with the consent, a person of another club never."""
    from datetime import timedelta

    from tutti.clock import today
    from tutti.models import ConsentKind, RegisterConsent, RegisterPerson

    soon = today() + timedelta(days=5)
    born = soon.replace(year=soon.year - 40)
    agreed = env.person("1", "Anna", "Treu", birth_date=born)
    env.person("2", "Ben", "Stumm", birth_date=born)
    env.db.add(
        RegisterPerson(
            account_id=env.foreign.account_id,
            member_number="9",
            first_name="Fritz",
            last_name="Fremd",
            birth_date=born,
        )
    )
    env.db.add(RegisterConsent(person_id=agreed.id, kind=ConsentKind.BIRTHDAY, granted=True))
    env.db.commit()

    birthdays = env.client.get(f"{BASE}/lists/birthdays", headers=env.headers).json()
    names = " ".join(" ".join(row) for row in birthdays["rows"])
    assert "Treu" in names and "Stumm" not in names and "Fremd" not in names
    period = f"starts_on={soon.isoformat()}&ends_on={(soon + timedelta(days=9)).isoformat()}"
    chosen = env.client.get(f"{BASE}/lists/birthdays?{period}", headers=env.headers).json()
    assert f"starts_on={chosen['starts_on']}&ends_on={chosen['ends_on']}" == period
    whole = env.client.get(f"{BASE}/lists/round_birthdays?year=2030", headers=env.headers).json()
    assert (whole["kind"], whole["starts_on"], whole["ends_on"]) == (
        "round_birthdays",
        "2030-01-01",
        "2030-12-31",
    )
    address = env.client.get(f"{BASE}/lists/address", headers=env.headers).json()
    assert "Fremd" not in " ".join(" ".join(row) for row in address["rows"])
    body = env.client.get(f"{BASE}/upcoming", headers=env.headers).json()
    shown = " ".join(o["name"] for o in body["occasions"])
    assert "Stumm" not in shown and "Fremd" not in shown
    assert body["mandates"] == [] and body["open_changes"] == 0 and body["erasures_due"] == 0


def test_a_year_out_of_reach_is_422(env: Env) -> None:
    """The period of a list needs a year between 1900 and 2200 (#1071)."""
    for query in ("birthdays?starts_on=9998-01-01", "anniversaries?on=9999-12-31"):
        answer = env.client.get(f"{BASE}/lists/{query}", headers=env.headers)
        assert answer.status_code == 422
        assert "zwischen 1900 und 2200" in answer.json()["detail"]["message"]
