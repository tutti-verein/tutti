# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the import of members from lists of another program (#722): API and what is written.

The files have the structure of the lists of Commusic (Windows-1252, commas, ``TT.MM.JJJJ``, an
empty last line, spaces at the end of names and before the postal code, first and last name in
changing order). All people, numbers and addresses are invented. The pages have their own file,
``test_register_import_pages.py``.
"""

# ruff: noqa: F811
import io
import json
import zipfile
from datetime import date
from typing import Any

import httpx2
import openpyxl
import pytest
from PIL import Image
from sqlalchemy import func, select

from tests.test_register_people_api import PEOPLE, Env, env, ids  # noqa: F401
from tutti.groups.roles import standard_role
from tutti.models import (
    Instrument,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterImportMatch,
    RegisterInstrument,
    RegisterPerson,
    RegisterPersonQualification,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder.register_import import merging, service
from tutti.table_import import Sheet, parse_workbook

BASE = "/api/v1/g/beispiel/register/import"

LISTS = {
    "Aktive Mitglieder.csv": """Lfd. Nr.,Vorname,Name,Aktiv seit,Geburtsdatum,Alter,Instrument
1,Anna ,Beispiel,01.09.1998,01.02.1985,41,Trompete / Flügelhorn
2,Jörg,Straßer,01.01.2005,03.04.1990,36,Tuba
3,Max,Muster,01.05.2010,05.05.1999,27,Dirigent
""",
    "Ehrenmitglieder.csv": """Lfd. Nr.,Name,Vorname,Ehrenmitglied seit,Geburtsdatum,Alter,Instrument
1,Beispiel,Anna,01.01.2020,01.02.1985,41,Trompete
""",
    "Fördernde Mitglieder.csv": """Lfd. Nr.,Vorname,Name,Fördernd seit,Geburtsdatum,Alter,Instrument
1,Gerda,Gönner,01.01.2000,07.07.1950,76,
""",
    "Funktionsträger.csv": "offizielle Verbandsbezeichnung,eigene Bezeichnung,"
    """Name,Vorname,Straße,PLZ,Ort
1. Vorsitzender,Vorstand Verwaltung,Beispiel ,Anna,Hauptstraße 1 , 12345,Beispielstadt
Notenwart,Archiv,Straßer,Jörg,Am Bach 2, 12345,Beispielstadt
""",
    "Mitglieder nach Bereichen.csv": """Nummer,Vorname,Name,Stammorchester,Jugendkapelle
12,Anna,Beispiel,01.09.1998,
13,Jörg,Straßer,01.01.2005,
14,Max,Muster,,01.05.2010
15,Gerda,Gönner,,
16,Otto,Früher,,

""",
}
# What the user has to say about them: the club does not know these areas and functions yet
CHOSEN: dict[str, Any] = {
    "columns": {
        "Mitglieder nach Bereichen": {
            "0": "number",
            "1": "first_name",
            "2": "last_name",
            "3": "area_since",
            "4": "area_since",
        }
    },
    "values": [
        {"kind": kind, "source": source, "target": "new"}
        for kind, source in (
            ("area", "Stammorchester"),
            ("area", "Jugendkapelle"),
            ("function", "Vorstand Verwaltung"),
            ("function", "Archiv"),
        )
    ],
}


def files_of(lists: dict[str, str]) -> list[tuple[str, tuple[str, bytes, str]]]:
    """Builds the upload of several lists.

    :param lists: Text by file name.
    :return: The files as Commusic writes them.
    """
    return [
        ("files", (name, text.replace("\n", "\r\n").encode("cp1252"), "text/csv"))
        for name, text in lists.items()
    ]


def send(
    env: Env, step: str, lists: dict[str, str] | None = None, **options: Any
) -> httpx2.Response:
    """Sends lists to a step of the import.

    :param env: The test world.
    :param step: ``analyze`` or ``apply``.
    :param lists: The lists, ``LISTS`` without.
    :param options: Choices of the client.
    :return: The answer.
    """
    return env.client.post(
        f"{BASE}/{step}",
        files=files_of(LISTS if lists is None else lists),
        data={"options": json.dumps(options)} if options else {},
        headers=env.headers,
    )


def run(env: Env, step: str, lists: dict[str, str] | None = None, **options: Any) -> dict:
    """Sends lists to a step of the import that has to work.

    :param env: The test world.
    :param step: ``analyze`` or ``apply``.
    :param lists: The lists, ``LISTS`` without.
    :param options: Choices of the client.
    :return: The report.
    """
    response = send(env, step, lists, **options)
    assert response.status_code == 200, response.text
    env.db.expire_all()
    return response.json()


def stored(env: Env, number: str) -> RegisterPerson:
    """Loads a person of the club.

    :param env: The test world.
    :param number: Member number.
    :return: The person.
    """
    return env.db.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == env.group.account_id,
            RegisterPerson.member_number == number,
        )
    ).one()


def periods(env: Env, model: type, person: RegisterPerson) -> dict[str, date | None]:
    """Lists the running entries of a person.

    :param env: The test world.
    :param model: The table of the periods.
    :param person: The person.
    :return: First day by the name of the value.
    """
    return {
        name: since
        for name, since in env.db.execute(
            select(RegisterValue.name, model.valid_from)
            .join(RegisterValue, RegisterValue.id == model.value_id)
            .where(model.person_id == person.id, model.valid_to.is_(None))
        )
    }


def instruments(env: Env, person: RegisterPerson) -> list[str]:
    """Lists the instruments of a person.

    :param env: The test world.
    :param person: The person.
    :return: Their names.
    """
    return sorted(
        env.db.scalars(
            select(Instrument.name)
            .join(RegisterInstrument, RegisterInstrument.instrument_id == Instrument.id)
            .where(RegisterInstrument.person_id == person.id)
        )
    )


def test_analyze_writes_nothing(env: Env) -> None:
    """The check names what would happen and leaves the card index as it is."""
    values = env.db.scalar(select(func.count()).select_from(RegisterValue))
    report = run(env, "analyze")
    assert report["outcome"] is None
    assert report["importable"] == 5
    assert not report["questions"]
    assert env.db.scalar(select(func.count()).select_from(RegisterPerson)) == 0
    assert env.db.scalar(select(func.count()).select_from(RegisterValue)) == values
    assert env.db.scalar(select(func.count()).select_from(RegisterImportMatch)) == 0


def test_one_person_per_member_with_everything_the_lists_say(env: Env) -> None:
    """Five lists become five people with status, areas, functions, instruments and address."""
    report = run(env, "apply", **CHOSEN)
    assert report["outcome"]["created"] == 5
    assert report["outcome"]["problems"] == []
    people = env.client.get(PEOPLE, headers=env.headers).json()
    assert {"12", "13", "14", "15"} <= set(ids(people))

    anna = stored(env, "12")
    assert (anna.first_name, anna.last_name) == ("Anna", "Beispiel")
    assert anna.birth_date == date(1985, 2, 1)
    assert (anna.street, anna.postal_code, anna.city) == ("Hauptstraße 1", "12345", "Beispielstadt")
    status = periods(env, RegisterStatusPeriod, anna)
    assert date(1998, 9, 1) in status.values() and date(2020, 1, 1) in status.values()
    assert periods(env, RegisterAreaPeriod, anna) == {"Stammorchester": date(1998, 9, 1)}
    assert periods(env, RegisterFunctionPeriod, anna) == {"Vorstand Verwaltung": None}
    assert instruments(env, anna) == ["Flügelhorn", "Trompete"]

    joerg = stored(env, "13")
    assert joerg.last_name == "Straßer"
    assert periods(env, RegisterFunctionPeriod, joerg) == {"Archiv": None}
    office = env.value(ValueKind.FUNCTION, "Vorstand Verwaltung")
    assert office.association_name == "1. Vorsitzender"


def test_a_second_import_changes_nothing(env: Env) -> None:
    """The same lists find the same people and values again."""
    run(env, "apply", **CHOSEN)
    again = run(env, "analyze")
    assert again["importable"] == 0
    assert {person["action"] for person in again["people"]} == {"unchanged"}
    assert all(value["target"] not in ("new",) for value in again["values"])
    report = run(env, "apply")
    assert (report["outcome"]["created"], report["outcome"]["updated"]) == (0, 0)
    assert env.db.scalar(select(func.count()).select_from(RegisterPerson)) == 5


def person_of(report: dict, name: str) -> dict:
    """Finds a person of a report.

    :param report: The report.
    :param name: Beginning of the last name.
    :return: The person.
    """
    return next(p for p in report["people"] if p["label"].startswith(name))


def test_the_names_of_the_club_are_asked_and_never_created_unasked(env: Env) -> None:
    """Without a choice unknown areas and functions stay out, and the report says so at the top."""
    report = run(env, "apply")
    assert report["outcome"]["values"] == 0
    assert report["sheets"][4]["unused"] == ["Stammorchester", "Jugendkapelle"]
    open_names = {v["source"]: v["note"] for v in report["values"] if v["target"] == ""}
    assert set(open_names) == {"Vorstand Verwaltung", "Archiv", "Dirigent"}
    assert all("Ordne es zu" in note for note in open_names.values())
    # Columns chosen by the user are asked for their names just the same
    report = run(env, "analyze", columns=CHOSEN["columns"])
    assert {v["target"] for v in report["values"] if v["kind"] == "area"} == {""}


def test_an_empty_cell_makes_nobody_a_leaver(env: Env) -> None:
    """Without a word about a status people come in without one, told in the report."""
    report = run(env, "apply")
    otto = person_of(report, "Früher")
    assert otto["entries"] == [] and "Kein Status" in " ".join(otto["warnings"])
    assert periods(env, RegisterStatusPeriod, stored(env, "16")) == {}
    assert not any("Kein Status" in " ".join(p["warnings"]) for p in report["people"][:1])


def test_one_question_gives_the_people_without_a_word_a_status(env: Env) -> None:
    """The user answers it for all of them at once; the next import asks again."""
    report = run(env, "analyze")
    question = next(v for v in report["values"] if v["source"] == "")
    assert (question["kind"], question["target"], question["rows"]) == ("status", "skip", 1)
    assert question["note"] == ""

    left = env.value(ValueKind.STATUS, "Ausgetreten")
    answer = [{"kind": "status", "source": "", "target": str(left.id)}]
    report = run(env, "apply", values=answer)
    assert person_of(report, "Früher")["warnings"] == []
    period = env.db.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == stored(env, "16").id)
    ).one()
    assert period.value_id == left.id and period.valid_from is None
    assert not any(
        "Ausgetreten" in periods(env, RegisterStatusPeriod, stored(env, n)) for n in ("12", "15")
    )
    other = {"Liste.csv": "Nummer,Vorname,Name\n30,Clara,Probe\n"}
    assert run(env, "analyze", other)["values"][0]["target"] == "skip"


def test_a_person_can_be_left_out(env: Env) -> None:
    """The others are imported."""
    key = person_of(run(env, "analyze"), "Früher")["key"]
    assert run(env, "apply", left_out=[key])["outcome"]["created"] == 4


SAME_NAMES = {
    "Bereiche.csv": """Nummer,Vorname,Name,Förderverein
21,Eva,Doppelt,01.01.2001
22,Eva,Doppelt,01.01.2002
""",
    "Fördernde.csv": """Lfd. Nr.,Vorname,Name,Fördernd seit,Geburtsdatum,Alter,Instrument
1,Eva,Doppelt,01.01.2003,01.01.1970,56,
""",
}


def test_two_people_of_one_name_are_offered_and_never_merged(env: Env) -> None:
    """The row without a number waits for a choice; the choice is remembered for the next time."""
    report = run(env, "analyze", SAME_NAMES)
    question = report["questions"][0]
    assert len(report["questions"]) == 1 and question["decision"] == ""
    assert len(question["candidates"]) == 2
    assert "Eva" in question["name"]

    second = next(c for c in question["candidates"] if "22" in c["label"])
    run(env, "apply", SAME_NAMES, people={question["key"]: second["key"]})
    assert stored(env, "21").birth_date is None
    assert stored(env, "22").birth_date == date(1970, 1, 1)
    assert date(2003, 1, 1) in periods(env, RegisterStatusPeriod, stored(env, "22")).values()

    again = run(env, "analyze", SAME_NAMES)
    assert again["importable"] == 0
    assert [q["decision"] for q in again["questions"]] in ([], [f"p:{stored(env, '22').id}"])


def test_an_open_question_leaves_only_its_row_out(env: Env) -> None:
    """The rest is imported."""
    report = run(env, "apply", SAME_NAMES)
    assert report["outcome"]["created"] == 2
    assert stored(env, "22").birth_date is None


def test_another_spelling_is_asked_and_not_merged(env: Env) -> None:
    """A name with "ss" instead of "ß" may be the same person, nobody decides that but the user."""
    env.person("13", "Jörg", "Straßer")
    lists = {
        "Aktive.csv": "Lfd. Nr.,Vorname,Name,Aktiv seit,Geburtsdatum\n"
        "1,Jörg,Strasser,01.01.2005,03.04.1990\n"
    }
    question = run(env, "analyze", lists)["questions"][0]
    assert [c["label"][:8] for c in question["candidates"]] == ["Straßer,"]
    new = run(env, "apply", lists, people={question["key"]: "new"})
    assert new["outcome"]["created"] == 1


def test_faulty_rows_are_reported_and_stop_nothing(env: Env) -> None:
    """A row without a name is left out, a day that is none is named, the person comes in."""
    lists = {
        "Aktive.csv": "Lfd. Nr.,Vorname,Name,Aktiv seit,Geburtsdatum\n"
        "1,,,01.01.2005,03.04.1990\n"
        "2,Anna,Beispiel,31.02.2005,irgendwann\n"
    }
    report = run(env, "apply", lists)
    assert len(report["dropped"]) == 1
    assert report["outcome"]["created"] == 1
    warnings = " ".join(report["people"][0]["warnings"])
    assert "31.02.2005" in warnings and "irgendwann" in warnings


def test_existing_data_win_unless_the_user_says_otherwise(env: Env) -> None:
    """Empty fields are filled, a different one is only named until ``overwrite`` is set."""
    env.person("12", "Anna", "Beispiel", city="Musterhausen")
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Straße,PLZ,Ort\n"
        "12,Anna,Beispiel,Hauptstraße 1,12345,Beispielstadt\n"
    }
    report = run(env, "apply", lists)
    assert any("Musterhausen" in text for text in report["people"][0]["warnings"])
    assert (stored(env, "12").street, stored(env, "12").city) == ("Hauptstraße 1", "Musterhausen")
    changed = run(env, "apply", lists, overwrite=True)
    assert changed["people"][0]["changes"] == {"Ort": ["Musterhausen", "Beispielstadt"]}
    assert stored(env, "12").city == "Beispielstadt"


def test_a_period_that_was_ended_does_not_come_back(env: Env) -> None:
    """What somebody ended in Tutti stays ended although an old list still names it."""
    run(env, "apply", **CHOSEN)
    anna = stored(env, "12")
    row = env.db.scalars(
        select(RegisterAreaPeriod).where(RegisterAreaPeriod.person_id == anna.id)
    ).one()
    row.valid_to = date(2025, 12, 31)
    env.db.commit()
    assert run(env, "analyze")["importable"] == 0


def test_an_erased_person_does_not_come_back(env: Env) -> None:
    """The row of somebody whose data were deleted is left out with the reason."""
    run(env, "apply")
    otto = stored(env, "16")
    otto.erased_on = date(2026, 1, 1)
    env.db.commit()
    report = run(env, "apply")
    assert any("gelöscht" in row["reason"] for row in report["dropped"])
    assert report["outcome"]["created"] == 0
    assert stored(env, "16").street == ""


ACTIVE = "Lfd. Nr.,Vorname,Name,Aktiv seit,Geburtsdatum\n"
AREAS = "Nummer,Vorname,Name,Förderverein\n"


def count(env: Env) -> int:
    """Counts the people of the club.

    :param env: The test world.
    :return: The number, erased ones included.
    """
    return env.db.scalar(
        select(func.count())
        .select_from(RegisterPerson)
        .where(RegisterPerson.account_id == env.group.account_id)
    )


def test_an_erased_person_is_known_by_name_too(env: Env) -> None:
    """A list without numbers must not bring erased people back unasked; a namesake may come."""
    otto = env.person("16", "Otto", "Früher")
    otto.erased_on = date(2026, 1, 1)
    env.db.commit()
    lists = {"Aktive.csv": f"{ACTIVE}1,Otto,Früher,01.01.2005,03.04.1990\n"}
    report = run(env, "apply", lists)
    assert "gelöscht" in report["questions"][0]["reason"] and count(env) == 1
    # A list with the number settles it for the others
    both = {**lists, "Bereiche.csv": f"{AREAS}16,Otto,Früher,01.01.2001\n"}
    report = run(env, "analyze", both)
    assert report["questions"] == [] and len(report["dropped"]) == 2
    key = run(env, "analyze", lists)["questions"][0]["key"]
    run(env, "apply", lists, people={key: "new"})
    assert stored(env, "17").birth_date == date(1990, 4, 3)
    assert stored(env, "16").birth_date is None


def test_the_number_of_an_erased_person_is_not_given_again(env: Env) -> None:
    """Somebody else with that number is asked for and gets the next free one."""
    otto = env.person("16", "Otto", "Früher")
    otto.erased_on = date(2026, 1, 1)
    env.db.commit()
    lists = {"Bereiche.csv": f"{AREAS}16,Clara,Probe,01.01.2001\n"}
    question = run(env, "analyze", lists)["questions"][0]
    assert question["candidates"] == []
    report = run(env, "apply", lists, people={question["key"]: "new"})
    assert any("16" in text for text in report["people"][0]["warnings"])
    assert stored(env, "17").last_name == "Probe"


def test_a_member_with_another_number_is_asked_for(env: Env) -> None:
    """Members taken over from a group have numbers from 1 on and no birth date."""
    env.person("1", "Anna", "Beispiel")
    lists = {
        "Bereiche.csv": f"{AREAS}12,Anna,Beispiel,01.09.1998\n",
        "Aktive.csv": f"{ACTIVE}1,Anna,Beispiel,01.09.1998,01.02.1985\n",
    }
    report = run(env, "apply", lists)
    # The row without a number waits for the answer to the other one
    assert len(report["questions"]) == 1 and "noch eine Frage" in report["dropped"][0]["reason"]
    assert count(env) == 1 and stored(env, "1").birth_date is None

    question = report["questions"][0]
    chosen = {question["key"]: question["candidates"][0]["key"]}
    report = run(env, "apply", lists, people=chosen)
    assert count(env) == 1 and report["dropped"] == []
    assert stored(env, "1").birth_date == date(1985, 2, 1)
    assert run(env, "analyze", lists)["importable"] == 0
    run(env, "apply", lists, people=chosen, overwrite=True)
    assert stored(env, "12").birth_date == date(1985, 2, 1)


def test_a_similar_name_with_another_birth_date_is_no_match(env: Env) -> None:
    """The same number and nearly the same name, but born on another day: nobody is overwritten."""
    env.person("12", "Jana", "Muster", birth_date=date(1990, 1, 1))
    lists = {"Liste.csv": "Nummer,Vorname,Name,Geburtsdatum\n12,Jona,Muster,02.02.1995\n"}
    report = run(env, "apply", lists, overwrite=True)
    assert len(report["questions"]) == 1
    assert (stored(env, "12").first_name, stored(env, "12").birth_date.year) == ("Jana", 1990)


def test_a_number_of_somebody_else_offers_the_right_person(env: Env) -> None:
    """The person of that name comes first; as a new one she gets a free number, with a note."""
    env.person("1", "Anna", "Beispiel")
    env.person("2", "Bernd", "Muster")
    lists = {
        "Bereiche.csv": f"{AREAS}2,Anna,Beispiel,01.09.1998\n",
        "Weitere.csv": "Nummer,Vorname,Name,Ort\n2,Anna,Beispiel,Beispielstadt\n",
    }
    question = run(env, "analyze", lists)["questions"][0]
    assert ["Beispiel" in c["label"] for c in question["candidates"]] == [True, False]
    chosen = question["candidates"][0]["key"]
    run(env, "apply", lists, people={question["key"]: chosen}, overwrite=True)
    # Both lists name number 2, one answer is enough; the number stays with its owner
    assert stored(env, "1").city == "Beispielstadt" and stored(env, "2").city == ""

    other = {"Bereiche.csv": f"{AREAS}2,Clara,Probe,01.09.1998\n"}
    question = run(env, "analyze", other)["questions"][0]
    report = run(env, "apply", other, people={question["key"]: "new"})
    assert any("nächste freie" in text for text in report["people"][0]["warnings"])
    assert stored(env, "3").last_name == "Probe"


def test_father_and_son_in_one_list_stay_two_people(env: Env) -> None:
    """A list that names the area in a column still has one line per person."""
    lists = {
        "Liste.csv": "Vorname,Name,Bereich\nHans,Doppelt,Stammorchester\n"
        "Hans,Doppelt,Jugendkapelle\n"
    }
    report = run(env, "apply", lists)
    assert len(report["questions"]) == 1 and report["outcome"]["created"] == 1
    run(env, "apply", lists, people={report["questions"][0]["key"]: "new"})
    born = {
        "Liste.csv": "Vorname,Name,Geburtsdatum,Bereich\n"
        "Eva,Probe,01.02.1990,Stammorchester\nEva,Probe,01.02.1990,Jugendkapelle\n"
    }
    assert run(env, "analyze", born)["questions"] == []


def test_an_end_alone_is_a_word_about_the_person(env: Env) -> None:
    """Who is known to have been active until 2010 is not asked for with the others."""
    lists = {"A.csv": "Nummer,Vorname,Name,Aktiv bis\n12,Anna,Beispiel,31.12.2010\n"}
    report = run(env, "analyze", lists)
    assert report["values"] == [] and report["people"][0]["entries"] == []


def test_a_name_left_out_is_not_a_person_without_a_word(env: Env) -> None:
    """Who has a status or an area in a list is not asked for with the others."""
    lists = {"Bereiche.csv": f"{AREAS}12,Anna,Beispiel,01.09.1998\n"}
    skip = [{"kind": "area", "source": "Förderverein", "target": "skip"}]
    report = run(env, "analyze", lists, values=skip)
    assert [v["source"] for v in report["values"]] == ["Förderverein"]
    assert "Kein Status" in " ".join(report["people"][0]["warnings"])


def test_an_open_question_is_told_at_the_people_it_may_be_about(env: Env) -> None:
    """The row that waits may hold the status of the person."""
    lists = {
        "Bereiche.csv": f"{AREAS}21,Eva,Doppelt,\n22,Eva,Doppelt,\n",
        "Fördernde.csv": SAME_NAMES["Fördernde.csv"],
    }
    report = run(env, "analyze", lists)
    assert all("offene Frage" in " ".join(p["warnings"]) for p in report["people"])
    assert "" not in {v["source"] for v in report["values"]}


def test_an_old_list_ends_no_running_membership(env: Env) -> None:
    """ "Ausgetreten" ends everything that runs, so it needs the consent to overwrite."""
    run(env, "apply", **CHOSEN)
    lists = {"Liste.csv": "Nummer,Vorname,Name,Ausgetreten seit\n12,Anna,Beispiel,01.01.2024\n"}
    report = run(env, "analyze", lists)
    assert report["importable"] == 0
    assert "bleibt weg" in " ".join(report["people"][0]["warnings"])
    assert periods(env, RegisterAreaPeriod, stored(env, "12"))
    report = run(env, "apply", lists, overwrite=True)
    assert "beendet alles" in " ".join(report["people"][0]["warnings"])
    assert periods(env, RegisterAreaPeriod, stored(env, "12")) == {}


def test_a_leaving_without_a_day_never_ends_a_running_membership(env: Env) -> None:
    """The rules would refuse it while writing, so the report says it before."""
    run(env, "apply", **CHOSEN)
    lists = {"Liste.csv": "Nummer,Vorname,Name,Ausgetreten\n12,Anna,Beispiel,ja\n"}
    report = run(env, "analyze", lists, overwrite=True)
    assert report["importable"] == 0
    assert "bleibt weg" in " ".join(report["people"][0]["warnings"])


@pytest.mark.parametrize(
    ("text", "entries"),
    [
        ("Aktiv seit,Austritt\n01.01.2001,31.12.2015", ["Aktiv", "Ausgetreten"]),
        ("Aktiv seit,Austritt\n01.01.2001,2015", []),
        ("Aktiv seit,Austritt\n01.01.2001,ja", ["Ausgetreten"]),
        ("Aktiv seit,Austritt\n01.01.2001,nein", ["Aktiv"]),
        # Left before it began: the person came back
        ("Aktiv seit,Austritt\n01.01.2001,01.01.1999", ["Aktiv"]),
        ("Aktiv seit,Austritt\n01.01.2001,01.01.2001", ["Ausgetreten"]),
        ("Status,Seit,Bereich\nAusgetreten,2015,Förderverein", []),
        ("Aktiv seit,Verstorben am\n01.01.2001,01.05.2015", ["Aktiv", "Verstorben"]),
        ("Aktiv seit,Förderverein,Ausgetreten\n01.01.2001,ja,2015", []),
    ],
)
def test_who_left_comes_in_with_nothing_running(env: Env, text: str, entries: list[str]) -> None:
    """Without a day everything can end on, the rest stays out and the report says why."""
    header, line = text.split("\n")
    lists = {"Liste.csv": f"Nummer,Vorname,Name,{header}\n12,Anna,Beispiel,{line}\n"}
    report = run(env, "apply", lists)
    found = [entry.split(" seit ")[0] for entry in report["people"][0]["entries"]]
    assert found == entries
    assert report["outcome"]["problems"] == []
    assert running(env, "12") == entries[-1:]
    held = "wird nicht übernommen" in " ".join(report["people"][0]["warnings"])
    assert held == ("Aktiv" not in entries)


def running(env: Env, number: str) -> list[str]:
    """Names the statuses, areas and functions of a person that have no last day.

    :param env: The test world.
    :param number: Member number.
    :return: Their names.
    """
    models = (RegisterStatusPeriod, RegisterAreaPeriod, RegisterFunctionPeriod)
    return [name for model in models for name in periods(env, model, stored(env, number))]


def two_lists(first: str, second: str) -> dict[str, str]:
    """Builds two lists about the same person, only the first one has the number.

    :param first: Header and line of the first list without number and name.
    :param second: The same of the second one.
    :return: The lists.
    """
    (header, line), (other, cells) = first.split("\n"), second.split("\n")
    return {
        "Eins.csv": f"Nummer,Vorname,Name,{header}\n12,Anna,Beispiel,{line}\n",
        "Zwei.csv": f"Vorname,Name,{other}\nAnna,Beispiel,{cells}\n",
    }


@pytest.mark.parametrize(
    ("first", "second", "left", "told"),
    [
        (
            "Aktiv seit\n01.01.2001",
            "Status,Seit,Bis\nAktiv,01.01.2001,31.12.2010",
            [],
            "31.12.2010",
        ),
        ("Aktiv\nja", "Status,Seit,Bis\nAktiv,01.01.2001,31.12.2010", [], "31.12.2010"),
        ("Aktiv seit\n01.01.2001", "Aktiv\nnein", [], "nein"),
        ("Aktiv seit\n01.01.2001", "Aktiv bis\n31.12.2010", [], "31.12.2010"),
        ("Aktiv seit\n01.01.2001", "Aktiv seit,Bis\n,31.12.2010", [], "31.12.2010"),
        ("Aktiv seit\n01.01.2001", "Aktiv seit\n2005-2010", [], "2005-2010"),
        ("Förderverein\nja", "Austritt\nSommer 2015", [], "Sommer 2015"),
        ("Förderverein,Aktiv\nja,ja", "Förderverein\nnein", ["Aktiv"], "nein"),
        ("Aktiv seit\n01.01.2001", "Status\nausgeschieden", [], "ausgeschieden"),
        # Began for certain after the end
        ("Aktiv seit\n01.01.2015", "Status,Seit,Bis\nAktiv,01.01.2001,31.12.2010", ["Aktiv"], ""),
        ("Aktiv seit\n01.01.2001", "Austritt\n01.01.1999", ["Aktiv"], "„Ausgetreten“ bleibt weg"),
        ("Aktiv seit\n01.01.2015", "Aktiv\nnein", [], "nein"),
        # Two names of one leaving, and a leaving that is no longer known to be the last word
        ("Aktiv seit,Austritt\n01.01.2001,31.12.2015", "Ausgetreten am\n31.12.2015")
        + (["Ausgetreten"], ""),
        ("Aktiv seit,Austritt\n01.01.2001,31.12.2015", "Ausgetreten am\nSommer 2016")
        + ([], "Sommer 2016"),
        # No contradiction
        ("Aktiv seit\n01.01.2001", "Austritt\nnein", ["Aktiv"], ""),
        ("Aktiv seit\n01.01.2001", "Austritt\n31.12.2015", ["Ausgetreten"], ""),
    ],
)
def test_an_end_in_any_list_counts_for_the_person(
    env: Env, first: str, second: str, left: list[str], told: str
) -> None:
    """What is over in one list does not come in as running with another one."""
    report = run(env, "apply", two_lists(first, second))
    assert running(env, "12") == left
    assert report["outcome"]["problems"] == []
    assert told in " ".join(report["people"][0]["warnings"])


LEFT_LIST = {
    "Liste.csv": "Nummer,Vorname,Name,Aktiv seit,Austritt\n12,Anna,Beispiel,01.01.2001,31.12.2015\n"
}


@pytest.mark.parametrize("case", ["open", "skip"])
def test_a_leaving_that_is_not_taken_over_still_counts(env: Env, case: str) -> None:
    """Undecided or left out: the list says that the person left, so nothing runs on."""
    skip = [{"kind": "status", "source": "Austritt", "target": "skip"}]
    if case == "open":
        env.db.add(
            RegisterValue(
                account_id=env.group.account_id,
                kind=ValueKind.STATUS,
                name="Ausgeschlossen",
                meaning=StatusMeaning.LEFT,
            )
        )
        env.db.commit()
    report = run(env, "apply", LEFT_LIST, values=skip if case == "skip" else [])
    assert running(env, "12") == []
    warnings = " ".join(report["people"][0]["warnings"])
    assert "„Aktiv“" in warnings and "31.12.2015" in warnings


def test_who_left_in_tutti_gets_nothing_old_back(env: Env) -> None:
    """The card index knows the leaving; only what began later for certain comes in."""
    run(
        env,
        "apply",
        {"A.csv": "Nummer,Vorname,Name,Status,Seit\n12,Anna,Beispiel,Ausgetreten,31.12.2015\n"},
    )
    old = "Nummer,Vorname,Name,Aktiv seit,Förderverein,Austritt\n"
    report = run(env, "apply", {"A.csv": f"{old}12,Anna,Beispiel,01.01.2001,ja,31.12.2015\n"})
    assert running(env, "12") == ["Ausgetreten"]
    warnings = " ".join(report["people"][0]["warnings"])
    assert "„Aktiv“" in warnings and "„Förderverein“" in warnings and "in Tutti" in warnings
    run(env, "apply", {"B.csv": f"{AREAS}12,Anna,Beispiel,01.03.2020\n"})
    assert running(env, "12") == ["Ausgetreten", "Förderverein"]


def test_one_impossible_year_stops_nothing(env: Env) -> None:
    """The report names the day before anything is written, the rest comes in (#1183)."""
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Geburtsdatum,Aktiv seit,Förderverein seit,Ort\n"
        "12,Anna,Beispiel,01.02.0085,01.01.2001,05.10.3026,Beispielstadt\n"
        "13,Jörg,Straßer,03.04.1990,01.01.0005,01.01.2005,Beispielstadt\n",
        "Kurse.csv": "Nummer,Vorname,Name,Qualifikation,Seit\n"
        "13,Jörg,Straßer,D1,10.05.0026\n14,Max,Muster,D1,10.05.2016\n",
    }
    values = [{"kind": "qualification", "source": "D1", "target": "new"}]

    report = run(env, "analyze", lists, values=values)

    warnings = [" ".join(person["warnings"]) for person in report["people"]]
    assert ["„01.02.0085“" in text and "„05.10.3026“" in text for text in warnings] == [
        True,
        False,
        False,
    ]
    assert ["„01.01.0005“" in text and "„10.05.0026“" in text for text in warnings] == [
        False,
        False,
        True,
    ]
    assert [text.count("Bitte prüfe das Jahr.") for text in warnings] == [2, 0, 2]

    outcome = run(env, "apply", lists, values=values, checked=report["digest"])["outcome"]

    assert (outcome["created"], outcome["problems"]) == (3, [])
    anna, joerg = stored(env, "12"), stored(env, "13")
    assert (anna.birth_date, anna.city) == (None, "Beispielstadt")
    assert (joerg.birth_date, joerg.city) == (date(1990, 4, 3), "Beispielstadt")
    assert (running(env, "12"), running(env, "13")) == (["Aktiv"], ["Förderverein"])
    kept = select(RegisterPersonQualification.person_id, RegisterPersonQualification.obtained_on)
    assert env.db.execute(kept).all() == [(stored(env, "14").id, date(2016, 5, 10))]


def test_nothing_new_runs_beside_a_leaving_that_stays_out(env: Env) -> None:
    """Still active in Tutti: the leaving needs the consent, and with it everything ends."""
    run(env, "apply", {"A.csv": "Nummer,Vorname,Name,Aktiv seit\n12,Anna,Beispiel,01.01.2001\n"})
    lists = {
        "B.csv": "Nummer,Vorname,Name,Förderverein,Austritt\n"
        "12,Anna,Beispiel,01.01.2001,31.12.2015\n"
    }
    report = run(env, "apply", lists)
    assert running(env, "12") == ["Aktiv"]
    warnings = " ".join(report["people"][0]["warnings"])
    assert "bleibt weg" in warnings and "„Förderverein“" in warnings
    report = run(env, "apply", lists, overwrite=True)
    assert running(env, "12") == ["Ausgetreten"] and report["outcome"]["problems"] == []


def test_an_ended_function_that_began_again_comes_in(env: Env) -> None:
    """Each line of a list of offices counts on its own."""
    lists = {
        "A.csv": "Nummer,Vorname,Name,Funktion,Von,Bis\n"
        "12,Anna,Beispiel,Kassier,01.01.2005,31.12.2010\n"
        "12,Anna,Beispiel,Kassier,01.01.2015,\n"
    }
    new = [{"kind": "function", "source": "Kassier", "target": "new"}]
    run(env, "apply", lists, values=new)
    assert periods(env, RegisterFunctionPeriod, stored(env, "12")) == {"Kassier": date(2015, 1, 1)}


def test_several_days_of_one_value_are_told(env: Env) -> None:
    """The earliest one comes in; the others, also one that Tutti does not have, are named."""
    head = "Nummer,Vorname,Name,Lehrgang,Seit\n"
    first, second = (f"12,Anna,Beispiel,Erste Hilfe,01.01.{year}\n" for year in (2010, 2024))
    report = run(env, "apply", {"A.csv": head + first + second})
    assert entries_of(report) == {"Beispiel": ["Erste Hilfe seit 01.01.2010"]}
    assert "01.01.2024" in " ".join(report["people"][0]["warnings"])
    report = run(env, "analyze", {"A.csv": head + second})
    assert report["importable"] == 0
    assert "01.01.2024" in " ".join(report["people"][0]["warnings"])
    assert run(env, "analyze", {"A.csv": head + first})["people"][0]["warnings"] == []
    lists = two_lists("Aktiv seit\n01.01.2010", "Aktiv seit\n01.01.2015")
    report = run(env, "analyze", lists)
    assert "01.01.2015" in " ".join(report["people"][0]["warnings"])


def test_the_check_binds_the_old_values_too(env: Env) -> None:
    """What somebody changed meanwhile is not overwritten, nor ended without being seen."""
    env.person("12", "Anna", "Beispiel", city="Altstadt")
    lists = {"A.csv": "Nummer,Vorname,Name,Ort\n12,Anna,Beispiel,Dorf\n"}
    digest = run(env, "analyze", lists, overwrite=True)["digest"]
    stored(env, "12").city = "Neustadt"
    env.db.commit()
    assert send(env, "apply", lists, overwrite=True, checked=digest).status_code == 409

    run(env, "apply", {"A.csv": "Nummer,Vorname,Name,Aktiv seit\n12,Anna,Beispiel,01.01.2001\n"})
    lists = {"A.csv": "Nummer,Vorname,Name,Austritt\n12,Anna,Beispiel,31.12.2015\n"}
    digest = run(env, "analyze", lists, overwrite=True)["digest"]
    env.db.add(
        RegisterAreaPeriod(
            person_id=stored(env, "12").id,
            value_id=env.value(ValueKind.AREA, "Förderverein").id,
            valid_from=date(2005, 1, 1),
        )
    )
    env.db.commit()
    assert send(env, "apply", lists, overwrite=True, checked=digest).status_code == 409


def put_periods(env: Env, *entries: tuple[ValueKind, str, date | None, date | None]) -> None:
    """Enters person 12 with a history by hand.

    :param env: The test world.
    :param entries: Kind and name of the value, first and last day.
    """
    person = env.person("12", "Anna", "Beispiel")
    for kind, name, since, until in entries:
        model = RegisterStatusPeriod if kind == ValueKind.STATUS else RegisterAreaPeriod
        value = env.value(kind, name)
        env.db.add(model(person_id=person.id, value_id=value.id, valid_from=since, valid_to=until))
    env.db.commit()


LEFT_2015 = {"A.csv": "Nummer,Vorname,Name,Austritt\n12,Anna,Beispiel,31.12.2015\n"}


def test_the_day_of_a_known_leaving_needs_the_consent_too(env: Env) -> None:
    """Filling in its first day ends the same as a new leaving."""
    status = ValueKind.STATUS
    put_periods(
        env,
        (status, "Ausgetreten", None, None),
        (status, "Aktiv", date(2010, 1, 1), None),
    )
    report = run(env, "apply", LEFT_2015)
    assert periods(env, RegisterStatusPeriod, stored(env, "12")) == {
        "Ausgetreten": None,
        "Aktiv": date(2010, 1, 1),
    }
    warnings = " ".join(report["people"][0]["warnings"])
    assert "bleibt weg" in warnings and "31.12.2015" in warnings

    digest = run(env, "analyze", LEFT_2015, overwrite=True)["digest"]
    put = RegisterAreaPeriod(
        person_id=stored(env, "12").id,
        value_id=env.value(ValueKind.AREA, "Förderverein").id,
        valid_from=date(2005, 1, 1),
    )
    env.db.add(put)
    env.db.commit()
    assert send(env, "apply", LEFT_2015, overwrite=True, checked=digest).status_code == 409
    report = run(env, "apply", LEFT_2015, overwrite=True)
    assert "beendet alles" in " ".join(report["people"][0]["warnings"])
    assert running(env, "12") == ["Ausgetreten"]


def test_the_day_of_a_known_leaving_comes_in_where_nothing_ends(env: Env) -> None:
    """Somebody who is gone, and somebody who came back after the leaving."""
    status = ValueKind.STATUS
    put_periods(
        env,
        (status, "Ausgetreten", None, date(2017, 12, 31)),
        (status, "Aktiv", date(2018, 1, 1), None),
    )
    report = run(env, "apply", LEFT_2015)
    assert report["people"][0]["warnings"] == [] and running(env, "12") == ["Aktiv"]
    left = select(RegisterStatusPeriod.valid_from).where(RegisterStatusPeriod.valid_to.is_not(None))
    assert env.db.scalars(left).all() == [date(2015, 12, 31)]


def test_a_leaving_does_not_shorten_the_past_unseen(env: Env) -> None:
    """What ended after the day of the list would get another last day."""
    put_periods(env, (ValueKind.AREA, "Förderverein", date(2001, 1, 1), date(2018, 6, 30)))
    report = run(env, "apply", LEFT_2015)
    assert "bleibt weg" in " ".join(report["people"][0]["warnings"])
    assert running(env, "12") == []
    until = select(RegisterAreaPeriod.valid_to)
    assert env.db.scalar(until) == date(2018, 6, 30)
    run(env, "apply", LEFT_2015, overwrite=True)
    assert env.db.scalar(until) == date(2015, 12, 30) and running(env, "12") == ["Ausgetreten"]


def test_a_death_after_a_leaving_ends_nothing(env: Env) -> None:
    """Without anything that runs it comes in beside the leaving, with something it has to wait."""
    status = ValueKind.STATUS
    left = (status, "Ausgetreten", date(2010, 12, 31), None)
    lists = {"A.csv": "Nummer,Vorname,Name,Verstorben am\n12,Anna,Beispiel,01.05.2015\n"}
    put_periods(env, left)
    report = run(env, "apply", lists)
    known = {"Ausgetreten": date(2010, 12, 31), "Verstorben": date(2015, 5, 1)}
    assert periods(env, RegisterStatusPeriod, stored(env, "12")) == known
    assert report["people"][0]["warnings"] == [] and report["outcome"]["problems"] == []


def test_a_death_that_would_end_something_waits(env: Env) -> None:
    """Active in Tutti in spite of the leaving: nothing ends without the consent."""
    status = ValueKind.STATUS
    left = (status, "Ausgetreten", date(2010, 12, 31), None)
    lists = {"A.csv": "Nummer,Vorname,Name,Verstorben am\n12,Anna,Beispiel,01.05.2015\n"}
    put_periods(env, left, (status, "Aktiv", date(2012, 1, 1), None))
    report = run(env, "apply", lists)
    known = {"Ausgetreten": date(2010, 12, 31), "Aktiv": date(2012, 1, 1)}
    assert periods(env, RegisterStatusPeriod, stored(env, "12")) == known
    assert "„Verstorben“ bleibt weg" in " ".join(report["people"][0]["warnings"])


@pytest.mark.parametrize(
    ("known", "header", "line", "told"),
    [
        (None, "Austritt,Verstorben am", "31.12.2015,01.05.2010", "„Verstorben“ 01.05.2010"),
        (None, "Austritt,Status", "31.12.2015,Verstorben", "„Verstorben“ ohne Tag"),
        (date(2015, 12, 31), "Verstorben am", "01.05.2010", "„Ausgetreten“ 31.12.2015"),
        (date(2015, 12, 31), "Status", "Verstorben", "„Ausgetreten“ 31.12.2015"),
        (None, "Austritt,Verstorben am", "31.12.2015,01.05.2020", ""),
    ],
)
def test_a_leaving_that_does_not_fit_the_death_is_told(
    env: Env, known: date | None, header: str, line: str, told: str
) -> None:
    """Nobody leaves after the death, and a death without a day may be meant instead."""
    if known:
        put_periods(env, (ValueKind.STATUS, "Ausgetreten", known, None))
    lists = {"A.csv": f"Nummer,Vorname,Name,{header}\n12,Anna,Beispiel,{line}\n"}
    report = run(env, "apply", lists)
    assert sorted(running(env, "12")) == ["Ausgetreten", "Verstorben"]
    warnings = " ".join(report["people"][0]["warnings"])
    assert ("ob beides stimmt" in warnings) is bool(told) and told in warnings
    assert run(env, "analyze", lists)["people"][0]["warnings"] == []


@pytest.mark.parametrize("left", [False, True])
def test_a_later_first_day_keeps_the_leaving_out(env: Env, left: bool) -> None:
    """Tutti does not know since when somebody is active, the list does: after the leaving."""
    known = [(ValueKind.STATUS, "Ausgetreten", None, None)] if left else []
    put_periods(env, (ValueKind.STATUS, "Aktiv", None, None), *known)
    lists = {
        "A.csv": "Nummer,Vorname,Name,Aktiv seit,Austritt\n12,Anna,Beispiel,01.01.2020,31.12.2015\n"
    }
    report = run(env, "apply", lists, overwrite=True)
    assert "Aktiv" in running(env, "12") and report["outcome"]["problems"] == []
    assert "danach „Aktiv“ begonnen" in " ".join(report["people"][0]["warnings"])


def test_a_first_day_comes_in_with_the_leaving_that_ends_it(env: Env) -> None:
    """The time in Tutti gets both of its days."""
    put_periods(env, (ValueKind.STATUS, "Aktiv", None, None))
    lists = two_lists("Aktiv seit\n01.01.2001", "Austritt\n31.12.2015")
    run(env, "apply", lists, overwrite=True)
    assert running(env, "12") == ["Ausgetreten"]
    model = RegisterStatusPeriod
    ended = select(model.valid_from, model.valid_to).where(model.valid_to.is_not(None))
    assert env.db.execute(ended).one() == (date(2001, 1, 1), date(2015, 12, 30))


def test_an_ended_time_gives_no_first_day_to_what_runs(env: Env) -> None:
    """The list knows an earlier time of the value, not the one that runs in Tutti."""
    put_periods(env, (ValueKind.STATUS, "Aktiv", None, None))
    report = run(env, "apply", two_lists("Aktiv seit\n01.01.2001", "Aktiv bis\n31.12.2005"))
    assert periods(env, RegisterStatusPeriod, stored(env, "12")) == {"Aktiv": None}
    assert "01.01.2001" in " ".join(report["people"][0]["warnings"])


def test_a_day_that_is_held_back_beside_another_one_is_told(env: Env) -> None:
    """The later one comes in, the one before the leaving is named with the reason."""
    put_periods(env, (ValueKind.STATUS, "Ausgetreten", date(2010, 12, 31), None))
    lists = two_lists("Förderverein\n01.01.2001", "Förderverein\n01.01.2015")
    report = run(env, "apply", lists)
    person = stored(env, "12")
    assert periods(env, RegisterAreaPeriod, person) == {"Förderverein": date(2015, 1, 1)}
    warnings = " ".join(report["people"][0]["warnings"])
    assert "01.01.2001" in warnings and "in Tutti steht" in warnings


def test_a_row_that_waits_may_hold_the_leaving(env: Env) -> None:
    """Until somebody says whose it is, neither of the two gets something that runs."""
    lists = {
        "A.csv": f"{AREAS}21,Eva,Doppelt,ja\n22,Eva,Doppelt,ja\n",
        "B.csv": "Vorname,Name,Austritt\nEva,Doppelt,31.12.2015\n",
    }
    report = run(env, "apply", lists)
    assert running(env, "21") == running(env, "22") == []
    assert all("31.12.2015" in " ".join(p["warnings"]) for p in report["people"])
    question = run(env, "analyze", lists)["questions"][0]
    chosen = {question["key"]: question["candidates"][0]["key"]}
    run(env, "apply", lists, people=chosen)
    assert running(env, "21") + running(env, "22") == ["Ausgetreten", "Förderverein"]


def test_only_decisions_are_remembered(env: Env) -> None:
    """A name found by itself follows the value list, also when a value is renamed."""
    run(env, "apply", {"A.csv": "Nummer,Vorname,Name,Status\n12,Anna,Beispiel,Aktiv\n"})
    assert env.db.scalar(select(func.count()).select_from(RegisterImportMatch)) == 0
    env.value(ValueKind.STATUS, "Aktiv").name = "Aktiv (Jugend)"
    fresh = RegisterValue(account_id=env.group.account_id, kind=ValueKind.STATUS, name="Aktiv")
    env.db.add(fresh)
    env.db.commit()
    report = run(env, "analyze", {"A.csv": "Nummer,Vorname,Name,Status\n13,Bea,Muster,Aktiv\n"})
    assert report["values"][0]["target"] == str(fresh.id)


def test_cells_beyond_the_header_are_told(env: Env) -> None:
    """A comma in an address moves the rest of the line to the right."""
    lists = {"A.csv": "Nummer,Vorname,Name,Straße,Ort\n12,Anna,Beispiel,Am Bach 2, 1. OG,Dorf\n"}
    assert run(env, "analyze", lists)["sheets"][0]["unused"] == ["(Spalte 6)"]


def test_a_sheet_that_starts_with_an_empty_line_is_read(env: Env) -> None:
    """It was skipped without a word; empty lines do not change the numbers of the others."""
    book = openpyxl.Workbook()
    book.active.append(["Nummer", "Vorname", "Name"])
    book.active.append([1, "Anna", "Beispiel"])
    book.active.append([])
    book.active.append([2, None, None])
    other = book.create_sheet("Fördernde")
    other["A3"], other["B3"], other["A4"], other["B4"] = "Vorname", "Name", "Bea", "Muster"
    book.create_sheet("Leer")
    content = io.BytesIO()
    book.save(content)
    report = env.client.post(
        f"{BASE}/analyze",
        files=[("files", ("Mappe.xlsx", content.getvalue(), "application/zip"))],
        headers=env.headers,
    ).json()
    assert [sheet["name"] for sheet in report["sheets"]] == ["Mappe · Sheet", "Mappe · Fördernde"]
    assert [p["label"].split(",")[0] for p in report["people"]] == ["Beispiel", "Muster"]
    assert "Zeile 4" in report["dropped"][0]["source"]


@pytest.mark.parametrize(
    ("text", "unused", "asked", "warned"),
    [
        ("Ort,Stammorchester,Jugendkapelle\nDorf,,01.05.2010", ["Jugendkapelle"], [""], []),
        ("Aktiv seit,Inaktiv seit\n,01.01.2015", ["Inaktiv seit"], [""], []),
        ("Aktiv seit\nverstorben 2015", [], [], ["verstorben 2015"]),
        ("Status\nNicht mehr aktiv", [], ["Nicht mehr aktiv"], []),
        ("Geb.,Stammorchester\n01.02.1985,x", ["Geb.", "Stammorchester"], [""], []),
        ("Date of birth,Member since\n1985,2001", ["Date of birth", "Member since"], [""], []),
        ("Förderverein,Förderverein seit\n,", [], [""], []),
        ("Fördernd seit\n01.01.2000", ["Fördernd seit"], [""], []),
    ],
)
def test_what_is_open_is_said_and_nothing_wrong_comes_in(
    env: Env, text: str, unused: list[str], asked: list[str], warned: list[str]
) -> None:
    """Headers and cells that only look like something known."""
    header, line = text.split("\n")
    lists = {"Liste.csv": f"Nummer,Vorname,Name,{header}\n12,Anna,Beispiel,{line}\n"}
    report = run(env, "apply", lists)
    person = report["people"][0]
    assert report["sheets"][0]["unused"] == unused
    assert [v["source"] for v in report["values"]] == asked
    assert person["entries"] == [] and report["outcome"]["values"] == 0
    warnings = " ".join(person["warnings"])
    assert "Kein Status" in warnings and all(word in warnings for word in warned)


def entries_of(report: dict) -> dict[str, list[str]]:
    """Lists what is added to each person.

    :param report: The report.
    :return: Texts of the entries by last name.
    """
    return {p["label"].split(",")[0]: p["entries"] for p in report["people"]}


def test_a_column_named_like_an_area_is_that_area(env: Env) -> None:
    """ "Förderverein" sounds like a status, but the club has an area of that name."""
    env.person("13", "Jörg", "Straßer")
    lists = {
        "Bereiche.csv": "Nummer,Vorname,Name,Förderverein\n"
        "12,Anna,Beispiel,01.09.1998\n13,Jörg,Straßer,\n14,Max,Muster,\n"
    }
    report = run(env, "analyze", lists)
    assert report["sheets"][0]["columns"]["3"] == "area_since"
    assert entries_of(report) == {
        "Beispiel": ["Förderverein seit 01.09.1998"],
        "Straßer": [],
        "Muster": [],
    }


def test_an_empty_cell_below_the_name_of_a_status_says_nothing(env: Env) -> None:
    """A column named after a status marks the people who have it, also as the only one."""
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Ehrenmitglied seit\n12,Anna,Beispiel,01.09.1998\n"
        "13,Jörg,Straßer,\n14,Max,Muster,01.05.2010\n"
    }
    report = run(env, "analyze", lists)
    assert report["sheets"][0]["columns"]["3"] == "status_since"
    assert entries_of(report)["Straßer"] == []
    assert "Kein Status" in " ".join(person_of(report, "Straßer")["warnings"])


def test_one_unreadable_day_does_not_cost_the_whole_column(env: Env) -> None:
    """The others have the area, the cell is named at its person."""
    lists = {
        "Bereiche.csv": f"{AREAS}12,Anna,Beispiel,01.09.1998\n13,Jörg,Straßer,Sommer 2003\n"
        "14,Max,Muster,01.05.2010\n"
    }
    report = run(env, "analyze", lists)
    assert [len(entries) for entries in entries_of(report).values()] == [1, 1, 0]
    assert "Sommer 2003" in " ".join(person_of(report, "Straßer")["warnings"])


def test_a_column_named_like_a_value_needs_no_day(env: Env) -> None:
    """An area, a status or a function of the club is known by its name; "nein" is no "yes"."""
    env.db.add(
        RegisterValue(account_id=env.group.account_id, kind=ValueKind.FUNCTION, name="Kassier")
    )
    env.db.commit()
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Förderverein,Kassier,Ehrenmitglied\n"
        "12,Anna,Beispiel,ja,x,nein\n13,Jörg,Straßer,nein,,x\n"
    }
    report = run(env, "apply", lists)
    columns = report["sheets"][0]["columns"]
    assert [columns[i] for i in "345"] == ["area_since", "function_since", "status_since"]
    assert entries_of(report) == {
        "Beispiel": ["Förderverein", "Kassier"],
        "Straßer": ["Ehrenmitglied"],
    }
    assert set(periods(env, RegisterFunctionPeriod, stored(env, "12"))) == {"Kassier"}


def test_filled_columns_that_are_left_out_are_named(env: Env) -> None:
    """Counting lines and the age lose nothing, everything else is said."""
    lists = {
        "Liste.csv": "Lfd. Nr.,Nummer,Vorname,Name,Alter,Kleidergröße,Leer,\n"
        "1,12,Anna,Beispiel,41,M,,links\n"
    }
    assert run(env, "analyze", lists)["sheets"][0]["unused"] == ["Kleidergröße", "(Spalte 8)"]
    assert run(env, "analyze")["sheets"][0]["unused"] == []


def test_the_report_names_a_missing_last_name(env: Env) -> None:
    """A first name alone is enough for the card index, but rarely meant."""
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Aktiv\n12,Anna,,x\n13,Jörg,Straßer,x\n14,,Max Muster,x\n"
    }
    warned = {p["label"][:4]: p["warnings"] for p in run(env, "analyze", lists)["people"]}
    assert "Nachname" in warned["Anna"][0] and warned["Stra"] == []
    assert "Vorname" in warned["Max "][0]
    env.person("12", "Anna", "Beispiel")
    again = run(env, "analyze", lists)["people"]
    assert not any("Nachname" in text for p in again for text in p["warnings"])


def test_the_report_names_a_qualification_of_the_future(env: Env) -> None:
    """The rule would refuse it while writing, so it is left out before."""
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Qualifikation,Seit\n"
        "12,Anna,Beispiel,Erste Hilfe,01.05.2099\n13,Jörg,Straßer,Erste Hilfe,01.05.2020\n"
    }
    new = [{"kind": "qualification", "source": "Erste Hilfe", "target": "new"}]
    report = run(env, "apply", lists, values=new)
    assert entries_of(report) == {"Beispiel": [], "Straßer": ["Erste Hilfe seit 01.05.2020"]}
    anna = next(p for p in report["people"] if p["label"].startswith("Beispiel"))
    assert "Zukunft" in " ".join(anna["warnings"])
    assert report["outcome"]["problems"] == []


def test_the_report_says_when_not_all_names_were_compared(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the note a similar name would be missed silently."""
    env.person("13", "Jörg", "Straßer")
    lists = {"Aktive.csv": f"{ACTIVE}1,Jörg,Strasser,01.01.2005,03.04.1990\n"}
    assert run(env, "analyze", lists)["notices"] == []
    monkeypatch.setattr(merging, "MAX_COMPARISONS", 0)
    report = run(env, "analyze", lists)
    assert report["questions"] == []
    assert len(report["notices"]) == 1 and "ähnliche" in report["notices"][0]


def test_too_many_sheets_are_refused(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit counts the sheets of all files together."""
    monkeypatch.setattr(service, "MAX_TOTAL_SHEETS", 2)
    response = send(env, "analyze")
    assert response.status_code == 422
    assert "Blätter" in response.json()["detail"]["message"]


def test_the_name_of_the_association_goes_to_the_function_of_a_cell(env: Env) -> None:
    """A function the header names has nothing to do with it; without another it is asked for."""
    env.db.add(
        RegisterValue(account_id=env.group.account_id, kind=ValueKind.FUNCTION, name="Kassier")
    )
    env.db.commit()
    lists = {
        "Liste.csv": "Nummer,Vorname,Name,Kassier,Verbandsbezeichnung,Funktion\n"
        "12,Anna,Beispiel,x,Notenwart,Archiv\n13,Jörg,Straßer,x,Dirigent,\n"
    }
    report = run(env, "analyze", lists)
    names = {v["source"]: v["association_name"] for v in report["values"]}
    assert names == {"Kassier": "", "Archiv": "Notenwart", "Dirigent": "Dirigent"}
    assert entries_of(report) == {"Beispiel": ["Kassier"], "Straßer": ["Kassier"]}


def test_the_limits_stop_before_the_next_file_is_read(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twenty huge files must not be parsed only to be refused afterwards."""
    parsed = []

    def parse(name: str, content: bytes, **options: bool) -> list[Sheet]:
        parsed.append(name)
        return parse_workbook(name, content, **options)

    monkeypatch.setattr(service, "parse_workbook", parse)
    monkeypatch.setattr(service, "MAX_TOTAL_ROWS", 4)
    assert send(env, "analyze").status_code == 422
    assert len(parsed) == 3


def test_long_names_and_nul_characters_do_no_harm(env: Env) -> None:
    """What a column cannot hold is cut, not answered with an error of the database."""
    long = "Kapelle " + "x" * 400
    lists = {
        "Liste.csv": f"Nummer,Vorname,Name,Anrede,{long}\n"
        f"12,An\0na,Beispiel,{'Frau ' * 80},01.09.1998\n"
    }
    roles = ("number", "first_name", "last_name", "salutation", "area_since")
    report = run(
        env,
        "apply",
        lists,
        columns={"Liste": {str(n): role for n, role in enumerate(roles)}},
        values=[{"kind": "area", "source": long[:120], "target": "new"}],
    )
    assert report["outcome"]["values"] == 1
    assert report["outcome"]["created"] == 1
    assert stored(env, "12").first_name == "Anna"


def test_new_for_a_name_that_exists_takes_the_value(env: Env) -> None:
    """Creating it again would be refused each time."""
    value = env.value(ValueKind.AREA, "Förderverein")
    lists = {"Liste.csv": "Nummer,Vorname,Name,Bereich\n12,Anna,Beispiel,Förderverein\n"}
    choice = [{"kind": "area", "source": "Förderverein", "target": "new"}]
    report = run(env, "apply", lists, values=choice)
    assert report["values"][0]["target"] == str(value.id)
    assert set(periods(env, RegisterAreaPeriod, stored(env, "12"))) == {"Förderverein"}


def test_ids_of_another_club_are_ignored(env: Env) -> None:
    """A value or a person of a foreign club is no choice."""
    foreign = env.db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == env.foreign.account_id,
            RegisterValue.kind == ValueKind.AREA,
        )
    ).first()
    stranger = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Eva", last_name="Doppelt"
    )
    env.db.add(stranger)
    env.db.commit()
    assert foreign is not None
    choice = [{"kind": "area", "source": "Förderverein", "target": str(foreign.id)}]
    question = run(env, "analyze", SAME_NAMES)["questions"][0]
    report = run(
        env,
        "apply",
        SAME_NAMES,
        values=choice,
        people={question["key"]: f"p:{stranger.id}"},
    )
    assert report["questions"][0]["decision"] == ""
    assert str(foreign.id) not in {value["target"] for value in report["values"]}


def test_a_function_with_a_role_needs_the_right_to_give_it(env: Env) -> None:
    """Without it the function stays out with a note, the rest of the row comes in."""
    lists = {"Liste.csv": "Nummer,Vorname,Name,Ort,Funktion\n12,Anna,Beispiel,Ort,Archiv\n"}
    value = RegisterValue(
        account_id=env.group.account_id,
        kind=ValueKind.FUNCTION,
        name="Archiv",
        role_id=standard_role(env.db, env.group.id, "committee").id,
    )
    env.db.add(value)
    env.db.commit()
    report = run(env, "apply", lists)
    assert "nicht vergeben" in report["values"][0]["note"]
    assert periods(env, RegisterFunctionPeriod, stored(env, "12")) == {}
    env.give("board")
    run(env, "apply", lists)
    assert set(periods(env, RegisterFunctionPeriod, stored(env, "12"))) == {"Archiv"}


def test_values_can_be_assigned_and_left_out(env: Env) -> None:
    """The user chooses what a name stands for; the choice counts for the next import too."""
    area = env.value(ValueKind.AREA, "Förderverein")
    choices = [
        {"kind": "area", "source": "Stammorchester", "target": str(area.id)},
        {"kind": "function", "source": "Archiv", "target": "skip"},
    ]
    run(env, "apply", values=choices, columns=CHOSEN["columns"])
    assert set(periods(env, RegisterAreaPeriod, stored(env, "12"))) == {"Förderverein"}
    assert periods(env, RegisterFunctionPeriod, stored(env, "13")) == {}
    targets = {(v["kind"], v["source"]): v["target"] for v in run(env, "analyze")["values"]}
    assert targets["area", "Stammorchester"] == str(area.id)
    assert targets["function", "Archiv"] == "skip"
    # What nobody has decided is asked again
    assert targets["function", "Vorstand Verwaltung"] == targets["area", "Jugendkapelle"] == ""


def test_only_columns_the_user_left_out_are_remembered(env: Env) -> None:
    """A column nobody knew is found as soon as the club has an area of its name."""
    lists = {"Liste.csv": "Nummer,Vorname,Name,Ort,Jugendkapelle\n12,Anna,Beispiel,Dorf,x\n"}
    known = {"0": "number", "1": "first_name", "2": "last_name"}
    assert run(env, "apply", lists)["sheets"][0]["columns"] == {**known, "3": "city"}
    assert env.db.scalar(select(func.count()).select_from(RegisterImportMatch)) == 0
    env.db.add(
        RegisterValue(account_id=env.group.account_id, kind=ValueKind.AREA, name="Jugendkapelle")
    )
    env.db.commit()
    report = run(env, "apply", lists)
    assert report["sheets"][0]["columns"] == {**known, "3": "city", "4": "area_since"}
    run(
        env,
        "apply",
        {"Liste.csv": lists["Liste.csv"].replace("12", "13")},
        columns={"Liste": known},
    )
    again = run(env, "analyze", lists)["sheets"][0]
    assert again["columns"] == known and again["unused"] == ["Ort", "Jugendkapelle"]


def test_an_unknown_instrument_is_named_and_left_out(env: Env) -> None:
    """ "Dirigent" is no instrument of the catalogue: the person comes in without one."""
    report = run(env, "apply")
    choice = next(v for v in report["values"] if v["source"] == "Dirigent")
    assert (choice["kind"], choice["target"]) == ("instrument", "")
    assert choice["note"]
    assert instruments(env, stored(env, "14")) == []


def test_a_salutation_is_only_suggested(env: Env) -> None:
    """The gender is never taken from the word; the user confirms it."""
    lists = {
        "Liste.csv": "Nummer,Anrede,Vorname,Name\n"
        "1,Musikfreundin,Anna,Beispiel\n2,Musikkamerad,Max,Muster\n"
    }
    report = run(env, "analyze", lists)
    assert {s["source"]: (s["target"], s["suggestion"]) for s in report["salutations"]} == {
        "Musikfreundin": ("keep", "Frau"),
        "Musikkamerad": ("keep", "Herr"),
    }
    run(env, "apply", lists, salutations={"Musikfreundin": "Frau", "Musikkamerad": "empty"})
    assert stored(env, "1").salutation == "Frau"
    assert not stored(env, "2").salutation


def test_apply_refuses_when_the_card_index_changed(env: Env) -> None:
    """``checked`` binds the import to the report the user has seen."""
    digest = run(env, "analyze")["digest"]
    env.person("12", "Anna", "Beispiel")
    response = send(env, "apply", checked=digest)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "version_conflict"
    env.db.expire_all()
    assert env.db.scalar(select(func.count()).select_from(RegisterPerson)) == 1
    run(env, "apply", checked=run(env, "analyze")["digest"])


@pytest.mark.parametrize(
    ("options", "word"),
    [
        ("{", "Import"),
        ('{"unknown": 1}', "unknown"),
        ('{"columns": {"Fehlt": {}}}', "Fehlt"),
        ('{"columns": {"Aktive Mitglieder": {"99": "city"}}}', "99"),
        ('{"columns": {"Aktive Mitglieder": {"²": "city"}}}', "²"),
        ('{"columns": {"Aktive Mitglieder": {"1": "bank"}}}', "1"),
    ],
)
def test_wrong_options_are_refused(env: Env, options: str, word: str) -> None:
    """The answer is 422 and names what is wrong."""
    response = env.client.post(
        f"{BASE}/analyze", files=files_of(LISTS), data={"options": options}, headers=env.headers
    )
    assert response.status_code == 422, response.text
    assert word in response.json()["detail"]["message"]


def test_columns_can_be_named_by_the_client(env: Env) -> None:
    """A list with headers of its own works once the columns are named."""
    lists = {"Eigene.csv": "A,B,C\n7,Anna,Beispiel\n"}
    assert run(env, "analyze", lists)["importable"] == 0
    columns = {"Eigene": {"0": "number", "1": "first_name", "2": "last_name"}}
    assert run(env, "apply", lists, columns=columns)["outcome"]["created"] == 1
    # The next import remembers them
    assert run(env, "analyze", lists)["sheets"][0]["columns"] == columns["Eigene"]


def test_a_broken_file_is_named(env: Env) -> None:
    """Several files come at once, so the message says which one cannot be read."""
    response = env.client.post(
        f"{BASE}/analyze",
        files=[*files_of(LISTS), ("files", ("kaputt.xlsx", b"nothing", "application/zip"))],
        headers=env.headers,
    )
    assert response.status_code == 422
    assert "kaputt.xlsx" in response.json()["detail"]["message"]


@pytest.mark.parametrize("role", [None, "member", "committee"])
def test_only_who_may_set_up_and_edit_imports(env: Env, role: str | None) -> None:
    """Reading the card index is not enough."""
    env.give(role)
    assert send(env, "analyze").status_code in (403, 404)
    assert send(env, "apply").status_code in (403, 404)


def picture(size: int = 400) -> bytes:
    """Draws a synthetic portrait.

    :param size: Length of each edge.
    :return: JPEG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (size, size), "steelblue").save(buffer, "JPEG")
    return buffer.getvalue()


def zipped(entries: dict[str, bytes]) -> bytes:
    """Packs a ZIP file.

    :param entries: Content by name.
    :return: ZIP bytes.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_photos_come_from_a_zip_by_member_number(env: Env) -> None:
    """The name is the number; everything else is named and left out."""
    env.person("12", "Anna", "Beispiel")
    env.person("13", "Jörg", "Straßer")
    archive = zipped(
        {
            "Fotos/12.jpg": picture(),
            "__MACOSX/Fotos/._12.jpg": b"twin",
            "Fotos/99.jpg": picture(),
            "Fotos/13.jpg": b"no picture",
            "Fotos/liste.txt": b"text",
        }
    )

    def post(content: bytes, **data: str) -> httpx2.Response:
        return env.client.post(
            f"{BASE}/photos",
            files={"file": ("fotos.zip", content, "application/zip")},
            data=data,
            headers=env.headers,
        )

    result = post(archive).json()
    assert (result["stored"], result["kept"]) == (1, 0)
    assert {p["source"] for p in result["problems"]} == {"99.jpg", "13.jpg", "liste.txt"}
    env.db.expire_all()
    first = stored(env, "12").photo_key
    assert first and stored(env, "13").photo_key is None

    only = zipped({"12.jpg": picture(300)})
    assert post(only).json()["kept"] == 1
    env.db.expire_all()
    assert stored(env, "12").photo_key == first
    assert post(only, replace="true").json()["stored"] == 1
    env.db.expire_all()
    assert stored(env, "12").photo_key != first
    assert post(b"no zip").status_code == 422


def test_a_damaged_picture_leaves_the_others_alone(env: Env) -> None:
    """Broken compressed data are named like any other unreadable file."""
    env.person("12", "Anna", "Beispiel")
    env.person("13", "Jörg", "Straßer")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("12.jpg", b"a" * 5000)
        archive.writestr("13.jpg", picture())
    content = bytearray(out.getvalue())
    start = content.index(b"12.jpg") + len("12.jpg")
    content[start : start + 8] = b"\xff" * 8
    result = env.client.post(
        f"{BASE}/photos",
        files={"file": ("fotos.zip", bytes(content), "application/zip")},
        headers=env.headers,
    ).json()
    assert result["stored"] == 1 and result["problems"][0]["source"] == "12.jpg"


def test_a_club_of_350_people_is_imported_in_one_go(env: Env) -> None:
    """The size of a real club stays far below the time a browser waits."""
    rows = "".join(
        f"{n},Vorname{n},Nachname{n},01.01.2001,{'01.02.2003' if n % 3 else ''}\n"
        for n in range(1, 351)
    )
    lists = {
        "Mitglieder nach Bereichen.csv": f"Nummer,Vorname,Name,Stammorchester,Jugendkapelle\n{rows}"
    }
    report = run(env, "apply", lists, **CHOSEN)
    assert report["outcome"]["created"] == 350
    assert run(env, "analyze", lists)["importable"] == 0
