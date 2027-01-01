# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo letters of the module Ausschuss (#1433): shared address book, a template and two letters.

An invitation to the festival waits as a draft for two clubs of the address book, with the place
holder of the project filled and the one of the recipient still in the text. A letter to the town
is sent and holds its PDF. Everything is written through the services, so history, checks and the
PDF are those of the app. Names and addresses are invented; a group never writes to itself.
"""

from dataclasses import replace

from sqlalchemy.orm import Session

from tutti.address_book.service import AddressValues, create_address
from tutti.config import Settings
from tutti.models import Group, PlanningProject, User
from tutti.modules.ausschuss.letter_setup import (
    LetterSettings,
    TemplateValues,
    create_letter_template,
    store_letter_settings,
)
from tutti.modules.ausschuss.letters import (
    RecipientValues,
    create_letter,
    mark_sent,
    starting_values,
)
from tutti.seed.language import english

# Address book: (name, person, address, email, salutation), German and English
ADDRESSES = (
    (
        (
            "Brassband Musterhausen",
            "Erika Muster",
            "Probenweg 4\n12346 Musterhausen",
            "vorstand@brassband.example.org",
            "Liebe Erika,",
        ),
        (
            "Sampleton Brass Band",
            "Erica Sample",
            "4 Rehearsal Lane\nSampleton SA1 2MP",
            "chair@brassband.example.org",
            "Dear Erica,",
        ),
    ),
    (
        (
            "Stadtkapelle Beispielstadt",
            "Max Beispiel",
            "Am Stadtpark 1\n12345 Beispielstadt",
            "info@stadtkapelle.example.org",
            None,
        ),
        (
            "Exampleton Town Band",
            "Max Example",
            "1 Park Road\nExampleton EX1 1PL",
            "info@townband.example.org",
            None,
        ),
    ),
    (
        (
            "Trachtenverein Musterhausen",
            None,
            "Lindenstraße 12\n12346 Musterhausen",
            "post@trachtenverein.example.org",
            None,
        ),
        (
            "Sampleton Folk Dancers",
            None,
            "12 Lime Street\nSampleton SA1 2MP",
            "post@folkdancers.example.org",
            None,
        ),
    ),
)
TOWN = (
    ("Stadt Beispielstadt, Kulturamt", "Rathausplatz 1\n12345 Beispielstadt"),
    ("Exampleton Council, Arts Office", "1 Town Hall Square\nExampleton EX1 1PL"),
)
INVITATION = (
    TemplateValues(
        name="Einladung an Vereine",
        subject="Einladung zum {projekt}",
        salutation="Liebe Musikfreunde,",
        body=(
            "hiermit laden wir den Verein **{verein}** herzlich zu unserem {projekt} ein.\n\n"
            "Wir würden uns freuen, wenn ihr mit einer Abordnung dabei seid. Für das leibliche "
            "Wohl ist gesorgt:\n\n- Mittagstisch ab 11:30 Uhr\n- Kaffee und Kuchen am Nachmittag\n"
            "- Unterhaltungsmusik am Abend\n\nBitte gebt uns bis zwei Wochen vorher Bescheid, mit "
            "wie vielen Personen ihr kommt. Dann reservieren wir euch gerne Plätze."
        ),
        closing="Mit musikalischen Grüßen",
    ),
    TemplateValues(
        name="Invitation to clubs",
        subject="Invitation: {projekt}",
        salutation="Dear friends of music,",
        body=(
            "we warmly invite **{verein}** to our {projekt}.\n\n"
            "We would be delighted to welcome a group of yours. There will be plenty to eat and "
            "drink:\n\n- Lunch from 11:30 am\n- Coffee and cake in the afternoon\n"
            "- Live music in the evening\n\nPlease let us know two weeks in advance how many of "
            "you will come, and we will gladly keep seats for you."
        ),
        closing="With musical greetings",
    ),
)
PERMIT = (
    (
        "Nutzung des Stadtparks für unser Sommerkonzert",
        "Sehr geehrte Damen und Herren,",
        "wir möchten auch in diesem Jahr ein Konzert im Stadtpark geben und bitten um die "
        "Erlaubnis, die Fläche vor dem Pavillon zu nutzen.\n\nDer Aufbau beginnt am Nachmittag, "
        "nach dem Konzert räumen wir den Platz noch am selben Abend. Die Haftpflichtversicherung "
        "des Vereins deckt die Veranstaltung ab.",
        "Mit freundlichen Grüßen",
    ),
    (
        "Use of the town park for our summer concert",
        "Dear Sir or Madam,",
        "we would like to give a concert in the town park again this year and ask for permission "
        "to use the area in front of the pavilion.\n\nWe set up in the afternoon and clear the "
        "ground the same evening after the concert. The liability insurance of the club covers "
        "the event.",
        "Yours faithfully",
    ),
)


def seed_letters(
    db: Session, settings: Settings, group: Group, writer: User, festival: PlanningProject | None
) -> None:
    """Writes address book, template, letterhead and two letters of one group.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: The group, with its committee.
    :param writer: Who writes the letters.
    :param festival: Project the invitation belongs to; without one there is no invitation.
    """
    pick = 1 if english(group) else 0
    street = ("Musikweg 2, 12345 Beispielstadt", "2 Music Road, Exampleton EX1 1PL")[pick]
    footer = (
        f"{group.name}\n{street}\n\nkontakt@verein.example.org\nwww.verein.example.org",
        f"{group.name}\n{street}\n\ncontact@club.example.org\nwww.club.example.org",
    )[pick]
    store_letter_settings(db, group, LetterSettings(f"{group.name}, {street}", footer))
    book = [
        create_address(db, group, AddressValues(*texts[pick]))
        for texts in ADDRESSES
        # The name of the group ends in "e.V.", the entry has it without
        if not group.name.startswith(texts[pick][0])
    ]
    town = create_address(
        db, group, AddressValues(name=TOWN[pick][0], address=TOWN[pick][1], note=None)
    )
    template = create_letter_template(db, group, INVITATION[pick])
    place = ("Beispielstadt", "Exampleton")[pick]
    role = ("Schriftführung", "Secretary")[pick]
    subject, salutation, body, closing = PERMIT[pick]
    permit = create_letter(
        db,
        group,
        writer,
        replace(
            starting_values(db, group, writer),
            subject=subject,
            salutation=salutation,
            body=body,
            closing=closing,
            place=place,
            signer_role=role,
        ),
        addressed=[RecipientValues(address_id=town.id)],
    )
    mark_sent(db, settings, group, permit, check_quota=False)
    if festival is None:
        return
    create_letter(
        db,
        group,
        writer,
        replace(starting_values(db, group, writer, template), project_id=festival.id),
        addressed=[RecipientValues(address_id=each.id) for each in book[:2]],
        may_link_project=True,
    )
