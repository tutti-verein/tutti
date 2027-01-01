# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the module Mitgliederverwaltung (#709): the card index of the demo club.

The card index belongs to the account, so it is written once for the groups of the demo account,
not per group (Beispielstadt, Musterhausen and Exampleton share it; the names of the values are
the German defaults, an English card index is not seeded). About forty invented people
(twenty running areas per group) show every state: running and ended status (Aktiv,
Passiv/Fördernd, Ehrenmitglied, Extern, Ausgetreten, Verstorben), several statuses at the
same time (the main status follows the value list), areas per group plus "Förderverein" and
"Pausiert", functions running and ended, instruments with a rank, and contacts with all
three levels of passing on. Four people are linked to the demo members of ``members`` (a
login) whose memberships then come from the card index (#713), one more person holds an open
access link, the others have no login. Names, addresses and numbers are invented; the phone numbers
sit in the range reserved for fiction, the domains end in ``.example``. Running it again
changes nothing. Where the card index already holds other people, the demo people come beside them
and nothing else changes: no data for the others, no lists or settings of the club, no module in
their groups (``DemoRegister``, #1026). The linked people and some others
have dated consents and the first linked person has changed the address, which shows as an open
notice "Geänderte Daten" (#715). ``seed_register_extras`` adds the custom fields with values and
the first photos (#716), ``seed_register_relations`` the family: a guardian with a login for a
child without one, external guardians and a minor without a guardian (#716), and
``seed_register_honours`` the catalogue of honours with awarded and planned ones (#717).
``seed_register_qualifications`` qualifications in every state and teacher data (#718).
``seed_register_fees`` fee kinds, fees and bank data (#719), ``seed_register_fee_runs`` a closed
fee run and a draft (#720). ``seed_register_own_lists`` lists the club made itself, one of them
with a filter and a column whose field is gone (#1439).
"""

import itertools
import secrets
import uuid
from collections.abc import Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupContext
from tutti.clock import now as clock_now
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.iban import iban_hint
from tutti.loans.service import record_loan
from tutti.models import (
    Account,
    ChangeGroup,
    ConsentKind,
    ContactKind,
    ContactScope,
    FeeChargeStatus,
    FeeRhythm,
    FieldKind,
    FieldVisibility,
    Group,
    HonourBasis,
    HonourIssuer,
    HonourState,
    ListColumnKind,
    ListGrouping,
    Loan,
    Membership,
    MembershipSource,
    PaymentMethod,
    PlanningPerson,
    RegisterAccessLink,
    RegisterAreaPeriod,
    RegisterBankAccess,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterField,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterInstrument,
    RegisterOwnListColumn,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    Role,
    ScoreSet,
    Sharing,
    StatusMeaning,
    User,
    ValueKind,
)
from tutti.modules.mitglieder.access import FEES, READ
from tutti.modules.mitglieder.access_links import LINK_VALID_DAYS, hash_token
from tutti.modules.mitglieder.active_years import yearly_day
from tutti.modules.mitglieder.fields import create_field, list_fields, set_field_value
from tutti.modules.mitglieder.honour_settings import set_honour_settings
from tutti.modules.mitglieder.honours import (
    Condition,
    DueEntry,
    create_default_honours,
    create_honour,
    due_entries,
    honorary_people,
)
from tutti.modules.mitglieder.membership_sync import sync_person
from tutti.modules.mitglieder.own_lists import ColumnSpec, ListViewer, all_lists, create_list
from tutti.modules.mitglieder.photos import store_photo
from tutti.modules.mitglieder.register import (
    ensure_default_values,
    next_member_number,
    running_on,
)
from tutti.modules.mitglieder.values import create_value
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.organisation.helpers import PersonValues, add_register_people, create_person
from tutti.seed.members import SUBJECT_PREFIX, instrument_named
from tutti.seed.samples import portrait_jpeg

MODULE_KEY = "mitglieder"

# Short names for the three levels of passing on
INTERN, CLUB, ASSOCIATION = Sharing.INTERN, Sharing.CLUB, Sharing.ASSOCIATION


@dataclass(frozen=True)
class Period:
    """A value with a start and an end, in days before today.

    :param name: Name of the value (status, area or function), or of the instrument.
    :param start: Days before today the period began, ``None`` for "from the beginning".
    :param end: Days before today it ended, ``None`` while it runs.
    :param rank: Rank of an instrument, 1 is the main instrument.
    """

    name: str
    start: int | None
    end: int | None = None
    rank: int = 1


@dataclass(frozen=True)
class Contact:
    """A contact entry of a person."""

    kind: ContactKind
    value: str
    sharing: Sharing
    scope: ContactScope = ContactScope.PRIVATE
    remark: str = ""


@dataclass(frozen=True)
class SeedPerson:
    """An invented person of the card index.

    :param first_name: First name.
    :param last_name: Last name, also the name of the linked demo member with the first name.
    :param street: Street with number, invented.
    :param city: ``"Beispielstadt"`` or ``"Musterhausen"``.
    :param born_years_ago: Age in years, the birth day is spread by the order.
    :param linked: Whether the person is the demo member of that name (has a login).
    :param statuses: Status periods.
    :param areas: Area periods; the names are group names or "Förderverein"/"Pausiert".
    :param functions: Function periods.
    :param instruments: Instruments by name.
    :param contacts: Contact entries.
    :param remark: Short remark of the sheet.
    :param memo: Internal note of the board.
    :param gema_free: Whether the person is exempt from GEMA fees (children).
    :param no_honours: Whether the person wants no further honours (#1410).
    """

    first_name: str
    last_name: str
    street: str
    city: str
    born_years_ago: int
    linked: bool = False
    statuses: tuple[Period, ...] = ()
    areas: tuple[Period, ...] = ()
    functions: tuple[Period, ...] = ()
    instruments: tuple[Period, ...] = ()
    contacts: tuple[Contact, ...] = ()
    remark: str = ""
    memo: str = ""
    gema_free: bool = False
    no_honours: bool = False
    extra: dict = field(default_factory=dict)


YEAR = 365
BEISPIELSTADT = "Stadtkapelle Beispielstadt e.V."
MUSTERHAUSEN = "Brassband Musterhausen"
PHONE = ContactKind.PHONE
MOBILE = ContactKind.MOBILE
EMAIL = ContactKind.EMAIL
BUSINESS = ContactScope.BUSINESS

PEOPLE = (
    SeedPerson(
        "Clara",
        "Probe",
        "Notenweg 1",
        "Beispielstadt",
        41,
        linked=True,
        statuses=(Period("Aktiv", 15 * YEAR),),
        areas=(Period(BEISPIELSTADT, 15 * YEAR),),
        functions=(Period("Notenwart(in)", 6 * YEAR),),
        instruments=(Period("Klarinette", None), Period("Flöte", None, rank=2)),
        contacts=(
            Contact(MOBILE, "0555 0100 101", ASSOCIATION),
            Contact(EMAIL, "clara.probe@beispielstadt.example", CLUB),
            Contact(PHONE, "0555 0100 102", INTERN, BUSINESS, "Büro, nur Vorstand"),
        ),
    ),
    SeedPerson(
        "Lena",
        "Beispiel",
        "Hauptstraße 12",
        "Beispielstadt",
        34,
        linked=True,
        statuses=(Period("Aktiv", 9 * YEAR),),
        areas=(Period(BEISPIELSTADT, 9 * YEAR),),
        functions=(
            Period("1. Vorsitzende(r)", 2 * YEAR),
            Period("2. Vorsitzende(r)", 5 * YEAR, 2 * YEAR),
        ),
        instruments=(Period("Flöte", None),),
        contacts=(
            Contact(MOBILE, "0555 0100 201", CLUB),
            Contact(EMAIL, "lena.beispiel@beispielstadt.example", ASSOCIATION),
        ),
    ),
    SeedPerson(
        "Tom",
        "Muster",
        "Lindenallee 7",
        "Beispielstadt",
        29,
        linked=True,
        statuses=(Period("Aktiv", 7 * YEAR),),
        areas=(Period(BEISPIELSTADT, 7 * YEAR),),
        functions=(
            Period("Kassier(in)", 3 * YEAR),
            Period("Schriftführer(in)", 6 * YEAR, 3 * YEAR),
        ),
        instruments=(Period("Klarinette", None),),
        contacts=(Contact(EMAIL, "tom.muster@beispielstadt.example", INTERN),),
        memo="Kassenprüfung im Frühjahr vorbereiten.",
    ),
    SeedPerson(
        "Hanna",
        "Horn",
        "Wiesenweg 4",
        "Musterhausen",
        36,
        linked=True,
        statuses=(Period("Aktiv", 11 * YEAR),),
        areas=(Period(MUSTERHAUSEN, 11 * YEAR),),
        functions=(Period("Jugendleiter(in)", 4 * YEAR),),
        instruments=(Period("Althorn", None),),
        contacts=(
            Contact(MOBILE, "0555 0100 301", CLUB),
            Contact(EMAIL, "hanna.horn@musterhausen.example", ASSOCIATION),
        ),
    ),
    SeedPerson(
        "Ben",
        "Bühne",
        "Am Markt 3",
        "Beispielstadt",
        27,
        statuses=(
            Period("Aktiv", 8 * YEAR, 120),
            Period("Passiv/Fördernd", 120),
        ),
        areas=(Period(BEISPIELSTADT, 8 * YEAR, 120), Period("Pausiert", 120)),
        instruments=(Period("Altsaxophon", None),),
        contacts=(Contact(MOBILE, "0555 0100 401", INTERN),),
        remark="Elternzeit, kommt im Herbst zurück",
    ),
    SeedPerson(
        "Greta",
        "Hall",
        "Birkenstraße 9",
        "Musterhausen",
        58,
        statuses=(
            Period("Aktiv", 30 * YEAR),
            Period("Ehrenmitglied", 2 * YEAR),
        ),
        areas=(Period(MUSTERHAUSEN, 30 * YEAR), Period("Förderverein", 2 * YEAR)),
        functions=(Period("Ausschussmitglied", 10 * YEAR),),
        instruments=(Period("Flügelhorn", None),),
        contacts=(
            Contact(PHONE, "0555 0100 501", CLUB),
            Contact(EMAIL, "greta.hall@musterhausen.example", CLUB),
        ),
    ),
    SeedPerson(
        "Walter",
        "Altmann",
        "Gartenstraße 21",
        "Beispielstadt",
        78,
        statuses=(
            Period("Aktiv", 50 * YEAR, 6 * YEAR),
            Period("Passiv/Fördernd", 6 * YEAR),
            Period("Ehrenmitglied", 5 * YEAR),
        ),
        areas=(Period(BEISPIELSTADT, 50 * YEAR, 6 * YEAR), Period("Förderverein", 6 * YEAR)),
        functions=(Period("1. Vorsitzende(r)", 25 * YEAR, 12 * YEAR),),
        instruments=(Period("Tuba", None, 6 * YEAR),),
        contacts=(Contact(PHONE, "0555 0100 601", INTERN),),
        remark="Ehrenvorsitzender",
    ),
    SeedPerson(
        "Mia",
        "Schlag",
        "Fabrikweg 15",
        "Musterhausen",
        24,
        statuses=(Period("Aktiv", 5 * YEAR),),
        areas=(Period(MUSTERHAUSEN, 5 * YEAR), Period(BEISPIELSTADT, 2 * YEAR)),
        instruments=(Period("Schlagwerk", None), Period("Posaune", None, rank=2)),
        contacts=(
            Contact(MOBILE, "0555 0100 701", ASSOCIATION),
            Contact(EMAIL, "mia.schlag@musterhausen.example", INTERN),
        ),
    ),
    SeedPerson(
        "Karl",
        "Weber",
        "Brunnenplatz 2",
        "Beispielstadt",
        45,
        statuses=(
            Period("Aktiv", 12 * YEAR, 2 * YEAR),
            Period("Ausgetreten", 2 * YEAR),
        ),
        areas=(Period(BEISPIELSTADT, 12 * YEAR, 2 * YEAR),),
        instruments=(Period("Posaune", None, 2 * YEAR),),
        contacts=(Contact(EMAIL, "karl.weber@beispielstadt.example", INTERN),),
        memo="Ausgetreten wegen Umzugs, Notenmappe zurückgegeben.",
    ),
    SeedPerson(
        "Anna",
        "Ruhe",
        "Kirchgasse 6",
        "Beispielstadt",
        81,
        statuses=(
            Period("Ehrenmitglied", 25 * YEAR, YEAR),
            Period("Verstorben", YEAR),
        ),
        areas=(Period("Förderverein", 25 * YEAR, YEAR),),
        instruments=(Period("Klarinette", None, 25 * YEAR),),
        remark="In stillem Gedenken",
    ),
    SeedPerson(
        "Felix",
        "Gast",
        "Bahnhofstraße 30",
        "Musterhausen",
        33,
        statuses=(Period("Extern", 60),),
        areas=(Period(BEISPIELSTADT, 60),),
        instruments=(Period("Trompete", None),),
        contacts=(
            Contact(MOBILE, "0555 0100 801", CLUB, remark="Aushilfe beim Sommerfest"),
            Contact(EMAIL, "felix.gast@musterhausen.example", INTERN),
        ),
    ),
    SeedPerson(
        "Paula",
        "Neumann",
        "Rosenweg 8",
        "Beispielstadt",
        12,
        statuses=(Period("Aktiv", 20),),
        areas=(Period(BEISPIELSTADT, 20),),
        instruments=(Period("Trompete", None),),
        contacts=(
            Contact(PHONE, "0555 0100 901", CLUB, remark="Eltern"),
            Contact(EMAIL, "familie.neumann@beispielstadt.example", INTERN, remark="Eltern"),
        ),
        gema_free=True,
    ),
)

_PHONE_NUMBERS = itertools.count(10, 2)
_LEVELS = itertools.cycle((CLUB, ASSOCIATION, INTERN))


def _extra(
    first: str,
    last: str,
    street: str,
    city: str,
    age: int,
    statuses: tuple[Period, ...],
    areas: tuple[Period, ...],
    instrument: str | None = None,
    *,
    functions: tuple[Period, ...] = (),
    contact: str = "all",
    memo: str = "",
    remark: str = "",
    gema_free: bool = False,
    no_honours: bool = False,
) -> SeedPerson:
    """Builds one of the additional people with numbers and mail addresses in the fiction range.

    :param first: First name.
    :param last: Last name.
    :param street: Street with number, invented.
    :param city: ``"Beispielstadt"`` or ``"Musterhausen"``.
    :param age: Age in years.
    :param statuses: Status periods.
    :param areas: Area periods.
    :param instrument: Main instrument, ``None`` for people who do not play.
    :param functions: Function periods.
    :param contact: ``"all"`` (mobile and mail), ``"phone"`` (one number) or ``"none"``.
    :param memo: Internal note of the board.
    :param remark: Short remark of the sheet.
    :param gema_free: Whether the person is exempt from GEMA fees.
    :param no_honours: Whether the person wants no further honours.
    :return: The person; the level of passing on of each contact rotates through all three.
    """
    number = next(_PHONE_NUMBERS)
    mail = f"{first}.{last}@{city}.example".lower()
    contacts: tuple[Contact, ...] = ()
    if contact == "all":
        contacts = (
            Contact(MOBILE, f"0555 0100 {number:03d}", next(_LEVELS)),
            Contact(EMAIL, mail, next(_LEVELS)),
        )
    elif contact == "phone":
        contacts = (Contact(PHONE, f"0555 0100 {number + 1:03d}", next(_LEVELS)),)
    return SeedPerson(
        first,
        last,
        street,
        city,
        age,
        statuses=statuses,
        areas=areas,
        functions=functions,
        instruments=(Period(instrument, None),) if instrument else (),
        contacts=contacts,
        memo=memo,
        remark=remark,
        gema_free=gema_free,
        no_honours=no_honours,
    )


def _active(years: int) -> tuple[Period, ...]:
    """Status "Aktiv" since some years."""
    return (Period("Aktiv", years * YEAR),)


B_, M_ = "Beispielstadt", "Musterhausen"
BS, MH = BEISPIELSTADT, MUSTERHAUSEN

# Additional invented people: each group has about twenty running areas in total
EXTRA_PEOPLE = (
    _extra(
        "Jonas", "Fiedler", "Schulstraße 3", B_, 17, _active(4), (Period(BS, 4 * YEAR),), "Trompete"
    ),
    _extra(
        "Lina",
        "Fiedler",
        "Schulstraße 3",
        B_,
        14,
        _active(3),
        (Period(BS, 3 * YEAR),),
        "Flöte",
        contact="phone",
        remark="Schwester von Jonas",
        gema_free=True,
    ),
    _extra(
        "Sofie", "Lenz", "Mühlgasse 5", B_, 22, _active(6), (Period(BS, 6 * YEAR),), "Klarinette"
    ),
    _extra(
        "Max",
        "Ritter",
        "Ringstraße 18",
        B_,
        31,
        _active(10),
        (Period(BS, 10 * YEAR),),
        "Posaune",
        functions=(Period("Inventarwart(in)", 3 * YEAR),),
    ),
    _extra(
        "Elke",
        "Sommer",
        "Lindenplatz 2",
        B_,
        52,
        _active(20),
        (Period(BS, 20 * YEAR),),
        "Flöte",
        functions=(Period("Schriftführer(in)", 2 * YEAR),),
        memo="Protokolle per Mail an alle.",
    ),
    _extra(
        "Uwe",
        "Brandt",
        "Feldweg 11",
        B_,
        47,
        _active(18),
        (Period(BS, 18 * YEAR),),
        "Tuba",
        functions=(Period("Ausschussmitglied", 4 * YEAR),),
    ),
    _extra(
        "Nora",
        "Vogel",
        "Parkallee 6",
        B_,
        38,
        _active(12),
        (Period(BS, 12 * YEAR),),
        "Altsaxophon",
        functions=(Period("Dirigent(in)", 5 * YEAR),),
        remark="Dirigentin seit fünf Jahren",
    ),
    _extra(
        "Dieter",
        "Kraus",
        "Eichenweg 14",
        B_,
        66,
        # Nobody knows any more when the active time began (#722)
        (Period("Aktiv", None, 9 * YEAR + 1), Period("Passiv/Fördernd", 9 * YEAR)),
        (Period("Förderverein", 9 * YEAR),),
        contact="phone",
    ),
    _extra(
        "Rosi",
        "Engel",
        "Kastanienweg 1",
        B_,
        71,
        (Period("Aktiv", 40 * YEAR, 8 * YEAR), Period("Ehrenmitglied", 8 * YEAR)),
        (Period(BS, 40 * YEAR, 8 * YEAR), Period("Förderverein", 8 * YEAR)),
        "Klarinette",
        remark="Ehrenmitglied seit 40 Jahren Mitgliedschaft",
        no_honours=True,
    ),
    _extra(
        "Jakob",
        "Stein",
        "Gerberstraße 9",
        B_,
        26,
        (
            Period("Aktiv", 6 * YEAR, 3 * YEAR),
            Period("Ruhend", 3 * YEAR, 2 * YEAR),
            Period("Aktiv", 2 * YEAR),
        ),
        (Period(BS, 6 * YEAR),),
        "Schlagwerk",
        remark="Pause wegen Studium, wieder dabei",
    ),
    _extra(
        "Pia",
        "Lorenz",
        "Quellenweg 4",
        B_,
        29,
        _active(8),
        (Period(BS, 8 * YEAR), Period(MH, 3 * YEAR)),
        "Horn",
    ),
    _extra(
        "Heiner",
        "Roth",
        "Sägewerkstraße 7",
        M_,
        55,
        _active(25),
        (Period(MH, 25 * YEAR), Period(BS, 5 * YEAR)),
        "Posaune",
        memo="Fährt zu beiden Proben.",
    ),
    _extra(
        "Kevin", "Daum", "Bachgasse 8", B_, 23, _active(5), (Period(BS, 5 * YEAR),), "Schlagwerk"
    ),
    _extra(
        "Marta",
        "Quast",
        "Zehntstraße 20",
        B_,
        44,
        _active(14),
        (Period(BS, 14 * YEAR),),
        "Trompete",
    ),
    _extra(
        "Tilda", "Frei", "Wasserturmweg 3", B_, 35, _active(7), (Period(BS, 7 * YEAR),), "Kornett"
    ),
    _extra(
        "Lotta", "Wirth", "Dorfstraße 10", M_, 16, _active(4), (Period(MH, 4 * YEAR),), "Trompete"
    ),
    _extra(
        "Emma",
        "Wirth",
        "Dorfstraße 10",
        M_,
        13,
        _active(2),
        (Period(MH, 2 * YEAR),),
        "Klarinette",
        contact="phone",
        gema_free=True,
    ),
    _extra("Rolf", "Krug", "Sandweg 6", M_, 49, _active(17), (Period(MH, 17 * YEAR),), "Bariton"),
    _extra(
        "Svenja",
        "Pohl",
        "Hafenstraße 12",
        M_,
        27,
        _active(9),
        (Period(MH, 9 * YEAR),),
        "Flügelhorn",
    ),
    _extra(
        "Timo", "Arnold", "Ziegeleiweg 2", M_, 34, _active(11), (Period(MH, 11 * YEAR),), "Posaune"
    ),
    _extra(
        "Hilde",
        "Voss",
        "Rathausplatz 1",
        M_,
        63,
        _active(35),
        (Period(MH, 35 * YEAR),),
        "Altsaxophon",
        functions=(
            Period("Ausschussmitglied", 28 * YEAR, 10 * YEAR),
            Period("Notenwart(in)", 8 * YEAR),
        ),
    ),
    _extra(
        "Gustav",
        "Meier",
        "Weidenstraße 15",
        M_,
        74,
        (Period("Ehrenmitglied", 12 * YEAR),),
        (Period(MH, 45 * YEAR),),
        "Tenorhorn",
        contact="phone",
    ),
    _extra(
        "Nadja",
        "Fuchs",
        "Gutshofweg 5",
        M_,
        41,
        _active(10),
        (Period(MH, 10 * YEAR),),
        "Horn",
        functions=(Period("Dirigent(in)", 6 * YEAR),),
    ),
    _extra(
        "Leo", "Brandl", "Turmgasse 9", M_, 21, _active(5), (Period(MH, 5 * YEAR),), "Schlagwerk"
    ),
    _extra(
        "Vera",
        "Stahl",
        "Gleisweg 3",
        M_,
        39,
        (Period("Extern", 90),),
        (Period(MH, 90),),
        "Klarinette",
        remark="Aushilfe zum Herbstkonzert",
    ),
    _extra(
        "Anton",
        "Pick",
        "Obstgartenweg 7",
        M_,
        58,
        _active(22),
        (Period(MH, 22 * YEAR),),
        "Tenorhorn",
        functions=(Period("Schriftführer(in)", 21 * YEAR, 3 * YEAR),),
    ),
    _extra("Carla", "Dorn", "Hohlweg 4", M_, 30, _active(6), (Period(MH, 6 * YEAR),), "Flöte"),
    _extra(
        "Piet",
        "Lang",
        "Kiesgrubenweg 8",
        M_,
        45,
        _active(16),
        (Period(MH, 16 * YEAR),),
        "Tuba",
        functions=(Period("Ausschussmitglied", 3 * YEAR),),
        memo="Hat den Schlüssel zum Proberaum.",
    ),
    _extra(
        "Finn", "Haas", "Birkenallee 13", M_, 25, _active(7), (Period(MH, 7 * YEAR),), "Trompete"
    ),
    _extra(
        "Otto",
        "Linde",
        "Alter Postweg 2",
        M_,
        42,
        (Period("Aktiv", 10 * YEAR, YEAR), Period("Ausgetreten", YEAR)),
        (Period(MH, 10 * YEAR, YEAR),),
        "Tuba",
        contact="none",
        memo="Ausgetreten, Instrument zurückgegeben.",
    ),
    _extra(
        "Franz",
        "Lehmann",
        "Friedhofstraße 1",
        M_,
        86,
        (Period("Ehrenmitglied", 30 * YEAR, 2 * YEAR), Period("Verstorben", 2 * YEAR)),
        (Period(MH, 50 * YEAR, 2 * YEAR),),
        "Tenorhorn",
        contact="none",
        remark="In stillem Gedenken",
    ),
    _extra(
        "Ines", "Falk", "Lerchenweg 16", M_, 53, _active(13), (Period(MH, 13 * YEAR),), "Schlagwerk"
    ),
    _extra(
        "Harald",
        "Busch",
        "Tannenweg 5",
        B_,
        69,
        # Nobody knows the day of the leaving, so no period of retention ever ends (#1256)
        (Period("Ausgetreten", None),),
        (),
        contact="phone",
        memo="Aus der alten Mitgliederliste übernommen, der Austrittstag fehlt dort.",
    ),
)

PEOPLE = PEOPLE + EXTRA_PEOPLE

# People ``seed_register_relations`` adds: first name, last name, street, city
FAMILY = (
    ("Jonas", "Beispiel", "Hauptstraße 12", B_),
    ("Katrin", "Neumann", "Rosenweg 8", B_),
    ("Peter", "Neumann", "Rosenweg 8", B_),
    ("Gerda", "Altmann", "Gartenstraße 21", B_),
    ("Mila", "Findling", "", B_),
)
_OWN = frozenset(
    {(each.first_name, each.last_name, each.street, each.city) for each in PEOPLE} | set(FAMILY)
)


@dataclass(frozen=True)
class DemoRegister:
    """What the seed may touch in the card index of an account (#1026).

    The demo groups may lie in an account whose card index holds real people. Everything the seed
    adds to a person goes to its own people only. Lists and settings of the whole club (custom
    fields, fee kinds, honours, roles of functions, retention) are filled only in a card index
    that was empty before.

    :param account: The account of the demo groups.
    :param groups: The demo groups, in the order of their slugs.
    :param fresh: Whether the card index held no other people.
    """

    account: Account
    groups: tuple[Group, ...]
    fresh: bool

    def people(self, db: Session) -> list[RegisterPerson]:
        """Loads the people of the seed.

        :param db: Database session.
        :return: The people by member number.
        """
        everyone = db.scalars(
            select(RegisterPerson).where(RegisterPerson.account_id == self.account.id)
        )
        # The numbers of other people are free text ("A12"), those of the seed are digits
        return sorted(
            (person for person in everyone if _is_own(person)),
            key=lambda person: (len(person.member_number), person.member_number),
        )

    def ids(self, db: Session) -> list[uuid.UUID]:
        """Gives the ids of the people of the seed.

        :param db: Database session.
        :return: The ids by member number.
        """
        return [person.id for person in self.people(db)]


def _is_own(person: RegisterPerson) -> bool:
    """Tells whether the seed created a person, by name and invented address.

    :param person: A person of the card index.
    :return: ``True`` for the people of ``PEOPLE`` and ``FAMILY``.
    """
    key = (person.first_name, person.last_name, person.street or "", person.city or "")
    return key in _OWN


def other_people(db: Session, account: Account) -> int:
    """Counts the people of a card index that the seed did not create.

    :param db: Database session.
    :param account: The account.
    :return: How many there are.
    """
    everyone = db.scalars(select(RegisterPerson).where(RegisterPerson.account_id == account.id))
    return sum(not _is_own(person) for person in everyone)


def demo_register(db: Session, account: Account, slugs: Collection[str]) -> DemoRegister:
    """Describes what the seed may touch, before it adds anything.

    :param db: Database session.
    :param account: The account of the demo groups.
    :param slugs: Slugs of the demo groups.
    :return: The description.
    """
    groups = db.scalars(
        select(Group)
        .where(Group.account_id == account.id, Group.slug.in_(slugs))
        .order_by(Group.slug)
    )
    return DemoRegister(account, tuple(groups), other_people(db, account) == 0)


def _day(days_ago: int | None, base: date) -> date | None:
    """Turns "days before today" into a date.

    :param days_ago: Days before ``base``, ``None`` for no date.
    :param base: Today.
    :return: The date, ``None`` when ``days_ago`` is ``None``.
    """
    return None if days_ago is None else base - timedelta(days=days_ago)


def seed_register(db: Session, demo: DemoRegister) -> int:
    """Writes the card index of the demo club, without commit.

    Switches the module on for the demo groups, fills the default values and adds the people of
    ``PEOPLE``. Left alone once one of them is there.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    :return: Number of people created, 0 when they exist already.
    """
    account = demo.account
    for group in demo.groups:
        if MODULE_KEY not in group.enabled_modules:
            group.enabled_modules = [*group.enabled_modules, MODULE_KEY]
    ensure_default_values(db, account)
    seeded = {(each.first_name, each.last_name) for each in PEOPLE}
    if any((each.first_name, each.last_name) in seeded for each in demo.people(db)):
        return 0
    if demo.fresh:
        _add_value_examples(db, account)
    values = {
        (value.kind, value.name): value
        for value in db.scalars(select(RegisterValue).where(RegisterValue.account_id == account.id))
    }
    base = today()
    for number, seed_person in enumerate(PEOPLE):
        _add_person(db, account, seed_person, values, base, number)
    db.flush()
    _seed_logins(db, demo, base)
    _seed_consents(db, demo)
    return len(PEOPLE)


def _seed_consents(db: Session, demo: DemoRegister) -> None:
    """Adds dated consents and one open notice of a changed address (#715).

    The people linked to a login gave their consents themselves (the first: photo on the website,
    photo in Tutti and birthday; the second withdrew the photo on the website), every third other
    person gave "Geburtstag in Listen" on paper, so the member list shows some birthdays and hides
    the rest. The first linked person changed the address, which leaves an open notice for the
    keeper on "Geänderte Daten". Only names and states, no personal data.

    :param db: Database session; flushed, not committed.
    :param demo: What the seed may touch.
    """
    moment = clock_now()
    people = demo.people(db)
    linked = [person for person in people if person.user_id is not None]
    for index, person in enumerate(linked):
        states = (
            {ConsentKind.PHOTO_WEB: True, ConsentKind.PHOTO_TUTTI: True, ConsentKind.BIRTHDAY: True}
            if index == 0
            else {ConsentKind.PHOTO_WEB: False, ConsentKind.BIRTHDAY: True}
            if index == 1
            else {ConsentKind.PHOTO_TUTTI: True}
        )
        for number, (kind, granted) in enumerate(states.items()):
            db.add(
                RegisterConsent(
                    person_id=person.id,
                    kind=kind,
                    granted=granted,
                    changed_at=moment - timedelta(days=30 + number),
                    changed_by_id=person.user_id,
                )
            )
    others = [person for person in people if person.user_id is None]
    for person in others[::3]:
        db.add(
            RegisterConsent(
                person_id=person.id,
                kind=ConsentKind.BIRTHDAY,
                granted=True,
                changed_at=moment - timedelta(days=90),
            )
        )
    if linked:
        db.add(
            RegisterChangeNotice(
                account_id=demo.account.id,
                person_id=linked[0].id,
                part=ChangeGroup.ADDRESS,
                changed_at=moment - timedelta(days=2),
                changed_by_id=linked[0].user_id,
            )
        )
    db.flush()


def _seed_logins(db: Session, demo: DemoRegister, base: date) -> None:
    """Makes the memberships of the linked demo people follow the card index, opens one link (#713).

    In a group with the module on, memberships come from the card index. The demo members that
    ``_add_person`` linked to a person therefore become register memberships where their area
    runs (a membership they lack is made), and one unlinked person with a running area gets an
    open access link, so the page of the person shows both states. The token of the link is
    random and thrown away; only its hash is stored, the demo never needs to open it.

    :param db: Database session; flushed, not committed.
    :param demo: What the seed may touch.
    :param base: Today.
    """
    people = demo.people(db)
    own = [person.id for person in people]
    for person in people:
        sync_person(db, person, base)
    group_ids = [group.id for group in demo.groups]
    linked = db.execute(
        select(Membership, RegisterPerson)
        .join(RegisterPerson, RegisterPerson.user_id == Membership.user_id)
        .where(RegisterPerson.id.in_(own), Membership.group_id.in_(group_ids))
    ).all()
    for membership, person in linked:
        runs = db.scalar(
            select(RegisterAreaPeriod.id)
            .join(RegisterValue, RegisterValue.id == RegisterAreaPeriod.value_id)
            .where(
                RegisterAreaPeriod.person_id == person.id,
                RegisterValue.group_id == membership.group_id,
                running_on(RegisterAreaPeriod, base),
            )
            .limit(1)
        )
        if runs is not None:
            membership.source = MembershipSource.REGISTER
    # The memberships are register memberships now: the running functions give their roles (#714)
    db.flush()
    for person in people:
        sync_person(db, person, base)
    waiting = db.scalar(
        select(RegisterPerson)
        .join(RegisterAreaPeriod, RegisterAreaPeriod.person_id == RegisterPerson.id)
        .join(RegisterValue, RegisterValue.id == RegisterAreaPeriod.value_id)
        .where(
            RegisterPerson.id.in_(own),
            RegisterPerson.user_id.is_(None),
            RegisterValue.group_id.in_(group_ids),
            running_on(RegisterAreaPeriod, base),
        )
        .order_by(func.length(RegisterPerson.member_number), RegisterPerson.member_number)
        .limit(1)
    )
    if waiting is not None:
        moment = clock_now()
        db.add(
            RegisterAccessLink(
                account_id=demo.account.id,
                person_id=waiting.id,
                token_hash=hash_token(secrets.token_urlsafe(32)),
                created_at=moment,
                expires_at=moment + timedelta(days=LINK_VALID_DAYS),
            )
        )
    db.flush()


def _add_value_examples(db: Session, account: Account) -> None:
    """Adds what the default value lists lack to show the whole feature (#710).

    An archived status ("Ruhend", one person had it in the past), the function "Kassier(in)"
    pointing at the committee role of the group of the first area (the role it gives while the
    function runs), "Notenwart(in)" and "Jugendleiter(in)" pointing at a role as well (the
    relation kinds come with the defaults, #716). Skipped where the data is missing: a card
    index without areas linked to a group gets no role link, a list that already has entries is
    left alone.

    :param db: Database session; flushed, not committed.
    :param account: The demo account.
    """
    values = list(db.scalars(select(RegisterValue).where(RegisterValue.account_id == account.id)))
    by_key = {(value.kind, value.name): value for value in values}
    statuses = [value.position for value in values if value.kind == ValueKind.STATUS]
    if (ValueKind.STATUS, "Ruhend") not in by_key:
        db.add(
            RegisterValue(
                account_id=account.id,
                kind=ValueKind.STATUS,
                name="Ruhend",
                position=max(statuses, default=-1) + 1,
                archived=True,
            )
        )
    cashier = by_key.get((ValueKind.FUNCTION, "Kassier(in)"))
    area = by_key.get((ValueKind.AREA, BEISPIELSTADT))
    if cashier is not None:
        # The association lists the officers under its own names (#722)
        cashier.association_name = "Schatzmeister(in)"
    if (
        cashier is not None
        and cashier.role_id is None
        and area is not None
        and area.group_id is not None
    ):
        with suppress(LookupError):
            cashier.role_id = standard_role(db, area.group_id, COMMITTEE_KEY).id
    # Functions that give a role in their group (#714): "Notenwart(in)" the role Notenwart, and
    # "Jugendleiter(in)" the role Organisation of Musterhausen, which its demo holder lacks by hand,
    # so the demo shows a role that comes from a function
    for function, area_name, role_key in (
        ("Notenwart(in)", BEISPIELSTADT, Role.EDITOR),
        ("Jugendleiter(in)", MUSTERHAUSEN, "organisation"),
    ):
        value = by_key.get((ValueKind.FUNCTION, function))
        target = by_key.get((ValueKind.AREA, area_name))
        if value is None or value.role_id is not None:
            continue
        if target is not None and target.group_id is not None:
            with suppress(LookupError):
                value.role_id = standard_role(db, target.group_id, role_key).id
    db.flush()


def _add_person(
    db: Session,
    account: Account,
    seed_person: SeedPerson,
    values: dict[tuple[ValueKind, str], RegisterValue],
    base: date,
    number: int,
) -> None:
    """Writes one person with their histories and contacts.

    :param db: Database session.
    :param account: The demo account.
    :param seed_person: The person to write.
    :param values: Value lists of the account by kind and name.
    :param base: Today.
    :param number: Position in ``PEOPLE``, spreads the birth days over the year.
    """
    user = None
    if seed_person.linked:
        user = db.scalar(
            select(User).where(
                User.oidc_subject.startswith(SUBJECT_PREFIX),
                User.display_name == f"{seed_person.first_name} {seed_person.last_name}",
                User.id.not_in(
                    select(RegisterPerson.user_id).where(
                        RegisterPerson.account_id == account.id, RegisterPerson.user_id.is_not(None)
                    )
                ),
            )
        )
    birth = base - timedelta(days=seed_person.born_years_ago * YEAR + 30 * number + 17)
    person = RegisterPerson(
        account_id=account.id,
        member_number=next_member_number(db, account.id),
        first_name=seed_person.first_name,
        last_name=seed_person.last_name,
        birth_date=birth,
        street=seed_person.street,
        postal_code="12345" if seed_person.city == "Beispielstadt" else "54321",
        city=seed_person.city,
        country="Deutschland",
        remark=seed_person.remark,
        memo=seed_person.memo,
        gema_free=seed_person.gema_free,
        no_honours=seed_person.no_honours,
        user_id=user.id if user else None,
    )
    db.add(person)
    db.flush()
    for kind, model, periods in (
        (ValueKind.STATUS, RegisterStatusPeriod, seed_person.statuses),
        (ValueKind.AREA, RegisterAreaPeriod, seed_person.areas),
        (ValueKind.FUNCTION, RegisterFunctionPeriod, seed_person.functions),
    ):
        for period in periods:
            value = values.get((kind, period.name))
            if value is None:
                # A demo with only one of the groups has no area of the other one
                continue
            db.add(
                model(
                    person_id=person.id,
                    value_id=value.id,
                    valid_from=_day(period.start, base),
                    valid_to=_day(period.end, base),
                )
            )
    for period in seed_person.instruments:
        db.add(
            RegisterInstrument(
                person_id=person.id,
                instrument_id=instrument_named(db, period.name).id,
                rank=period.rank,
                valid_from=_day(period.start, base),
                valid_to=_day(period.end, base),
            )
        )
    for position, contact in enumerate(seed_person.contacts):
        db.add(
            RegisterContact(
                person_id=person.id,
                kind=contact.kind,
                scope=contact.scope,
                value=contact.value,
                remark=contact.remark,
                sharing=contact.sharing,
                position=position,
            )
        )


# Custom fields of the demo club (#716): name, kind, options and visibility; the last one is
# visible only to the keeper of the card index
DEMO_FIELDS = (
    ("Schlüsselnummer", FieldKind.TEXT, (), FieldVisibility.READ),
    ("Konfektionsgröße", FieldKind.CHOICE, ("XS", "S", "M", "L", "XL"), FieldVisibility.READ),
    ("Eigenes Instrument", FieldKind.BOOL, (), FieldVisibility.READ),
    ("Uniform ausgegeben am", FieldKind.DATE, (), FieldVisibility.READ),
    ("Beitragsgruppe intern", FieldKind.NUMBER, (), FieldVisibility.EDIT),
)
# Pastel backgrounds of the stand-in portraits, going round
PORTRAIT_COLOURS = ((120, 150, 190), (190, 150, 120), (130, 170, 140), (170, 130, 160))
# How many people of the card index get a photo (the first ones; a few of them also the consent)
PHOTO_COUNT = 6


def _seed_fields(db: Session, account: Account, people: list[RegisterPerson]) -> None:
    """Adds the custom fields of the demo club and values for part of its people (#716).

    :param db: Database session, the caller commits.
    :param account: The demo account; left alone when it already has fields.
    :param people: The people of the seed by member number.
    """
    if db.scalar(
        select(func.count())
        .select_from(RegisterField)
        .where(RegisterField.account_id == account.id)
    ):
        return
    fields = [
        create_field(db, account.id, name, kind, choices=options, visibility=visibility)
        for name, kind, options, visibility in DEMO_FIELDS
    ]
    base = today()
    for index, person in enumerate(people):
        if index % 2 == 0:
            set_field_value(db, person, fields[0], f"S-{100 + index}")
        if index % 3 != 2:
            set_field_value(db, person, fields[1], fields[1].choices[index % 5])
        if index % 4 < 2:
            set_field_value(db, person, fields[2], index % 4 == 0)
        if index % 5 == 0:
            set_field_value(db, person, fields[3], base - timedelta(days=30 * index + 20))
        if index % 6 == 1:
            set_field_value(db, person, fields[4], 1 + index % 3)
        if person.last_name == "Altmann":
            # The sheet of the screenshots shows a value in every field
            for field, value in zip(
                fields, ("S-007", "L", True, base - timedelta(days=400), 2), strict=True
            ):
                set_field_value(db, person, field, value)


def seed_register_extras(db: Session, settings: Settings, demo: DemoRegister) -> None:
    """Adds the custom fields with values and some photos to the demo card index (#716).

    Five fields of every kind (one visible only to the keeper), values for part of the people, and
    portraits for the first six people. Two of them have the consent "Foto in Tutti" (the others
    show the note "keine Einwilligung" to the keeper), and the second linked person has uploaded
    their photo, which leaves a notice "Foto". The fields come only to a card index that was empty
    before, the photos once.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store for the photos.
    :param demo: What the seed may touch.
    """
    account = demo.account
    people = demo.people(db)
    if demo.fresh:
        _seed_fields(db, account, people)
    if any(person.photo_key for person in people):
        return
    moment = clock_now()
    group_id = demo.groups[0].id
    # The first people, and Walter Altmann, whose sheet the screenshots show, in place of the last
    shown = people[:PHOTO_COUNT]
    altmann = next((p for p in people if p.last_name == "Altmann"), None)
    if altmann is not None and altmann not in shown:
        shown = [*shown[:-1], altmann]
    for index, person in enumerate(shown):
        letters = (person.first_name[:1] + person.last_name[:1]).upper()
        store_photo(
            db,
            settings,
            person,
            portrait_jpeg(letters, PORTRAIT_COLOURS[index % len(PORTRAIT_COLOURS)]),
            group_id=group_id,
        )
        if index in (0, 3, PHOTO_COUNT - 1) and not db.scalar(
            select(RegisterConsent.id).where(
                RegisterConsent.person_id == person.id,
                RegisterConsent.kind == ConsentKind.PHOTO_TUTTI,
            )
        ):
            db.add(
                RegisterConsent(
                    person_id=person.id,
                    kind=ConsentKind.PHOTO_TUTTI,
                    granted=True,
                    changed_at=moment - timedelta(days=40),
                    changed_by_id=person.user_id,
                )
            )
    linked = [person for person in shown if person.user_id is not None]
    if len(linked) > 1:
        db.add(
            RegisterChangeNotice(
                account_id=account.id,
                person_id=linked[1].id,
                part=ChangeGroup.PHOTO,
                changed_at=moment - timedelta(days=1),
                changed_by_id=linked[1].user_id,
            )
        )
    db.flush()


def seed_register_own_lists(db: Session, demo: DemoRegister) -> None:
    """Adds the lists the demo club made itself (#1439).

    A list to sign, grouped by area, the young people in landscape, the uniform sizes of one area
    with custom fields, and an old list whose field was deleted: it still opens, says what is
    missing and shows nobody. Only in a card index that was empty before, and only once.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    account = demo.account
    if not demo.fresh or all_lists(db, account.id):
        return
    viewer = ListViewer(restricted=True, fees=True)
    fields = {
        field.name: field.id for field in list_fields(db, account.id, include_restricted=True)
    }
    area = db.scalar(
        select(RegisterValue.id).where(
            RegisterValue.account_id == account.id,
            RegisterValue.kind == ValueKind.AREA,
            RegisterValue.name == BEISPIELSTADT,
        )
    )
    kind = ListColumnKind
    create_list(
        db,
        account.id,
        {
            "name": "Teilnehmerliste mit Unterschrift",
            "description": "Für Ausflüge und Probentage, zum Abhaken vor Ort",
            "columns": [
                ColumnSpec(kind.NAME),
                ColumnSpec(kind.MOBILE),
                ColumnSpec(kind.BLANK, label="Bezahlt"),
                ColumnSpec(kind.BLANK, label="Unterschrift"),
            ],
            "group_by": ListGrouping.AREA,
        },
        viewer,
    )
    create_list(
        db,
        account.id,
        {
            "name": "Jugend bis 26",
            "description": "Für den Zuschussantrag",
            "columns": [
                ColumnSpec(each)
                for each in (kind.LAST_NAME, kind.FIRST_NAME, kind.BIRTHDAY, kind.AGE)
            ]
            + [
                ColumnSpec(each)
                for each in (kind.POSTAL_CODE, kind.CITY, kind.INSTRUMENTS, kind.JOINED)
            ],
            "age_to": 26,
            "sort": "age",
            "landscape": True,
        },
        viewer,
    )
    create_list(
        db,
        account.id,
        {
            "name": "Uniformgrößen",
            "columns": [
                ColumnSpec(kind.NAME),
                ColumnSpec(kind.FIELD, field_id=fields["Konfektionsgröße"]),
                ColumnSpec(kind.FIELD, field_id=fields["Uniform ausgegeben am"]),
                ColumnSpec(kind.BLANK, label="Passt noch"),
            ],
            "area_id": area,
        },
        viewer,
    )
    old = create_list(
        db,
        account.id,
        {
            "name": "Lehrgang D1",
            "description": "Von der letzten Jugendleitung",
            "columns": [ColumnSpec(kind.NAME), ColumnSpec(kind.EMAIL)],
        },
        viewer,
    )
    # What stays of a deleted custom field: its name
    old.field_name, old.field_value = "Lehrgang", "D1"
    old.columns.append(
        RegisterOwnListColumn(account_id=account.id, position=2, kind=kind.FIELD, label="Lehrgang")
    )
    db.flush()


def seed_register_relations(db: Session, demo: DemoRegister) -> None:
    """Adds the family of the demo club: relations, external people and minors (#716).

    The linked member Lena Beispiel is parent of Jonas (9), who has no login, so her "Meine Daten"
    switches between the two. Paula Neumann (12) has an external guardian (status "Extern"), a
    spouse relation links two external people, and Mila Findling (11) has no guardian: she shows
    the hint and the badge in the list. Left alone once one of the people of ``FAMILY`` is there.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    account = demo.account
    present = demo.people(db)
    family = {(first, last) for first, last, _street, _city in FAMILY}
    if any((person.first_name, person.last_name) in family for person in present):
        return
    kinds = {
        value.name: value
        for value in db.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.RELATION
            )
        )
    }
    external = db.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == account.id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.meaning == StatusMeaning.EXTERNAL,
        )
    )
    active = db.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == account.id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.name == "Aktiv",
        )
    )
    base = today()

    def add(
        first: str, last: str, years: int, status: RegisterValue | None, **fields
    ) -> RegisterPerson:  # noqa: ANN003
        """Stores one person with a start status.

        :param first: First name.
        :param last: Last name.
        :param years: Age in years.
        :param status: Status that starts 60 days ago, none for ``None``.
        :param fields: More columns.
        :return: The person.
        """
        person = RegisterPerson(
            account_id=account.id,
            member_number=next_member_number(db, account.id),
            first_name=first,
            last_name=last,
            birth_date=base - timedelta(days=years * YEAR + 100),
            **fields,
        )
        db.add(person)
        db.flush()
        if status is not None:
            db.add(
                RegisterStatusPeriod(
                    person_id=person.id,
                    value_id=status.id,
                    valid_from=base - timedelta(days=60),
                    counts_for_honours=status is not external,
                )
            )
        return person

    def relate(a: RegisterPerson, kind: str, b: RegisterPerson, user: User | None = None) -> None:
        """Stores "A is <kind> of B".

        :param a: Person A.
        :param kind: Name of the relation kind.
        :param b: Person B.
        :param user: Who created it.
        """
        if kind not in kinds:
            # The club has renamed or removed this kind
            return
        db.add(
            RegisterRelation(
                account_id=account.id,
                person_a_id=a.id,
                kind_value_id=kinds[kind].id,
                person_b_id=b.id,
                created_by_id=user.id if user else None,
            )
        )

    people = {(person.first_name, person.last_name): person for person in present}
    mother = people.get(("Lena", "Beispiel"))
    if mother is not None and active is not None and "Erziehungsberechtigte(r)" in kinds:
        jonas = add("Jonas", "Beispiel", 9, active, street=mother.street, city=mother.city)
        relate(mother, "Erziehungsberechtigte(r)", jonas)
        db.add(
            RegisterContact(
                person_id=jonas.id,
                kind=ContactKind.EMAIL,
                value="eltern.beispiel@beispielstadt.example",
                sharing=Sharing.INTERN,
                remark="Eltern",
            )
        )
    paula = people.get(("Paula", "Neumann"))
    if paula is not None and external is not None and "Erziehungsberechtigte(r)" in kinds:
        katrin = add("Katrin", "Neumann", 41, external, street=paula.street, city=paula.city)
        db.add(
            RegisterContact(
                person_id=katrin.id,
                kind=ContactKind.MOBILE,
                value="0555 0100 902",
                sharing=Sharing.INTERN,
            )
        )
        peter = add("Peter", "Neumann", 43, external, street=paula.street, city=paula.city)
        relate(katrin, "Erziehungsberechtigte(r)", paula)
        relate(peter, "Elternteil", paula)
        relate(katrin, "Ehepartner(in)/Lebenspartner(in)", peter)
    walter = people.get(("Walter", "Altmann"))
    if walter is not None and external is not None and kinds:
        # The sheet of the screenshots shows a relation: his wife is no member
        gerda = add("Gerda", "Altmann", 79, external, street=walter.street, city=walter.city)
        relate(walter, "Ehepartner(in)/Lebenspartner(in)", gerda)
    if active is not None:
        # A minor with nobody entered as guardian: the hint on the sheet and the badge in the list
        add("Mila", "Findling", 11, active, city="Beispielstadt")
    db.flush()


def _seed_former_club(db: Session, demo: DemoRegister) -> None:
    """Gives an active member earlier years in another club of the association (#1440).

    Those years make them due for a pin of the association, but not for the one of the club that
    only counts its own time.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    account = demo.account
    former = create_value(
        db,
        account.id,
        ValueKind.STATUS,
        "Aktiv in einem anderen Verein",
        meaning=StatusMeaning.ACTIVE,
        other_club=True,
    )
    base = today()
    # Old enough for 18 years of music before, and only a few in this club
    period = db.scalar(
        select(RegisterStatusPeriod)
        .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterPerson.account_id == account.id,
            RegisterPerson.birth_date < yearly_day(base, base.year - 40),
            RegisterValue.meaning == StatusMeaning.ACTIVE,
            RegisterStatusPeriod.valid_from > yearly_day(base, base.year - 12),
            RegisterStatusPeriod.valid_to.is_(None),
        )
        .order_by(RegisterStatusPeriod.valid_from, RegisterPerson.member_number)
        .limit(1)
    )
    if period is None or period.valid_from is None:
        return
    db.add(
        RegisterStatusPeriod(
            person_id=period.person_id,
            value_id=former.id,
            valid_from=yearly_day(period.valid_from, period.valid_from.year - 18),
            valid_to=period.valid_from - timedelta(days=1),
            counts_for_honours=True,
        )
    )


# Functions whose years count for the honorary membership of the demo club (#1441)
HONORARY_OFFICES = ("1. Vorsitzende(r)", "Schriftführer(in)", "Ausschussmitglied")
# Functions that count together for the honour for work on the board (#1454)
BOARD_OFFICES = (
    "1. Vorsitzende(r)",
    "2. Vorsitzende(r)",
    "Kassier(in)",
    "Schriftführer(in)",
)


def seed_register_honours(db: Session, demo: DemoRegister) -> None:
    """Adds the honours of the demo club: the catalogue, awarded and planned honours (#717).

    The default catalogue (steps of an association and of the club under neutral names) and one
    honour each for supporting years and for the whole membership (#1404) and one only for the time
    in the own club (#1440) are created, one for the years in several functions of the board
    together (#1454), and the honorary membership with three conditions (#1441):
    somebody meets one, and somebody has it awarded but not the status yet. Somebody active was in
    another club before, and both rules for all honours are on (#1440, #1442). What falls due is
    computed from the periods of the people: up to three people who reached a step by the end of
    last year got it at last year's concert, up to two who reach one this year are planned for it,
    the others stay on the list of the honours falling due; next year has some more. An honour
    planned for an honorary member shows the hint that they get none of the club any more. Left
    alone where the club has a catalogue already or the card index held other people.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    account = demo.account
    if not demo.fresh or db.scalar(
        select(func.count())
        .select_from(RegisterHonour)
        .where(RegisterHonour.account_id == account.id)
    ):
        return
    create_default_honours(db, account.id)
    for name, basis, years, least in (
        ("Treuenadel für Fördermitglieder", HonourBasis.SUPPORTING_YEARS, 5, 0),
        ("Treuenadel Gesamtmitgliedschaft", HonourBasis.TOTAL_YEARS, 40, 30),
    ):
        create_honour(
            db,
            account.id,
            name,
            issuer=HonourIssuer.ASSOCIATION,
            basis=basis,
            years=years,
            min_active_years=least,
            max_years_after_end=5,
        )
    club_pin = create_honour(
        db,
        account.id,
        "Vereinsnadel 20 aktive Jahre",
        basis=HonourBasis.ACTIVE_YEARS,
        years=20,
        own_club_only=True,
    )

    def offices(names: tuple[str, ...]) -> Sequence[uuid.UUID]:
        """Finds functions of the value list.

        :param names: Their names.
        :return: The ids in the order of the list.
        """
        return db.scalars(
            select(RegisterValue.id)
            .where(
                RegisterValue.account_id == account.id,
                RegisterValue.kind == ValueKind.FUNCTION,
                RegisterValue.name.in_(names),
            )
            .order_by(RegisterValue.position)
        ).all()

    honorary_honour = create_honour(
        db,
        account.id,
        "Ehrenmitgliedschaft",
        basis=HonourBasis.CONDITIONS,
        conditions=[Condition(50), Condition(40, 10), Condition(20, 15)],
        office_value_ids=offices(HONORARY_OFFICES),
        grants_honorary=True,
    )
    create_honour(
        db,
        account.id,
        "Verdienstnadel für Vorstandsarbeit",
        issuer=HonourIssuer.ASSOCIATION,
        basis=HonourBasis.FUNCTION_YEARS,
        years=5,
        office_value_ids=offices(BOARD_OFFICES),
        max_years_after_end=5,
    )
    set_honour_settings(
        db, account.id, active_covers_supporting=True, honorary_ends_club_honours=True
    )
    _seed_former_club(db, demo)
    db.flush()
    year = today().year

    def first_per_person(entries: list[DueEntry], count: int) -> list[DueEntry]:
        """Picks the first entry of up to ``count`` different people.

        :param entries: Entries by honour order.
        :param count: How many people at most.
        :return: The entries, one per person.
        """
        seen: set = set()
        picked = []
        for entry in entries:
            if entry.person.id not in seen and len(picked) < count:
                seen.add(entry.person.id)
                picked.append(entry)
        return picked

    # The honorary membership (#1441): one person has it awarded and waits for the status, the
    # others stay on the list
    reached = [
        entry
        for entry in due_entries(db, account.id, year - 1)
        if entry.honour.id == honorary_honour.id
    ]
    for entry in reached[:1]:
        db.add(
            RegisterPersonHonour(
                account_id=account.id,
                person_id=entry.person.id,
                honour_id=honorary_honour.id,
                state=HonourState.AWARDED,
                year=year - 1,
                awarded_on=date(year - 1, 11, 12),
                occasion="Generalversammlung",
            )
        )
    db.flush()
    others = [
        entry
        for entry in due_entries(db, account.id, year - 1)
        if entry.honour.id != honorary_honour.id
    ]
    for entry in first_per_person(others, 3):
        db.add(
            RegisterPersonHonour(
                account_id=account.id,
                person_id=entry.person.id,
                honour_id=entry.honour.id,
                state=HonourState.AWARDED,
                year=year - 1,
                awarded_on=date(year - 1, 11, 12),
                occasion="Jahreskonzert",
            )
        )
    db.flush()
    others = [
        entry
        for entry in due_entries(db, account.id, year)
        if entry.honour.id != honorary_honour.id
    ]
    for entry in first_per_person(others, 2):
        db.add(
            RegisterPersonHonour(
                account_id=account.id,
                person_id=entry.person.id,
                honour_id=entry.honour.id,
                state=HonourState.PLANNED,
                year=year,
                occasion="Generalversammlung",
            )
        )
    # Planned before the honorary membership: it stays in the list with a hint (#1442)
    honorary = db.scalar(
        select(RegisterPerson)
        .where(
            RegisterPerson.id.in_(honorary_people(db, account.id, date(year, 12, 31))),
            RegisterPerson.no_honours.is_(False),
        )
        .order_by(RegisterPerson.member_number)
        .limit(1)
    )
    if honorary is not None:
        db.add(
            RegisterPersonHonour(
                account_id=account.id,
                person_id=honorary.id,
                honour_id=club_pin.id,
                state=HonourState.PLANNED,
                year=year,
                occasion="Generalversammlung",
            )
        )
    db.flush()


def seed_register_qualifications(db: Session, demo: DemoRegister) -> None:
    """Adds qualifications and teacher data to the demo club (#718).

    The first people who have not left get one qualification each in every state: one valid, one
    that ends within the next weeks (expiring), one that ended last year (expired, without a
    renewal) and one that was renewed (an old entry, superseded by a later one). The first two of
    them also carry teacher data. Left alone once one of the people of the seed has an entry.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    account = demo.account
    if db.scalar(
        select(func.count())
        .select_from(RegisterPersonQualification)
        .where(RegisterPersonQualification.person_id.in_(demo.ids(db)))
    ):
        return
    kinds = {
        value.name: value
        for value in db.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == account.id,
                RegisterValue.kind == ValueKind.QUALIFICATION,
            )
        )
    }
    if not kinds:
        return
    gone = set(
        db.scalars(
            select(RegisterStatusPeriod.person_id)
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterValue.account_id == account.id,
                RegisterValue.name.in_(("Ausgetreten", "Verstorben")),
            )
        )
    )
    # By the number as text, like the lists of the demo have always been filled
    everyone = sorted(demo.people(db), key=lambda person: person.member_number)
    people = [person for person in everyone if person.id not in gone][:5]
    base = today()
    first_aid = kinds.get("Erste Hilfe") or next(iter(kinds.values()))
    plan = (
        (first_aid, base - timedelta(days=400), base + timedelta(days=700)),
        (first_aid, base - timedelta(days=1000), base + timedelta(days=30)),
        (first_aid, base - timedelta(days=1500), base - timedelta(days=300)),
        (first_aid, base - timedelta(days=1800), base - timedelta(days=600)),
    )
    for person, (kind, obtained, valid_to) in zip(people, plan, strict=False):
        db.add(
            RegisterPersonQualification(
                account_id=account.id,
                person_id=person.id,
                kind_value_id=kind.id,
                obtained_on=obtained,
                valid_to=valid_to,
            )
        )
    if len(people) >= 4:
        db.add(
            RegisterPersonQualification(
                account_id=account.id,
                person_id=people[3].id,
                kind_value_id=first_aid.id,
                obtained_on=base - timedelta(days=500),
                valid_to=base + timedelta(days=600),
                remark="Aufgefrischt",
            )
        )
    course = kinds.get("Dirigentenkurs")
    if course is not None and people:
        db.add(
            RegisterPersonQualification(
                account_id=account.id,
                person_id=people[0].id,
                kind_value_id=course.id,
                # An old course of which nobody knows the day any more (#722)
                obtained_on=None,
            )
        )
    for person, instruments, students, hours in (
        (people[:1], "Trompete, Flügelhorn", 6, "7.5"),
        (people[1:2], "Klarinette", 3, "3"),
    ):
        for teacher in person:
            db.add(
                RegisterTeacher(
                    person_id=teacher.id,
                    account_id=account.id,
                    instruments=instruments,
                    students=students,
                    weekly_hours=Decimal(hours),
                )
            )
    db.flush()


# What the declaration of joining says beyond the built-in texts (#1429)
JOINING_FORM = {
    "link": "https://www.example.org/datenschutz",
    "address": "Musterweg 1\n12345 Beispielstadt",
    "footer": "Stadtkapelle Beispielstadt e.V.\nMusterweg 1\n12345 Beispielstadt\n\n"
    "Telefon 07000 123456\nvorstand@example.org\nwww.example.org\n\n"
    "Beispielbank\nIBAN DE02 1203 0000 0000 2020 51",
    "as_of": "Januar 2027",
}
# Published example IBANs with a valid check digit; they belong to nobody
_DEMO_IBANS = ("DE89370400440532013000", "AT611904300234573201", "DE02120300000000202051")


def _seed_fee_kinds(db: Session, account: Account, people: list[RegisterPerson]) -> None:
    """Adds the fee kinds, the creditor ID and the fees of the demo club (#719).

    :param db: Database session, the caller commits.
    :param account: The demo account; left alone when it already has a fee kind.
    :param people: The first people of the seed who have not left.
    """
    if db.scalar(
        select(func.count())
        .select_from(RegisterFeeKind)
        .where(RegisterFeeKind.account_id == account.id)
    ):
        return
    kinds = [
        RegisterFeeKind(
            account_id=account.id,
            name=name,
            amount=Decimal(amount),
            rhythm=rhythm,
            suggest_max_age=max_age,
            family=family,
            position=position,
        )
        for position, (name, amount, rhythm, max_age, family) in enumerate(
            (
                ("Aktives Mitglied", "36.00", FeeRhythm.YEARLY, None, False),
                ("Jugendliche", "12.00", FeeRhythm.YEARLY, 17, False),
                ("Fördermitglied", "5.00", FeeRhythm.MONTHLY, None, False),
                ("Familienbeitrag", "48.00", FeeRhythm.YEARLY, None, True),
            )
        )
    ]
    db.add_all(kinds)
    db.flush()
    # The honours may have created the row of the club before (``set_honour_settings``)
    stored = db.get(RegisterSettings, account.id) or RegisterSettings(account_id=account.id)
    stored.creditor_id = "DE98ZZZ09999999999"
    stored.honorary_exempt = True
    stored.joining_form = JOINING_FORM
    db.add(stored)
    active, youth, supporter, family = kinds
    start = today().replace(month=1, day=1)
    plan = (
        (active, None, False, None),
        (active, Decimal("30.00"), False, None),
        (youth, None, False, None),
        (active, None, True, None),
        (family, None, False, None),
        (family, None, False, 0),
    )
    for person, (kind, own, exempt, payer) in zip(people, plan, strict=False):
        db.add(
            RegisterPersonFee(
                account_id=account.id,
                person_id=person.id,
                fee_kind_id=kind.id,
                valid_from=start,
                amount=own,
                exempt=exempt,
                payer_person_id=people[payer].id
                if payer is not None and person is not people[payer]
                else None,
            )
        )
    if people:
        db.add(
            RegisterPersonFee(
                account_id=account.id,
                person_id=people[0].id,
                fee_kind_id=supporter.id,
                valid_from=start - timedelta(days=900),
                valid_to=start - timedelta(days=1),
                remark="Früher Förderer",
            )
        )


def seed_register_fees(db: Session, settings: Settings, demo: DemoRegister) -> None:
    """Adds fee kinds, fees, bank data and a creditor ID to the demo club (#719).

    Four kinds (one a family fee), the first people who have not left get a fee each (one exempt,
    one with an own amount, a family fee paid by the first person), and payment methods in all
    three kinds. An IBAN is only stored when the app has a ``DATA_ENCRYPTION_KEY``; without it the
    demo shows the locked state and the rows carry the payment method only. Fee kinds, fees and
    creditor ID come only to a card index that was empty before, bank data once.

    :param db: Database session, the caller commits.
    :param settings: Settings of the app, the data encryption key decides about the IBANs.
    :param demo: What the seed may touch.
    """
    account = demo.account
    gone = set(
        db.scalars(
            select(RegisterStatusPeriod.person_id)
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterValue.account_id == account.id,
                RegisterValue.name.in_(("Ausgetreten", "Verstorben")),
            )
        )
    )
    # By the number as text, like the lists of the demo have always been filled
    everyone = sorted(demo.people(db), key=lambda person: person.member_number)
    people = [person for person in everyone if person.id not in gone][:6]
    if demo.fresh:
        _seed_fee_kinds(db, account, people)
    if db.scalar(
        select(func.count())
        .select_from(RegisterBankAccount)
        .where(RegisterBankAccount.person_id.in_(demo.ids(db)))
    ):
        return
    base = today()
    methods = (PaymentMethod.DIRECT_DEBIT, PaymentMethod.TRANSFER, PaymentMethod.CASH)
    for index, person in enumerate(people):
        method = methods[index % len(methods)]
        row = RegisterBankAccount(
            account_id=account.id,
            person_id=person.id,
            payment_method=method,
            holder_name=f"{person.first_name} {person.last_name}".strip(),
        )
        if method is PaymentMethod.DIRECT_DEBIT:
            row.mandate_reference = f"M{person.member_number}"
            row.mandate_date = base - timedelta(days=(1500 if index == 0 else 200))
            row.mandate_last_used = None if index else base - timedelta(days=1300)
            if data_crypto.available(settings):
                iban = _DEMO_IBANS[index % len(_DEMO_IBANS)]
                row.iban_token = data_crypto.encrypt(settings, iban)
                row.iban_hint = iban_hint(iban)
        db.add(row)
    db.flush()


def _seed_debit_payers(
    db: Session, settings: Settings, demo: DemoRegister, kind: RegisterFeeKind
) -> list[RegisterPerson]:
    """Lets three more people of the demo club pay by direct debit with a valid mandate.

    :param db: Database session.
    :param settings: Settings of the app, the data encryption key decides about the IBANs.
    :param demo: What the seed may touch.
    :param kind: The fee they get.
    :return: The people.
    """
    account, base = demo.account, today()
    busy = {
        *db.scalars(select(RegisterPersonFee.person_id)),
        *db.scalars(select(RegisterBankAccount.person_id)),
        *db.scalars(
            select(RegisterStatusPeriod.person_id)
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterValue.account_id == account.id,
                RegisterValue.meaning.in_((StatusMeaning.LEFT, StatusMeaning.DECEASED)),
            )
        ),
    }
    people = [person for person in demo.people(db) if person.id not in busy][:3]
    for index, person in enumerate(people):
        db.add(
            RegisterPersonFee(
                account_id=account.id,
                person_id=person.id,
                fee_kind_id=kind.id,
                valid_from=base.replace(month=1, day=1),
            )
        )
        bank = RegisterBankAccount(
            account_id=account.id,
            person_id=person.id,
            payment_method=PaymentMethod.DIRECT_DEBIT,
            holder_name=f"{person.first_name} {person.last_name}".strip(),
            mandate_reference=f"M{person.member_number}",
            mandate_date=base - timedelta(days=300 + index),
        )
        if data_crypto.available(settings):
            iban = _DEMO_IBANS[index % 2]
            bank.iban_token = data_crypto.encrypt(settings, iban)
            bank.iban_hint = iban_hint(iban)
        db.add(bank)
    db.flush()
    return people


def seed_register_fee_runs(db: Session, settings: Settings, demo: DemoRegister) -> None:
    """Charges the yearly fees of the demo club and prepares a second run (#720).

    The first run is closed: with a ``DATA_ENCRYPTION_KEY`` three people are debited and there is
    a file for the bank, without one everybody still owes their fee. One fee was paid by transfer
    and one waived. The draft holds the monthly fee of a supporter. Only for a card index that was
    empty before and has no run yet.

    :param db: Database session, the caller commits.
    :param settings: Settings of the app with the key for the bank data.
    :param demo: What the seed may touch.
    """
    from tutti.modules.mitglieder import fee_charges, fee_preview, fee_runs
    from tutti.modules.mitglieder.fees import set_club_account

    account = demo.account
    kinds = {
        kind.name: kind
        for kind in db.scalars(
            select(RegisterFeeKind).where(RegisterFeeKind.account_id == account.id)
        )
    }
    member = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id.in_([group.id for group in demo.groups]))
        .order_by(User.display_name, Membership.id)
    ).first()
    supporter, active = kinds.get("Fördermitglied"), kinds.get("Aktives Mitglied")
    if (
        not demo.fresh
        or member is None
        or supporter is None
        or active is None
        or db.scalar(select(RegisterFeeRun.id).where(RegisterFeeRun.account_id == account.id))
    ):
        return
    membership, user = member
    group = db.get_one(Group, membership.group_id)
    ctx = GroupContext(group, user, membership, frozenset({READ, FEES}))
    if data_crypto.available(settings):
        set_club_account(db, settings, account.id, {"iban": _DEMO_IBANS[2]})
    payers = _seed_debit_payers(db, settings, demo, active)
    base = today()
    year = fee_runs.create_run(
        db,
        ctx,
        fee_runs.RunFields(
            title=f"Jahresbeiträge {base.year}",
            due_to=base,
            collect_on=fee_preview.earliest_collection(),
            kind_ids=[kind.id for kind in kinds.values() if kind is not supporter],
        ),
    )
    seen = fee_preview.build(db, settings, year).fingerprint
    fee_runs.close_run(db, settings, ctx, year.id, seen)
    charges, _count, _amount = fee_charges.list_charges(
        db, account.id, status=FeeChargeStatus.OPEN, run_id=year.id
    )
    by_hand = [charge for charge in charges if not charge.to_collect]
    if by_hand:
        fee_charges.record_payment(db, ctx, [by_hand[0].id], paid_on=base)
    if len(by_hand) > 1:
        fee_charges.waive_charge(db, ctx, by_hand[1].id, "Beschluss des Vorstands")
    if payers:
        db.add(
            RegisterPersonFee(
                account_id=account.id,
                person_id=payers[0].id,
                fee_kind_id=supporter.id,
                valid_from=base.replace(month=1, day=1),
                remark="Fördert den Verein zusätzlich",
            )
        )
        db.flush()
    fee_runs.create_run(
        db,
        ctx,
        fee_runs.RunFields(
            title=f"Förderbeiträge {base.year}",
            due_to=base,
            collect_on=fee_preview.earliest_collection(),
            kind_ids=[supporter.id],
        ),
    )


def seed_register_helpers(db: Session, demo: DemoRegister) -> None:
    """Links the helper card index of the demo club to the member register (#721).

    In the first group with the modules Organisation and Mitgliederverwaltung two register people
    are taken over as helpers (their name, phone and email come from the register), and one
    helper without a link carries the name of a register person, so the page "Aus der
    Mitgliederkartei" offers a match. Left alone once a helper is linked.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    group = db.scalars(
        select(Group)
        .where(
            Group.id.in_([each.id for each in demo.groups]),
            Group.enabled_modules.any("organisation"),
            Group.enabled_modules.any("mitglieder"),
        )
        .order_by(Group.slug)
    ).first()
    if group is None or db.scalar(
        select(func.count())
        .select_from(PlanningPerson)
        .where(PlanningPerson.group_id == group.id, PlanningPerson.register_person_id.is_not(None))
    ):
        return
    people = list(
        db.scalars(
            select(RegisterPerson)
            .where(RegisterPerson.id.in_(demo.ids(db)))
            .order_by(RegisterPerson.last_name, RegisterPerson.first_name)
        )
    )
    if len(people) < 3:
        return
    add_register_people(db, group, [each.id for each in people[:2]], None)
    matching = people[2]
    create_person(
        db,
        group,
        PersonValues(last_name=matching.last_name, first_name=matching.first_name or None),
    )


def _lending_group(db: Session, demo: DemoRegister) -> Group | None:
    """Finds the group of the demo that lends score sets to people of the member records.

    :param db: Database session.
    :param demo: What the seed may touch.
    :return: The first group with the modules Noten and Mitgliederverwaltung, if there is one.
    """
    return db.scalars(
        select(Group)
        .where(
            Group.id.in_([each.id for each in demo.groups]),
            Group.enabled_modules.any("noten"),
            Group.enabled_modules.any("mitglieder"),
        )
        .order_by(Group.slug)
    ).first()


def _free_score_set(db: Session, group: Group) -> ScoreSet | None:
    """Finds a score set of a group that is not lent.

    :param db: Database session.
    :param group: The group.
    :return: The newest one, if there is one.
    """
    return db.scalars(
        select(ScoreSet)
        .where(
            ScoreSet.group_id == group.id,
            ScoreSet.id.not_in(
                select(Loan.object_id).where(
                    Loan.kind == SCORE_SET_KIND, Loan.returned_on.is_(None)
                )
            ),
        )
        .order_by(ScoreSet.created_at.desc())
    ).first()


def seed_register_loans(db: Session, demo: DemoRegister) -> None:
    """Lends a score set to a person of the member records without a login (#721).

    The first group with the modules Noten and Mitgliederverwaltung gives its first free score
    set to the first person of the records who has no user, so the master sheet shows the loan
    and the loans page lists the person. Left alone once such a loan exists.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    group = _lending_group(db, demo)
    if group is None or db.scalar(
        select(func.count())
        .select_from(Loan)
        .where(Loan.group_id == group.id, Loan.recipient_register_person_id.is_not(None))
    ):
        return
    child = db.scalars(
        select(RegisterPerson)
        .where(RegisterPerson.id.in_(demo.ids(db)), RegisterPerson.user_id.is_(None))
        .order_by(RegisterPerson.last_name, RegisterPerson.first_name)
    ).first()
    free = _free_score_set(db, group)
    if child is None or free is None:
        return
    record_loan(
        db,
        group_id=group.id,
        kind=SCORE_SET_KIND,
        object_id=free.id,
        recipient=" ".join(part for part in (child.first_name, child.last_name) if part),
        membership_id=None,
        register_person_id=child.id,
        issued_on=today() - timedelta(days=9),
        due_on=today() + timedelta(days=20),
    )


def seed_register_retention(db: Session, demo: DemoRegister) -> None:
    """Sets a short retention period so the demo shows people due for erasure (#724).

    Twelve months after leaving make everyone who left a year or more ago due, so the privacy
    page and the hint on the start page have something to show. Left alone once the period
    differs from the default, and where the card index held other people. The first of them has a
    helper card and a loan that came back, the second one still has a score set, so the dialog
    shows both what is cleared and what blocks (#1152).

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    from tutti.modules.mitglieder.erasure import due_people, retention, set_retention

    if not demo.fresh:
        return
    account = demo.account
    current = retention(db, account.id)
    if current.left_months != 24:
        return
    set_retention(db, account.id, 12, current.deceased_months, current.keep_chronicle)
    group = _lending_group(db, demo)
    if group is None:
        return
    for number, entry in enumerate(due_people(db, account.id, today())[:2]):
        free = _free_score_set(db, group)
        if free is None:
            return
        name = " ".join(part for part in (entry.person.first_name, entry.person.last_name) if part)
        record_loan(
            db,
            group_id=group.id,
            kind=SCORE_SET_KIND,
            object_id=free.id,
            recipient=name,
            membership_id=None,
            register_person_id=entry.person.id,
            issued_on=entry.left_on - timedelta(days=60),
            returned_on=None if number else entry.left_on - timedelta(days=5),
        )
        if number == 0 and "organisation" in group.enabled_modules:
            db.add(
                PlanningPerson(
                    group_id=group.id,
                    first_name=entry.person.first_name,
                    last_name=entry.person.last_name,
                    phone="0151 0000199",
                    note="Hat bei Festen an der Kasse geholfen",
                    register_person_id=entry.person.id,
                )
            )


def seed_register_bank_log(db: Session, demo: DemoRegister) -> None:
    """Adds some entries to the access log of the bank data so its page has content (#724).

    One look, one change and one information file for the first person with bank data, written
    by an invented treasurer. Left alone once the log has entries about the people of the seed.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    account = demo.account
    own = demo.ids(db)
    if db.scalar(
        select(func.count())
        .select_from(RegisterBankAccess)
        .where(RegisterBankAccess.person_id.in_(own))
    ):
        return
    bank = db.scalars(
        select(RegisterBankAccount)
        .where(RegisterBankAccount.person_id.in_(own))
        .order_by(RegisterBankAccount.person_id)
    ).first()
    person = db.get(RegisterPerson, bank.person_id) if bank else None
    if person is None:
        return
    for days, action in ((3, "change"), (2, "view"), (1, "information")):
        db.add(
            RegisterBankAccess(
                account_id=account.id,
                person_id=person.id,
                member_number=person.member_number,
                user_name="Karin Kassier",
                action=action,
                at=clock_now() - timedelta(days=days),
            )
        )


def seed_register_start(db: Session, demo: DemoRegister) -> None:
    """Makes the start page of the demo show something under "Demnächst" (#725).

    The birth date of one person who consented to the birthday moves to a day five days ahead,
    and the first mandate that is still running is signed so that it expires in a month. The two
    oldest who consented get a round birthday this year (#1438). Each is left alone once there is
    such an entry, so a second run changes nothing.

    :param db: Database session, the caller commits.
    :param demo: What the seed may touch.
    """
    from tutti.modules.mitglieder.active_years import yearly_day
    from tutti.modules.mitglieder.fees import MANDATE_EXPIRY_MONTHS, add_months
    from tutti.modules.mitglieder.lists import (
        ROUND_BIRTHDAYS,
        ROUND_FROM,
        build_list,
        collect_people,
        is_round,
    )
    from tutti.modules.mitglieder.people import PeopleFilter
    from tutti.modules.mitglieder.start import mandates_expiring, occasions

    now = today()
    account = demo.account
    own = demo.ids(db)
    if not any(row.birthday for row in occasions(db, account.id, now)):
        person = db.scalars(
            select(RegisterPerson)
            .join(RegisterConsent, RegisterConsent.person_id == RegisterPerson.id)
            .where(
                RegisterPerson.id.in_(own),
                RegisterConsent.kind == ConsentKind.BIRTHDAY,
                RegisterConsent.granted.is_(True),
                RegisterPerson.birth_date.is_not(None),
            )
            .order_by(func.length(RegisterPerson.member_number), RegisterPerson.member_number)
        ).first()
        if person is not None and person.birth_date is not None:
            ahead = now + timedelta(days=5)
            person.birth_date = date(ahead.year - 30, ahead.month, min(ahead.day, 28))
            db.flush()
    everybody = PeopleFilter(sort="name")
    if not build_list(db, account.id, ROUND_BIRTHDAYS, everybody).rows:
        rows, _more = collect_people(db, account.id, everybody)
        shown = [row for row in rows if row.birthday is not None and row.person.id in own]
        for row in sorted(shown, key=lambda each: each.birthday or now)[:2]:
            if row.birthday is None:
                continue
            age = max(now.year - row.birthday.year, ROUND_FROM)
            while not is_round(age):
                age += 1
            row.person.birth_date = yearly_day(row.birthday, now.year - age)
    if not mandates_expiring(db, account.id, now):
        bank = db.scalars(
            select(RegisterBankAccount)
            .where(
                RegisterBankAccount.person_id.in_(own),
                RegisterBankAccount.mandate_date.is_not(None),
                RegisterBankAccount.mandate_last_used.is_(None),
            )
            .order_by(RegisterBankAccount.person_id)
        ).first()
        if bank is not None:
            bank.mandate_date = add_months(now + timedelta(days=30), -MANDATE_EXPIRY_MONTHS)
    db.flush()
