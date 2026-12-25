# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of periods and qualifications without a known day (#722).

Lists of other programs name a status, an area or a course without the day it began. Such a period
runs from the beginning, adds no time to the honours, and nobody gets an anniversary or a deadline
that nobody can compute. All people are invented.
"""

# ruff: noqa: F811
import io
import uuid
from dataclasses import replace
from datetime import date, timedelta

import pytest
from pypdf import PdfReader
from sqlalchemy import delete, select

from tests.test_register_honours import association_due, catalogue, due, status
from tests.test_register_honours_pages import DUE, sign_in
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti import i18n
from tutti.clock import now, today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    GroupRole,
    HonourState,
    RegisterAccessLink,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RegisterValue,
    RolePermission,
    ValueKind,
)
from tutti.modules.mitglieder.access_links import open_link
from tutti.modules.mitglieder.active_years import anniversary_spans, counting_spans
from tutti.modules.mitglieder.erasure import due_count, due_people, set_retention
from tutti.modules.mitglieder.honours import DueEntry, ceremony_entries, topic_markdown
from tutti.modules.mitglieder.people import person_sheet
from tutti.modules.mitglieder.person_pdf import load_collection, page_for, render_collection
from tutti.modules.mitglieder.register import overlapping_status_periods
from tutti.modules.mitglieder.stats import counts
from tutti.modules.mitglieder.table_export import register_tables
from tutti.modules.mitglieder.timeline import build_timeline


def add(env: Env, person: RegisterPerson, kind: str, **body: object):  # noqa: ANN201
    """Adds a period through the API.

    :param env: The test world.
    :param person: The person.
    :param kind: The history.
    :param body: The fields of the period.
    :return: The answer.
    """
    data = {k: str(v) if isinstance(v, uuid.UUID | date) else v for k, v in body.items()}
    return env.client.post(f"{PEOPLE}/{person.id}/{kind}", json=data, headers=env.headers)


def sheet(env: Env, person: RegisterPerson) -> dict:
    """Reads the master sheet of a person.

    :param env: The test world.
    :param person: The person.
    :return: The sheet.
    """
    return env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers).json()


@pytest.mark.parametrize(
    ("kind", "list_kind", "name"),
    [
        ("status", ValueKind.STATUS, "Aktiv"),
        ("areas", ValueKind.AREA, "Förderverein"),
        ("functions", ValueKind.FUNCTION, "Schriftführer(in)"),
    ],
)
def test_a_period_may_start_on_an_unknown_day(
    env: Env, kind: str, list_kind: ValueKind, name: str
) -> None:
    """``null`` is unknown, a day left out is today, and both can be changed into the other."""
    person = env.person("1", "Anna", "Beispiel")
    value = env.value(list_kind, name)
    env.db.commit()
    made = add(env, person, kind, value_id=value.id, valid_from=None)
    assert made.status_code == 201, made.text
    period = made.json()["period"]
    assert (period["valid_from"], period["current"]) == (None, True)
    assert add(env, person, kind, value_id=value.id).json()["period"]["valid_from"] == str(today())

    path = f"{PEOPLE}/{person.id}/{kind}/{period['id']}"
    known = env.client.patch(path, json={"valid_from": "2010-01-01"}, headers=env.headers).json()
    assert known["period"]["valid_from"] == "2010-01-01"
    again = env.client.patch(path, json={"valid_from": None}, headers=env.headers).json()
    assert again["period"]["valid_from"] is None
    # The newest start comes first, the unknown one last
    key = "statuses" if kind == "status" else kind
    assert [row["valid_from"] for row in sheet(env, person)[key]] == [str(today()), None]


def test_an_unknown_start_adds_no_time_and_says_so(env: Env) -> None:
    """The years count the known periods only and are marked as too low."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    env.db.commit()
    day = date(2000, 1, 1)
    first = add(env, person, "status", value_id=active.id, valid_from=None, valid_to=day).json()
    assert first["active_years"] == {
        "since": None,
        "total_days": 0,
        "total_years": "0.0",
        "incomplete": True,
    }
    start = today() - timedelta(days=9)
    second = add(env, person, "status", value_id=active.id, valid_from=start).json()
    assert second["active_years"]["total_days"] == 10
    assert second["active_years"]["incomplete"] is True
    # No anniversary from a time that is too low
    assert list(counting_spans(env.db, [person.id])) == [person.id]
    assert anniversary_spans(env.db, [person.id]) == {}

    path = f"{PEOPLE}/{person.id}/status/{first['period']['id']}"
    known = env.client.patch(path, json={"valid_from": "1999-12-31"}, headers=env.headers).json()
    assert known["active_years"]["total_days"] == 12
    assert known["active_years"]["incomplete"] is False
    assert list(anniversary_spans(env.db, [person.id])) == [person.id]


def test_an_unknown_start_overlaps_like_one_from_the_beginning(env: Env) -> None:
    """The warning about the same value looks at periods without a start day too."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    row = RegisterStatusPeriod(
        person_id=person.id, value_id=active.id, valid_from=None, valid_to=date(2010, 12, 31)
    )
    env.db.add(row)
    env.db.commit()

    def hits(start: date | None, end: date | None) -> list[RegisterStatusPeriod]:
        """Asks for overlaps with a period of the same status.

        :param start: Start day.
        :param end: End day.
        :return: The periods found.
        """
        return overlapping_status_periods(env.db, person, active.id, start, end)

    assert hits(date(2010, 12, 31), None) == [row]
    assert hits(date(2011, 1, 1), None) == []
    assert hits(None, date(1950, 1, 1)) == [row]
    assert hits(None, None) == [row]


def test_somebody_left_on_an_unknown_day_only_when_nothing_runs(env: Env) -> None:
    """A leaving without a day cannot end what runs, so it is refused then."""
    person = env.person("1", "Anna", "Beispiel")
    gone = env.value(ValueKind.STATUS, "Ausgetreten")
    area = env.value(ValueKind.AREA, "Förderverein")
    env.db.commit()
    running = add(env, person, "areas", value_id=area.id, valid_from=None).json()["period"]
    refused = add(env, person, "status", value_id=gone.id, valid_from=None)
    assert refused.status_code == 409
    assert "Förderverein" in refused.json()["detail"]["message"]
    assert sheet(env, person)["statuses"] == []

    path = f"{PEOPLE}/{person.id}/areas/{running['id']}"
    ended = {"valid_to": str(today() - timedelta(days=1))}
    assert env.client.patch(path, json=ended, headers=env.headers).status_code == 200
    made = add(env, person, "status", value_id=gone.id, valid_from=None)
    assert made.status_code == 201, made.text
    # Without the day of the leaving there is no deadline, and it is no leaving of this year
    env.db.expire_all()
    assert due_people(env.db, person.account_id) == []
    assert counts(env.db, env.group)["mitglieder.left_year"] == 0


@pytest.mark.parametrize("way", ["added", "changed"])
def test_a_leaving_on_an_unknown_day_closes_the_access_link(env: Env, way: str) -> None:
    """Whoever is gone must not get in with an old link, whether the day is known or not."""
    person = env.person("1", "Anna", "Beispiel")
    gone = env.value(ValueKind.STATUS, "Ausgetreten")
    env.db.commit()
    path = f"{PEOPLE}/{person.id}/status"
    if way == "changed":
        over = add(
            env, person, "status", value_id=gone.id, valid_from=None, valid_to=date(2020, 1, 1)
        ).json()["period"]
        path += f"/{over['id']}"
    env.db.add(
        RegisterAccessLink(
            account_id=person.account_id,
            person_id=person.id,
            token_hash="0" * 64,
            expires_at=now() + timedelta(days=3),
        )
    )
    env.db.commit()
    assert open_link(env.db, person) is not None
    if way == "added":
        answer = add(env, person, "status", value_id=gone.id, valid_from=None)
    else:
        answer = env.client.patch(path, json={"valid_to": None}, headers=env.headers)
    assert answer.status_code in (200, 201), answer.text
    env.db.expire_all()
    assert open_link(env.db, person) is None


def test_a_leaving_that_is_over_keeps_the_access_link(env: Env) -> None:
    """Somebody who left once and came back keeps the open link."""
    person = env.person("1", "Anna", "Beispiel")
    gone = env.value(ValueKind.STATUS, "Ausgetreten")
    env.db.add(
        RegisterAccessLink(
            account_id=person.account_id,
            person_id=person.id,
            token_hash="0" * 64,
            expires_at=now() + timedelta(days=3),
        )
    )
    env.db.commit()
    made = add(env, person, "status", value_id=gone.id, valid_from=None, valid_to=date(2020, 1, 1))
    assert made.status_code == 201, made.text
    env.db.expire_all()
    assert open_link(env.db, person) is not None


def test_somebody_who_came_back_may_have_left_on_an_unknown_day(env: Env) -> None:
    """What began after the end of the leaving is a re-entry and does not stand in the way."""
    person = env.person("1", "Anna", "Beispiel")
    gone = env.value(ValueKind.STATUS, "Ausgetreten")
    active = env.value(ValueKind.STATUS, "Aktiv")
    env.db.commit()
    add(env, person, "status", value_id=active.id, valid_from=date(2016, 1, 1))
    during = add(
        env, person, "status", value_id=gone.id, valid_from=None, valid_to=date(2016, 6, 30)
    )
    assert during.status_code == 409
    before = add(
        env, person, "status", value_id=gone.id, valid_from=None, valid_to=date(2015, 12, 31)
    )
    assert before.status_code == 201, before.text

    other = env.person("2", "Ben", "Beispiel")
    env.db.commit()
    left = add(env, other, "status", value_id=gone.id, valid_from=None).json()["period"]
    add(env, other, "status", value_id=active.id, valid_from=today())
    ended = env.client.patch(
        f"{PEOPLE}/{other.id}/status/{left['id']}",
        json={"valid_to": str(today() - timedelta(days=1))},
        headers=env.headers,
    )
    assert ended.status_code == 200, ended.text
    assert [row["name"] for row in sheet(env, other)["statuses"]] == ["Aktiv", "Ausgetreten"]


def test_switching_and_ending_in_bulk_take_an_unknown_start(env: Env) -> None:
    """The running period gets its end and keeps its unknown start."""
    person = env.person("1", "Anna", "Beispiel")
    active, passive = (env.value(ValueKind.STATUS, n) for n in ("Aktiv", "Passiv/Fördernd"))
    area = env.value(ValueKind.AREA, "Förderverein")
    env.db.commit()
    add(env, person, "status", value_id=active.id, valid_from=None)
    add(env, person, "areas", value_id=area.id, valid_from=None)
    switched = env.client.post(
        f"{PEOPLE}/{person.id}/status/switch",
        json={"value_id": str(passive.id), "on": "2020-03-01"},
        headers=env.headers,
    )
    assert switched.status_code in (200, 201), switched.text
    ended = env.client.post(
        f"{PEOPLE}/bulk-periods",
        json={
            "person_ids": [str(person.id)],
            "action": "end",
            "kind": "areas",
            "value_id": str(area.id),
            "valid_to": "2021-12-31",
            "dry_run": False,
        },
        headers=env.headers,
    )
    assert ended.status_code == 200, ended.text
    now_shown = sheet(env, person)
    assert [(r["valid_from"], r["valid_to"]) for r in now_shown["statuses"]] == [
        ("2020-03-01", None),
        (None, "2020-02-29"),
    ]
    assert [(r["valid_from"], r["valid_to"]) for r in now_shown["areas"]] == [(None, "2021-12-31")]


def test_an_honour_says_that_the_years_are_too_low(env: Env, settings: Settings) -> None:
    """The known years decide who is due; every output says that there are more of them."""
    catalogue(env)
    anna, ben, cora = (env.person(str(n), name, "Treu") for n, name in enumerate("ABC", 1))
    status(env, anna, "Aktiv", None, date(1990, 12, 31))
    status(env, anna, "Aktiv", date(2006, 1, 1), None)
    status(env, ben, "Aktiv", date(2006, 1, 1), None)
    # Nobody knows how long this one is in the club, so nothing falls due
    status(env, cora, "Aktiv", None, None)

    found = {(d["person_name"], d["incomplete"], d["joined"]) for d in due(env, 2015)["due"]}

    assert association_due(env, 2015)
    assert found == {("A Treu", True, None), ("B Treu", False, "2006-01-01")}
    sign_in(env, settings)
    page = env.client.get(DUE, params={"year": 2015}).text
    assert "mind. 10,0 Jahre" in page and "· 10,0 Jahre" in page
    rows = env.client.get(f"{DUE}/due.csv", params={"year": 2015}).text.splitlines()
    assert rows[0].endswith(";Jahre;Eintritt;Hinweis")
    assert {row.split(";")[1]: row.split(";")[5:] for row in rows[1:]} == {
        "A Treu": ["10,0", "", "Mindestens, ein Beginn ist unbekannt"],
        "B Treu": ["10,0", "01.01.2006", ""],
    }
    pdf = env.client.get(f"{DUE}/laudatio.pdf", params={"year": 2015})
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "mind. 10,0" in text
    entries = ceremony_entries(env.db, env.group.account_id, 2015)
    assert "- A Treu (mind. 10,0 Jahre)" in topic_markdown(entries, with_joined=True)


def test_a_planned_honour_says_it_too(env: Env) -> None:
    """The outputs count the years of a planned honour for the person, here those of a member."""
    silver = catalogue(env)["Vereinsehrennadel 25 Jahre"]
    anna = env.person("1", "Anna", "Treu")
    status(env, anna, "Passiv/Fördernd", None, date(1990, 12, 31))
    status(env, anna, "Passiv/Fördernd", date(2006, 1, 1), None)
    env.db.add(
        RegisterPersonHonour(
            account_id=anna.account_id,
            person_id=anna.id,
            honour_id=silver.id,
            state=HonourState.PLANNED,
            year=2015,
        )
    )
    env.db.commit()
    entries = ceremony_entries(env.db, anna.account_id, 2015)
    (entry,) = [each for each in entries if each.honour.id == silver.id]
    assert (entry.years, entry.incomplete) == (10, True)
    assert "- Anna Treu (mind. 10,0 Jahre)" in topic_markdown([entry], with_joined=False)


@pytest.mark.parametrize(
    ("language", "whole", "at_least"),
    [("de", "12,5 Jahre", "mind. 12,5 Jahre"), ("en", "12.5 years", "at least 12.5 years")],
)
def test_the_counted_years_follow_the_language(
    env: Env, language: i18n.Language, whole: str, at_least: str
) -> None:
    """The years of an honour are written with the decimal sign of the language (#1103)."""
    honour = catalogue(env)["Vereinsehrennadel 25 Jahre"]
    anna = env.person("1", "Anna", "Treu")
    cutoff = date(2026, 12, 31)
    entry = DueEntry(
        person=anna,
        honour=honour,
        total_days=(cutoff - date(2014, 12, 31)).days + 183,
        years=12,
        since=date(2014, 7, 2),
        joined=date(2014, 7, 2),
        cutoff=cutoff,
        incomplete=False,
    )
    token = i18n.set_language(language)
    try:
        text = topic_markdown([entry, replace(entry, incomplete=True)], with_joined=True)
        joined = i18n.format_day(date(2014, 7, 2))
    finally:
        i18n.reset_language(token)

    assert f"- Anna Treu ({whole}, " in text and f"- Anna Treu ({at_least}, " in text
    assert text.count(f" {joined})") == 2


def test_the_timeline_marks_an_unknown_start(env: Env) -> None:
    """The bar begins at the edge of the chart; an arrow and the tooltip say why."""
    person = env.person("1", "Anna", "Beispiel")
    status(env, person, "Aushilfe", date(2012, 1, 1), date(2012, 3, 31))
    status(env, person, "Aktiv", None, date(2019, 5, 4))
    status(env, person, "Passiv/Fördernd", date(2019, 5, 5), None)
    shown = person_sheet(env.db, person.account_id, person.id, today())
    chart = build_timeline({"status": shown.statuses}, today())
    assert chart is not None
    assert "Aktiv: bis 04.05.2019, Beginn unbekannt" in chart.svg and "← A" in chart.svg
    assert "Fördernd: seit 05.05.2019<" in chart.svg and "← P" not in chart.svg


def test_the_tables_leave_an_unknown_day_empty(env: Env) -> None:
    """The export of the module writes an empty cell for a day nobody knows."""
    person = env.person("1", "Anna", "Beispiel")
    status(env, person, "Aktiv", None, None)
    kind = env.value(ValueKind.QUALIFICATION, "Dirigentenkurs")
    env.db.commit()
    path = f"{PEOPLE}/{person.id}/qualifications"
    body = {"kind_value_id": str(kind.id), "obtained_on": None}
    assert env.client.post(path, json=body, headers=env.headers).status_code == 201
    tables = {table.name: table for table in register_tables(env.db, env.group).tables}
    assert [row["valid_from"] for row in tables["register_status_periods"].rows] == [None]
    assert [row["obtained_on"] for row in tables["register_qualifications"].rows] == [None]


def test_a_leaving_ends_an_area_with_an_unknown_start(env: Env) -> None:
    """With a day the leaving ends such a period the day before, it does not delete it."""
    person = env.person("1", "Anna", "Beispiel")
    gone = env.value(ValueKind.STATUS, "Ausgetreten")
    area = env.value(ValueKind.AREA, "Förderverein")
    env.db.commit()
    add(env, person, "areas", value_id=area.id, valid_from=None)
    made = add(env, person, "status", value_id=gone.id, valid_from=today())
    assert made.status_code == 201, made.text
    (row,) = sheet(env, person)["areas"]
    assert (row["valid_from"], row["valid_to"]) == (None, str(today() - timedelta(days=1)))


def test_an_unknown_start_is_no_entry_of_this_year(env: Env) -> None:
    """The figures count the person as a member, but not as somebody who joined this year."""
    old, new = env.person("1", "Anna", "Beispiel"), env.person("2", "Ben", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    env.db.commit()
    add(env, old, "status", value_id=active.id, valid_from=None, valid_to=today())
    for person in (old, new):
        add(env, person, "status", value_id=active.id, valid_from=today())
    figures = counts(env.db, env.group)
    assert figures["mitglieder.joined_year"] == 1


def test_the_sheet_prints_an_unknown_start(env: Env, settings: Settings) -> None:
    """The PDF of a person renders periods without a start day, ended and running ones."""
    person = env.person("1", "Anna", "Beispiel")
    active = env.value(ValueKind.STATUS, "Aktiv")
    env.db.commit()
    add(env, person, "status", value_id=active.id, valid_from=None, valid_to=date(2010, 5, 4))
    add(env, person, "status", value_id=active.id, valid_from=None)
    env.db.expire_all()
    page = page_for(person_sheet(env.db, person.account_id, person.id, today()), False)
    assert "bis 04.05.2010" in str(page)
    assert "Beginn unbekannt" in str(page)
    store = file_store(settings)
    sheets = load_collection(env.db, env.group, store, person.account_id, [person.id])
    assert render_collection(sheets).startswith(b"%PDF")


def test_a_qualification_may_have_no_day(env: Env) -> None:
    """The day is required in the body but may be ``null``; a dated entry leads over it."""
    person = env.person("1", "Anna", "Beispiel")
    kind = env.value(ValueKind.QUALIFICATION, "Dirigentenkurs")
    env.db.commit()
    path = f"{PEOPLE}/{person.id}/qualifications"
    body = {"kind_value_id": str(kind.id)}
    assert env.client.post(path, json=body, headers=env.headers).status_code == 422
    made = env.client.post(path, json={**body, "obtained_on": None}, headers=env.headers)
    assert made.status_code == 201, made.text
    assert (made.json()["obtained_on"], made.json()["state"]) == (None, "valid")
    env.client.post(path, json={**body, "obtained_on": "2020-01-01"}, headers=env.headers)
    rows = env.client.get(path, headers=env.headers).json()
    assert [(r["obtained_on"], r["state"]) for r in rows] == [
        ("2020-01-01", "valid"),
        (None, "superseded"),
    ]
    entry = f"{path}/{rows[0]['id']}"
    changed = env.client.patch(entry, json={"obtained_on": None}, headers=env.headers)
    assert changed.json()["obtained_on"] is None


PRIVACY = "/api/v1/g/beispiel/register/privacy"
PRIVACY_PAGE = "/g/beispiel/register/privacy"


def undated(env: Env) -> list[str]:
    """Reads the member numbers of those whose leaving day nobody knows.

    :param env: The test world.
    :return: The numbers in the order of the API.
    """
    answer = env.client.get(PRIVACY, headers=env.headers)
    assert answer.status_code == 200, answer.text
    return [row["member_number"] for row in answer.json()["left_on_unknown"]]


def test_the_api_names_who_left_on_an_unknown_day(env: Env) -> None:
    """They are a list of their own by name; who is due stays as it was (#1256)."""
    long_ago = date(2000, 1, 1)
    anna = env.person("1", "Anna", "Zahn")
    status(env, anna, "Aktiv", long_ago, date(2010, 1, 1))
    status(env, anna, "Ausgetreten", None, None)
    status(env, env.person("2", "Ben", "Acker"), "Ausgetreten", None, None)
    status(env, env.person("3", "Cora", "Faellig"), "Ausgetreten", long_ago, None)

    answer = env.client.get(PRIVACY, headers=env.headers).json()
    assert undated(env) == ["2", "1"]
    assert answer["left_on_unknown"][1] == {
        "person_id": str(anna.id),
        "name": "Anna Zahn",
        "member_number": "1",
        "status": "Ausgetreten",
    }
    assert [row["member_number"] for row in answer["due"]] == ["3"]
    assert due_count(env.db, anna.account_id) == 1
    # Still nothing that the club could erase without looking at the person
    path = f"{PRIVACY}/{anna.id}/erase"
    assert env.client.post(path, headers=env.headers).status_code == 409

    # With the day the period counts as for everybody else
    (period,) = [row for row in sheet(env, anna)["statuses"] if row["current"]]
    path = f"{PEOPLE}/{anna.id}/status/{period['id']}"
    known = env.client.patch(path, json={"valid_from": str(today())}, headers=env.headers)
    assert known.status_code == 200, known.text
    assert undated(env) == ["2"]


def test_only_a_leaving_that_lacks_its_day_is_named(env: Env) -> None:
    """Members, those who came back, the erased and those with a known day are not in the list."""
    past = date(2015, 12, 31)
    back = env.person("1", "Anna", "Zurueck")
    status(env, back, "Ausgetreten", None, None)
    status(env, back, "Aktiv", today(), None)
    over = env.person("2", "Ben", "Vorbei")
    status(env, over, "Ausgetreten", None, past)
    status(env, env.person("3", "Cora", "Geloescht", erased_on=past), "Ausgetreten", None, None)
    # Two leavings, one with a day: the period of retention runs from that one
    recent = env.person("4", "Dora", "Bekannt")
    status(env, recent, "Ausgetreten", None, None)
    status(env, recent, "Ausgetreten", today(), None)
    status(env, env.person("5", "Emil", "Mitglied"), "Aktiv", None, None)
    # A person of another club
    stranger = RegisterPerson(
        account_id=env.foreign.account_id, member_number="6", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(stranger)
    env.db.commit()
    gone = env.db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == env.foreign.account_id, RegisterValue.name == "Ausgetreten"
        )
    ).one()
    env.db.add(RegisterStatusPeriod(person_id=stranger.id, value_id=gone.id, valid_from=None))
    env.db.commit()

    assert undated(env) == []


def test_the_dead_without_a_day_follow_the_period_after_death(env: Env) -> None:
    """They are named only when the club erases the dead at all, a known leaving changes nothing."""
    dead = env.person("1", "Anna", "Beispiel")
    status(env, dead, "Verstorben", None, None)
    both = env.person("2", "Ben", "Beispiel")
    status(env, both, "Ausgetreten", date(2000, 1, 1), None)
    status(env, both, "Verstorben", None, None)
    known = env.person("3", "Cora", "Beispiel")
    status(env, known, "Ausgetreten", None, None)
    status(env, known, "Verstorben", today(), None)
    assert undated(env) == []

    set_retention(env.db, dead.account_id, 24, 12, True)
    env.db.commit()
    assert undated(env) == ["1", "2"]
    rows = env.client.get(PRIVACY, headers=env.headers).json()["left_on_unknown"]
    assert {row["status"] for row in rows} == {"Verstorben"}
    assert due_people(env.db, dead.account_id) == []


def test_the_page_leads_to_whoever_left_on_an_unknown_day(env: Env, settings: Settings) -> None:
    """The page has a section of its own with a link to the sheet, and none without such people."""
    sign_in(env, settings)
    assert "Tag des Austritts oder Todes unbekannt" not in env.client.get(PRIVACY_PAGE).text
    person = env.person("7", "Anna", "Beispiel")
    status(env, person, "Ausgetreten", None, None)

    page = env.client.get(PRIVACY_PAGE).text
    assert "Tag des Austritts oder Todes unbekannt" in page and "Anna Beispiel" in page
    assert f'href="/g/beispiel/register/people/{person.id}#status"' in page
    assert "Trage den Tag" in page and "notfalls einen geschätzten" in page
    assert "Nichts fällig." in page and f"#erase-{person.id}" not in page
    assert (
        "Aufbewahrungsfrist abgelaufen. Ihre Daten"
        not in env.client.get("/g/beispiel/register").text
    )

    env.db.execute(
        delete(RolePermission).where(
            RolePermission.role_id == env.membership.roles[0].id,
            RolePermission.permission == "mitglieder.bearbeiten",
        )
    )
    env.db.commit()
    page = env.client.get(PRIVACY_PAGE).text
    assert "Anna Beispiel" in page and "Trage den Tag" not in page
    assert "wer Mitglieder bearbeiten darf" in page


def test_who_left_on_an_unknown_day_needs_the_setup_right(env: Env, settings: Settings) -> None:
    """Whoever only reads the card index gets neither the page nor the list, others a 404."""
    status(env, env.person("1", "Anna", "Beispiel"), "Ausgetreten", None, None)
    env.give(COMMITTEE_KEY)
    sign_in(env, settings)
    role = env.db.get(GroupRole, env.membership.roles[0].id)
    assert "mitglieder.einrichten" not in {entry.permission for entry in role.permissions}
    for path, headers in ((PRIVACY, env.headers), (PRIVACY_PAGE, {})):
        answer = env.client.get(path, headers=headers)
        assert answer.status_code == 403
        assert "Anna Beispiel" not in answer.text
        foreign = path.replace("beispiel", "fremd")
        assert env.client.get(foreign, headers=headers).status_code == 404
