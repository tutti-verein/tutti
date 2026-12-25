# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the histories of a person (#712): status, areas, functions and instruments.

Covers ``/api/v1/g/{slug}/register/people/{person_id}/{kind}`` and the services ``periods.py`` and
``active_years.py``: the honours time with gaps and overlaps, the switch without gap and overlap,
warnings for overlapping periods of the same value, the checks of values and days, the bulk
action, the history of the person (never the remark), rights and the 404 for another club.
All people are invented.
"""

# ruff: noqa: F811
from datetime import date

from sqlalchemy import select

from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    Instrument,
    ObjectEvent,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.active_years import anniversaries, counted_since, yearly_day, years_of


def url(person: RegisterPerson, *parts: object) -> str:
    """Builds the URL below a person.

    :param person: The person.
    :param parts: Path parts after the person.
    :return: The URL.
    """
    return "/".join([PEOPLE, str(person.id), *map(str, parts)])


def test_years_merge_overlaps_and_skip_gaps() -> None:
    """Overlapping and touching periods count once, a gap not at all, open ends up to the day."""
    spans = [
        (date(2010, 1, 1), date(2010, 12, 31)),
        (date(2010, 6, 1), date(2011, 12, 31)),
        (date(2012, 1, 1), date(2012, 12, 31)),
        (date(2015, 1, 1), None),
        (date(2030, 1, 1), None),
    ]
    result = years_of(spans, date(2015, 12, 31))
    # 2010-01-01 to 2012-12-31 is 1096 days, the open period 365 days of 2015
    assert result.since == date(2010, 1, 1)
    assert result.total_days == 1096 + 365
    assert result.total_years == 4.0
    assert years_of([], date(2020, 1, 1)).since is None


def test_a_membership_counts_from_before_the_break() -> None:
    """Ten years, ten years away, back again: the new membership counts ten years more (#1069)."""
    spans = [(date(2000, 3, 1), date(2010, 2, 28)), (date(2020, 6, 15), None)]
    assert counted_since(spans, date(2025, 1, 1)) == date(2010, 6, 15)
    assert counted_since(spans, date(2005, 1, 1)) == date(2000, 3, 1)
    assert counted_since(spans, date(2015, 1, 1)) is None
    # Years and days of the earlier time, 1 January to 10 March 2004
    odd = [(date(2001, 1, 1), date(2004, 3, 10)), (date(2020, 6, 15), None)]
    assert counted_since(odd, date(2025, 1, 1)) == date(2017, 4, 6)


def test_anniversaries_leave_the_break_out() -> None:
    """An anniversary falls on a day of the membership, by the time that counts (#1069)."""
    spans = [(date(2000, 3, 1), date(2010, 2, 28)), (date(2020, 6, 15), None)]
    decade = (date(2020, 1, 1), date(2030, 12, 31))
    assert anniversaries(spans, *decade, 10) == [
        (date(2020, 6, 15), 10),
        (date(2030, 6, 15), 20),
    ]
    assert anniversaries(spans, date(2010, 1, 1), date(2019, 12, 31), 5) == []
    # One that fell before the leaving within the same period is listed as well
    left = [(date(2000, 3, 1), date(2010, 5, 31)), (date(2010, 9, 1), None)]
    assert anniversaries(left, date(2010, 1, 1), date(2010, 12, 31), 10) == [(date(2010, 3, 1), 10)]
    assert anniversaries([], *decade, 10) == []


def test_a_leap_day_falls_on_the_28th() -> None:
    """The start page, the lists and the committee agree on 29 February."""
    assert yearly_day(date(2000, 2, 29), 2027) == date(2027, 2, 28)
    assert yearly_day(date(2000, 2, 29), 2028) == date(2028, 2, 29)


def test_sheet_shows_active_years_without_the_gap(env: Env) -> None:
    """Honours time on the sheet leaves out gaps and periods that do not count."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    guest = env.value(ValueKind.STATUS, "Extern")
    env.db.add_all(
        [
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=active.id,
                valid_from=date(2000, 1, 1),
                valid_to=date(2009, 12, 31),
            ),
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=active.id,
                valid_from=date(2015, 1, 1),
                valid_to=date(2019, 12, 31),
            ),
            RegisterStatusPeriod(
                person_id=person.id,
                value_id=guest.id,
                valid_from=date(2010, 1, 1),
                valid_to=date(2014, 12, 31),
                counts_for_honours=False,
            ),
        ]
    )
    env.db.commit()
    sheet = env.client.get(url(person), params={"on": "2024-06-01"}, headers=env.headers).json()
    years = sheet["active_years"]
    assert years["since"] == "2000-01-01"
    # 10 years (3653 days) and 5 years (1826 days); the 5 years in between do not count
    assert years["total_days"] == 3653 + 1826
    assert years["total_years"] == "15.0"


def test_the_sheet_takes_the_time_after_leaving_as_a_break(env: Env) -> None:
    """A leaving status counts nothing, although its flag is on, and the change says the same."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    left = env.value(ValueKind.STATUS, "Ausgetreten")
    env.db.add_all(
        RegisterStatusPeriod(
            person_id=person.id,
            value_id=value.id,
            valid_from=date(first, 1, 1),
            valid_to=last and date(last, 12, 31),
        )
        for value, first, last in ((active, 2000, 2009), (left, 2010, None))
    )
    env.db.commit()
    sheet = env.client.get(url(person), params={"on": "2024-06-01"}, headers=env.headers).json()
    assert (sheet["active_years"]["since"], sheet["active_years"]["total_days"]) == (
        "2000-01-01",
        3653,
    )


def test_add_period_warns_about_overlap_and_saves(env: Env) -> None:
    """An overlap of the same value is saved and reported; the history names value and days."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    body = {"value_id": str(active.id), "valid_from": "2020-01-01", "remark": "geheime Notiz"}
    first = env.client.post(url(person, "status"), json=body, headers=env.headers)
    assert first.status_code == 201
    assert first.json()["warnings"] == []
    assert first.json()["period"]["name"] == "Aktiv"
    again = env.client.post(
        url(person, "status"),
        json={"value_id": str(active.id), "valid_from": "2021-01-01"},
        headers=env.headers,
    )
    assert again.status_code == 201
    assert len(again.json()["warnings"]) == 1
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == person.id)).all()
    shown = str([e.data for e in events])
    assert "Aktiv" in shown
    assert "geheime Notiz" not in shown
    assert any("period_remark" in e.data for e in events)


def test_period_checks(env: Env) -> None:
    """End before start, archived, foreign and wrongly typed values are refused."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    area = env.value(ValueKind.AREA, "Förderverein")
    post = env.client.post
    bad_days = {"value_id": str(active.id), "valid_from": "2020-05-01", "valid_to": "2020-04-30"}
    assert post(url(person, "status"), json=bad_days, headers=env.headers).status_code == 422
    assert post(url(person, "status"), json={}, headers=env.headers).status_code == 422
    # An area is not a status
    wrong = {"value_id": str(area.id)}
    assert post(url(person, "status"), json=wrong, headers=env.headers).status_code == 404
    foreign = RegisterValue(account_id=env.foreign.account_id, kind=ValueKind.STATUS, name="Fremd")
    env.db.add(foreign)
    env.db.commit()
    other = {"value_id": str(foreign.id)}
    assert post(url(person, "status"), json=other, headers=env.headers).status_code == 404
    active.archived = True
    env.db.commit()
    archived = {"value_id": str(active.id)}
    assert post(url(person, "status"), json=archived, headers=env.headers).status_code == 409
    assert env.db.scalars(select(RegisterStatusPeriod)).all() == []


def test_a_late_exit_answers_409_and_changes_nothing(env: Env) -> None:
    """Every route that can enter a leaving refuses to delete what began after it (#1049)."""
    person = env.person("1", "Anna", "Beispiel")
    active, left = (env.value(ValueKind.STATUS, name) for name in ("Aktiv", "Ausgetreten"))
    for start, end in (("1990-01-01", "1999-12-31"), ("2005-01-01", None)):
        body = {"value_id": str(active.id), "valid_from": start, "valid_to": end}
        made = env.client.post(url(person, "status"), json=body, headers=env.headers)
        assert made.status_code == 201
    late = {"value_id": str(left.id), "valid_from": "2000-01-01"}
    switch = {"value_id": str(left.id), "on": "2000-01-01"}
    period = made.json()["period"]["id"]
    for answer in (
        env.client.post(url(person, "status"), json=late, headers=env.headers),
        env.client.post(url(person, "status", "switch"), json=switch, headers=env.headers),
        env.client.patch(
            url(person, "status", period),
            json={"value_id": str(left.id), "valid_from": "1989-01-01"},
            headers=env.headers,
        ),
    ):
        assert answer.status_code == 409, answer.text
        assert "Aktiv" in answer.json()["detail"]["message"]
    env.db.expire_all()
    rows = env.db.scalars(select(RegisterStatusPeriod)).all()
    assert {(row.value_id, row.valid_from.year) for row in rows} == {
        (active.id, 1990),
        (active.id, 2005),
    }


def test_patch_reopen_and_delete(env: Env) -> None:
    """A period is changed, reopened with a null end and deleted."""
    person = env.person("1", "Anna", "Beispiel")
    function = env.value(ValueKind.FUNCTION, "Kassier(in)")
    made = env.client.post(
        url(person, "functions"),
        json={"value_id": str(function.id), "valid_from": "2020-01-01", "valid_to": "2021-12-31"},
        headers=env.headers,
    ).json()
    period = made["period"]["id"]
    one = url(person, "functions", period)
    reopened = env.client.patch(one, json={"valid_to": None}, headers=env.headers)
    assert reopened.status_code == 200
    assert reopened.json()["period"]["valid_to"] is None
    wrong = env.client.patch(one, json={"valid_to": "2019-01-01"}, headers=env.headers)
    assert wrong.status_code == 422
    assert env.client.delete(one, headers=env.headers).status_code == 204
    assert env.client.delete(one, headers=env.headers).status_code == 404


def test_instruments_by_name_with_rank(env: Env) -> None:
    """An instrument comes from the catalog by name; the rank defaults to the next free one."""
    person = env.person("1", "Anna", "Beispiel")
    env.db.add_all(
        [
            Instrument(name="Testhorn", sort_order=9001),
            Instrument(name="Testflöte", sort_order=9002),
        ]
    )
    env.db.commit()
    first = env.client.post(
        url(person, "instruments"), json={"instrument_name": "testhorn"}, headers=env.headers
    )
    assert first.status_code == 201
    assert first.json()["period"]["rank"] == 1
    assert first.json()["period"]["valid_from"] is None
    second = env.client.post(
        url(person, "instruments"), json={"instrument_name": "Testflöte"}, headers=env.headers
    )
    assert second.json()["period"]["rank"] == 2
    unknown = env.client.post(
        url(person, "instruments"), json={"instrument_name": "Nichtda"}, headers=env.headers
    )
    assert unknown.status_code == 404
    sheet = env.client.get(url(person), headers=env.headers).json()
    assert [i["name"] for i in sheet["instruments"]] == ["Testhorn", "Testflöte"]


def test_switch_leaves_no_gap_and_no_overlap(env: Env) -> None:
    """The old period ends the day before the cut-off day, the new one starts on it."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    passive = env.value(ValueKind.STATUS, "Passiv/Fördernd")
    env.client.post(
        url(person, "status"),
        json={"value_id": str(active.id), "valid_from": "2018-01-01"},
        headers=env.headers,
    )
    switched = env.client.post(
        url(person, "status", "switch"),
        json={"value_id": str(passive.id), "on": "2024-03-01"},
        headers=env.headers,
    )
    assert switched.status_code == 201
    body = switched.json()
    assert body["ended"]["valid_to"] == "2024-02-29"
    assert body["period"]["valid_from"] == "2024-03-01"
    assert body["period"]["valid_to"] is None
    assert body["warnings"] == []
    # On every day exactly one status runs around the cut-off
    for day, name in (("2024-02-29", "Aktiv"), ("2024-03-01", "Passiv/Fördernd")):
        sheet = env.client.get(url(person), params={"on": day}, headers=env.headers).json()
        assert [s["name"] for s in sheet["statuses"] if s["current"]] == [name]


def test_switch_without_running_period_only_adds(env: Env) -> None:
    """Without a running period the switch starts the new value and ends nothing."""
    person = env.person("1", "Anna", "Beispiel")
    function = env.value(ValueKind.FUNCTION, "Kassier(in)")
    result = env.client.post(
        url(person, "functions", "switch"),
        json={"value_id": str(function.id), "on": "2024-01-01"},
        headers=env.headers,
    )
    assert result.status_code == 201
    assert result.json()["ended"] is None


def test_switch_refusals_change_nothing(env: Env) -> None:
    """Several running periods, a start on the cut-off day and the same value are refused."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    passive = env.value(ValueKind.STATUS, "Passiv/Fördernd")
    honour = env.value(ValueKind.STATUS, "Ehrenmitglied")
    first = env.client.post(
        url(person, "status"),
        json={"value_id": str(active.id), "valid_from": "2020-01-01"},
        headers=env.headers,
    ).json()["period"]["id"]
    switch = url(person, "status", "switch")
    same = env.client.post(
        switch, json={"value_id": str(active.id), "on": "2024-01-01"}, headers=env.headers
    )
    assert same.status_code == 409
    early = env.client.post(
        switch, json={"value_id": str(passive.id), "on": "2020-01-01"}, headers=env.headers
    )
    assert early.status_code == 422
    env.client.post(
        url(person, "status"),
        json={"value_id": str(honour.id), "valid_from": "2022-01-01"},
        headers=env.headers,
    )
    many = env.client.post(
        switch, json={"value_id": str(passive.id), "on": "2024-01-01"}, headers=env.headers
    )
    assert many.status_code == 422
    targeted = env.client.post(
        switch,
        json={"value_id": str(passive.id), "on": "2024-01-01", "period_id": first},
        headers=env.headers,
    )
    assert targeted.status_code == 201
    assert targeted.json()["ended"]["id"] == first
    ends = {p.value_id: p.valid_to for p in env.db.scalars(select(RegisterStatusPeriod)).all()}
    assert ends[active.id] == date(2023, 12, 31)
    assert ends[honour.id] is None


def test_bulk_assign_and_end(env: Env) -> None:
    """The bulk action reports each person; a dry run changes nothing, other clubs read unknown."""
    anna = env.person("1", "Anna", "Beispiel")
    bernd = env.person("2", "Bernd", "Muster")
    foreign = RegisterPerson(account_id=env.foreign.account_id, member_number="1", last_name="F")
    env.db.add(foreign)
    env.db.commit()
    area = env.value(ValueKind.AREA, "Förderverein")
    ids = [str(anna.id), str(bernd.id), str(foreign.id)]
    base = {"action": "assign", "kind": "areas", "person_ids": ids, "value_id": str(area.id)}
    bulk = f"{PEOPLE}/bulk-periods"

    dry = env.client.post(
        bulk, json={**base, "valid_from": "2024-01-01", "dry_run": True}, headers=env.headers
    ).json()
    assert (dry["done"], dry["skipped"]) == (2, 1)
    assert env.client.get(url(anna), headers=env.headers).json()["areas"] == []

    real = env.client.post(bulk, json={**base, "valid_from": "2024-01-01"}, headers=env.headers)
    assert real.json()["done"] == 2
    unknown = real.json()["results"][2]
    assert unknown["ok"] is False and unknown["name"] is None
    again = env.client.post(bulk, json={**base, "valid_from": "2024-06-01"}, headers=env.headers)
    assert again.json()["done"] == 0

    ended = env.client.post(
        bulk,
        json={**base, "action": "end", "valid_to": "2024-12-31"},
        headers=env.headers,
    ).json()
    assert ended["done"] == 2
    sheet = env.client.get(url(anna), headers=env.headers).json()
    assert sheet["areas"][0]["valid_to"] == "2024-12-31"
    nothing = env.client.post(
        bulk, json={**base, "action": "end", "valid_to": "2024-12-31"}, headers=env.headers
    ).json()
    assert nothing["done"] == 0
    functions = {**base, "kind": "functions"}
    assert env.client.post(bulk, json=functions, headers=env.headers).status_code == 422


def test_rights_module_switch_and_other_club(env: Env) -> None:
    """Writing needs bearbeiten; off module, foreign people and foreign periods answer 404."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    foreign = RegisterPerson(account_id=env.foreign.account_id, member_number="1", last_name="F")
    env.db.add(foreign)
    env.db.commit()
    other_value = RegisterValue(
        account_id=env.foreign.account_id, kind=ValueKind.STATUS, name="Fremd"
    )
    env.db.add(other_value)
    env.db.flush()
    foreign_period = RegisterStatusPeriod(
        person_id=foreign.id, value_id=other_value.id, valid_from=date(2020, 1, 1)
    )
    env.db.add(foreign_period)
    env.db.commit()
    body = {"value_id": str(active.id)}
    assert (
        env.client.post(url(foreign, "status"), json=body, headers=env.headers).status_code == 404
    )
    gone = url(foreign, "status", foreign_period.id)
    assert env.client.patch(gone, json={}, headers=env.headers).status_code == 404
    assert env.client.delete(gone, headers=env.headers).status_code == 404
    # A period of another person is not reachable through this person either
    through = url(person, "status", foreign_period.id)
    assert env.client.delete(through, headers=env.headers).status_code == 404

    env.give(COMMITTEE_KEY)
    assert env.client.post(url(person, "status"), json=body, headers=env.headers).status_code == 403
    assert (
        env.client.post(f"{PEOPLE}/bulk-periods", json={}, headers=env.headers).status_code == 403
    )
    env.give(None)
    assert env.client.post(url(person, "status"), json=body, headers=env.headers).status_code == 403

    env.give("mitglieder")
    env.group.enabled_modules = []
    env.db.commit()
    assert env.client.post(url(person, "status"), json=body, headers=env.headers).status_code == 404
