# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo regulations of the module Ausschuss (#752): an invented statute and rules of procedure.

Every demo group with a committee gets a short invented statute of 14 sections in two versions
and one invented set of rules of procedure with one version. The older statute is superseded and
the newer one in force; the newer one changes a paragraph (§ 5 Abs. 1), adds one (§ 8 Abs. 6),
drops one (§ 11 Abs. 2) and renames a section (§ 12), so the comparison shows all four kinds.
The texts are made up for the demo and are no real statute of any club (the repo ships none);
the club name is the one of the group. ``say(group)`` picks German or English.

The versions go through the services (``bylaws``), so history and checks are those of the app.
No decision of a general meeting is linked: the demo has none.
"""

from datetime import date, timedelta

from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import BylawKind, CommitteeBylaw, Group
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput

# One section: number, (German, English heading), [(German, English paragraph)]
_Section = tuple[str, tuple[str, str], list[tuple[str, str]]]

STATUTE: list[_Section] = [
    (
        "1",
        ("Name und Sitz", "Name and seat"),
        [
            ("Der Verein führt den Namen {club}.", "The association is called {club}."),
            ("Er hat seinen Sitz am Ort der Gruppe.", "Its seat is the place of the group."),
        ],
    ),
    (
        "2",
        ("Zweck", "Purpose"),
        [
            ("Der Verein pflegt die Blasmusik.", "The association cultivates wind music."),
            ("Er ist gemeinnützig.", "It is non-profit."),
        ],
    ),
    (
        "3",
        ("Mitgliedschaft", "Membership"),
        [
            ("Mitglied kann jede Person werden.", "Anyone can become a member."),
            ("Über die Aufnahme entscheidet der Vorstand.", "The board decides on admission."),
        ],
    ),
    (
        "4",
        ("Ende der Mitgliedschaft", "End of membership"),
        [("Die Mitgliedschaft endet durch Austritt.", "Membership ends by resignation.")],
    ),
    (
        "5",
        ("Beiträge", "Fees"),
        [
            ("Der Jahresbeitrag beträgt 20 Euro.", "The annual fee is 20 euros."),
            ("Jugendliche zahlen die Hälfte.", "Young people pay half."),
        ],
    ),
    (
        "6",
        ("Organe", "Bodies"),
        [
            (
                "Organe sind die Mitgliederversammlung und der Vorstand.",
                "The bodies are the general meeting and the board.",
            )
        ],
    ),
    (
        "7",
        ("Mitgliederversammlung", "General meeting"),
        [
            ("Sie tritt einmal im Jahr zusammen.", "It meets once a year."),
            (
                "Die Einladung erfolgt vier Wochen vorher.",
                "The invitation goes out four weeks before.",
            ),
        ],
    ),
    (
        "8",
        ("Vorstand", "Board"),
        [
            ("Der Vorstand besteht aus fünf Personen.", "The board consists of five people."),
            (
                "Der Verein wird durch zwei Vorstandsmitglieder gemeinsam vertreten.",
                "Two board members together represent the association.",
            ),
            ("Der Vorstand wird für zwei Jahre gewählt.", "The board is elected for two years."),
            ("Er führt die laufenden Geschäfte.", "It runs the daily business."),
            ("Er tagt nach Bedarf.", "It meets as needed."),
        ],
    ),
    (
        "9",
        ("Beschlüsse", "Decisions"),
        [
            (
                "Beschlüsse werden mit einfacher Mehrheit gefasst.",
                "Decisions are taken by simple majority.",
            )
        ],
    ),
    (
        "10",
        ("Kasse", "Finances"),
        [("Die Kasse wird jährlich geprüft.", "The accounts are audited every year.")],
    ),
    (
        "11",
        ("Musikalische Leitung", "Music direction"),
        [
            ("Die Leitung bestimmt das Programm.", "The director sets the programme."),
            ("Sie berichtet dem Vorstand.", "The director reports to the board."),
        ],
    ),
    (
        "12",
        ("Jugend", "Youth"),
        [("Die Jugend gibt sich eine eigene Ordnung.", "The youth has its own regulations.")],
    ),
    (
        "13",
        ("Änderung der Satzung", "Amending the statute"),
        [
            (
                "Änderungen brauchen drei Viertel der Stimmen.",
                "Amendments need three quarters of the votes.",
            )
        ],
    ),
    (
        "14",
        ("Auflösung", "Dissolution"),
        [
            (
                "Bei Auflösung fällt das Vermögen an die Stadt.",
                "On dissolution the assets go to the town.",
            )
        ],
    ),
]

PROCEDURE: list[_Section] = [
    (
        "1",
        ("Sitzungen", "Meetings"),
        [("Der Vorstand lädt eine Woche vorher ein.", "The board invites one week before.")],
    ),
    (
        "2",
        ("Tagesordnung", "Agenda"),
        [("Wer ein Thema hat, meldet es beim Vorstand.", "Whoever has a topic tells the board.")],
    ),
    (
        "3",
        ("Beschlussfähigkeit", "Quorum"),
        [
            (
                "Der Vorstand ist bei drei Anwesenden beschlussfähig.",
                "The board has a quorum with three present.",
            ),
            ("Das Protokoll führt die Schriftführung.", "The secretary keeps the minutes."),
        ],
    ),
    (
        "4",
        ("Protokoll", "Minutes"),
        [
            (
                "Das Protokoll wird bei der nächsten Sitzung freigegeben.",
                "The minutes are released at the next meeting.",
            )
        ],
    ),
]


def _inputs(sections: list[_Section], english: bool) -> list[SectionInput]:
    """Turns the table of a regulation into the input of ``replace_outline``.

    :param sections: Sections with their paragraphs.
    :param english: Whether to take the English texts.
    :return: The sections, paragraphs numbered from 1.
    """
    index = 1 if english else 0
    return [
        SectionInput(
            number,
            heading[index],
            [ParagraphInput(text[index], str(place)) for place, text in enumerate(texts, 1)],
        )
        for number, heading, texts in sections
    ]


def _newer_statute() -> list[_Section]:
    """Derives the newer statute from the older: one paragraph changed, added, dropped and a title.

    :return: The sections of the newer version.
    """
    result: list[_Section] = []
    for number, heading, texts in STATUTE:
        texts = list(texts)
        if number == "5":
            texts[0] = (
                "Der Jahresbeitrag beträgt 24 Euro.",
                "The annual fee is 24 euros.",
            )
        elif number == "8":
            texts.append(
                (
                    "Zwei Vorstandsmitglieder dürfen den Verein auch digital vertreten.",
                    "Two board members may also represent the association digitally.",
                )
            )
        elif number == "11":
            texts = texts[:1]
        elif number == "12":
            heading = ("Jugendarbeit", "Youth work")
        result.append((number, heading, texts))
    return result


def _publish(
    db: Session,
    bylaw,  # noqa: ANN001
    label: str,
    outline: list[SectionInput],
    adopted_on: date,
    in_force_from: date,
    body: str,
) -> None:
    """Writes a version and puts it in force.

    :param db: Database session.
    :param bylaw: The regulation.
    :param label: Name of the version.
    :param outline: Its sections.
    :param adopted_on: Day it was adopted.
    :param in_force_from: First day it applies.
    :param body: Body that adopted it.
    """
    version = bylaws.create_version(db, bylaw, None, label)
    bylaws.replace_outline(db, version, outline)
    bylaws.adopt_version(db, version, adopted_on=adopted_on, adopted_by=body)
    bylaws.put_in_force(db, version, in_force_from=in_force_from)


def _with_club(text: str, club: str) -> str:
    """Puts the club name into a text; no second period after a name that ends with one.

    :param text: Text with the placeholder ``{club}``.
    :param club: Name of the group, possibly ending in a period ("… e.V.").
    :return: The text; "…heißt {club}." gives "…heißt Name e.V." and not "…e.V..".
    """
    if club.endswith(".") and text.endswith("{club}."):
        text = text[:-1]
    return text.replace("{club}", club)


def seed_bylaws(db: Session, group: Group, english: bool) -> CommitteeBylaw:
    """Writes the demo statute with two versions and the rules of procedure of a group.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param english: Whether the group is seeded in English.
    :return: The statute, for the draft of the next version (``ausschuss_versammlung``).
    """
    club = group.name
    statute = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Statute" if english else "Satzung")
    assembly = "General meeting" if english else "Mitgliederversammlung"
    old = _inputs(STATUTE, english)
    new = _inputs(_newer_statute(), english)
    for outline in (old, new):
        for section in outline:
            for index, paragraph in enumerate(section.paragraphs):
                section.paragraphs[index] = ParagraphInput(
                    _with_club(paragraph.text, club), paragraph.number
                )
    _publish(
        db,
        statute,
        "Version 2018" if english else "Fassung 2018",
        old,
        date(2018, 3, 10),
        date(2018, 4, 1),
        assembly,
    )
    adopted = today() - timedelta(days=215)
    _publish(
        db,
        statute,
        "Version 2026" if english else "Fassung 2026",
        new,
        adopted,
        adopted + timedelta(days=15),
        assembly,
    )
    rules = bylaws.create_bylaw(
        db, group, BylawKind.PROCEDURE, "Rules of procedure" if english else "Geschäftsordnung"
    )
    _publish(
        db,
        rules,
        "Version 2022" if english else "Fassung 2022",
        _inputs(PROCEDURE, english),
        date(2022, 5, 5),
        date(2022, 5, 5),
        "Board" if english else "Vorstand",
    )
    return statute
