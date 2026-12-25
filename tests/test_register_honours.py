# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the honours of the card index (#717, part A): catalogue, honours of a person, due list.

Covers ``/api/v1/g/{slug}/register/honour-catalog``, ``…/people/{id}/honours``, ``…/honours/due``
with ``plan``, ``award``, ``unplan`` and the CSV, and the service ``honours.py``. The rules that
matter: 20 active years hit a member with a break one year later, an awarded step is no longer
due, a planned honour is not due but listed as planned, a higher step awarded hides the lower
ones, and nothing is changed when one pair of a selection is refused. All people and clubs are
invented, no test calls ``today()`` at import time.
"""

# ruff: noqa: F811
import io
from datetime import date, timedelta

import pytest
from pypdf import PdfWriter
from sqlalchemy import select

from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.clock import today
from tutti.filestore import file_store
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeTopic,
    ConsentKind,
    GroupRole,
    HonourBasis,
    HonourState,
    ObjectEvent,
    QuotaMetric,
    RegisterConsent,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RolePermission,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import honours
from tutti.modules.mitglieder.table_export import register_tables
from tutti.quotas.usage import current

CATALOGUE = "/api/v1/g/beispiel/register/honour-catalog"
DUE = "/api/v1/g/beispiel/register/honours"


def pdf_bytes() -> bytes:
    """Draws a one-page synthetic PDF.

    :return: PDF bytes.
    """
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def status(env: Env, person: RegisterPerson, name: str, start: date, end: date | None, **more):  # noqa: ANN003, ANN201
    """Stores a status period of a person.

    :param env: The test world.
    :param person: The person.
    :param name: Name of the status in the value list.
    :param start: First day.
    :param end: Last day, ``None`` while it runs.
    :param more: More columns (``counts_for_honours``).
    :return: The period.
    """
    period = RegisterStatusPeriod(
        person_id=person.id,
        value_id=env.value(ValueKind.STATUS, name).id,
        valid_from=start,
        valid_to=end,
        **more,
    )
    env.db.add(period)
    env.db.commit()
    return period


def catalogue(env: Env) -> dict[str, RegisterHonour]:
    """Creates the default catalogue and returns it by name.

    :param env: The test world.
    :return: The honours by name.
    """
    honours.create_default_honours(env.db, env.group.account_id)
    env.db.commit()
    return {h.name: h for h in env.db.scalars(select(RegisterHonour))}


def due(env: Env, year: int) -> dict:
    """Reads the due list of a year through the API.

    :param env: The test world.
    :param year: The year.
    :return: The ``HonourDueListOut`` body.
    """
    answer = env.client.get(f"{DUE}/due", params={"year": year}, headers=env.headers)
    assert answer.status_code == 200
    return answer.json()


def association_due(env: Env, year: int) -> list[str]:
    """Lists the names of the association honours falling due, in catalogue order.

    :param env: The test world.
    :param year: The year.
    :return: Honour names that start with "Verbandsehrennadel".
    """
    return [
        d["honour_name"]
        for d in due(env, year)["due"]
        if d["honour_name"].startswith("Verbandsehrennadel")
    ]


def due_names(env: Env, year: int, honour: str) -> list[str]:
    """Lists the names of the people due for one honour.

    :param env: The test world.
    :param year: The year.
    :param honour: Name of the honour.
    :return: Person names, sorted.
    """
    return sorted(d["person_name"] for d in due(env, year)["due"] if d["honour_name"] == honour)


def test_the_catalogue_is_set_up_through_the_api(env: Env) -> None:
    """Create, change, order and delete an honour; the defaults come once; names are unique."""
    made = env.client.post(
        CATALOGUE,
        json={"name": "Ehrennadel Sonne", "issuer": "verein", "basis": "member_years", "years": 12},
        headers=env.headers,
    )
    assert made.status_code == 201
    body = made.json()
    assert body["position"] == 0 and body["usage"] == 0 and body["years"] == 12

    twice = env.client.post(
        CATALOGUE, json={"name": "ehrennadel SONNE", "basis": "none"}, headers=env.headers
    )
    assert twice.status_code == 409
    for bad in (
        {"name": "A", "basis": "none", "years": 5},
        {"name": "B", "basis": "active_years"},
        {"name": "C", "basis": "active_years", "years": 10, "function_value_id": str(env.group.id)},
        {"name": " ", "basis": "none"},
    ):
        assert env.client.post(CATALOGUE, json=bad, headers=env.headers).status_code == 422

    defaults = env.client.post(f"{CATALOGUE}/defaults", headers=env.headers)
    assert defaults.status_code == 201
    assert [h["years"] for h in defaults.json()] == [10, 20, 30, 40, 50, 25, 40]
    assert env.client.post(f"{CATALOGUE}/defaults", headers=env.headers).json() == []

    listed = env.client.get(CATALOGUE, headers=env.headers).json()
    ids = [h["id"] for h in listed]
    reordered = env.client.put(
        f"{CATALOGUE}/order", json={"ids": [ids[-1], ids[0]]}, headers=env.headers
    ).json()
    assert [h["id"] for h in reordered][:2] == [ids[-1], ids[0]]

    renamed = env.client.patch(
        f"{CATALOGUE}/{body['id']}",
        json={"name": "Ehrennadel Mond", "basis": "none"},
        headers=env.headers,
    )
    assert renamed.status_code == 200
    assert renamed.json()["years"] is None and renamed.json()["name"] == "Ehrennadel Mond"
    assert env.client.delete(f"{CATALOGUE}/{body['id']}", headers=env.headers).status_code == 204


def test_a_function_rule_needs_a_function_of_the_club(env: Env) -> None:
    """``function_years`` takes a function value; another kind of value is refused."""
    treasurer = env.value(ValueKind.FUNCTION, "Kassier(in)")
    area = env.db.scalars(select(RegisterHonour)).first()
    assert area is None
    good = env.client.post(
        CATALOGUE,
        json={
            "name": "Kassenehrung",
            "basis": "function_years",
            "years": 5,
            "function_value_id": str(treasurer.id),
        },
        headers=env.headers,
    )
    assert good.status_code == 201 and good.json()["function_name"] == "Kassier(in)"
    status_value = env.value(ValueKind.STATUS, "Aktiv")
    bad = env.client.post(
        CATALOGUE,
        json={
            "name": "Falsch",
            "basis": "function_years",
            "years": 5,
            "function_value_id": str(status_value.id),
        },
        headers=env.headers,
    )
    assert bad.status_code == 422
    # A function that an honour uses cannot be deleted from the value list
    assert (
        env.client.delete(
            f"/api/v1/g/beispiel/register/values/{treasurer.id}", headers=env.headers
        ).status_code
        == 409
    )


def test_twenty_active_years_hit_a_member_with_a_break_one_year_later(env: Env) -> None:
    """A break of one year pushes the honour back by that year; without it the year is 2019."""
    names = catalogue(env)
    silver = names["Verbandsehrennadel Silber"].name
    anna = env.person("1", "Anna", "Ohnepause")
    status(env, anna, "Aktiv", date(2000, 1, 1), None)
    berta = env.person("2", "Berta", "Mitpause")
    status(env, berta, "Aktiv", date(2000, 1, 1), date(2009, 12, 31))
    status(env, berta, "Aktiv", date(2011, 1, 1), None)

    assert due_names(env, 2018, silver) == []
    assert due_names(env, 2019, silver) == ["Anna Ohnepause"]
    assert due_names(env, 2020, silver) == ["Anna Ohnepause", "Berta Mitpause"]


def test_years_of_membership_ignore_the_honours_flag_and_non_members(env: Env) -> None:
    """Member years count every membership status; a guest does not count and does not hit."""
    names = catalogue(env)
    club = names["Vereinsehrennadel 25 Jahre"].name
    passive = env.person("1", "Paula", "Passiv")
    status(env, passive, "Passiv/Fördernd", date(1990, 1, 1), None, counts_for_honours=False)
    guest = env.person("2", "Gerd", "Gast")
    status(env, guest, "Gast", date(1990, 1, 1), None, counts_for_honours=False)

    assert due_names(env, 2015, club) == ["Paula Passiv"]
    # Her time does not count for the active years, so the association steps stay away
    assert due_names(env, 2015, names["Verbandsehrennadel Bronze"].name) == []
    assert due_names(env, 2010, club) == []


def test_function_years_count_the_chosen_function_only(env: Env) -> None:
    """A rule with a function counts that function, a rule without one every function."""
    treasurer = env.value(ValueKind.FUNCTION, "Kassier(in)")
    secretary = env.value(ValueKind.FUNCTION, "Schriftführer(in)")
    for name, function in (("Nur Kasse", treasurer.id), ("Jede Funktion", None)):
        honours.create_honour(
            env.db,
            env.group.account_id,
            name,
            basis=HonourBasis.FUNCTION_YEARS,
            years=5,
            function_value_id=function,
        )
    env.db.commit()
    anna = env.person("1", "Anna", "Kasse")
    status(env, anna, "Aktiv", date(2000, 1, 1), None)
    for value, start, end in (
        (treasurer, date(2010, 1, 1), date(2012, 12, 31)),
        (secretary, date(2013, 1, 1), date(2015, 12, 31)),
    ):
        env.db.add(
            RegisterFunctionPeriod(
                person_id=anna.id, value_id=value.id, valid_from=start, valid_to=end
            )
        )
    env.db.commit()

    assert due_names(env, 2014, "Nur Kasse") == []
    # 2010 to 2014 are 1826 days, exactly the five calendar years 2010 to 2014
    assert due_names(env, 2013, "Jede Funktion") == []
    assert due_names(env, 2014, "Jede Funktion") == ["Anna Kasse"]
    assert due_names(env, 2020, "Nur Kasse") == []


def test_who_left_long_ago_is_not_listed_but_who_left_in_the_year_is(env: Env) -> None:
    """A person with only an old exit is no candidate; one who left in the year still is."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"].name
    leaver = env.person("1", "Ludwig", "Austritt")
    status(env, leaver, "Aktiv", date(2000, 1, 1), date(2010, 6, 30))
    status(env, leaver, "Ausgetreten", date(2010, 7, 1), None)

    assert due_names(env, 2010, bronze) == ["Ludwig Austritt"]
    assert due_names(env, 2011, bronze) == []
    assert due_names(env, 2030, bronze) == []


def test_an_awarded_step_is_not_due_and_a_higher_one_hides_the_lower(env: Env) -> None:
    """Awarded honours leave the list; with gold awarded, bronze and silver are not offered."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1980, 1, 1), None)
    bronze, silver, gold = (names[f"Verbandsehrennadel {n}"] for n in ("Bronze", "Silber", "Gold"))
    assert association_due(env, 2015) == [bronze.name, silver.name, gold.name]

    answer = env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={"honour_id": str(bronze.id), "state": "awarded", "awarded_on": "2011-05-01"},
        headers=env.headers,
    )
    assert answer.status_code == 201
    assert association_due(env, 2015) == [silver.name, gold.name]

    env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={"honour_id": str(gold.id), "state": "awarded", "awarded_on": "2015-05-01"},
        headers=env.headers,
    )
    assert association_due(env, 2015) == []


@pytest.mark.parametrize("year", [1899, 2201])
def test_the_year_of_an_awarded_honour_has_limits_too(env: Env, year: int) -> None:
    """A year out of range was stored as it came when the honour was awarded already (#1233)."""
    bronze = catalogue(env)["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")

    answer = env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={
            "honour_id": str(bronze.id),
            "state": "awarded",
            "awarded_on": "2011-05-01",
            "year": year,
        },
        headers=env.headers,
    )

    assert answer.status_code == 422
    assert [error["field"] for error in answer.json()["detail"]["errors"]] == ["year"]


@pytest.mark.parametrize(("state", "status"), [("planned", 422), ("awarded", 201)])
def test_only_an_award_lends_its_old_year(env: Env, state: str, status: int) -> None:
    """The year of an award of 1850 is fine, a ceremony planned for 1850 is a mistake (#1233)."""
    bronze = catalogue(env)["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")

    answer = env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={
            "honour_id": str(bronze.id),
            "state": state,
            "awarded_on": "1850-05-01",
            "year": 1850,
        },
        headers=env.headers,
    )

    assert answer.status_code == status, answer.text
    if status == 422:
        assert [error["field"] for error in answer.json()["detail"]["errors"]] == ["year"]


def test_a_planned_honour_is_not_due_but_listed_as_planned(env: Env) -> None:
    """Planning moves a pair from ``due`` to ``planned``; planning for one year hides it in all."""
    names = catalogue(env)
    silver = names["Verbandsehrennadel Silber"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1995, 1, 1), None)
    pair = {"person_id": str(anna.id), "honour_id": str(silver.id)}

    planned = env.client.post(
        f"{DUE}/plan", json={"year": 2015, "items": [pair]}, headers=env.headers
    )
    assert planned.status_code == 201 and planned.json()[0]["state"] == "planned"
    listed = due(env, 2015)
    assert association_due(env, 2015) == [names["Verbandsehrennadel Bronze"].name]
    assert [(p["person_name"], p["honour_name"]) for p in listed["planned"]] == [
        ("Anna Treu", silver.name)
    ]
    assert due(env, 2016)["planned"] == []
    assert silver.name not in association_due(env, 2016)

    entry = listed["planned"][0]["id"]
    assert (
        env.client.post(
            f"{DUE}/unplan", json={"entry_ids": [entry]}, headers=env.headers
        ).status_code
        == 204
    )
    assert silver.name in association_due(env, 2015)


def test_planning_checks_all_pairs_first_and_changes_nothing_on_a_refusal(env: Env) -> None:
    """One pair that is not due refuses the whole selection with 409; no entry is written."""
    names = catalogue(env)
    silver, platinum = names["Verbandsehrennadel Silber"], names["Verbandsehrennadel Platin"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1995, 1, 1), None)
    items = [
        {"person_id": str(anna.id), "honour_id": str(silver.id)},
        {"person_id": str(anna.id), "honour_id": str(platinum.id)},
    ]

    refused = env.client.post(
        f"{DUE}/plan", json={"year": 2015, "items": items}, headers=env.headers
    )

    assert refused.status_code == 409 and "Anna Treu" in refused.json()["detail"]["message"]
    assert env.db.scalars(select(RegisterPersonHonour)).all() == []
    twice = env.client.post(
        f"{DUE}/plan", json={"year": 2015, "items": items[:1] * 2}, headers=env.headers
    )
    assert twice.status_code == 422
    empty = env.client.post(f"{DUE}/plan", json={"year": 2015, "items": []}, headers=env.headers)
    assert empty.status_code == 422


def test_awarding_turns_planned_into_awarded_and_creates_the_due_ones(env: Env) -> None:
    """One call awards a planned pair and a due one; the day must not lie in the future."""
    names = catalogue(env)
    bronze, silver = names["Verbandsehrennadel Bronze"], names["Verbandsehrennadel Silber"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1995, 1, 1), None)
    env.client.post(
        f"{DUE}/plan",
        json={"year": 2015, "items": [{"person_id": str(anna.id), "honour_id": str(silver.id)}]},
        headers=env.headers,
    )
    items = [
        {"person_id": str(anna.id), "honour_id": str(silver.id)},
        {"person_id": str(anna.id), "honour_id": str(bronze.id)},
    ]
    future = (today() + timedelta(days=2)).isoformat()
    assert (
        env.client.post(
            f"{DUE}/award",
            json={"year": 2015, "items": items, "awarded_on": future},
            headers=env.headers,
        ).status_code
        == 422
    )

    done = env.client.post(
        f"{DUE}/award",
        json={
            "year": 2015,
            "items": items,
            "awarded_on": "2015-06-20",
            "occasion": "Jahreskonzert",
        },
        headers=env.headers,
    )

    assert done.status_code == 200
    assert {(d["honour_name"], d["state"], d["occasion"]) for d in done.json()} == {
        (silver.name, "awarded", "Jahreskonzert"),
        (bronze.name, "awarded", "Jahreskonzert"),
    }
    assert (
        env.db.scalars(
            select(RegisterPersonHonour).where(RegisterPersonHonour.state == HonourState.PLANNED)
        ).all()
        == []
    )
    nothing_due = env.client.post(
        f"{DUE}/award",
        json={"year": 2015, "items": items[:1], "awarded_on": "2015-06-20"},
        headers=env.headers,
    )
    assert nothing_due.status_code == 409


def test_honours_of_a_person_are_entered_changed_and_removed(env: Env) -> None:
    """A person holds an honour once, planned or awarded, and the history names it."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")
    path = f"{PEOPLE}/{anna.id}/honours"

    missing_year = env.client.post(
        path, json={"honour_id": str(bronze.id), "state": "planned"}, headers=env.headers
    )
    assert missing_year.status_code == 422
    made = env.client.post(
        path,
        json={"honour_id": str(bronze.id), "state": "planned", "year": 2031, "remark": "Urkunde"},
        headers=env.headers,
    )
    assert made.status_code == 201
    entry = made.json()
    assert entry["year"] == 2031 and entry["awarded_on"] is None
    again = env.client.post(
        path,
        json={"honour_id": str(bronze.id), "state": "planned", "year": 2032},
        headers=env.headers,
    )
    assert again.status_code == 409

    awarded = env.client.patch(
        f"{path}/{entry['id']}",
        json={"state": "awarded", "awarded_on": "2020-05-17", "occasion": "Generalversammlung"},
        headers=env.headers,
    )
    assert awarded.status_code == 200
    assert awarded.json()["state"] == "awarded" and awarded.json()["year"] == 2031
    back = env.client.patch(f"{path}/{entry['id']}", json={"state": "planned"}, headers=env.headers)
    assert back.json()["awarded_on"] is None and back.json()["year"] == 2031
    assert [e["id"] for e in env.client.get(path, headers=env.headers).json()] == [entry["id"]]

    assert env.client.delete(f"{path}/{entry['id']}", headers=env.headers).status_code == 204
    assert env.client.get(path, headers=env.headers).json() == []
    events = env.db.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == anna.id).order_by(ObjectEvent.seq)
    ).all()
    texts = [e.data["honours"] for e in events if "honours" in e.data]
    assert texts[0][0] is None and bronze.name in texts[0][1]
    assert texts[-1][1] is None


def test_an_archived_honour_is_no_longer_offered_or_computed(env: Env) -> None:
    """Archiving hides the honour from the due list and from new entries, holders keep it."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(2000, 1, 1), None)
    env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={"honour_id": str(bronze.id), "state": "awarded", "awarded_on": "2011-05-01"},
        headers=env.headers,
    )
    assert env.client.delete(f"{CATALOGUE}/{bronze.id}", headers=env.headers).status_code == 409

    env.client.patch(f"{CATALOGUE}/{bronze.id}", json={"archived": True}, headers=env.headers)

    assert [d["honour_name"] for d in due(env, 2012)["due"]] == []
    other = env.person("2", "Berta", "Neu")
    refused = env.client.post(
        f"{PEOPLE}/{other.id}/honours",
        json={"honour_id": str(bronze.id), "state": "planned", "year": 2031},
        headers=env.headers,
    )
    assert refused.status_code == 409
    assert len(env.client.get(f"{PEOPLE}/{anna.id}/honours", headers=env.headers).json()) == 1


def test_the_certificate_is_stored_booked_downloaded_and_removed_with_the_entry(
    env: Env, settings
) -> None:
    """Upload replaces, the counter follows, delete and person deletion take the file away."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Treu")
    path = f"{PEOPLE}/{anna.id}/honours"
    entry = env.client.post(
        path,
        json={
            "honour_id": str(names["Verbandsehrennadel Bronze"].id),
            "state": "awarded",
            "awarded_on": "2020-05-17",
        },
        headers=env.headers,
    ).json()
    url = f"{path}/{entry['id']}/certificate"
    assert env.client.get(url, headers=env.headers).status_code == 404
    before = current(env.db, env.group.account_id, QuotaMetric.STORAGE)

    sent = env.client.post(
        url, files={"file": ("urkunde.pdf", pdf_bytes(), "application/pdf")}, headers=env.headers
    )

    assert sent.status_code == 201
    assert sent.json()["has_certificate"] and sent.json()["certificate_name"] == "urkunde.pdf"
    stored = env.db.scalars(select(RegisterPersonHonour)).one()
    key = stored.certificate_key
    assert key.startswith(f"accounts/{env.group.account_id}/register/{anna.id}/honours/")
    assert file_store(settings).size(key)
    after = current(env.db, env.group.account_id, QuotaMetric.STORAGE)
    assert after - before == stored.certificate_size_bytes > 0
    download = env.client.get(url, headers=env.headers)
    assert download.status_code == 200 and download.content.startswith(b"%PDF")

    assert (
        env.client.post(
            url, files={"file": ("x.txt", b"hello", "text/plain")}, headers=env.headers
        ).status_code
        == 422
    )
    assert env.client.delete(url, headers=env.headers).status_code == 204
    assert file_store(settings).size(key) is None
    assert current(env.db, env.group.account_id, QuotaMetric.STORAGE) == before
    assert env.client.delete(url, headers=env.headers).status_code == 404

    env.client.post(
        url, files={"file": ("urkunde.pdf", pdf_bytes(), "application/pdf")}, headers=env.headers
    )
    env.db.expire_all()
    key = env.db.scalars(select(RegisterPersonHonour)).one().certificate_key
    assert env.client.delete(f"{PEOPLE}/{anna.id}", headers=env.headers).status_code == 204
    assert file_store(settings).size(key) is None
    assert current(env.db, env.group.account_id, QuotaMetric.STORAGE) == before


def test_rights_a_reader_reads_only_and_another_club_is_not_found(env: Env) -> None:
    """Readers list and download, changes need the right; foreign people and honours are 404."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")
    foreign_person = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    foreign_honour = RegisterHonour(account_id=env.foreign.account_id, name="Fremde Ehrung")
    env.db.add_all([foreign_person, foreign_honour])
    env.db.commit()
    own = env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={"honour_id": str(bronze.id), "state": "planned", "year": 2031},
        headers=env.headers,
    ).json()

    assert (
        env.client.post(
            f"{PEOPLE}/{foreign_person.id}/honours",
            json={"honour_id": str(bronze.id), "state": "planned", "year": 2031},
            headers=env.headers,
        ).status_code
        == 404
    )
    assert (
        env.client.post(
            f"{PEOPLE}/{anna.id}/honours",
            json={"honour_id": str(foreign_honour.id), "state": "planned", "year": 2031},
            headers=env.headers,
        ).status_code
        == 404
    )
    assert (
        env.client.get(f"{PEOPLE}/{foreign_person.id}/honours", headers=env.headers).status_code
        == 404
    )
    assert (
        env.client.patch(
            f"{CATALOGUE}/{foreign_honour.id}", json={"name": "X"}, headers=env.headers
        ).status_code
        == 404
    )
    assert (
        env.client.delete(f"{CATALOGUE}/{foreign_honour.id}", headers=env.headers).status_code
        == 404
    )
    assert (
        env.client.post(
            f"{DUE}/unplan",
            json={"entry_ids": ["00000000-0000-0000-0000-000000000001"]},
            headers=env.headers,
        ).status_code
        == 404
    )

    env.give(COMMITTEE_KEY)
    assert env.client.get(CATALOGUE, headers=env.headers).status_code == 200
    assert env.client.get(f"{PEOPLE}/{anna.id}/honours", headers=env.headers).status_code == 200
    assert env.client.get(f"{DUE}/due", headers=env.headers).status_code == 200
    assert env.client.get(f"{DUE}/due.csv", headers=env.headers).status_code == 200
    assert env.client.post(CATALOGUE, json={"name": "Neu"}, headers=env.headers).status_code == 403
    assert env.client.post(f"{CATALOGUE}/defaults", headers=env.headers).status_code == 403
    assert (
        env.client.post(
            f"{PEOPLE}/{anna.id}/honours",
            json={"honour_id": str(bronze.id), "state": "planned", "year": 2032},
            headers=env.headers,
        ).status_code
        == 403
    )
    assert (
        env.client.delete(
            f"{PEOPLE}/{anna.id}/honours/{own['id']}", headers=env.headers
        ).status_code
        == 403
    )
    assert (
        env.client.post(
            f"{DUE}/unplan", json={"entry_ids": [own["id"]]}, headers=env.headers
        ).status_code
        == 403
    )


def test_the_csv_shows_the_birth_date_only_with_the_consent(env: Env) -> None:
    """The order list is a semicolon CSV; the birth date follows "Geburtstag in Listen"."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"].name
    anna = env.person("1", "Anna", "Treu", birth_date=date(1970, 3, 4))
    berta = env.person("2", "Berta", "Still", birth_date=date(1971, 5, 6))
    sum_up = env.person("3", "=SUMME(A1)", "Treu")
    for person in (anna, berta, sum_up):
        status(env, person, "Aktiv", date(2000, 1, 1), None)
    env.db.add(
        RegisterConsent(
            person_id=anna.id, kind=ConsentKind.BIRTHDAY, granted=True, changed_at=env_now()
        )
    )
    env.db.commit()

    answer = env.client.get(f"{DUE}/due.csv", params={"year": 2012}, headers=env.headers)

    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/csv")
    assert 'filename="honours-2012.csv"' in answer.headers["content-disposition"]
    rows = [line.split(";") for line in answer.content.decode("utf-8-sig").splitlines()]
    assert rows[0][:3] == ["Mitgliedsnummer", "Name", "Geburtsdatum"]
    by_name = {row[1]: row for row in rows[1:] if row[3] == bronze}
    assert by_name["Anna Treu"][2] == "04.03.1970"
    assert by_name["Berta Still"][2] == ""
    # A spreadsheet would run the name as a formula (#1068)
    assert "'=SUMME(A1) Treu" in by_name
    assert by_name["Anna Treu"][5] == "13,0" and by_name["Anna Treu"][6] == "01.01.2000"


def env_now():  # noqa: ANN201
    """Gives a time for a consent row without calling ``today()`` at import time.

    :return: The current time.
    """
    from tutti.models.base import utc_now

    return utc_now()


def test_the_export_holds_the_catalogue_and_the_honours_of_the_people(env: Env) -> None:
    """The two tables carry names, states and whether a certificate is stored."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Treu")
    env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={
            "honour_id": str(names["Vereinsehrennadel 25 Jahre"].id),
            "state": "awarded",
            "awarded_on": "2020-05-17",
            "occasion": "Jahreskonzert",
        },
        headers=env.headers,
    )

    tables = {t.name: t for t in register_tables(env.db, env.group).tables}

    assert [r["name"] for r in tables["register_honours"].rows][:2] == [
        "Verbandsehrennadel Bronze",
        "Verbandsehrennadel Silber",
    ]
    row = tables["register_person_honours"].rows[0]
    assert row["person_name"] == "Anna Treu" and row["state"] == "awarded"
    assert row["honour_name"] == "Vereinsehrennadel 25 Jahre" and row["has_certificate"] is False
    assert row["awarded_on"] == date(2020, 5, 17) and row["occasion"] == "Jahreskonzert"


def test_full_years_count_calendar_years(env: Env) -> None:
    """Joining on 1 January makes the years at the end of the year; 365.25 days would miss it."""
    end = date(2026, 12, 31)
    assert honours.full_years(3652, end) == 10
    assert honours.full_years(3651, end) == 9
    assert honours.full_years(0, end) == 0
    names = catalogue(env)
    bronze, silver = (
        names["Verbandsehrennadel Bronze"].name,
        names["Verbandsehrennadel Silber"].name,
    )
    anna = env.person("1", "Anna", "Kalender")
    status(env, anna, "Aktiv", date(2017, 1, 1), None)
    berta = env.person("2", "Berta", "Kalender")
    status(env, berta, "Aktiv", date(2013, 1, 1), None)

    assert due_names(env, 2025, bronze) == ["Berta Kalender"]
    assert due_names(env, 2026, bronze) == ["Anna Kalender", "Berta Kalender"]
    assert due_names(env, 2031, silver) == []
    assert due_names(env, 2032, silver) == ["Berta Kalender"]
    anna_2026 = next(d for d in due(env, 2026)["due"] if d["person_name"] == "Anna Kalender")
    assert anna_2026["years"] == 10 and anna_2026["years_exact"] == "10.0"


def test_the_shown_years_never_reach_a_year_too_early(env: Env) -> None:
    """One day short of ten years shows 9.9, not a rounded 10.0."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Knapp")
    status(env, anna, "Aktiv", date(2017, 1, 2), None)

    entries = honours.ceremony_entries(env.db, env.group.account_id, 2027)
    bronze = next(e for e in entries if e.honour.id == names["Verbandsehrennadel Bronze"].id)
    assert bronze.years == 10 and bronze.years_display == 10.9
    found = honours.due_entries(env.db, env.group.account_id, 2026)
    assert all(e.honour.id != names["Verbandsehrennadel Bronze"].id for e in found)
    bronze_id = names["Verbandsehrennadel Bronze"].id
    planned = env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={"honour_id": str(bronze_id), "state": "planned", "year": 2026},
        headers=env.headers,
    )
    assert planned.status_code == 201
    listed = honours.ceremony_entries(env.db, env.group.account_id, 2026)
    assert [(e.years, e.years_display) for e in listed if e.honour.id == bronze_id] == [(9, 9.9)]


def test_the_outputs_hold_every_planned_honour_of_the_year(env: Env) -> None:
    """CSV lists due ones and every planned one: without a rule, archived or not reached."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    plain = honours.create_honour(env.db, env.group.account_id, "Dank des Vereins")
    old = honours.create_honour(
        env.db, env.group.account_id, "Alte Nadel", basis=HonourBasis.ACTIVE_YEARS, years=60
    )
    env.db.commit()
    anna = env.person("1", "Anna", "Faellig")
    status(env, anna, "Aktiv", date(2000, 1, 1), None)
    berta = env.person("2", "Berta", "Ohneregel")
    status(env, berta, "Aktiv", date(2010, 1, 1), None)
    for honour in (plain, old):
        answer = env.client.post(
            f"{PEOPLE}/{berta.id}/honours",
            json={"honour_id": str(honour.id), "state": "planned", "year": 2015},
            headers=env.headers,
        )
        assert answer.status_code == 201
    old.archived = True
    env.db.commit()

    answer = env.client.get(f"{DUE}/due.csv", params={"year": 2015}, headers=env.headers)

    rows = [line.split(";") for line in answer.content.decode("utf-8-sig").splitlines()][1:]
    listed = {(row[1], row[3]) for row in rows}
    assert ("Anna Faellig", bronze.name) in listed
    assert ("Berta Ohneregel", "Dank des Vereins") in listed
    assert ("Berta Ohneregel", "Alte Nadel") in listed
    berta_row = next(row for row in rows if row[3] == "Dank des Vereins")
    assert berta_row[5] == "6,0" and berta_row[6] == "01.01.2010"
    assert ("Berta Ohneregel", "Dank des Vereins") not in {
        (d["person_name"], d["honour_name"]) for d in due(env, 2015)["due"]
    }


def test_a_person_who_died_is_never_due(env: Env) -> None:
    """Dying in the year or before takes a person off the due list, unlike leaving."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"].name
    karl = env.person("1", "Karl", "Verstorben")
    status(env, karl, "Aktiv", date(2000, 1, 1), date(2014, 5, 31))
    status(env, karl, "Verstorben", date(2014, 6, 1), None)

    assert due_names(env, 2013, bronze) == ["Karl Verstorben"]
    assert due_names(env, 2014, bronze) == []
    assert due_names(env, 2015, bronze) == []


def test_awarding_keeps_the_occasion_and_takes_only_planned_ones_of_the_year(env: Env) -> None:
    """An empty occasion keeps the planned one; a pair planned for another year is refused."""
    names = catalogue(env)
    bronze, silver = names["Verbandsehrennadel Bronze"], names["Verbandsehrennadel Silber"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1990, 1, 1), None)
    for honour, year in ((bronze, 2015), (silver, 2016)):
        env.client.post(
            f"{PEOPLE}/{anna.id}/honours",
            json={
                "honour_id": str(honour.id),
                "state": "planned",
                "year": year,
                "occasion": "Frühjahrskonzert",
            },
            headers=env.headers,
        )

    other_year = env.client.post(
        f"{DUE}/award",
        json={
            "year": 2015,
            "items": [{"person_id": str(anna.id), "honour_id": str(silver.id)}],
            "awarded_on": "2015-06-20",
        },
        headers=env.headers,
    )
    done = env.client.post(
        f"{DUE}/award",
        json={
            "year": 2015,
            "items": [{"person_id": str(anna.id), "honour_id": str(bronze.id)}],
            "awarded_on": "2015-06-20",
            "occasion": " ",
        },
        headers=env.headers,
    )

    assert other_year.status_code == 409
    assert done.status_code == 200 and done.json()[0]["occasion"] == "Frühjahrskonzert"
    env.db.expire_all()
    silver_entry = env.db.scalars(
        select(RegisterPersonHonour).where(RegisterPersonHonour.honour_id == silver.id)
    ).one()
    assert silver_entry.state == HonourState.PLANNED and silver_entry.year == 2016


def test_a_year_out_of_range_has_its_own_message(env: Env) -> None:
    """Planning for the year 1800 says the year is not possible, not that it is missing."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Treu")

    answer = env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={
            "honour_id": str(names["Verbandsehrennadel Bronze"].id),
            "state": "planned",
            "year": 1800,
        },
        headers=env.headers,
    )

    assert answer.status_code == 422
    assert "Das Jahr ist nicht möglich." in answer.text


def test_deleting_a_honour_entered_meanwhile_is_refused(env: Env, monkeypatch) -> None:  # noqa: ANN001
    """Should the count miss an entry, the database refusal still answers 409 and keeps it."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1990, 1, 1), None)
    env.client.post(
        f"{PEOPLE}/{anna.id}/honours",
        json={"honour_id": str(bronze.id), "state": "planned", "year": 2015},
        headers=env.headers,
    )
    monkeypatch.setattr(honours, "usage_counts", lambda db, ids: {})

    with pytest.raises(honours.RegisterHonourError) as refused:
        honours.delete_honour(env.db, bronze)

    assert refused.value.status == 409
    env.db.rollback()
    assert env.db.get(RegisterHonour, bronze.id) is not None


def test_the_honours_of_a_year_become_a_topic_of_the_committee(env: Env) -> None:
    """The topic needs the committee and its right; the text depends on the confidential right."""
    catalogue(env)
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Aktiv", date(1995, 1, 1), None)
    keeper = standard_role(env.db, env.group.id, "mitglieder")

    def post(body: dict) -> tuple[int, dict]:
        """Sends the year and returns status and answer."""
        answer = env.client.post(f"{DUE}/topic", json=body, headers=env.headers)
        return answer.status_code, answer.json()

    assert post({"year": 2015})[0] == 404  # the group has no committee
    switch_modules(env.db, env.group, {"mitglieder", "ausschuss"})
    env.db.commit()
    assert post({"year": 2015})[0] == 404  # the member may not submit topics
    assert env.db.scalars(select(CommitteeTopic)).all() == []

    env.membership.roles = [keeper, standard_role(env.db, env.group.id, COMMITTEE_KEY)]
    env.db.commit()
    code, made = post({"year": 2015})
    assert code == 201
    topic = env.db.scalars(select(CommitteeTopic)).one()
    assert made == {"topic_id": str(topic.id), "title": "Ehrungen 2015", "confidential": True}
    assert topic.requested_by_membership_id == env.membership.id
    assert topic.confidential and "Anna Treu" in topic.description
    assert "01.01.1995" in topic.description
    assert post({"year": 1500})[0] == 422

    env.db.delete(topic)
    writer = GroupRole(group_id=env.group.id, name="Themen einreichen")
    writer.permissions = [RolePermission(permission="ausschuss.schreiben")]
    env.db.add(writer)
    env.membership.roles = [keeper, writer]
    env.db.commit()
    code, made = post({"year": 2015})
    assert code == 201 and made["confidential"] is False
    opened = env.db.scalars(select(CommitteeTopic)).one()
    assert not opened.confidential and "Anna Treu" in opened.description
    assert "1995" not in opened.description
    assert post({})[1]["title"] == f"Ehrungen {today().year}"

    env.membership.roles = [writer]
    env.db.commit()
    assert post({"year": 2015})[0] == 403  # the member records are not readable
