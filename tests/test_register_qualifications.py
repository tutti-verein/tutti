# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the qualifications and teacher data of the card index (#718): API and service.

Covers ``/api/v1/g/{slug}/register/qualifications`` (overview), ``…/people/{id}/qualifications``
with the proof, ``…/people/{id}/teacher`` and the service ``qualifications.py``. The rules that
matter: an entry that ends within 60 days is "expiring", a renewal makes the old entry
"superseded" so that it never warns, people who left are not warned about, the proof is stored,
booked and removed with the entry or the person, the hourly rate needs ``mitglieder.beitraege``
and never reaches the history, a person or qualification of another club answers 404. All people
and clubs are invented; no test calls ``today()`` at import time.
"""

# ruff: noqa: F811
import io
from datetime import date, timedelta

from pypdf import PdfWriter
from sqlalchemy import select

from tests.helpers import without_ids
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.clock import today
from tutti.filestore import file_store
from tutti.groups.roles import BOARD_KEY, COMMITTEE_KEY
from tutti.models import (
    ObjectEvent,
    QuotaMetric,
    RegisterPerson,
    RegisterPersonQualification,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder import qualifications
from tutti.modules.mitglieder.register import ensure_default_values
from tutti.modules.mitglieder.table_export import register_tables
from tutti.quotas.usage import current

OVERVIEW = "/api/v1/g/beispiel/register/qualifications"


def pdf_bytes() -> bytes:
    """Draws a one-page synthetic PDF.

    :return: PDF bytes.
    """
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def kind(env: Env, name: str) -> RegisterValue:
    """Reads an entry of the qualification list by name.

    :param env: The test world.
    :param name: Its name.
    :return: The value.
    """
    return env.value(ValueKind.QUALIFICATION, name)


def enter(env: Env, person: RegisterPerson, name: str, obtained: date, valid_to: date | None):  # noqa: ANN201
    """Enters a qualification through the API.

    :param env: The test world.
    :param person: The person.
    :param name: Name of the qualification.
    :param obtained: Day it was earned.
    :param valid_to: Last day it counts.
    :return: The answer of the API.
    """
    return env.client.post(
        f"{PEOPLE}/{person.id}/qualifications",
        json={
            "kind_value_id": str(kind(env, name).id),
            "obtained_on": obtained.isoformat(),
            "valid_to": valid_to.isoformat() if valid_to else None,
        },
        headers=env.headers,
    )


def status(env: Env, person: RegisterPerson, name: str) -> None:
    """Stores a status period of a person that runs since long ago.

    :param env: The test world.
    :param person: The person.
    :param name: Name of the status in the value list.
    """
    env.db.add(
        RegisterStatusPeriod(
            person_id=person.id,
            value_id=env.value(ValueKind.STATUS, name).id,
            valid_from=date(2000, 1, 1),
        )
    )
    env.db.commit()


def test_a_new_club_starts_with_the_usual_qualifications(env: Env) -> None:
    """The list ``qualification`` is filled like the other value lists."""
    names = {
        v.name
        for v in env.db.scalars(
            select(RegisterValue).where(RegisterValue.kind == ValueKind.QUALIFICATION)
        )
    }
    assert {"Erste Hilfe", "Jugendleiterkarte", "Dirigentenkurs"} <= names
    # The junior badge comes before D1, as in the wind band associations (#1400)
    assert {
        "Juniorabzeichen",
        "Leistungsabzeichen D1 (Bronze)",
        "Leistungsabzeichen D2 (Silber)",
        "Leistungsabzeichen D3 (Gold)",
    } <= names


def test_a_club_keeps_its_own_qualifications(env: Env) -> None:
    """A filled list stays as it is when the defaults are looked after again (#1400)."""
    # Only of this club, another test of the worker may have left one with a list of its own
    listed = select(RegisterValue).where(
        RegisterValue.kind == ValueKind.QUALIFICATION,
        RegisterValue.account_id == env.group.account_id,
    )
    badge, *others = env.db.scalars(listed.order_by(RegisterValue.position)).all()
    badge.name = "Leistungsabzeichen D1 (Junior)"
    for value in others:
        env.db.delete(value)
    env.db.commit()

    ensure_default_values(env.db, env.group.account)
    env.db.commit()

    assert [value.name for value in env.db.scalars(listed)] == ["Leistungsabzeichen D1 (Junior)"]


def test_a_qualification_is_entered_changed_and_removed(env: Env) -> None:
    """Enter with and without an end, change the days, remove; the history names it, no more."""
    anna = env.person("1", "Anna", "Treu")
    path = f"{PEOPLE}/{anna.id}/qualifications"

    made = enter(
        env, anna, "Erste Hilfe", today() - timedelta(days=30), today() + timedelta(days=700)
    )
    assert made.status_code == 201
    entry = made.json()
    assert (
        entry["name"] == "Erste Hilfe" and entry["state"] == "valid" and entry["days_left"] == 700
    )
    no_end = enter(env, anna, "Dirigentenkurs", date(2015, 6, 1), None)
    assert no_end.status_code == 201 and no_end.json()["state"] == "valid"
    assert no_end.json()["valid_to"] is None and no_end.json()["days_left"] is None

    patched = env.client.patch(
        f"{path}/{entry['id']}",
        json={"valid_to": (today() + timedelta(days=10)).isoformat(), "remark": "Auffrischung"},
        headers=env.headers,
    )
    assert patched.status_code == 200
    assert patched.json()["state"] == "expiring" and patched.json()["remark"] == "Auffrischung"
    cleared = env.client.patch(
        f"{path}/{entry['id']}", json={"valid_to": None}, headers=env.headers
    )
    assert cleared.json()["valid_to"] is None and cleared.json()["state"] == "valid"

    names = [e["name"] for e in env.client.get(path, headers=env.headers).json()]
    assert sorted(names) == ["Dirigentenkurs", "Erste Hilfe"]
    assert env.client.delete(f"{path}/{entry['id']}", headers=env.headers).status_code == 204
    assert [e["name"] for e in env.client.get(path, headers=env.headers).json()] == [
        "Dirigentenkurs"
    ]
    events = env.db.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == anna.id).order_by(ObjectEvent.seq)
    ).all()
    texts = [e.data["qualifications"] for e in events if "qualifications" in e.data]
    assert texts[0][0] is None and "Erste Hilfe" in texts[0][1]
    assert texts[-1][1] is None


def test_wrong_days_are_refused(env: Env) -> None:
    """A day in the future, an end before the start and a missing day change nothing."""
    anna = env.person("1", "Anna", "Treu")
    path = f"{PEOPLE}/{anna.id}/qualifications"
    first = kind(env, "Erste Hilfe")

    assert enter(env, anna, "Erste Hilfe", today() + timedelta(days=2), None).status_code == 422
    assert enter(env, anna, "Erste Hilfe", date(2020, 5, 5), date(2020, 5, 4)).status_code == 422
    assert (
        env.client.post(
            path, json={"kind_value_id": str(first.id)}, headers=env.headers
        ).status_code
        == 422
    )
    assert env.db.scalars(select(RegisterPersonQualification)).all() == []
    ok = enter(env, anna, "Erste Hilfe", date(2020, 5, 5), None).json()
    assert (
        env.client.patch(
            f"{path}/{ok['id']}", json={"valid_to": "2019-01-01"}, headers=env.headers
        ).status_code
        == 422
    )


def test_states_follow_the_end_and_a_renewal_replaces_the_old_entry(env: Env) -> None:
    """States: valid, expiring (60 days), expired; a renewal makes the old entry superseded."""
    anna = env.person("1", "Anna", "Treu")
    first_aid = "Erste Hilfe"
    old = enter(env, anna, first_aid, date(2018, 1, 1), today() - timedelta(days=5)).json()
    assert old["state"] == "expired" and old["days_left"] == -5
    soon = enter(
        env, anna, "Jugendleiterkarte", date(2023, 1, 1), today() + timedelta(days=60)
    ).json()
    far = enter(env, anna, "Dirigentenkurs", date(2023, 1, 1), today() + timedelta(days=61)).json()
    assert soon["state"] == "expiring" and far["state"] == "valid"

    renewed = enter(
        env, anna, first_aid, today() - timedelta(days=1), today() + timedelta(days=900)
    )
    assert renewed.json()["state"] == "valid"
    by_id = {
        e["id"]: e
        for e in env.client.get(f"{PEOPLE}/{anna.id}/qualifications", headers=env.headers).json()
    }
    assert by_id[old["id"]]["state"] == "superseded"
    assert [
        r["state"] for r in env.client.get(OVERVIEW, headers=env.headers).json()["items"]
    ].count("expired") == 0


def test_the_overview_filters_and_leaves_out_people_who_left(env: Env) -> None:
    """Filter by qualification, state and name; the warnings skip people who left or died."""
    anna = env.person("1", "Anna", "Treu")
    berta = env.person("2", "Berta", "Still")
    carl = env.person("3", "Carl", "Fort")
    for person in (anna, berta):
        status(env, person, "Aktiv")
    status(env, carl, "Ausgetreten")
    enter(env, anna, "Erste Hilfe", date(2020, 1, 1), today() + timedelta(days=20))
    enter(env, berta, "Erste Hilfe", date(2020, 1, 1), today() - timedelta(days=3))
    enter(env, carl, "Erste Hilfe", date(2020, 1, 1), today() + timedelta(days=5))
    enter(env, anna, "Dirigentenkurs", date(2015, 1, 1), None)

    everything = env.client.get(OVERVIEW, headers=env.headers).json()["items"]
    assert [r["person_name"] for r in everything][:3] == ["Berta Still", "Carl Fort", "Anna Treu"]
    assert everything[-1]["valid_to"] is None
    expiring = env.client.get(OVERVIEW, params={"state": "expiring"}, headers=env.headers).json()[
        "items"
    ]
    assert [r["person_name"] for r in expiring] == ["Anna Treu"]
    expired = env.client.get(OVERVIEW, params={"state": "expired"}, headers=env.headers).json()[
        "items"
    ]
    assert [r["person_name"] for r in expired] == ["Berta Still"]
    only = env.client.get(
        OVERVIEW, params={"kind_value_id": str(kind(env, "Dirigentenkurs").id)}, headers=env.headers
    ).json()["items"]
    assert [r["name"] for r in only] == ["Dirigentenkurs"]
    named = env.client.get(OVERVIEW, params={"q": "still"}, headers=env.headers).json()["items"]
    assert [r["member_number"] for r in named] == ["2"]
    assert (
        env.client.get(OVERVIEW, params={"state": "gone"}, headers=env.headers).status_code == 422
    )

    soon = qualifications.expiring_soon(env.db, env.group.account_id, 30)
    assert [(r.person.last_name, r.days_left) for r in soon] == [("Treu", 20)]
    assert qualifications.expiring_soon(env.db, env.group.account_id, 10) == []


def test_the_proof_is_stored_booked_downloaded_and_removed_with_the_entry(
    env: Env, settings
) -> None:
    """Upload replaces, the counter follows, delete and person deletion take the file away."""
    anna = env.person("1", "Anna", "Treu")
    entry = enter(env, anna, "Erste Hilfe", date(2022, 3, 3), None).json()
    url = f"{PEOPLE}/{anna.id}/qualifications/{entry['id']}/proof"
    assert env.client.get(url, headers=env.headers).status_code == 404
    before = current(env.db, env.group.account_id, QuotaMetric.STORAGE)

    sent = env.client.post(
        url, files={"file": ("kurs.pdf", pdf_bytes(), "application/pdf")}, headers=env.headers
    )

    assert sent.status_code == 201
    assert sent.json()["has_proof"] and sent.json()["proof_name"] == "kurs.pdf"
    stored = env.db.scalars(select(RegisterPersonQualification)).one()
    key = stored.proof_key
    assert key.startswith(f"accounts/{env.group.account_id}/register/{anna.id}/qualifications/")
    assert file_store(settings).size(key)
    assert (
        current(env.db, env.group.account_id, QuotaMetric.STORAGE) - before
        == (stored.proof_size_bytes)
        > 0
    )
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
        url, files={"file": ("kurs.pdf", pdf_bytes(), "application/pdf")}, headers=env.headers
    )
    env.db.expire_all()
    key = env.db.scalars(select(RegisterPersonQualification)).one().proof_key
    assert env.client.delete(f"{PEOPLE}/{anna.id}", headers=env.headers).status_code == 204
    assert file_store(settings).size(key) is None
    assert current(env.db, env.group.account_id, QuotaMetric.STORAGE) == before


def test_a_qualification_in_use_cannot_be_deleted_only_archived(env: Env) -> None:
    """The value list counts the entries; an archived qualification is no longer offered."""
    anna = env.person("1", "Anna", "Treu")
    first_aid = kind(env, "Erste Hilfe")
    enter(env, anna, "Erste Hilfe", date(2022, 3, 3), None)
    values = env.client.get(
        "/api/v1/g/beispiel/register/values", params={"kind": "qualification"}, headers=env.headers
    ).json()
    assert {v["name"]: v["usage"] for v in values}["Erste Hilfe"] == 1

    env.give(BOARD_KEY)
    base = "/api/v1/g/beispiel/register/values"
    assert env.client.delete(f"{base}/{first_aid.id}", headers=env.headers).status_code == 409
    assert (
        env.client.patch(
            f"{base}/{first_aid.id}", json={"archived": True}, headers=env.headers
        ).status_code
        == 200
    )
    assert enter(env, anna, "Erste Hilfe", date(2023, 3, 3), None).status_code == 409


def test_teacher_data_hourly_rate_needs_the_fees_right_and_stays_out_of_the_history(
    env: Env,
) -> None:
    """The keeper sets instruments and hours; the rate needs the board role and is never logged."""
    anna = env.person("1", "Anna", "Treu")
    path = f"{PEOPLE}/{anna.id}/teacher"
    empty = env.client.get(path, headers=env.headers).json()
    assert empty["exists"] is False and empty["students"] is None and empty["instruments"] is None

    saved = env.client.patch(
        path,
        json={"instruments": "Trompete", "students": 7, "weekly_hours": "5.5"},
        headers=env.headers,
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["exists"] and body["students"] == 7 and body["weekly_hours"] in ("5.5", "5.50")
    assert body["hourly_rate"] is None and body["hourly_rate_visible"] is False
    refused = env.client.patch(path, json={"hourly_rate": "30.00"}, headers=env.headers)
    assert refused.status_code == 403
    assert env.db.get(RegisterTeacher, anna.id).hourly_rate is None

    env.give(BOARD_KEY)
    rated = env.client.patch(path, json={"hourly_rate": "32.50"}, headers=env.headers).json()
    assert rated["hourly_rate"] == "32.50" and rated["hourly_rate_visible"] is True
    assert env.client.patch(path, json={"students": -1}, headers=env.headers).status_code == 422
    assert (
        env.client.patch(path, json={"hourly_rate": "1.234"}, headers=env.headers).status_code
        == 422
    )
    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == anna.id)).all()
    logged = str([e.data for e in events if "teacher" in e.data])
    assert (
        "Trompete" in logged
        and "Stundensatz geändert" in logged
        and "32" not in without_ids(logged)
    )

    env.give("mitglieder")
    assert env.client.get(path, headers=env.headers).json()["hourly_rate"] is None
    assert env.client.delete(path, headers=env.headers).status_code == 403
    assert env.db.get(RegisterTeacher, anna.id) is not None
    env.give(BOARD_KEY)
    assert env.client.delete(path, headers=env.headers).status_code == 204
    assert env.client.delete(path, headers=env.headers).status_code == 404
    assert env.client.get(path, headers=env.headers).json()["exists"] is False


def test_rights_a_reader_reads_only_and_another_club_is_not_found(env: Env) -> None:
    """Readers list and download, changes need the right; foreign people and values are 404."""
    anna = env.person("1", "Anna", "Treu")
    foreign_person = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    foreign_kind = RegisterValue(
        account_id=env.foreign.account_id, kind=ValueKind.QUALIFICATION, name="Fremder Kurs"
    )
    env.db.add_all([foreign_person, foreign_kind])
    env.db.commit()
    own = enter(env, anna, "Erste Hilfe", date(2022, 3, 3), None).json()

    assert enter(env, foreign_person, "Erste Hilfe", date(2022, 3, 3), None).status_code == 404
    assert (
        env.client.post(
            f"{PEOPLE}/{anna.id}/qualifications",
            json={"kind_value_id": str(foreign_kind.id), "obtained_on": "2022-03-03"},
            headers=env.headers,
        ).status_code
        == 404
    )
    assert (
        env.client.get(
            f"{PEOPLE}/{foreign_person.id}/qualifications", headers=env.headers
        ).status_code
        == 404
    )
    assert (
        env.client.get(f"{PEOPLE}/{foreign_person.id}/teacher", headers=env.headers).status_code
        == 404
    )
    assert (
        env.client.get(
            OVERVIEW, params={"kind_value_id": str(foreign_kind.id)}, headers=env.headers
        ).status_code
        == 404
    )

    env.give(COMMITTEE_KEY)
    assert env.client.get(OVERVIEW, headers=env.headers).status_code == 200
    assert (
        env.client.get(f"{PEOPLE}/{anna.id}/qualifications", headers=env.headers).status_code == 200
    )
    assert env.client.get(f"{PEOPLE}/{anna.id}/teacher", headers=env.headers).status_code == 200
    assert enter(env, anna, "Erste Hilfe", date(2023, 3, 3), None).status_code == 403
    assert (
        env.client.delete(
            f"{PEOPLE}/{anna.id}/qualifications/{own['id']}", headers=env.headers
        ).status_code
        == 403
    )
    assert (
        env.client.patch(
            f"{PEOPLE}/{anna.id}/teacher", json={"students": 3}, headers=env.headers
        ).status_code
        == 403
    )
    env.give(None)
    assert env.client.get(OVERVIEW, headers=env.headers).status_code == 403


def test_the_export_holds_the_qualifications_but_not_the_hourly_rate(env: Env) -> None:
    """The tables carry names, days and whether a proof is stored; the rate stays out."""
    anna = env.person("1", "Anna", "Treu")
    enter(env, anna, "Erste Hilfe", date(2022, 3, 3), date(2024, 3, 3))
    env.give(BOARD_KEY)
    env.client.patch(
        f"{PEOPLE}/{anna.id}/teacher",
        json={"instruments": "Horn", "hourly_rate": "40.00", "weekly_hours": "3"},
        headers=env.headers,
    )

    tables = {t.name: t for t in register_tables(env.db, env.group).tables}

    row = tables["register_qualifications"].rows[0]
    assert row["person_name"] == "Anna Treu" and row["kind_name"] == "Erste Hilfe"
    assert row["obtained_on"] == date(2022, 3, 3) and row["valid_to"] == date(2024, 3, 3)
    assert row["has_proof"] is False
    teacher = tables["register_teachers"].rows[0]
    assert teacher["instruments"] == "Horn" and teacher["weekly_hours"] in ("3", "3.00")
    assert "hourly_rate" not in teacher
