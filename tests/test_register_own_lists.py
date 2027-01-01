# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the lists a club makes for itself (#1439): service, table and ``/register/own-lists``.

What matters: page, CSV, PDF and API show the same columns and people, consents, sharing levels and
the visibility of custom fields hold in each of them, and a list whose value or field is gone still
opens, says what is missing and shows nobody it was never meant for. All people are invented, no
test calls ``today()`` at import time. The pages are in ``test_register_own_list_pages.py``.
"""

# ruff: noqa: F811
import uuid
from datetime import date, timedelta

import pymupdf
import pytest

from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.clock import today
from tutti.models import (
    ConsentKind,
    ContactKind,
    FieldKind,
    FieldVisibility,
    Instrument,
    ListColumnKind,
    ListGrouping,
    RegisterAreaPeriod,
    RegisterConsent,
    RegisterContact,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterOwnList,
    RegisterPerson,
    RegisterStatusPeriod,
    Sharing,
    ValueKind,
)
from tutti.modules.mitglieder import fields, lists, own_lists, values
from tutti.modules.mitglieder.list_pdf import ListSheet, render_list
from tutti.modules.mitglieder.own_list_table import build_table
from tutti.modules.mitglieder.own_lists import ColumnSpec, ListViewer, OwnListError

OWN = "/api/v1/g/beispiel/register/own-lists"
KEEPER = ListViewer(restricted=True, fees=True)
EDITOR = ListViewer(restricted=True, fees=False)
READER = ListViewer(restricted=False, fees=False)
NAME = ColumnSpec(ListColumnKind.NAME)


def make(env: Env, name: str = "Freizeit", viewer: ListViewer = KEEPER, **more) -> RegisterOwnList:  # noqa: ANN003
    """Stores a list through the service.

    :param env: The test world.
    :param name: Name of the list.
    :param viewer: Who makes it.
    :param more: Changes as ``own_lists.update_list`` takes them.
    :return: The list.
    """
    own = own_lists.create_list(
        env.db, env.group.account_id, {"name": name, "columns": [NAME], **more}, viewer
    )
    env.db.commit()
    return own


def rows(env: Env, own: RegisterOwnList, viewer: ListViewer = KEEPER) -> list[tuple[str, ...]]:
    """Reads the rows of a list.

    :param env: The test world.
    :param own: The list.
    :param viewer: Who opens it.
    :return: The rows.
    """
    return list(build_table(env.db, own, viewer).rows)


def years_ago(years: int, days: int = 0) -> date:
    """Finds the birthday of somebody who has an age today.

    :param years: The age.
    :param days: Days after today, so the birthday is still to come.
    :return: The day; 28 February for 29 February.
    """
    day = today() + timedelta(days=days)
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return date(day.year - years, 2, 28)


def agree(env: Env, person: RegisterPerson) -> None:
    """Stores the consent "Geburtstag in Listen".

    :param env: The test world.
    :param person: Who agrees.
    """
    env.db.add(RegisterConsent(person_id=person.id, kind=ConsentKind.BIRTHDAY, granted=True))
    env.db.commit()


def period(env: Env, model: type, person: RegisterPerson, value_id: uuid.UUID, **more) -> None:  # noqa: ANN003
    """Stores a period of a person.

    :param env: The test world.
    :param model: Model of the period.
    :param person: The person.
    :param value_id: The value of the list.
    :param more: ``valid_from`` and ``valid_to``.
    """
    env.db.add(
        model(
            person_id=person.id,
            value_id=value_id,
            **{"valid_from": date(2020, 1, 1), **more},
        )
    )
    env.db.commit()


def refused(env: Env, changes: dict, viewer: ListViewer = KEEPER) -> OwnListError:
    """Makes a list that has to be refused.

    :param env: The test world.
    :param changes: The changes.
    :param viewer: Who makes it.
    :return: The refusal.
    """
    with pytest.raises(OwnListError) as caught:
        own_lists.create_list(
            env.db, env.group.account_id, {"name": "Neu", "columns": [NAME], **changes}, viewer
        )
    env.db.rollback()
    return caught.value


# ---- what a list shows ---------------------------------------------------------------------


def test_columns_of_the_card_index(env: Env) -> None:
    """Each kind of column takes its text from the card index, an empty column stays empty."""
    anna = env.person(
        "7", "Anna", "Beispiel", street="Hauptstraße 1", postal_code="12345", city="Musterhausen"
    )
    anna.birth_date = years_ago(30)
    agree(env, anna)
    period(env, RegisterStatusPeriod, anna, env.value(ValueKind.STATUS, "Aktiv").id)
    period(env, RegisterAreaPeriod, anna, env.value(ValueKind.AREA, "Förderverein").id)
    period(env, RegisterFunctionPeriod, anna, env.value(ValueKind.FUNCTION, "Kassier(in)").id)
    horn = env.db.query(Instrument).order_by(Instrument.sort_order).first()
    assert horn is not None
    env.db.add(RegisterInstrument(person_id=anna.id, instrument_id=horn.id, rank=1))
    env.db.commit()
    kinds = [kind for kind in ListColumnKind if kind not in ("field", "blank", "member_years")]

    own = make(
        env, columns=[*map(ColumnSpec, kinds[:14]), ColumnSpec(ListColumnKind.BLANK, None, "Ja")]
    )
    more = make(env, "Rest", columns=[*map(ColumnSpec, kinds[14:]), NAME])
    table, rest = build_table(env.db, own, KEEPER), build_table(env.db, more, KEEPER)
    shown = dict(zip((*table.columns, *rest.columns), (*table.rows[0], *rest.rows[0]), strict=True))

    assert shown == {
        "Nummer": "7",
        "Name": "Anna Beispiel",
        "Vorname": "Anna",
        "Nachname": "Beispiel",
        "Straße": "Hauptstraße 1",
        "PLZ": "12345",
        "Ort": "Musterhausen",
        "Geburtsdatum": f"{anna.birth_date:%d.%m.%Y}",
        "Alter": "30",
        "Mobil": "",
        "Telefon": "",
        "E-Mail": "",
        "Status": "Aktiv",
        "Bereiche": "Förderverein",
        "Funktionen": "Kassier(in)",
        "Instrumente": horn.name,
        "Eintritt": "01.01.2020",
        "Ja": "",
    }
    assert table.blank == (14,)


def test_member_years_leave_breaks_out(env: Env) -> None:
    """Breaks and the time as a helper do not count, an unknown start gives a lower bound."""
    active = env.value(ValueKind.STATUS, "Aktiv").id
    broken, vague, helper = (
        env.person("1", "Anna", "A"),
        env.person("2", "Bernd", "B"),
        env.person("3", "Clara", "C"),
    )
    start = years_ago(5, -1)
    old = {"valid_from": date(1990, 1, 1), "valid_to": date(1999, 12, 31)}
    period(env, RegisterStatusPeriod, broken, active, **old)
    period(env, RegisterStatusPeriod, broken, active, valid_from=start)
    period(env, RegisterStatusPeriod, vague, active, valid_from=None, valid_to=start - timedelta(1))
    period(env, RegisterStatusPeriod, vague, active, valid_from=start)
    period(env, RegisterStatusPeriod, helper, env.value(ValueKind.STATUS, "Aushilfe").id)
    own = make(
        env,
        columns=[NAME, ColumnSpec(ListColumnKind.JOINED), ColumnSpec(ListColumnKind.MEMBER_YEARS)],
    )

    assert rows(env, own) == [
        ("Anna A", "01.01.1990", "15"),
        ("Bernd B", "", "mind. 5"),
        ("Clara C", "", ""),
    ]


def test_contacts_and_birthdays_need_sharing_and_consent(env: Env) -> None:
    """A number "Nur Vorstand" and a birthday without consent stay out, also for editors."""
    for number, name, sharing in (
        ("1", "Intern", Sharing.INTERN),
        ("2", "Verein", Sharing.CLUB),
        ("3", "Verband", Sharing.ASSOCIATION),
    ):
        person = env.person(number, "Anna", name, birth_date=years_ago(40))
        env.db.add(
            RegisterContact(
                person_id=person.id, kind=ContactKind.MOBILE, value=f"0{number}", sharing=sharing
            )
        )
        if name != "Intern":
            agree(env, person)
    env.db.commit()
    own = make(
        env,
        columns=[
            ColumnSpec(kind)
            for kind in (ListColumnKind.NUMBER, ListColumnKind.MOBILE, ListColumnKind.AGE)
        ],
        sort="number",
    )

    assert rows(env, own) == [("1", "", ""), ("2", "02", "40"), ("3", "03", "40")]
    note = build_table(env.db, own, KEEPER).note
    assert "zugestimmt" in note and "weitergegeben" in note


def test_age_range_includes_both_ends(env: Env) -> None:
    """The range goes by the age on the day, whoever has no date of birth is left out."""
    env.person("1", "Anna", "Zwölf", birth_date=years_ago(12))
    env.person("2", "Bernd", "Fast", birth_date=years_ago(12, 1))
    env.person("3", "Clara", "Achtzehn", birth_date=years_ago(19, 1))
    env.person("4", "Doris", "Neunzehn", birth_date=years_ago(19))
    env.person("5", "Emil", "Unbekannt")

    assert rows(env, make(env, age_from=12, age_to=18)) == [("Clara Achtzehn",), ("Anna Zwölf",)]
    assert rows(env, make(env, "Ab", age_from=19)) == [("Doris Neunzehn",)]
    assert rows(env, make(env, "Bis", age_to=11)) == [("Bernd Fast",)]


def test_ages_around_the_leap_day(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Filter and column agree for somebody born on 29 February, on every day around it."""
    leap = env.person("1", "Anna", "Schalt", birth_date=date(2004, 2, 29))
    agree(env, leap)
    age = [ColumnSpec(ListColumnKind.AGE)]
    seen = {}
    for day in (date(2022, 2, 28), date(2022, 3, 1), date(2024, 2, 28), date(2024, 2, 29)):
        monkeypatch.setattr("tutti.modules.mitglieder.own_list_table.today", lambda day=day: day)
        found = []
        for years in range(16, 22):
            own = make(env, f"{day} {years}", age_from=years, age_to=years, columns=age)
            found += rows(env, own)
        seen[day] = found
    assert list(seen.values()) == [[("17",)], [("18",)], [("19",)], [("20",)]]


def test_birth_month_takes_only_people_who_agreed(env: Env) -> None:
    """Who has not agreed to be listed with the birthday is not told by the month either."""
    agree(env, env.person("1", "Anna", "Mai", birth_date=date(1990, 5, 4)))
    env.person("2", "Bernd", "Mai", birth_date=date(1990, 5, 4))
    agree(env, env.person("3", "Clara", "Juni", birth_date=date(1990, 6, 4)))

    own = make(env, birth_month=5)

    assert rows(env, own) == [("Anna Mai",)]
    found = own_lists.findings(env.db, own, KEEPER)
    assert own_lists.filter_texts(env.db, own, found) == ["Geburtstag im Mai"]


def test_sorting_by_birthday_keeps_the_rest_by_name(env: Env) -> None:
    """Age and day of the year order whoever agreed, the others follow by name."""
    agree(env, env.person("1", "Anna", "Alt", birth_date=date(1950, 12, 1)))
    agree(env, env.person("2", "Bernd", "Jung", birth_date=date(2000, 3, 1)))
    env.person("3", "Clara", "Still", birth_date=date(2010, 1, 1))
    env.person("4", "Doris", "Offen")
    last = ["Doris Offen", "Clara Still"]

    orders = {
        sort: [name for (name,) in rows(env, make(env, sort, sort=sort))]
        for sort in ("age", "-age", "birthday", "-birthday", "-name")
    }

    assert orders == {
        "age": ["Bernd Jung", "Anna Alt", *last],
        "-age": ["Anna Alt", "Bernd Jung", *last],
        "birthday": ["Bernd Jung", "Anna Alt", *last],
        "-birthday": ["Anna Alt", "Bernd Jung", *last],
        "-name": ["Clara Still", "Doris Offen", "Bernd Jung", "Anna Alt"],
    }


def test_groups_follow_the_value_list(env: Env) -> None:
    """Somebody in two areas is in both groups, whoever has none comes last."""
    youth, club = (env.value(ValueKind.AREA, name) for name in ("Pausiert", "Förderverein"))
    first, second = sorted((youth, club), key=lambda value: value.position)
    both, one = env.person("1", "Anna", "Beide"), env.person("2", "Bernd", "Eins")
    env.person("3", "Clara", "Keins")
    period(env, RegisterAreaPeriod, both, first.id)
    period(env, RegisterAreaPeriod, both, second.id)
    period(env, RegisterAreaPeriod, one, second.id)

    own = make(env, group_by=ListGrouping.AREA)
    table = build_table(env.db, own, KEEPER)

    assert table.sections == [
        (first.name, (("Anna Beide",),)),
        (second.name, (("Anna Beide",), ("Bernd Eins",))),
        ("Ohne Bereich", (("Clara Keins",),)),
    ]
    # A list of one area has only that group
    own_lists.update_list(env.db, own, {"area_id": first.id}, KEEPER)
    assert build_table(env.db, own, KEEPER).groups == ((first.name, 1),)
    csv = lists.to_csv(table).splitlines()
    assert csv[0].lstrip("\ufeff") == "Bereich;Name"
    assert csv[-1] == "Ohne Bereich;Clara Keins"


@pytest.mark.parametrize(
    ("group_by", "expected"),
    [
        ("status", ["Aktiv", "Ohne Status"]),
        ("function", ["Kassier(in)", "Ohne Funktion"]),
        ("instrument", ["Ohne Instrument"]),
        ("city", ["Beispielstadt", "Musterhausen", "Ohne Ort"]),
    ],
)
def test_other_groupings(env: Env, group_by: str, expected: list[str]) -> None:
    """Status, function, instrument and city group the same way, cities whatever their case."""
    anna = env.person("1", "Anna", "A", city="Musterhausen")
    env.person("2", "Bernd", "B", city="musterhausen ")
    env.person("3", "Clara", "C", city="Beispielstadt")
    env.person("4", "Doris", "D")
    period(env, RegisterStatusPeriod, anna, env.value(ValueKind.STATUS, "Aktiv").id)
    period(env, RegisterFunctionPeriod, anna, env.value(ValueKind.FUNCTION, "Kassier(in)").id)

    table = build_table(env.db, make(env, group_by=group_by), KEEPER)

    assert [title for title, _count in table.groups] == expected
    assert sum(count for _title, count in table.groups) == 4


# ---- what is gone or not theirs to see -----------------------------------------------------


def test_deleted_value_empties_the_list_and_is_named(env: Env) -> None:
    """The list opens, names the filter by its last name and shows nobody until it is changed."""
    area = env.value(ValueKind.AREA, "Pausiert")
    env.person("1", "Anna", "Beispiel")
    own = make(env, area_id=area.id, group_by="area")
    values.update_value(env.db, area, {"name": "Nachwuchs"})
    values.delete_value(env.db, area)
    env.db.commit()
    env.db.expire_all()

    table = build_table(env.db, own, KEEPER)

    assert (own.area_id, own.area_name) == (None, "Nachwuchs")
    assert table.rows == () and table.missing == (
        "Den Filter Bereich „Nachwuchs“ gibt es nicht mehr.",
    )
    # Changing something else keeps the note, taking the filter away brings the people back
    own_lists.update_list(env.db, own, {"description": "Neu"}, KEEPER)
    assert rows(env, own) == []
    own_lists.update_list(env.db, own, {"area_id": None}, KEEPER)
    assert rows(env, own) == [("Anna Beispiel",)]


def test_deleted_field_leaves_its_column_out(env: Env) -> None:
    """The other columns stay, the list names the one that is missing."""
    field = fields.create_field(env.db, env.group.account_id, "Größe", FieldKind.TEXT)
    env.person("1", "Anna", "Beispiel")
    own = make(env, columns=[NAME, ColumnSpec(ListColumnKind.FIELD, field.id)])
    fields.update_field(env.db, field, {"name": "Konfektionsgröße"})
    env.db.commit()
    assert build_table(env.db, own, KEEPER).columns == ("Name", "Konfektionsgröße")
    fields.delete_field(env.db, field)
    env.db.commit()
    env.db.expire_all()

    table = build_table(env.db, own, KEEPER)

    assert table.columns == ("Name",) and table.rows == (("Anna Beispiel",),)
    assert table.missing == ("Die Spalte „Konfektionsgröße“ fehlt, das Feld gibt es nicht mehr.",)


def test_removed_option_of_a_choice_empties_the_list(env: Env) -> None:
    """A filter by an option the field no longer has is named and shows nobody."""
    field = fields.create_field(
        env.db, env.group.account_id, "Größe", FieldKind.CHOICE, choices=("S", "M")
    )
    env.person("1", "Anna", "Beispiel")
    own = make(env, field_id=field.id, field_value="S")
    fields.update_field(env.db, field, {"choices": ["M"]})
    env.db.commit()

    table = build_table(env.db, own, KEEPER)

    assert table.rows == ()
    assert table.missing == ("Den Wert „S“ des Feldes „Größe“ gibt es nicht mehr.",)


def test_restricted_field_stays_hidden_from_readers(env: Env) -> None:
    """A reader gets neither the column nor the people a hidden field picks, nor its name."""
    field = fields.create_field(
        env.db,
        env.group.account_id,
        "Geheimnis",
        FieldKind.TEXT,
        visibility=FieldVisibility.EDIT,
    )
    anna = env.person("1", "Anna", "Beispiel")
    env.db.add(RegisterFieldValue(person_id=anna.id, field_id=field.id, value="ja"))
    env.db.commit()
    shows = make(env, "Zeigt", columns=[NAME, ColumnSpec(ListColumnKind.FIELD, field.id)])
    picks = make(env, "Filtert", field_id=field.id, field_value="ja")

    assert rows(env, shows) == [("Anna Beispiel", "ja")] and rows(env, picks) == [
        ("Anna Beispiel",)
    ]
    seen, picked = build_table(env.db, shows, READER), build_table(env.db, picks, READER)
    assert seen.columns == ("Name",) and seen.rows == (("Anna Beispiel",),)
    assert picked.rows == ()
    assert seen.missing and picked.missing and "Geheimnis" not in str((seen, picked))

    # Also after the field is gone
    fields.delete_field(env.db, field)
    env.db.commit()
    env.db.expire_all()
    later = [build_table(env.db, own, READER) for own in (shows, picks)]
    assert later[1].rows == () and all(each.missing for each in later)
    assert "Geheimnis" not in str(later) and picks.field_value == ""


def test_list_without_a_column_left_is_empty_everywhere(env: Env) -> None:
    """Only a hidden column: no lines without text on the page, and the PDF is drawn."""
    field = fields.create_field(
        env.db, env.group.account_id, "Intern", FieldKind.TEXT, visibility=FieldVisibility.EDIT
    )
    env.person("1", "Anna", "Beispiel")
    own = make(env, columns=[ColumnSpec(ListColumnKind.FIELD, field.id)], group_by="status")

    table = build_table(env.db, own, READER)

    assert (table.columns, table.rows, table.groups) == ((), (), ())
    with pymupdf.open(stream=render_list(ListSheet(table, "Beispiel")), filetype="pdf") as pdf:
        assert "Keine Einträge." in pdf[0].get_text()


def test_missing_mandates_need_the_fees_right(env: Env) -> None:
    """Without the right the filter cannot be chosen, and such a list shows nobody."""
    env.person("1", "Anna", "Beispiel")
    for wanted in ("any", "mandate"):
        assert refused(env, {"incomplete": wanted}, EDITOR).status == 403
    own = make(env, incomplete="any")

    assert rows(env, own) == [("Anna Beispiel",)]
    table = build_table(env.db, own, EDITOR)
    assert table.rows == () and "Beiträge" in table.missing[0]
    # An editor without the right may still change the rest
    own_lists.update_list(env.db, own, {"incomplete": "any", "name": "Lücken"}, EDITOR)
    assert own.name == "Lücken"
    assert rows(env, make(env, "Kontakte", EDITOR, incomplete="contacts")) == [("Anna Beispiel",)]


# ---- changes -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "status", "field"),
    [
        ({"name": " "}, 422, "name"),
        ({"name": "x" * 121}, 422, "name"),
        ({"description": "x" * 501}, 422, "description"),
        ({"columns": []}, 422, "columns"),
        ({"columns": [NAME] * 16}, 422, "columns"),
        ({"columns": [NAME, NAME]}, 422, "columns.1.kind"),
        ({"columns": [NAME, ColumnSpec(ListColumnKind.BLANK)]}, 422, "columns.1.label"),
        ({"columns": [ColumnSpec(ListColumnKind.FIELD)]}, 422, "columns.0.field_id"),
        ({"columns": [ColumnSpec(ListColumnKind.FIELD, uuid.uuid4())]}, 422, "columns.0.field_id"),
        ({"status_id": uuid.uuid4()}, 422, "status_id"),
        ({"instrument_id": uuid.uuid4()}, 422, "instrument_id"),
        ({"field_id": uuid.uuid4(), "field_value": "1"}, 422, "field_id"),
        ({"field_value": "1"}, 422, "field_id"),
        ({"age_from": 151}, 422, "age_from"),
        ({"age_to": -1}, 422, "age_to"),
        ({"age_from": 20, "age_to": 10}, 422, "age_to"),
        ({"birth_month": 13}, 422, "birth_month"),
        ({"incomplete": "alles"}, 422, "incomplete"),
        ({"sort": "iban"}, 422, "sort"),
        ({"group_by": "iban"}, 422, "group_by"),
    ],
)
def test_wrong_input_names_its_field(env: Env, changes: dict, status: int, field: str) -> None:
    """Each refusal tells which field is wrong."""
    error = refused(env, changes)
    assert (error.status, error.field) == (status, field) and str(error)


def test_values_of_another_kind_or_club_are_refused(env: Env) -> None:
    """A filter only takes a value of its own list and of the own club."""
    area = env.value(ValueKind.AREA, "Pausiert")
    assert refused(env, {"status_id": area.id}).field == "status_id"
    with pytest.raises(OwnListError) as caught:
        own_lists.create_list(
            env.db,
            env.foreign.account_id,
            {"name": "Fremd", "columns": [NAME], "area_id": area.id},
            KEEPER,
        )
    assert caught.value.field == "area_id"


def test_two_empty_columns_and_a_taken_name(env: Env) -> None:
    """Empty columns may repeat, a name may not, whatever its case."""
    blank = ColumnSpec(ListColumnKind.BLANK, None, "Unterschrift")
    own = make(env, columns=[NAME, blank, blank])
    assert [column.label for column in own.columns] == ["", "Unterschrift", "Unterschrift"]
    error = refused(env, {"name": "FREIZEIT"})
    assert (error.status, error.field, error.api_code) == (409, "name", "already_exists")


def test_copy_takes_everything_but_what_is_gone(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """The copy has its own name and keeps the note of a filter that is gone."""
    area = env.value(ValueKind.AREA, "Pausiert")
    field = fields.create_field(env.db, env.group.account_id, "Größe", FieldKind.TEXT)
    own = make(
        env,
        area_id=area.id,
        age_to=20,
        landscape=True,
        sort="-age",
        columns=[NAME, ColumnSpec(ListColumnKind.FIELD, field.id)],
    )
    values.delete_value(env.db, area)
    fields.delete_field(env.db, field)
    env.db.commit()
    env.db.expire_all()

    copies = [own_lists.copy_list(env.db, own, KEEPER) for _count in range(2)]

    assert [copy.name for copy in copies] == ["Kopie von Freizeit", "Kopie von Freizeit (2)"]
    copy = copies[0]
    assert (copy.area_name, copy.age_to, copy.landscape, copy.sort) == (
        "Pausiert",
        20,
        True,
        "-age",
    )
    assert [column.kind for column in copy.columns] == [ListColumnKind.NAME]
    assert rows(env, copy) == []
    long = make(env, "x" * 120)
    assert len(own_lists.copy_list(env.db, long, KEEPER).name) == 120
    env.db.flush()

    monkeypatch.setattr(own_lists, "MAX_LISTS", 5)
    with pytest.raises(OwnListError) as caught:
        own_lists.copy_list(env.db, own, KEEPER)
    assert (caught.value.status, caught.value.api_code) == (409, "limit_reached")


# ---- PDF -----------------------------------------------------------------------------------


def test_pdf_across_with_groups_and_lines_to_write_on(env: Env) -> None:
    """The PDF lies across, repeats the headings per group and has the same people as the page."""
    for number in range(1, 61):
        env.person(
            str(number), "Anna", f"Nummer{number:02}", city="Beispielstadt" if number < 40 else ""
        )
    own = make(
        env,
        columns=[NAME, ColumnSpec(ListColumnKind.BLANK, None, "Unterschrift")],
        group_by="city",
        landscape=True,
    )
    table = build_table(env.db, own, KEEPER)

    with pymupdf.open(stream=render_list(ListSheet(table, "Beispiel")), filetype="pdf") as pdf:
        assert pdf.page_count > 1
        assert all(page.rect.width > page.rect.height for page in pdf)
        text = "\n".join(page.get_text() for page in pdf)
        assert all("Unterschrift" in page.get_text() for page in pdf)
    assert text.count("Nummer") == 60
    assert "Beispielstadt (39)" in text and "Ohne Ort (21)" in text


def test_pdf_upright_tells_what_is_missing(env: Env) -> None:
    """A list without people is a page that says why."""
    area = env.value(ValueKind.AREA, "Pausiert")
    own = make(env, area_id=area.id)
    values.delete_value(env.db, area)
    env.db.commit()
    env.db.expire_all()

    sheet = ListSheet(build_table(env.db, own, KEEPER), "Beispiel")

    with pymupdf.open(stream=render_list(sheet), filetype="pdf") as pdf:
        assert pdf[0].rect.width < pdf[0].rect.height
        text = pdf[0].get_text()
    assert "Keine Einträge." in text and "„Pausiert“ gibt es nicht mehr" in text


# ---- API -----------------------------------------------------------------------------------


def test_life_of_a_list_through_the_api(env: Env) -> None:
    """A list is made, read, filled, changed, copied and deleted; what is left out stays."""
    youth = env.value(ValueKind.AREA, "Pausiert")
    anna = env.person("1", "Anna", "Beispiel", birth_date=years_ago(15))
    env.person("2", "Bernd", "Muster", birth_date=years_ago(15))
    period(env, RegisterAreaPeriod, anna, youth.id)

    made = env.client.post(
        OWN,
        json={
            "name": " Jugendfreizeit ",
            "columns": [{"kind": "name"}, {"kind": "blank", "label": "Unterschrift"}],
            "area_id": str(youth.id),
            "age_to": 17,
        },
        headers=env.headers,
    )
    assert made.status_code == 201, made.text
    body = made.json()
    path = f"{OWN}/{body['id']}"
    assert body["name"] == "Jugendfreizeit" and body["sort_mode"] == "name"
    assert body["columns"] == [
        {"kind": "name", "field_id": None, "title": "Name"},
        {"kind": "blank", "field_id": None, "title": "Unterschrift"},
    ]
    assert body["missing"] == [] and body["shows_nobody"] is False
    assert env.client.get(OWN, headers=env.headers).json() == [body]
    assert env.client.get(path, headers=env.headers).json() == body

    table = env.client.get(f"{path}/table", headers=env.headers).json()
    assert table["columns"] == ["Name", "Unterschrift"]
    assert table["rows"] == [["Anna Beispiel", ""]]
    assert table["on"] == today().isoformat()

    changed = env.client.patch(
        path,
        json={
            "area_id": None,
            "group_by": "area",
            "landscape": True,
            "search_text": "beispiel muster",
            "sort_mode": "-name",
        },
        headers=env.headers,
    ).json()
    assert (changed["search_text"], changed["sort_mode"]) == ("beispiel muster", "-name")
    assert env.client.get(f"{path}/table", headers=env.headers).json()["rows"] == []
    env.client.patch(path, json={"search_text": None}, headers=env.headers)
    assert changed["area_id"] is None and changed["age_to"] == 17 and changed["landscape"] is True
    table = env.client.get(f"{path}/table", headers=env.headers).json()
    assert table["group_label"] == "Bereich"
    assert table["groups"] == [
        {"title": "Pausiert", "count": 1},
        {"title": "Ohne Bereich", "count": 1},
    ]

    copy = env.client.post(f"{path}/copy", headers=env.headers)
    assert copy.status_code == 201 and copy.json()["name"] == "Kopie von Jugendfreizeit"
    assert env.client.delete(path, headers=env.headers).status_code == 204
    assert env.client.get(path, headers=env.headers).status_code == 404
    assert env.db.query(RegisterPerson).count() == 2


def test_api_refusals_carry_field_and_code(env: Env) -> None:
    """Wrong columns and a taken name come with the place and a code an app can read."""
    make(env)
    own = {"name": "Freizeit", "columns": [{"kind": "name"}]}
    taken = env.client.post(OWN, json=own, headers=env.headers)
    assert (taken.status_code, taken.json()["detail"]["code"]) == (409, "already_exists")
    twice = {"name": "Neu", "columns": [{"kind": "name"}, {"kind": "name"}]}
    refusal = env.client.post(OWN, json=twice, headers=env.headers)
    assert refusal.status_code == 422 and "columns.1.kind" in refusal.text
    for wrong in ({"columns": [{"kind": "iban"}]}, {"columns": [{"kind": "memo"}]}, {"x": 1}):
        assert env.client.post(OWN, json={**own, **wrong}, headers=env.headers).status_code == 422


def test_readers_open_lists_and_editors_change_them(env: Env) -> None:
    """``mitglieder.lesen`` opens a list, changing takes ``mitglieder.bearbeiten``."""
    own = make(env)
    path = f"{OWN}/{own.id}"
    env.give("committee")
    read = env.client.get(f"{path}/table", headers=env.headers).status_code
    writes = {
        env.client.post(
            OWN, json={"name": "A", "columns": [{"kind": "name"}]}, headers=env.headers
        ).status_code,
        env.client.patch(path, json={"name": "A"}, headers=env.headers).status_code,
        env.client.post(f"{path}/copy", headers=env.headers).status_code,
        env.client.delete(path, headers=env.headers).status_code,
    }
    env.give(None)
    assert read == 200 and writes == {403}
    assert env.client.get(path, headers=env.headers).status_code in (403, 404)


def test_lists_of_another_club_do_not_exist(env: Env) -> None:
    """Every route answers 404 for a list of the foreign club, and the own list is not changed."""
    foreign = own_lists.create_list(
        env.db, env.foreign.account_id, {"name": "Fremd", "columns": [NAME]}, KEEPER
    )
    env.db.commit()
    path = f"{OWN}/{foreign.id}"
    answers = {
        env.client.get(path, headers=env.headers).status_code,
        env.client.get(f"{path}/table", headers=env.headers).status_code,
        env.client.patch(path, json={"name": "A"}, headers=env.headers).status_code,
        env.client.post(f"{path}/copy", headers=env.headers).status_code,
        env.client.delete(path, headers=env.headers).status_code,
    }
    assert answers == {404}
    assert env.client.get(OWN, headers=env.headers).json() == []
