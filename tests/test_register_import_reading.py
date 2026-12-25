# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of how the member import reads the columns of a list (#722), without a database.

A matrix of usual headers and cells against what the row says about the person. The rule behind all
of them: only a known header and a cell that is a day, a yes or a no count. Everything else is named
and gives nobody a status, an area or a function. All lists are invented. What becomes of the rows
is tested in ``test_register_import.py``.
"""

import pytest

from tutti.models import StatusMeaning
from tutti.modules.mitglieder.register_import.reading import (
    guess_roles,
    read_rows,
    unused_columns,
)
from tutti.table_import import Sheet, Table

# The normalized names of the values of the club, as ``guess_roles`` takes them
NAMES = {
    "area": frozenset({"stammorchester", "foerderverein"}),
    "status": frozenset({"aktiv", "passivfoerdernd", "ehrenmitglied", "ausgetreten"}),
    "function": frozenset({"kassier"}),
}
WHO = "Nummer;Vorname;Name"


def read(text: str) -> tuple[list[list[str]], list[int], list[str]]:
    """Reads a list whose first three columns are number and name.

    :param text: Header and rows without those columns, cells separated by semicolons.
    :return: Per row what it says about the person; the number of its problems; the headers of the
        columns that are left out.
    """
    header, *lines = text.split("\n")
    rows = tuple((str(n), "Anna", f"Beispiel{n}", *x.split(";")) for n, x in enumerate(lines))
    sheet = Sheet("Liste", Table(tuple(f"{WHO};{header}".split(";")), rows))
    roles = guess_roles([sheet], {}, NAMES)
    found = read_rows([sheet], roles)
    said = [
        [f"{v.name} {v.since}" if v.since else v.name for v in row.values] + row.instruments
        for row in found
    ]
    return said, [len(row.problems) for row in found], unused_columns(sheet, roles[0])


@pytest.mark.parametrize(
    ("text", "said"),
    [
        # An empty cell never says anything, whatever the rest of the column holds
        (
            "Status;Ehrenmitglied seit\nAktiv;\nAktiv;01.01.2020",
            [["Aktiv"], ["Aktiv", "Ehrenmitglied"]],
        ),
        ("Aktiv seit\n01.01.2020\n01.01.2020\n", [["Aktiv"], ["Aktiv"], []]),
        ("Förderverein;Förderverein seit\n;\nja;01.01.2020", [[], ["Förderverein"] * 2]),
        # Yes and no, as people and as a workbook write them
        ("Förderverein\nja\nWAHR\nTrue\nyes\ny\nX\n1", [["Förderverein"]] * 7),
        ("Kassier\nnein\nFALSCH\nFalse\nno\nn\nkein\nkeine\n0\n-\n", [[]] * 10),
        # The name of a value may be written in another way
        ("PASSIV / FÖRDERND seit\n2020-01-01", [["PASSIV / FÖRDERND"]]),
        ("Förderverein (seit)\n2020-01-01", [["Förderverein"]]),
        # Cells that name a value are taken as they are, the user assigns them
        (
            "Status;Funktion\nNicht mehr aktiv;-\nnein;1. Vorstand",
            [["Nicht mehr aktiv"], ["1. Vorstand"]],
        ),
        ("Instrument\n-\nTuba\nFALSCH", [[], ["Tuba"], []]),
        # The day somebody left
        (
            "Aktiv seit;Austritt\n01.01.2001;31.12.2015\n01.01.2001;",
            [["Aktiv", "Austritt"], ["Aktiv"]],
        ),
    ],
)
def test_what_a_cell_says(text: str, said: list[list[str]]) -> None:
    """Days are left out here, the names are what counts."""
    names, problems, _unused = read(text)
    assert [[value.split(" 20")[0] for value in row] for row in names] == said
    assert problems == [0] * len(said)


@pytest.mark.parametrize(
    "cell",
    ["2010", "Sommer 2003", "verstorben 2015", "bis 2010", "2005-2010", "31.02.2005", "vielleicht"]
    + ["01.01.05", "Herr Muster"],
)
@pytest.mark.parametrize("header", ["Aktiv seit", "Förderverein", "Kassier", "Ausgetreten"])
def test_an_unclear_cell_gives_nothing(header: str, cell: str) -> None:
    """Neither a day nor yes or no: it is named at the person."""
    assert read(f"{header}\n{cell}") == ([[]], [1], [])


@pytest.mark.parametrize(
    "header",
    ["Verheiratet seit", "Mitglied seit", "Vorstandsmitglied seit", "Inaktiv seit", "Eintritt"]
    + ["Newsletter", "Eintrittsdatum", "Mitglied bis", "Ehrennadel", "Letzte Aktivität"]
    + ["Kündigung zum", "Bis", "Seit", "Beginn", "Jugendkapelle", "Fördernd seit", "Aktive"]
    + ["Geb.", "Date of birth", "Member since", "Ehrenmitglied der Stadt", "Aktiv (ja/nein)"],
)
def test_an_unknown_header_is_only_named(header: str) -> None:
    """A part of a known name is not that name, so the column waits for the user."""
    assert read(f"{header}\n2020-01-01\n2020-01-01") == ([[], []], [0, 0], [header])


def test_days_below_several_unknown_names_are_no_areas() -> None:
    """The club does not have the second one; an empty column loses nothing."""
    assert read("Ort;Stammorchester;Jugendkapelle\nDorf;;01.05.2010") == (
        [[]],
        [0],
        ["Jugendkapelle"],
    )


def test_a_name_of_two_lists_is_not_decided() -> None:
    """A status and an area called the same: only the user knows which one is meant."""
    sheet = Sheet("Liste", Table(("Aktiv seit",), (("2020-01-01",),)))
    names = {"status": frozenset({"aktiv"}), "area": frozenset({"aktiv"})}
    assert guess_roles([sheet], {}, names) == [[""]]
    assert guess_roles([sheet], {"aktivseit": "area_since"}, names) == [["area_since"]]


def test_the_lists_of_commusic_are_known_by_all_their_columns() -> None:
    """ "Fördernd" is no status of the club; one column more and the list is any other."""
    headers = ("Lfd. Nr.", "Vorname", "Name", "Fördernd seit", "Geburtsdatum", "Alter")
    cells = ("1", "Gerda", "Gönner", "01.01.2000", "07.07.1950", "76")
    sheet = Sheet("Liste", Table((*headers, "Instrument"), ((*cells, ""),)))
    roles = guess_roles([sheet], {}, NAMES)
    assert roles[0][3] == "status_since"
    value = read_rows([sheet], roles)[0].values[0]
    assert (value.name, value.meaning) == ("Fördernd", StatusMeaning.SUPPORTING)
    for extra in ((), ("Instrument", "Ort")):
        other = Sheet("Liste", Table((*headers, *extra), ((*cells, *extra),)))
        assert guess_roles([other], {}, NAMES)[0][3] == ""


def test_a_first_day_without_a_value_is_named() -> None:
    """ "Seit" belongs to the column directly before it, a day is never given to another value."""
    assert read("Ort;Seit\nDorf;2020-01-01")[2] == ["Seit"]
    assert read("Status;Instrument;Von\nAktiv;Tuba;2020-01-01") == (
        [["Aktiv", "Tuba"]],
        [0],
        ["Von"],
    )
    assert read("Status;Seit\nAktiv;2020-01-01\n;2020-01-01") == (
        [["Aktiv 2020-01-01"], []],
        [0, 1],
        [],
    )
    assert read("Förderverein;Seit\nja;2020-01-01") == ([["Förderverein 2020-01-01"]], [0], [])


def test_what_has_ended_is_not_running() -> None:
    """A value with a last day in the past would come in as if it still held."""
    said, problems, unused = read(
        "Funktion;Von;Bis\nChorleitung;2005-01-01;2010-01-01\nArchiv;2005-01-01;"
    )
    assert said == [[], ["Archiv 2005-01-01"]]
    assert problems == [1, 0] and unused == []
    assert read("Förderverein;Seit;Bis\nja;01.01.2005;31.12.2010") == ([[]], [1], [])
    said, problems, _unused = read("Aktiv seit;Aktiv bis\n2005-01-01;2010-01-01\n2005-01-01;")
    assert said == [[], ["Aktiv 2005-01-01"]] and problems == [1, 0]
    # The last day of another status leaves nothing that is certain
    assert read("Status;Aktiv bis\nPassiv;2010-01-01") == ([[]], [2], [])


def test_what_ends_today_or_later_still_runs() -> None:
    """ "heute" is no end, and a day to come is told because it is not taken over."""
    assert read("Funktion;Seit;Bis\nKassier;2005-01-01;heute") == (
        [["Kassier 2005-01-01"]],
        [0],
        [],
    )
    assert read("Funktion;Seit;Bis\nKassier;2005-01-01;01.01.2199") == (
        [["Kassier 2005-01-01"]],
        [1],
        [],
    )


@pytest.mark.parametrize(
    "text",
    [
        "Funktion;Seit\nKassier;2005-2010",
        "Funktion;Seit;Bis\nKassier;01.01.2005;2010",
        "Förderverein;Förderverein seit\nja;2005-2010",
        "Förderverein;Förderverein seit\nnein;01.01.2005",
        "Förderverein;Seit\nnein;01.01.2005",
        "Förderverein seit;Seit\n01.01.2005;01.01.2006",
    ],
)
def test_a_day_nobody_can_read_leaves_the_value_out(text: str) -> None:
    """It may have ended, so it must not come in as running."""
    assert read(text) == ([[]], [1], [])


@pytest.mark.parametrize(
    "text",
    [
        "Geburtsdatum\n05.10.0026",
        "Geburtsdatum\n05.10.3026",
        "Aktiv seit\n05.10.0026",
        "Aktiv seit\n05.10.3026",
        "Funktion;Seit\nKassier;0026-10-05",
        "Qualifikation;Seit\nD1;05.10.0026",
        # No course is that old, but somebody joined a club back then
        "Qualifikation;Seit\nD1;05.10.1885",
        "Funktion;Seit;Bis\nKassier;01.01.2005;05.10.0026",
    ],
)
def test_a_day_with_an_impossible_year_is_told_and_left_out(text: str) -> None:
    """The rule is the one of the card index (#1183), so nothing is refused while writing."""
    assert read(text) == ([[]], [1], [])


def test_a_day_long_ago_is_taken() -> None:
    """A card index also keeps the members of the first hour."""
    assert read("Aktiv seit;Geburtsdatum\n05.10.1885;01.02.1860") == (
        [["Aktiv 1885-10-05"]],
        [0],
        [],
    )


def test_an_end_in_the_year_9999_is_none() -> None:
    """Other programs write it for a time that is open; the end is told and not stored."""
    assert read("Funktion;Seit;Bis\nKassier;01.01.2005;31.12.9999") == (
        [["Kassier 2005-01-01"]],
        [1],
        [],
    )


def test_a_second_column_of_the_same_kind_is_named() -> None:
    """Only the first one counts; several contacts are all taken."""
    assert read("Ort;Wohnort;Telefon;Tel\nDorf;Stadt;0123 1;0123 2")[2] == ["Wohnort"]
    assert read("Ort;Wohnort\nDorf;Dorf")[2] == []


def test_several_remarks_are_joined() -> None:
    """No remark is lost and none stands twice."""
    text = "Bemerkung;Notiz;Kurznotiz\nTrägt die Fahne;Hat Schlüssel;Trägt die Fahne"
    rows = tuple([("1", "Anna", "Beispiel", *text.split("\n")[1].split(";"))])
    sheet = Sheet("Liste", Table(tuple(f"{WHO};{text.split(chr(10))[0]}".split(";")), rows))
    roles = guess_roles([sheet], {}, NAMES)
    assert read_rows([sheet], roles)[0].fields["remark"] == "Trägt die Fahne; Hat Schlüssel"
    assert unused_columns(sheet, roles[0]) == []


def test_a_number_beside_the_street_is_no_member_number() -> None:
    """It may be the one of the house, so the user decides."""
    sheet = Sheet("Liste", Table(("Name", "Straße", "Nummer"), (("Beispiel", "Am Bach", "7"),)))
    roles = guess_roles([sheet], {}, NAMES)
    assert roles == [["last_name", "street", ""]] and unused_columns(sheet, roles[0]) == ["Nummer"]
    assert guess_roles([sheet], {"nummer": "number"}, NAMES) == [["last_name", "street", "number"]]
    first = Sheet("Liste", Table(("Name", "Nummer", "Straße"), (("Beispiel", "7", "Am Bach"),)))
    assert guess_roles([first], {}, NAMES) == [["last_name", "number", "street"]]


@pytest.mark.parametrize(
    ("header", "cells", "names"),
    [
        ("Funktion;Verband;Funktion;Verband", "Kassier;;Archiv;Notenwart", ["", "Notenwart"]),
        ("Funktion;Seit;Verband;Funktion", "Kassier;;Rechner;Archiv", ["Rechner", ""]),
        (
            "Verband;Funktion;Verband;Funktion",
            "Rechner;Kassier;Notenwart;Archiv",
            ["Rechner", "Notenwart"],
        ),
        ("Verband;Funktion", "Rechner;Kassier", ["Rechner"]),
    ],
)
def test_the_name_of_the_association_belongs_to_its_function(
    header: str, cells: str, names: list[str]
) -> None:
    """The function before it, in a list that starts with the association the one after it."""
    headers = header.replace("Verband", "Verbandsbezeichnung").split(";")
    sheet = Sheet("Liste", Table(tuple(headers), (tuple(cells.split(";")),)))
    roles = guess_roles([sheet], {}, NAMES)
    assert [v.association_name for v in read_rows([sheet], roles)[0].values] == names
    assert unused_columns(sheet, roles[0]) == []


def test_a_contact_that_says_there_is_none_is_none() -> None:
    """ "keine" below a phone number is no number."""
    sheet = Sheet("Liste", Table(("Name", "Telefon", "E-Mail"), (("A", "keine", "-"),)))
    row = read_rows([sheet], guess_roles([sheet], {}, NAMES))[0]
    assert (row.contacts, row.problems) == ([], [])
