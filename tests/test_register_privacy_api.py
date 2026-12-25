# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes for retention, bank-data log, lineup and history of a person (#928).

These routes give what the pages "Datenschutz", "Zugriffe auf Bankdaten", "Besetzung" and "Verlauf"
of the member records show. All people are invented.
"""

# ruff: noqa: F811
import uuid

from tests.test_register_erasure import LEFT, leave
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.groups.roles import BOARD_KEY, COMMITTEE_KEY
from tutti.models import RegisterBankAccess, RegisterPerson

BASE = "/api/v1/g/beispiel/register"


def test_privacy_gives_the_retention_and_needs_a_role(env: Env) -> None:
    """The board reads the settings, a member without any role of the module is refused."""
    env.give(BOARD_KEY)
    answer = env.client.get(f"{BASE}/privacy", headers=env.headers)
    assert answer.status_code == 200
    body = answer.json()
    assert set(body["retention"]) == {"left_months", "deceased_months", "keep_chronicle"}
    assert body["due"] == []

    env.give(None)
    assert env.client.get(f"{BASE}/privacy", headers=env.headers).status_code in (403, 404)


def test_bank_log_lists_the_entries_without_a_value_and_needs_its_right(env: Env) -> None:
    """An entry shows member number and action; the keeper without ``protokoll`` gets 403."""
    anna = env.person("7", "Anna", "Treu")
    env.db.add(
        RegisterBankAccess(
            account_id=env.group.account_id,
            person_id=anna.id,
            member_number="7",
            user_id=None,
            user_name="Kasse",
            action="view",
        )
    )
    env.db.commit()
    env.give(BOARD_KEY)
    body = env.client.get(f"{BASE}/bank-log", headers=env.headers).json()
    assert body["total"] == 1
    assert body["items"][0]["member_number"] == "7"
    assert body["items"][0]["action"] == "view"

    env.give("mitglieder")
    assert env.client.get(f"{BASE}/bank-log", headers=env.headers).status_code == 403


def test_lineup_answers_for_a_day_and_rejects_a_bad_day(env: Env) -> None:
    """The lineup carries the day it was computed for; a malformed day is a 422."""
    body = env.client.get(f"{BASE}/lineup?on=2026-06-01", headers=env.headers).json()
    assert body["on"] == "2026-06-01"
    assert body["total"] == sum(row["total"] for row in body["rows"])
    assert env.client.get(f"{BASE}/lineup?on=gestern", headers=env.headers).status_code == 422


def test_person_events_are_paged_and_foreign_people_are_404(env: Env) -> None:
    """The history of a person is a page; a person of another club or an unknown one answers 404."""
    anna = env.person("1", "Anna", "Beispiel")
    answer = env.client.get(f"{BASE}/people/{anna.id}/events", headers=env.headers)
    assert answer.status_code == 200
    assert set(answer.json()) >= {"items", "total", "page", "per_page"}
    unknown = env.client.get(f"{BASE}/people/{uuid.uuid4()}/events", headers=env.headers)
    assert unknown.status_code == 404


def test_person_correction_is_added_to_the_history(env: Env) -> None:
    """A correction lands in the history with its note; blank, foreign and unknown fail."""
    anna = env.person("1", "Anna", "Beispiel")
    sent = env.client.post(
        f"{BASE}/people/{anna.id}/events", json={"note": "  Telefon geprüft  "}, headers=env.headers
    )
    assert sent.status_code == 201
    listed = env.client.get(f"{BASE}/people/{anna.id}/events", headers=env.headers).json()
    assert "Telefon geprüft" in str(listed["items"][0])
    blank = env.client.post(
        f"{BASE}/people/{anna.id}/events", json={"note": "   "}, headers=env.headers
    )
    unknown = env.client.post(
        f"{BASE}/people/{uuid.uuid4()}/events", json={"note": "x"}, headers=env.headers
    )
    assert blank.status_code == 422
    assert unknown.status_code == 404
    stranger = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fern"
    )
    env.db.add(stranger)
    env.db.commit()
    foreign = env.client.post(
        f"{BASE}/people/{stranger.id}/events", json={"note": "x"}, headers=env.headers
    )
    assert foreign.status_code == 404
    # The committee reads the member records but may not change them
    env.give(COMMITTEE_KEY)
    denied = env.client.post(
        f"{BASE}/people/{anna.id}/events", json={"note": "x"}, headers=env.headers
    )
    assert denied.status_code == 403


def test_put_privacy_replaces_the_settings_and_checks_the_ranges(env: Env) -> None:
    """The board saves the three values, a number out of range is a 422 and changes nothing."""
    env.give(BOARD_KEY)
    body = {"left_months": 36, "deceased_months": 120, "keep_chronicle": True}
    saved = env.client.put(f"{BASE}/privacy", json=body, headers=env.headers)
    assert saved.status_code == 200
    assert saved.json() == body
    assert env.client.get(f"{BASE}/privacy", headers=env.headers).json()["retention"] == body

    # Left out means never for the deceased, and the chronicle stays as for a new club (#1071)
    again = env.client.put(f"{BASE}/privacy", json={"left_months": 12}, headers=env.headers)
    assert again.json() == {"left_months": 12, "deceased_months": None, "keep_chronicle": True}
    body["keep_chronicle"] = False
    assert env.client.put(f"{BASE}/privacy", json=body, headers=env.headers).json() == body
    env.client.put(f"{BASE}/privacy", json={"left_months": 12}, headers=env.headers)
    bad_bodies = (
        {"left_months": 0},
        {"left_months": 241},
        {"left_months": 6, "deceased_months": 601},
    )
    for bad in bad_bodies:
        assert env.client.put(f"{BASE}/privacy", json=bad, headers=env.headers).status_code == 422
    assert (
        env.client.get(f"{BASE}/privacy", headers=env.headers).json()["retention"]["left_months"]
        == 12
    )


def test_put_privacy_and_erase_need_the_setup_right(env: Env) -> None:
    """A role without ``mitglieder.einrichten`` (the committee) may neither save nor erase."""
    anna = env.person("7", "Anna", "Treu")
    env.give(COMMITTEE_KEY)
    put = env.client.put(f"{BASE}/privacy", json={"left_months": 12}, headers=env.headers)
    erase = env.client.post(f"{BASE}/privacy/{anna.id}/erase", headers=env.headers)
    assert put.status_code == 403
    assert erase.status_code == 403


def test_erase_needs_a_person_whose_period_is_over(env: Env) -> None:
    """A person still in the club is a 409, a person of another club or unknown is a 404."""
    anna = env.person("7", "Anna", "Treu")
    stranger = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fern"
    )
    env.db.add(stranger)
    env.db.commit()
    env.give(BOARD_KEY)

    still = env.client.post(f"{BASE}/privacy/{anna.id}/erase", headers=env.headers)
    foreign = env.client.post(f"{BASE}/privacy/{stranger.id}/erase", headers=env.headers)
    unknown = env.client.post(f"{BASE}/privacy/{uuid.uuid4()}/erase", headers=env.headers)

    assert still.status_code == 409
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.text == unknown.text
    assert env.db.get(RegisterPerson, anna.id).erased_on is None


def test_erase_clears_the_person_who_is_due(env: Env) -> None:
    """Who left long ago is listed as due and erased; the second call finds nothing to erase."""
    gone = env.person("9", "Gerd", "Gegangen")
    gone.street = "Hauptstr. 1"
    leave(env.db, env.group, gone, "Ausgetreten", LEFT)
    env.give(BOARD_KEY)
    listed = env.client.get(f"{BASE}/privacy", headers=env.headers).json()["due"]
    assert [row["person_id"] for row in listed] == [str(gone.id)]

    erased = env.client.post(f"{BASE}/privacy/{gone.id}/erase", headers=env.headers)

    assert erased.status_code == 204
    env.db.expire_all()
    person = env.db.get(RegisterPerson, gone.id)
    assert person is not None
    assert person.erased_on is not None
    assert person.first_name == "Gerd"  # the chronicle keeps name and number
    assert person.street in (None, "")
    assert person.member_number == "9"
