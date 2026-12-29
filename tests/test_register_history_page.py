# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of what the history of a person says about a change (#1245), on the page and in the API.

The changes are made through the API, so the events look as the services store them; events of an
earlier time are written as they were stored. Covers every kind of change of the card index, German
and English, and that the page hides what the API hides: birth data, contacts, notes and bank data
from everybody, fees from whoever may not see them. All people are invented.
"""

import re
from datetime import date
from html import unescape

import pytest
from pydantic import SecretStr

from tests.helpers import HTMX, log_in
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti import data_crypto
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.history.service import record_event
from tutti.models import RegisterPerson, User, ValueKind
from tutti.modules.mitglieder.history import PERSON_FIELDS, PERSON_KIND, SENSITIVE_FIELDS

BASE = "/api/v1/g/beispiel/register"
IBAN = "DE89370400440532013000"


@pytest.fixture
def anna(env: Env, settings: Settings) -> RegisterPerson:  # noqa: F811
    """Creates a person and signs the keeper in for the pages.

    :param env: The test world.
    :param settings: Settings of the app, they get a key for the bank data.
    :return: The person.
    """
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)
    return env.person("1", "Anna", "Treu", occupation="Bäckerin", birth_date=date(1990, 3, 14))


def raw_lines(env: Env, person: RegisterPerson, language: str = "de") -> list[str]:  # noqa: F811
    """Reads the changes the page lists, as they stand in the HTML.

    :param env: The test world.
    :param person: The person.
    :param language: Language of the page.
    :return: One piece of HTML per changed field, newest event first.
    """
    answer = env.client.get(
        f"/g/beispiel/register/people/{person.id}/history",
        params={"per_page": "100"},
        headers={**HTMX, "Accept-Language": language},
    )
    assert answer.status_code == 200
    lists = re.findall(r'<ul class="nw-history-changes">(.*?)</ul>', answer.text, re.DOTALL)
    return [each for part in lists for each in re.findall(r"<li>(.*?)</li>", part)]


def lines(env: Env, person: RegisterPerson, language: str = "de") -> list[str]:  # noqa: F811
    """Reads the changes the page lists, as a reader sees them.

    :param env: The test world.
    :param person: The person.
    :param language: Language of the page.
    :return: One text per changed field, newest event first.
    """
    return [unescape(each) for each in raw_lines(env, person, language)]


def api_data(env: Env, person: RegisterPerson) -> list[dict]:  # noqa: F811
    """Reads the details of the events from the API.

    :param env: The test world.
    :param person: The person.
    :return: ``data`` per event, newest first.
    """
    answer = env.client.get(f"{PEOPLE}/{person.id}/events", headers=env.headers)
    assert answer.status_code == 200
    return [each["data"] for each in answer.json()["items"]]


def send(env: Env, method: str, path: str, body: dict | None = None) -> dict:  # noqa: F811
    """Sends a request to the API that has to work.

    :param env: The test world.
    :param method: HTTP method.
    :param path: Path below ``/register``.
    :param body: JSON body.
    :return: The answer, empty without content.
    """
    answer = env.client.request(method, f"{BASE}{path}", json=body, headers=env.headers)
    assert answer.status_code < 300, answer.text
    return answer.json() if answer.content else {}


def stored(env: Env, person: RegisterPerson, data: dict) -> None:  # noqa: F811
    """Stores an event as an earlier version or another language left it.

    :param env: The test world.
    :param person: The person.
    :param data: The details.
    """
    record_event(
        env.db,
        group_id=env.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data=data,
    )
    env.db.commit()


def test_changed_master_data_name_field_old_and_new_value(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Plain fields show both values, protected ones only that they changed."""
    send(
        env,
        "PATCH",
        f"/people/{anna.id}",
        {
            "occupation": "Meisterin <b>",
            "gema_free": True,
            "no_honours": True,
            "birth_date": "1991-04-15",
            "memo": "Geheime Notiz",
            "contacts": [{"kind": "email", "value": "anna@beispiel.example"}],
        },
    )
    assert lines(env, anna) == [
        "Geburtsdatum: geändert",
        "Beruf: Bäckerin → Meisterin <b>",
        "Notizen: geändert",
        "GEMA-frei: Nein → Ja",
        "Keine weiteren Ehrungen: Nein → Ja",
        "Kontaktdaten: geändert",
    ]
    assert raw_lines(env, anna)[1] == "Beruf: Bäckerin → Meisterin &lt;b&gt;"
    assert lines(env, anna, "en")[1:5] == [
        "Occupation: Bäckerin → Meisterin <b>",
        "Notes: changed",
        "Exempt from GEMA fee: No → Yes",
        "No further honours: No → Yes",
    ]


def test_periods_honours_qualifications_and_teacher_data_are_named(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Each kind names the entry with its days in the language of the reader."""
    path = f"/people/{anna.id}"
    active = env.value(ValueKind.STATUS, "Aktiv")
    aid = env.value(ValueKind.QUALIFICATION, "Erste Hilfe")
    honour = send(env, "POST", "/honour-catalog", {"name": "Ehrennadel", "issuer": "verein"})
    period = {"value_id": str(active.id), "valid_from": "2020-01-31", "remark": "Vertraulich"}
    send(env, "POST", f"{path}/status", period)
    planned = {"honour_id": honour["id"], "state": "planned", "year": 2031}
    entry = send(env, "POST", f"{path}/honours", planned)
    awarded = {"state": "awarded", "awarded_on": "2021-05-17"}
    send(env, "PATCH", f"{path}/honours/{entry['id']}", awarded)
    days = {"obtained_on": "2020-06-01", "valid_to": "2022-06-01"}
    send(env, "POST", f"{path}/qualifications", {"kind_value_id": str(aid.id), **days})
    teaching = {"instruments": "Trompete, Horn", "students": 7, "weekly_hours": "5.5"}
    send(env, "PATCH", f"{path}/teacher", teaching)

    assert lines(env, anna) == [
        "Ausbilder-Angaben: – → Trompete, Horn, 7 Schüler, 5,5 Wochenstunden",
        "Qualifikationen: – → Erste Hilfe (01.06.2020 – 01.06.2022)",
        "Ehrungen: Ehrennadel (vorgesehen 2031) → Ehrennadel (verliehen 17.05.2021)",
        "Ehrungen: – → Ehrennadel (vorgesehen 2031)",
        "Status: – → Aktiv (31.01.2020 –)",
        "Bemerkung zum Zeitraum: geändert",
    ]
    english = lines(env, anna, "en")
    assert english[0].endswith("– → Trompete, Horn, 7 students, 5.5 hours per week")
    assert english[1].endswith("– → Erste Hilfe (Jun 1, 2020 – Jun 1, 2022)")
    assert english[2].endswith("Ehrennadel (planned 2031) → Ehrennadel (awarded May 17, 2021)")
    assert english[4] == "Status: – → Aktiv (Jan 31, 2020 –)"


def test_relations_fields_consents_and_the_login_show_no_names(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Relations and custom fields only say that they changed, a consent and the login yes or no."""
    other = env.person("2", "Ben", "Heimlich")
    field = send(env, "POST", "/fields", {"name": "Schuhgröße", "kind": "text"})
    relation = {"kind_id": str(env.value(ValueKind.RELATION, "Elternteil").id)}
    send(env, "POST", f"/people/{anna.id}/relations", {**relation, "other_id": str(other.id)})
    send(env, "PUT", f"/people/{anna.id}/fields", {"values": {field["id"]: "Größe 47"}})
    send(env, "PUT", f"/people/{anna.id}/consents", {"photo_web": True})
    send(env, "PUT", f"/people/{anna.id}/user", {"user_id": str(env.membership.user_id)})

    assert lines(env, anna) == [
        "Anmeldung verknüpft: Nein → Ja",
        "Einwilligung Foto auf der Website: Nein → Ja",
        "Eigene Felder: geändert",
        "Beziehungen: geändert",
    ]


def test_fees_show_only_with_the_fees_right_and_bank_data_never(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """The keeper reads that fees changed, the board which; page and API hide the same."""
    kind = send(env, "POST", "/fee-kinds", {"name": "Förderbeitrag", "amount": "30"})
    env.give(BOARD_KEY)
    fee = {"fee_kind_id": kind["id"], "valid_from": "2026-01-01", "valid_to": "2026-12-31"}
    send(env, "POST", f"/people/{anna.id}/fees", {**fee, "amount": "12", "exempt": True})
    bank = {"payment_method": "direct_debit", "iban": IBAN, "holder_name": "Anna Treu"}
    send(env, "PATCH", f"/people/{anna.id}/bank", bank)

    assert lines(env, anna) == [
        "Bankdaten: geändert",
        "Beiträge: – → Förderbeitrag ab 01.01.2026 bis 31.12.2026 (eigener Betrag, beitragsfrei)",
    ]
    assert lines(env, anna, "en")[1].endswith(
        "– → Förderbeitrag from Jan 1, 2026 to Dec 31, 2026 (own amount, exempt)"
    )
    told = api_data(env, anna)
    assert told[0] == {"bank": ["", "geändert"]}
    assert "Förderbeitrag" in told[1]["fees"][1]

    env.give("mitglieder")
    assert lines(env, anna) == ["Bankdaten: geändert", "Beiträge: geändert"]
    assert api_data(env, anna) == [{"bank": ["", "geändert"]}, {"fees": ["", "geändert"]}]


def test_events_of_an_earlier_time_read_in_the_language_of_the_reader(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """English words and erased values are understood, odd details neither break nor leak a key."""
    stored(env, anna, {"honours": [None, "Ehrennadel (awarded 17.05.2021)"], "city": [None, None]})
    stored(env, anna, {"teacher": ["created", "2 students, hourly rate changed"]})
    stored(env, anna, {"street": "kaputt", "unknown_key": ["a", "b"], "occupation": ["", ""]})
    assert lines(env, anna) == [
        "Beruf: geändert",
        "Straße: geändert",
        "Ausbilder-Angaben: angelegt → 2 Schüler, Stundensatz geändert",
        "Ort: geändert",
        "Ehrungen: – → Ehrennadel (verliehen 17.05.2021)",
    ]


@pytest.mark.parametrize("language", ["de", "en"])
def test_free_text_that_looks_like_a_number_or_a_day_stays_as_entered(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
    language: str,
) -> None:
    """Numbers and days nobody can mean are no error, the page shows the text as it is."""
    env.give(BOARD_KEY)  # reads the fees too
    digits = "9" * 100
    teaching = {"instruments": f"{digits} Schüler, {digits}.5 Wochenstunden"}
    send(env, "PATCH", f"/people/{anna.id}/teacher", teaching)
    odd = {
        "statuses": f"Aktiv (0000-13-99 – 99.99.0000) {digits}",
        "fees": "Beitrag ab 0000-00-00 bis 9999-99-99 (eigener Betrag)",
        "honours": f"Nadel (verliehen {digits}.99.0000)",
    }
    for name, text in odd.items():
        stored(env, anna, {name: [None, text]})
    shown = "\n".join(lines(env, anna, language))
    for text in (teaching["instruments"], odd["statuses"], "0000-00-00", f"{digits}.99.0000"):
        assert text in shown


def test_values_that_are_no_text_only_say_that_they_changed(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """A stored list or object never reaches the page as Python writes it."""
    stored(env, anna, {"city": ["Musterhausen", ["a", "b"]], "street": [{"key": "a"}, "Weg 1"]})
    stored(env, anna, {"instrument_rank": [1, 2]})
    assert lines(env, anna) == [
        "Rang des Instruments: 1 → 2",
        "Straße: geändert",
        "Ort: geändert",
    ]


def test_every_protected_field_shows_only_that_it_changed(
    env: Env,  # noqa: F811
    anna: RegisterPerson,
) -> None:
    """Even a value that had been stored by mistake stays hidden on the page and in the API."""
    stored(env, anna, {name: ["Geheim A", "Geheim B"] for name in SENSITIVE_FIELDS})
    shown = lines(env, anna)
    assert sorted(shown) == sorted(f"{PERSON_FIELDS[name]}: geändert" for name in SENSITIVE_FIELDS)
    assert "Geheim" not in str(api_data(env, anna))
