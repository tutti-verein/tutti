# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the module Ausschuss (#592): seats, rubrics, a template and four meetings.

Every demo group gets an invented committee: seats for members who read the minutes already (or
free names without an account), one plain member without that right, the eight rubrics of
the club's minutes (Vorstand, Musik, Jugend, Orga, Finanzen, Marketing, Veranstaltungen,
Sonstiges; "Zurückgestellt" and "Nächster Termin" are the topic store and the next meeting, not
rubrics) and a default template that lists them, with the blocks appointments and birthdays under
"Vorstand". Four meetings are written through the services, so checks, history and the snapshot
are those of the app:

- two closed ones (``final``, with the snapshot of the living appointments), the older one
  with a decision that has votes and a task that was ticked off later,
- a running one with preparation and results as Markdown lists, a confidential item, a decision
  with an amount and tasks for several people, one of them "unsure",
- a planned one with a topic taken from the topic store,
- an imported one of the year before (#603): minutes from before Tutti, closed in one step, with
  an invented PDF as the original.

The topic store also holds a requested, a confidential and a postponed topic; appointments hold
an own one and an invitation that was accepted, and three birthdays are coming up. Item links to
the summer festival of Organisation are seeded for the running meeting (the models are core, the
module does not import from Organisation). Signatures are not seeded either: people draw them
themselves and they live in their own account export.
Letters with address book and template come from ``ausschuss_schreiben`` (#1433).
Exampleton (#576) gets the same in English, ``say(group)`` picks the text. Names are invented.
"""

from datetime import date, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import permissions_of
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.i18n import reset_language, set_language, translations
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    AttachmentKind,
    AttendanceStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeRubric,
    CommitteeSeat,
    CommitteeSection,
    CommitteeSettings,
    CommitteeTask,
    CommitteeTaskStatus,
    CommitteeTemplate,
    CommitteeTemplateSection,
    CommitteeTopic,
    DecisionResult,
    Group,
    Majority,
    Membership,
    PlanningProject,
    QuorumMode,
    SeatKind,
    Serenade,
    SignatureKind,
    SignatureRole,
    TopicStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules import enabled_modules
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import (
    CastingVote,
    DecisionValues,
    create_decision,
    set_replaced,
)
from tutti.modules.ausschuss.documents import add_document, add_link, store_file
from tutti.modules.ausschuss.handover import hand_over_to
from tutti.modules.ausschuss.imports import import_minutes
from tutti.modules.ausschuss.items import (
    ItemValues,
    create_item,
    defer_item,
    schedule_topic,
)
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    close_meeting,
    create_meeting,
    expect_seats,
    set_attendance,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.offices import DEFAULT_OFFICES
from tutti.modules.ausschuss.project_stand_text import stand_text
from tutti.modules.ausschuss.quorum import person_key, seats_on_day
from tutti.modules.ausschuss.responsibles import set_rubric_responsibles, set_topic_responsibles
from tutti.modules.ausschuss.seats import add_years
from tutti.modules.ausschuss.signing import sign_minutes
from tutti.modules.ausschuss.snapshot import snapshot_checksum
from tutti.modules.ausschuss.tasks import (
    AssigneeValues,
    TaskValues,
    create_task,
    set_task_status,
)
from tutti.modules.ausschuss.topics import TopicValues, create_topic, set_topic_status
from tutti.modules.organisation.committee_links import PROJECT_LINKS
from tutti.seed.ausschuss_satzung import seed_bylaws
from tutti.seed.language import english
from tutti.seed.samples import letter_pdf, photo_jpeg, receipt_pdf

# Rubrics in the order of the club's minutes, as (German, English)
RUBRICS: list[tuple[str, str]] = [
    ("Vorstand", "Board"),
    ("Musik", "Music"),
    ("Jugend", "Youth"),
    ("Orga", "Organisation"),
    ("Finanzen", "Finances"),
    ("Marketing", "Marketing"),
    ("Veranstaltungen", "Events"),
    ("Sonstiges", "Other"),
]

# Function of each seat by position, as (German, English); the first member chairs
FUNCTIONS: list[tuple[str, str]] = [
    ("Vorsitz", "Chair"),
    ("Schriftführung", "Secretary"),
    ("Kassier", "Treasurer"),
    ("Musikalische Leitung", "Music director"),
    ("Jugendwart", "Youth leader"),
]

# Rubrics whose template section carries the structured blocks
BLOCK_RUBRIC = "Vorstand"
BLOCKS = ["appointments", "birthdays"]

# Names of the seats of people without an account (invented), as (German, English), used when
# too few members read the minutes already
FREE_NAMES: list[tuple[str, str]] = [
    ("Rudolf Rat", "Ralph Council"),
    ("Silke Schrift", "Sylvia Script"),
    ("Konrad Kasse", "Conrad Cashbox"),
    ("Manfred Marsch", "Martin March"),
]

# Name of the guest seat (an invented treasurer's auditor without an account)
AUDITOR = ("Karla Prüfer", "Karla Auditor")

# Office of each seat of ``FUNCTIONS`` by position, by the German name of ``DEFAULT_OFFICES`` (#753)
OFFICES_OF_SEATS = ("1. Vorsitz", "Schriftführung", "Kassier", "Dirigent", "Jugendleitung")
# Place of each demo office in the statute (``ausschuss_satzung``), shown as a link
OFFICE_REFERENCES = {
    "1. Vorsitz": "§ 8 Abs. 3",
    "2. Vorsitz": "§ 8 Abs. 3",
    "Kassier": "§ 8",
    "Schriftführung": "§ 8",
    "Dirigent": "§ 11 Abs. 1",
    "Jugendleitung": "§ 12",
    "Beisitzer": "§ 8",
    "Kassenprüfer": "§ 10",
}
# Terms of the seats by position: how it came about and how many days ago it was elected. The terms
# are chosen so that "Wahlen fällig" has entries for the next general meeting in 60 days: the
# treasurer's term ends before it, the secretary's already ended (overdue), the youth leader sits
# on a by-election; the chair and the conductor are not due
SEAT_TERMS = (
    (SeatKind.ELECTED, 365),
    (SeatKind.ELECTED, 760),
    (SeatKind.ELECTED, 700),
    (SeatKind.APPOINTED, 300),
    (SeatKind.BY_ELECTION, 120),
)
# Days from today to the next general meeting in the demo
ASSEMBLY_IN_DAYS = 60
# Former holders for the chronicle of the offices, as (office, German name, English name, days since
# election); each held it for one term of two years, the one before the seats of today
FORMER_HOLDERS = (
    ("Kassier", "Erika Früher", "Erica Former", 1500),
    ("1. Vorsitz", "Gustav Gründer", "Gordon Founder", 1500),
)


def say(group: Group):  # noqa: ANN201
    """Returns the function that picks the German or the English text for a group.

    :param group: A seeded group.
    :return: Function taking the German and the English text.
    """
    use_english = english(group)

    def pick(german: str, english_text: str) -> str:
        """Picks one of the two texts.

        :param german: German text.
        :param english_text: English text.
        :return: The text in the language of the group.
        """
        return english_text if use_english else german

    return pick


def _person(members: list[tuple[Membership, User]], index: int) -> Person:
    """Builds the person for the member at a position, wrapping around.

    :param members: Memberships and users of the group.
    :param index: Position in the list.
    :return: The person as a membership.
    """
    return Person(membership_id=members[index % len(members)][0].id)


def _readers(db: Session, group: Group, members: list[tuple[Membership, User]]) -> list[Membership]:
    """Finds the members who already read the minutes with the roles they hold.

    The seed gives nobody a role: on a fresh demo this is empty, the demo users (board) come only
    after the seed; on a later run of the seed it finds them.

    :param db: Database session.
    :param group: The group.
    :param members: Memberships and users of the group.
    :return: The memberships with ``ausschuss.lesen``, in the order of ``members``.
    """
    return [
        membership
        for membership, _user in members
        if READ in permissions_of(db, group, membership, None)
    ]


def _give_committee_access(
    db: Session, group: Group, members: list[tuple[Membership, User]]
) -> None:
    """Gives two members an address and the role Ausschuss, so "An Ausschuss senden" has recipients.

    The members are invented and cannot log in; the address is invented too (``example.org``).
    The first member (the Notenwart, who imports the demo) stays as they are.

    :param db: Database session.
    :param group: The group.
    :param members: Memberships and users of the group.
    """
    role = standard_role(db, group.id, COMMITTEE_KEY)
    for membership, user in members[1:3]:
        if user.email is None:
            first = user.display_name.split()[0].lower()
            user.email = f"{first}.{group.slug}@example.org"
        if role not in membership.roles:
            membership.roles.append(role)
    db.flush()


def _seat_holders(
    db: Session, group: Group, members: list[tuple[Membership, User]]
) -> list[Person | tuple[Membership, User]]:
    """Picks who holds the seats: readers first, free names for the rest, one without the right.

    The last seat goes to a plain member without ``ausschuss.lesen``, so the setup page shows its
    warning. Seats do not give roles; two readers get the role Ausschuss before
    (``_give_committee_access``).

    :param db: Database session.
    :param group: The group.
    :param members: Memberships and users of the group.
    :return: One entry per seat: a membership with its user or a free-text person.
    """
    t = say(group)
    readers = _readers(db, group, members)
    reading = [pair for pair in members if pair[0] in readers]
    plain = [pair for pair in members if pair[0] not in readers]
    holders: list[Person | tuple[Membership, User]] = list(reading[: len(FUNCTIONS) - 1])
    for german, english_name in FREE_NAMES[: len(FUNCTIONS) - 1 - len(holders)]:
        holders.append(Person(name=t(german, english_name)))
    if plain:
        holders.append(plain[-1])
    return holders


def _offices(db: Session, group: Group) -> dict[str, CommitteeOffice]:
    """Writes the usual offices of a club (#753) in the language of the group.

    The same offices ``create_default_offices`` adds, with a minimum of two assessors so the demo
    shows a place that is missing, and with their place in the demo statute.

    :param db: Database session.
    :param group: The group.
    :return: The offices by the German name of ``DEFAULT_OFFICES``.
    """
    t = say(group)
    english_texts = translations("en")
    offices: dict[str, CommitteeOffice] = {}
    for position, default in enumerate(DEFAULT_OFFICES):
        office = CommitteeOffice(
            group_id=group.id,
            name=t(default.name, english_texts.ugettext(default.name)),
            seats_min=2 if default.name == "Beisitzer" else default.seats_min,
            seats_max=default.seats_max,
            in_committee=default.in_committee,
            appointment=default.appointment,
            is_chair=default.is_chair,
            position=position,
            bylaw_ref=OFFICE_REFERENCES.get(default.name),
        )
        db.add(office)
        offices[default.name] = office
    db.flush()
    db.add(
        CommitteeSettings(
            group_id=group.id, next_assembly_on=today() + timedelta(days=ASSEMBLY_IN_DAYS)
        )
    )
    return offices


def _setup(
    db: Session, group: Group, members: list[tuple[Membership, User]]
) -> tuple[CommitteeTemplate, dict[str, CommitteeRubric]]:
    """Writes the seats, the rubrics and the default template.

    :param db: Database session.
    :param group: The group.
    :param members: Memberships and users of the group.
    :return: The template and the rubrics by German name.
    """
    t = say(group)
    _give_committee_access(db, group, members)
    holders = _seat_holders(db, group, members)
    offices = _offices(db, group)
    for position, holder in enumerate(holders):
        function, function_en = FUNCTIONS[position]
        if isinstance(holder, Person):
            seat = CommitteeSeat(
                group_id=group.id,
                name=holder.name,
                short_name=(holder.name or "").split()[0],
            )
        else:
            membership, user = holder
            seat = CommitteeSeat(
                group_id=group.id,
                membership_id=membership.id,
                short_name=user.display_name.split()[0],
            )
        seat.function = t(function, function_en)
        seat.position = position
        seat.active_from = today() - timedelta(days=700)
        seat.office_id = offices[OFFICES_OF_SEATS[position]].id
        seat.kind, days_ago = SEAT_TERMS[position]
        seat.elected_on = today() - timedelta(days=days_ago)
        # A by-election has no end of its own, it holds until the next general meeting
        if seat.kind is not SeatKind.BY_ELECTION:
            seat.elected_until = add_years(
                seat.elected_on, offices[OFFICES_OF_SEATS[position]].term_years
            )
        db.add(seat)
    # The treasurer also sits as an assessor: one person with two offices, one vote
    treasurer_holder = holders[2]
    assessor = CommitteeSeat(
        group_id=group.id,
        office_id=offices["Beisitzer"].id,
        function=t("Beisitzer", "Assessor"),
        position=len(FUNCTIONS) + 1,
        active_from=today() - timedelta(days=365),
        elected_on=today() - timedelta(days=365),
        elected_until=add_years(today() - timedelta(days=365), 2),
    )
    if isinstance(treasurer_holder, Person):
        assessor.name = treasurer_holder.name
    else:
        assessor.membership_id = treasurer_holder[0].id
    db.add(assessor)
    # A seat held by somebody without an account, who left the committee again
    db.add(
        CommitteeSeat(
            group_id=group.id,
            name=t(*AUDITOR),
            function=t("Kassenprüfung", "Auditor"),
            office_id=offices["Kassenprüfer"].id,
            position=len(FUNCTIONS),
            active_from=today() - timedelta(days=700),
            active_to=today() - timedelta(days=100),
            elected_on=today() - timedelta(days=700),
            elected_until=today() - timedelta(days=100),
        )
    )
    # Former holders, so the chronicle of the offices has more than the people of today
    for number, (office, german, english_name, days_ago) in enumerate(FORMER_HOLDERS):
        elected_on = today() - timedelta(days=days_ago)
        db.add(
            CommitteeSeat(
                group_id=group.id,
                name=t(german, english_name),
                function=offices[office].name,
                office_id=offices[office].id,
                position=len(FUNCTIONS) + 2 + number,
                active_from=elected_on,
                active_to=add_years(elected_on, 2),
                elected_on=elected_on,
                elected_until=add_years(elected_on, 2),
            )
        )
    rubrics: dict[str, CommitteeRubric] = {}
    for position, (german, english_name) in enumerate(RUBRICS):
        rubric = CommitteeRubric(group_id=group.id, name=t(german, english_name), position=position)
        db.add(rubric)
        rubrics[german] = rubric
    template = CommitteeTemplate(
        group_id=group.id,
        name=t("Ausschusssitzung", "Committee meeting"),
        title=t("Ausschusssitzung", "Committee meeting"),
        location=t("Probelokal", "Rehearsal room"),
        starts_at=time(19, 30),
        is_default=True,
        # Rules of procedure (#754): half of the committee makes a quorum, online counts, the chair
        # decides a tie and is suggested from the offices
        quorum_mode=QuorumMode.SHARE,
        quorum_numerator=1,
        quorum_denominator=2,
        online_counts=True,
        default_majority=Majority.SIMPLE,
        casting_vote=True,
        chair_from_offices=True,
        signature_lines=["chair", "minutes"],
    )
    db.add(template)
    db.flush()
    for position, (german, _english_name) in enumerate(RUBRICS):
        db.add(
            CommitteeTemplateSection(
                group_id=group.id,
                template_id=template.id,
                rubric_id=rubrics[german].id,
                position=position,
                blocks=list(BLOCKS) if german == BLOCK_RUBRIC else [],
            )
        )
    db.flush()
    return template, rubrics


def _living_objects(db: Session, group: Group) -> None:
    """Writes the appointments and birthdays a meeting shows; the snapshot freezes the first.

    :param db: Database session.
    :param group: The group.
    """
    t = say(group)
    day = today()
    # The Saturday at least a week ahead: an own date and an open invitation on its weekend show the
    # hint for dates close together; a trip over the turn of the year is sorted at its first day
    saturday = day + timedelta(days=7 + (5 - day.weekday()) % 7)
    turn_of_year = date(day.year if day <= date(day.year, 12, 27) else day.year + 1, 12, 28)
    db.add_all(
        [
            CommitteeAppointment(
                group_id=group.id,
                title=t("Sommerkonzert im Stadtpark", "Summer concert in the park"),
                location=t("Stadtpark Beispielstadt", "Exampleton park"),
                starts_on=saturday,
                starts_at=time(17, 0),
                meeting_point=t("Probelokal", "Rehearsal room"),
                meeting_at=time(15, 45),
                origin=AppointmentOrigin.OWN,
                status=AppointmentStatus.ACCEPTED,
            ),
            CommitteeAppointment(
                group_id=group.id,
                title=t("Einladung zum Weinfest", "Invitation to the wine festival"),
                host=t("Winzerverein Musterhausen (Demo)", "Winegrowers of Sampletown (demo)"),
                location=t("Winzerhof", "Winery"),
                starts_on=saturday + timedelta(days=1),
                starts_at=time(11, 0),
                origin=AppointmentOrigin.INVITATION,
                status=AppointmentStatus.OPEN,
                terms=t(
                    "Verpflegung und Fahrtkosten, keine Gage", "Meals and travel costs, no fee"
                ),
            ),
            CommitteeAppointment(
                group_id=group.id,
                title=t("Jahreswechsel bei der Partnerkapelle", "New year with the partner band"),
                host=t("Partnerkapelle Seestadt (Demo)", "Lakeside Partner Band (demo)"),
                location=t("Seestadt", "Lakeside"),
                starts_on=turn_of_year,
                ends_on=turn_of_year + timedelta(days=5),
                origin=AppointmentOrigin.INVITATION,
                status=AppointmentStatus.ACCEPTED,
                reply_sent=False,
                terms=t("Übernachtung inklusive", "Lodging included"),
            ),
            CommitteeAppointment(
                group_id=group.id,
                title=t("Dankeschön-Abend für Helfer", "Thank-you evening for helpers"),
                location=t("Probelokal", "Rehearsal room"),
                starts_on=day - timedelta(days=30),
                starts_at=time(19, 0),
                origin=AppointmentOrigin.OWN,
                status=AppointmentStatus.ACCEPTED,
            ),
            CommitteeAppointment(
                group_id=group.id,
                title=t("Frühschoppen beim Gartenfest", "Brunch at the garden party"),
                location=t("Festwiese", "Festival meadow"),
                starts_on=day + timedelta(days=20),
                starts_at=time(10, 0),
                meeting_point=t("Probelokal", "Rehearsal room"),
                meeting_at=time(9, 15),
                origin=AppointmentOrigin.OWN,
                status=AppointmentStatus.ACCEPTED,
            ),
            CommitteeAppointment(
                group_id=group.id,
                title=t("Jubiläumsfest der Nachbarkapelle", "Anniversary of the neighbouring band"),
                host=t("Musikverein Nachbarort", "Neighbouring Town Band"),
                location=t("Festzelt Nachbarort", "Marquee in the neighbouring town"),
                starts_on=day + timedelta(days=35),
                starts_at=time(14, 0),
                origin=AppointmentOrigin.INVITATION,
                status=AppointmentStatus.ACCEPTED,
                reply_sent=True,
                terms=t(
                    "Gage 300 Euro, Gegenbesuch beim Herbstfest",
                    "Fee 300 euros, return visit at the autumn fair",
                ),
                note=t(
                    "Zusage per Mail, neue Uhrzeit 14 Uhr.", "Confirmed by mail, new time 2 pm."
                ),
            ),
            CommitteeAppointment(
                group_id=group.id,
                title=t("Einladung zum Straßenfest", "Invitation to the street party"),
                host=t("Stadtverwaltung (Demo)", "Town council (demo)"),
                starts_on=day + timedelta(days=60),
                origin=AppointmentOrigin.INVITATION,
                status=AppointmentStatus.POLLING,
            ),
            CommitteeBirthday(
                group_id=group.id,
                name=t("Berta Probe", "Bertha Trial"),
                day=day - timedelta(days=10),
                age=70,
                member_kind="active",
                gift_amount=Decimal("40.00"),
                serenade=Serenade.WANTED,
                visitors=t("Vorsitz", "Chair"),
                done=True,
            ),
            # Today, so the start page shows a birthday up to the day of the running meeting (#600)
            CommitteeBirthday(
                group_id=group.id,
                name=t("Karl Probe", "Karl Rehearsal"),
                day=day,
                age=50,
                member_kind="active",
                serenade=Serenade.UNWANTED,
            ),
            CommitteeBirthday(
                group_id=group.id,
                name=t("Hanna Beispiel", "Hanna Example"),
                day=day + timedelta(days=5),
                age=60,
                member_kind="supporting",
                gift_amount=Decimal("30.00"),
                serenade=Serenade.WANTED,
                visitors=t("Vorsitz und Jugendwart", "Chair and youth leader"),
            ),
            CommitteeBirthday(
                group_id=group.id,
                name=t("Otto Muster", "Otto Sample"),
                day=day + timedelta(days=12),
                age=80,
                member_kind="honorary",
                gift_amount=Decimal("50.00"),
                serenade=Serenade.UNKNOWN,
            ),
            CommitteeBirthday(
                group_id=group.id,
                name=t("Frieda Probe", "Frieda Rehearsal"),
                day=day + timedelta(days=40),
                member_kind="active",
                serenade=Serenade.UNWANTED,
                done=True,
            ),
        ]
    )
    db.flush()


def _section(db: Session, meeting: CommitteeMeeting, rubric: CommitteeRubric) -> CommitteeSection:
    """Finds the section of a meeting that was copied from a rubric.

    :param db: Database session.
    :param meeting: The meeting made from the template.
    :param rubric: The rubric.
    :return: The section.
    """
    return db.scalars(
        select(CommitteeSection).where(
            CommitteeSection.meeting_id == meeting.id, CommitteeSection.rubric_id == rubric.id
        )
    ).one()


def _meeting(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    members: list[tuple[Membership, User]],
    days_ago: int,
    title: str,
) -> CommitteeMeeting:
    """Creates a meeting with chair, minute taker and the people of the line-up.

    :param db: Database session.
    :param group: The group.
    :param template: Template of the group.
    :param members: Memberships and users of the group.
    :param days_ago: Days before today, negative for a day ahead.
    :param title: Title of the meeting.
    :return: The meeting; everyone expected is marked present except the last one.
    """
    meeting = create_meeting(
        db,
        group,
        MeetingValues(
            day=today() - timedelta(days=days_ago),
            title=title,
            chair=_person(members, 0),
            minutes_by=_person(members, 1),
        ),
        template,
    )
    expect_seats(db, group, meeting)
    return meeting


def _mark_attendance(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    members: list[tuple[Membership, User]],
    guest: str,
) -> None:
    """Sets who was there: most present, one online, one excused, one guest without an account.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param members: Memberships and users of the group.
    :param guest: Name of the guest.
    """
    states = [
        AttendanceStatus.PRESENT,
        AttendanceStatus.PRESENT,
        AttendanceStatus.PRESENT,
        AttendanceStatus.ONLINE,
        AttendanceStatus.EXCUSED,
    ]
    for index, status in enumerate(states[: len(members)]):
        set_attendance(db, group, meeting, _person(members, index), status)
    set_attendance(db, group, meeting, Person(name=guest), AttendanceStatus.GUEST)
    # Four of the five members of the committee are there (one online), so the quorum is met
    _seat_attendance(db, group, meeting, states)


def _seat_attendance(
    db: Session, group: Group, meeting: CommitteeMeeting, states: list[AttendanceStatus]
) -> None:
    """Sets how the members of the committee took part, so the quorum (#754) is as told.

    The members of the committee are the people with a seat at an office of the committee, each
    once, in the order of the line-up; the first one gets the first status and so on. A person
    with two offices counts once.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param states: One status per member of the committee; fewer leave the rest as they are.
    """
    seen: set[str] = set()
    people: list[Person] = []
    for seat, _is_chair, _order in seats_on_day(db, meeting):
        key = person_key(seat.membership_id, seat.name)
        if key is None or key in seen:
            continue
        seen.add(key)
        people.append(Person(membership_id=seat.membership_id, name=seat.name))
    for person, status in zip(people, states, strict=False):
        set_attendance(db, group, meeting, person, status)


# Invented demo signatures: two clearly artificial strokes, not the writing of a real person
DEMO_DRAWINGS = (
    "M 40.0 150.0 L 80.0 90.0 L 120.0 160.0 L 170.0 80.0 L 230.0 150.0 L 300.0 100.0 L 370.0 140.0",
    "M 60.0 120.0 L 110.0 160.0 L 150.0 70.0 L 210.0 150.0 L 260.0 90.0 L 340.0 130.0 "
    "L 390.0 110.0",
)


def sign_demo(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    members: list[tuple[Membership, User]],
    *,
    lines: int = 2,
) -> None:
    """Gives the demo signatures of chair and keeper to minutes in ``signing``.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting, in ``signing``.
    :param members: Memberships and users of the group; the first chairs, the second keeps.
    :param lines: How many lines sign, ``1`` leaves the keeper's line open.
    """
    checksum = snapshot_checksum(meeting.snapshot)
    for (role, (_membership, user)), drawing in zip(
        (
            (SignatureRole.CHAIR, members[0]),
            (SignatureRole.MINUTES, members[1]),
        )[:lines],
        DEMO_DRAWINGS,
        strict=False,
    ):
        sign_minutes(
            db,
            group,
            meeting,
            user,
            role=role,
            kind=SignatureKind.DRAWN,
            drawing=drawing,
            snapshot_sha256=checksum,
        )


def _close(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    members: list[tuple[Membership, User]],
    *,
    lines: int = 2,
) -> None:
    """Runs a meeting through running, review and signing; ``final`` once both lines signed.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param members: Memberships and users of the group; the first user closes the minutes.
    :param lines: How many lines sign; fewer leave the minutes in ``signing`` (#756).
    """
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    close_meeting(db, meeting, members[0][1], require_signatures=True)
    sign_demo(db, group, meeting, members, lines=lines)


def _first_meeting(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> None:
    """Writes the older closed meeting: a vote, a task ticked off later and a postponed item.

    :param db: Database session.
    :param group: The group.
    :param template: Template of the group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    meeting = _meeting(db, group, template, members, 70, t("Ausschusssitzung März", "March"))
    _mark_attendance(db, group, meeting, members, t("Gerda Gast", "Greta Guest"))
    board = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Vorstand"]),
        ItemValues(
            title=t("Neues Probelokal", "New rehearsal room"),
            preparation=t(
                "- Mietvertrag läuft aus\n- zwei Angebote liegen vor\n"
                "- Unterschrift nach § 8 Abs. 2 durch zwei Vorstandsmitglieder",
                "- the lease ends\n- two offers are on the table\n"
                "- signature by two board members under § 8 Abs. 2",
            ),
            result=t("- Angebot der Schule nehmen", "- take the offer of the school"),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Probelokal in der Schule mieten", "Rent the rehearsal room at the school"),
            item_id=board.id,
            votes_yes=6,
            votes_no=1,
            votes_abstain=1,
        ),
    )
    task = create_task(
        db,
        group,
        meeting,
        TaskValues(
            title=t("Mietvertrag unterschreiben", "Sign the lease"),
            item_id=board.id,
            due_on=today() - timedelta(days=50),
            assignees=(AssigneeValues(_person(members, 0)),),
        ),
    )
    postponed = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Marketing"]),
        ItemValues(
            title=t("Neue Webseite", "New website"),
            preparation=t("- Angebote einholen", "- ask for offers"),
        ),
    )
    defer_item(db, postponed)
    _close(db, group, meeting, members)
    set_task_status(db, task, CommitteeTaskStatus.DONE, members[0][1])


def _second_meeting(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> None:
    """Writes the newer closed meeting: a decision with an amount and a confidential item.

    :param db: Database session.
    :param group: The group.
    :param template: Template of the group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    meeting = _meeting(db, group, template, members, 35, t("Ausschusssitzung April", "April"))
    _mark_attendance(db, group, meeting, members, t("Gerda Gast", "Greta Guest"))
    music = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Musik"]),
        ItemValues(
            title=t("Neue Marschbücher", "New march books"),
            preparation=t(
                "- 40 Stück\n- Preis pro Buch 12 Euro", "- 40 copies\n- price per book 12 euros"
            ),
            result=t("- Kaufen!\n- Bestellung durch Kassier", "- buy!\n- order by the treasurer"),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Marschbücher kaufen", "Buy the march books"),
            item_id=music.id,
            amount=Decimal("480.00"),
            condition=t("Wenn der Zuschuss kommt", "If the grant arrives"),
        ),
    )
    # Votes after the rules (#754): a 2/3 majority that fails with 3 to 2, a tie the chair decides
    fees = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Finanzen"]),
        ItemValues(
            title=t("Mitgliedsbeitrag und Sommerfest", "Membership fee and summer festival"),
            preparation=t(
                "- Beitrag um 2 Euro anheben\n- Sommerfest im Probelokal oder im Park",
                "- raise the fee by 2 euros\n- summer festival at the room or in the park",
            ),
            result=t(
                "- Beitrag bleibt\n- Sommerfest im Park", "- the fee stays\n- festival in the park"
            ),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Mitgliedsbeitrag um 2 Euro anheben", "Raise the membership fee by 2 euros"),
            result=DecisionResult.REJECTED,
            item_id=fees.id,
            majority=Majority.TWO_THIRDS,
            votes_yes=3,
            votes_no=2,
        ),
    )
    _link_festival(db, group, fees)
    festival_decision = create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Sommerfest im Park feiern", "Hold the summer festival in the park"),
            result=DecisionResult.ACCEPTED,
            item_id=fees.id,
            votes_yes=2,
            votes_no=2,
            votes_abstain=1,
            casting_vote=CastingVote(used=True, result=DecisionResult.ACCEPTED),
        ),
    )
    _link_festival_decision(db, group, festival_decision)
    create_item(
        db,
        group,
        _section(db, meeting, rubrics["Sonstiges"]),
        ItemValues(
            title=t("Personalie Dirigent (vertraulich)", "Conductor contract (confidential)"),
            preparation=t("- Vertrag wird besprochen", "- the contract is discussed"),
            result=t("- Gespräch im Juni", "- talk in June"),
            confidential=True,
        ),
    )
    # An overdue task for two people and one that moves on to a project of Organisation (#597)
    create_task(
        db,
        group,
        meeting,
        TaskValues(
            title=t("Zuschuss beantragen", "Apply for the grant"),
            item_id=music.id,
            due_on=today() - timedelta(days=10),
            assignees=(
                AssigneeValues(_person(members, 1)),
                AssigneeValues(_person(members, 0), tentative=True),
            ),
        ),
    )
    banner = create_task(
        db,
        group,
        meeting,
        TaskValues(
            title=t(
                "Banner für das Sommerfest bestellen", "Order the banner for the summer festival"
            ),
            item_id=music.id,
            due_on=today() + timedelta(days=20),
            assignees=(AssigneeValues(_person(members, 1)),),
        ),
    )
    # The website postponed in March comes up again and waits on: its course spans two meetings
    website = db.scalars(
        select(CommitteeTopic).where(
            CommitteeTopic.group_id == group.id, CommitteeTopic.status == TopicStatus.DEFERRED
        )
    ).first()
    if website is not None:
        again = schedule_topic(db, group, website, _section(db, meeting, rubrics["Marketing"]))
        again.result = t(
            "- Zwei Angebote liegen vor\n- Entscheidung erst nach dem Sommerfest",
            "- two offers are on the table\n- decide after the summer festival",
        )
        defer_item(db, again)
    _close(db, group, meeting, members)
    _hand_over_demo(db, group, banner, members[0][1])


def _hand_over_demo(db: Session, group: Group, task: CommitteeTask, user: User) -> None:
    """Hands a task to the first open project of Organisation, as the page "Aufgaben" does.

    The seed has no request, so it takes the target the enabled modules announce
    (``ModuleSpec.task_target``) and goes through ``handover.hand_over_to`` with a stand-in for the
    context, which also writes the history entry ``handed_over``. Without a target or a project
    nothing happens.

    :param db: Database session.
    :param group: The group.
    :param task: The committee task to hand over.
    :param user: The user who ticks the task off here.
    """
    target = next(
        (module.task_target for module in enabled_modules(group) if module.task_target), None
    )
    project = db.scalars(
        select(PlanningProject)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.origin_project_id.is_(None), PlanningProject.name)
    ).first()
    if target is None or project is None:
        return
    # The description the handover writes is text of the group, in the language of its content
    token = set_language("en" if english(group) else "de")
    try:
        hand_over_to(
            db,
            SimpleNamespace(group=group, user=user),  # type: ignore[arg-type]
            target,
            task,
            project.id,
        )
    finally:
        reset_language(token)


def _festival(db: Session, group: Group) -> PlanningProject | None:
    """Finds this year's festival of Organisation, the project the minutes talk about.

    :param db: Database session.
    :param group: The group.
    :return: The project; ``None`` when the group has no projects.
    """
    return db.scalars(
        select(PlanningProject)
        .where(PlanningProject.group_id == group.id)
        .order_by(PlanningProject.origin_project_id.is_(None), PlanningProject.name)
    ).first()


def _link_festival(
    db: Session, group: Group, item: CommitteeItem, *, since_days: int | None = None
) -> None:
    """Links an item to this year's festival of Organisation, when the group has projects.

    With ``since_days`` the state of the project is taken over like "Stand übernehmen" does (#772):
    the text lands in the result, the state stays on the link, and what is new counts from that many
    days ago, the day of the earlier meeting that linked the project.

    :param db: Database session.
    :param group: The group.
    :param item: The item that refers to the project.
    :param since_days: Days back to the earlier meeting; ``None`` only links.
    """
    project = _festival(db, group)
    if project is None:
        return
    link = CommitteeItemLink(
        group_id=group.id,
        item_id=item.id,
        kind="organisation.project",
        ref_id=project.id,
        label=project.name,
    )
    db.add(link)
    db.flush()
    if since_days is None:
        return
    since = utc_now() - timedelta(days=since_days)
    # The text is written in the language of the group, like the app does for a request
    token = set_language("en" if english(group) else "de")
    try:
        stand = PROJECT_LINKS.stand(db, SimpleNamespace(group=group), project.id, since)
        text = stand_text(stand, today()) if stand is not None else ""
    finally:
        reset_language(token)
    if stand is None or stand.empty:
        return
    item.result = ((item.result or "") + "\n\n" + text).strip()
    link.status_snapshot = stand.to_json()
    link.taken_at = utc_now()
    db.flush()


def _link_festival_decision(db: Session, group: Group, decision: CommitteeDecision) -> None:
    """Links a decision to this year's festival of Organisation (#772).

    :param db: Database session.
    :param group: The group.
    :param decision: The decision about the festival.
    """
    project = _festival(db, group)
    if project is None:
        return
    db.add(
        CommitteeDecisionLink(
            group_id=group.id,
            decision_id=decision.id,
            kind="organisation.project",
            ref_id=project.id,
            label=project.name,
        )
    )
    db.flush()


def _documents(
    db: Session,
    settings: Settings,
    group: Group,
    meeting: CommitteeMeeting,
    events: CommitteeItem,
    secret: CommitteeItem,
    user: User,
) -> None:
    """Adds drawn sample files and a link to a meeting and its items (#599).

    One offer as PDF at the item "Sommerfest", a photo and a link at the meeting, a PDF at the
    confidential item (visible only with the right). All files are drawn, none is real.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param meeting: The running meeting.
    :param events: Item with the summer festival.
    :param secret: The confidential item.
    :param user: Who uploads the files.
    """
    t = say(group)
    add_document(
        db,
        settings,
        meeting,
        AttachmentKind.DOCUMENT,
        receipt_pdf(
            t("Festzelte Musterhausen", "Marquee Hire Exampleton"),
            "2026-0412",
            [
                (t("Festzelt 10 x 20 m, Aufbau", "Marquee 10 x 20 m, set-up"), "900,00 €"),
                (t("Bierzeltgarnituren, 40 Stück", "Bench sets, 40 pieces"), "120,00 €"),
            ],
            title=t("Angebot", "Offer"),
            footer=t("Beispieldaten, kein echtes Angebot", "Sample data, not a real offer"),
        ),
        t("angebot-festzelt.pdf", "offer-marquee.pdf"),
        item=events,
        title=t("Angebot Festzelt", "Marquee offer"),
        user=user,
        check_quota=False,
    )
    add_document(
        db,
        settings,
        meeting,
        AttachmentKind.PHOTO,
        photo_jpeg(t("Festplatz", "Festival ground"), (110, 160, 90)),
        "festplatz.jpg",
        title=t("Festplatz vor Ort", "Festival ground on site"),
        user=user,
        check_quota=False,
    )
    add_link(
        db,
        meeting,
        "https://cloud.example.org/ausschuss/2027/05",
        title=t("Ordner Sommerfest in der Cloud", "Summer festival folder in the cloud"),
        user=user,
    )
    add_document(
        db,
        settings,
        meeting,
        AttachmentKind.DOCUMENT,
        letter_pdf(
            t("Mitglied (erfunden)", "Member (invented)"),
            t("Anliegen", "Concern"),
            [t("Vertraulicher Beispieltext.", "Confidential sample text.")],
        ),
        "anliegen.pdf",
        item=secret,
        title=t("Schreiben zum Anliegen", "Letter about the concern"),
        user=user,
        check_quota=False,
    )


def _imported_meeting(
    db: Session, settings: Settings, group: Group, members: list[tuple[Membership, User]]
) -> None:
    """Takes over invented old minutes of the year before, as the simple way does (#603).

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param members: Memberships and users of the group; the first one takes it over.
    """
    t = say(group)
    last_year = today().year - 1
    original = store_file(
        db,
        settings,
        group.id,
        uuid4(),
        AttachmentKind.DOCUMENT,
        letter_pdf(
            t("Ausschuss Beispielstadt", "Exampleton Committee"),
            t("Protokoll der Sitzung vom 12.11.", "Minutes of the meeting of 12 Nov."),
            [
                t("Beispielprotokoll aus der Zeit vor Tutti.", "Sample minutes from before Tutti."),
                t(
                    "Die Planung des Herbstkonzerts wurde besprochen.",
                    "The autumn concert was planned.",
                ),
            ],
            footer=t("Beispieldaten, kein echtes Protokoll", "Sample data, not real minutes"),
        ),
        t("protokoll-november.pdf", "minutes-november.pdf"),
    )
    import_minutes(
        db,
        settings,
        group,
        members[0][1],
        MeetingValues(
            day=date(last_year, 11, 12),
            title=t(
                "Ausschusssitzung November (übernommen)", "Committee meeting November (imported)"
            ),
        ),
        original,
        close=True,
    )


def _running_meeting(
    db: Session,
    settings: Settings,
    group: Group,
    template: CommitteeTemplate,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> CommitteeMeeting:
    """Writes today's running meeting with the summer festival linked to an item.

    :param db: Database session.
    :param settings: Settings naming the file store, for the sample documents.
    :param group: The group.
    :param template: Template of the group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    :return: The meeting.
    """
    t = say(group)
    meeting = _meeting(db, group, template, members, 0, t("Ausschusssitzung Mai", "May"))
    running_states = [
        AttendanceStatus.PRESENT,
        AttendanceStatus.PRESENT,
        AttendanceStatus.ONLINE,
        AttendanceStatus.EXCUSED,
        AttendanceStatus.ABSENT,
    ]
    for index, status in enumerate(running_states[: len(members)]):
        set_attendance(db, group, meeting, _person(members, index), status)
    set_attendance(
        db, group, meeting, Person(name=t("Gerda Gast", "Greta Guest")), AttendanceStatus.GUEST
    )
    # Three of the five members of the committee are there: the quorum is just met (#754)
    _seat_attendance(
        db,
        group,
        meeting,
        [
            AttendanceStatus.PRESENT,
            AttendanceStatus.PRESENT,
            AttendanceStatus.ONLINE,
            AttendanceStatus.EXPECTED,
            AttendanceStatus.EXCUSED,
        ],
    )
    plan = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Musik"]),
        ItemValues(
            title=t("Probenplan Sommer", "Summer rehearsal plan"),
            preparation=t(
                "- Proben donnerstags\n- Pause im August",
                "- rehearsals on Thursdays\n- break in August",
            ),
            result=t("- Plan gilt bis Ende Juli", "- the plan holds until the end of July"),
        ),
    )
    events = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Veranstaltungen"]),
        ItemValues(
            title=t("Sommerfest", "Summer festival"),
            preparation=t(
                "- Helferplan steht\n- Kuchen und Salate fehlen noch",
                "- shift plan is ready\n- cakes and salads are still missing",
            ),
            result=t(
                "- Aufruf an alle Mitglieder\n- Zelt reservieren",
                "- call to all members\n- book the tent",
            ),
        ),
    )
    _link_festival(db, group, events, since_days=35)
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Festzelt für 900 Euro mieten", "Rent the tent for 900 euros"),
            item_id=events.id,
            amount=Decimal("900.00"),
        ),
    )
    # Replaces the rehearsal room of the closed meeting; both decisions point at each other (#597)
    move = create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t(
                "Probelokal doch im Pfarrheim statt in der Schule",
                "Rehearse in the parish hall after all instead of the school",
            ),
            item_id=plan.id,
        ),
    )
    earlier = db.scalar(
        select(CommitteeDecision)
        .where(CommitteeDecision.group_id == group.id, CommitteeDecision.id != move.id)
        .order_by(CommitteeDecision.created_at, CommitteeDecision.id)
        .limit(1)
    )
    if earlier is not None:
        set_replaced(db, move, [earlier], can_confidential=True)
    treasurer = db.scalar(
        select(CommitteeSeat)
        .where(CommitteeSeat.group_id == group.id, CommitteeSeat.function.is_not(None))
        .order_by(CommitteeSeat.position)
        .limit(1)
    )
    if treasurer is not None:
        create_task(
            db,
            group,
            meeting,
            TaskValues(
                title=t("Zeltmiete überweisen", "Pay the tent rent"),
                item_id=events.id,
                assignees=(AssigneeValues(seat_id=treasurer.id),),
            ),
        )
    create_task(
        db,
        group,
        meeting,
        TaskValues(
            title=t("Zelt reservieren", "Book the tent"),
            item_id=events.id,
            due_on=today() + timedelta(days=14),
            assignees=(
                AssigneeValues(_person(members, 2)),
                AssigneeValues(_person(members, 3), tentative=True),
            ),
        ),
    )
    create_task(
        db,
        group,
        meeting,
        TaskValues(title=t("Aufruf für Kuchenspenden", "Call for cake pledges"), item_id=events.id),
    )
    secret = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Sonstiges"]),
        ItemValues(
            title=t("Mitgliederanliegen (vertraulich)", "Member concern (confidential)"),
            confidential=True,
        ),
    )
    _documents(db, settings, group, meeting, events, secret, members[0][1])
    start_meeting(db, meeting)
    return meeting


def _signing_meeting(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> None:
    """Writes minutes closed and waiting for the signature of the keeper (#756).

    The chair has signed with an invented drawing, the line of the keeper is open.

    :param db: Database session.
    :param group: The group.
    :param template: Template of the group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    meeting = _meeting(
        db, group, template, members, 21, t("Sitzung zur Unterschrift", "Meeting to sign")
    )
    _mark_attendance(db, group, meeting, members, t("Gerda Gast", "Greta Guest"))
    item = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Vorstand"]),
        ItemValues(
            title=t("Jahresplanung", "Annual plan"),
            preparation=t("- Termine für das Jahr", "- dates for the year"),
            result=t("- Termine beschlossen", "- dates decided"),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Jahresplanung annehmen", "Adopt the annual plan"),
            item_id=item.id,
            votes_yes=7,
            votes_no=0,
        ),
    )
    _close(db, group, meeting, members, lines=1)


def _review_meeting(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> None:
    """Writes a meeting whose minutes await review, so the start page shows an open draft (#600).

    :param db: Database session.
    :param group: The group.
    :param template: Template of the group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    meeting = _meeting(
        db, group, template, members, 14, t("Außerordentliche Sitzung", "Extraordinary meeting")
    )
    _mark_attendance(db, group, meeting, members, t("Gerda Gast", "Greta Guest"))
    # An extraordinary meeting with few people: two of five members are there, so the committee is
    # not quorate and the decision below is marked (#754)
    _seat_attendance(
        db,
        group,
        meeting,
        [
            AttendanceStatus.PRESENT,
            AttendanceStatus.PRESENT,
            AttendanceStatus.EXCUSED,
            AttendanceStatus.ABSENT,
            AttendanceStatus.EXCUSED,
        ],
    )
    audit = create_item(
        db,
        group,
        _section(db, meeting, rubrics["Vorstand"]),
        ItemValues(
            title=t("Kassenprüfung vorbereiten", "Prepare the audit"),
            preparation=t("- Termin mit den Prüfern", "- date with the auditors"),
            result=t(
                "- Belege bis Monatsende sammeln", "- collect receipts by the end of the month"
            ),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Kassenprüfung im Juni durchführen", "Hold the audit in June"),
            item_id=audit.id,
            votes_yes=2,
            votes_no=0,
        ),
    )
    start_meeting(db, meeting)
    submit_for_review(db, meeting)


def _planned_meeting(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> CommitteeMeeting:
    """Writes the planned meeting with a topic of the topic store on its agenda.

    :param db: Database session.
    :param group: The group.
    :param template: Template of the group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    :return: The planned meeting.
    """
    t = say(group)
    meeting = _meeting(db, group, template, members, -21, t("Ausschusssitzung Juni", "June"))
    topic = create_topic(
        db,
        group,
        TopicValues(
            title=t("Jugendkonzert", "Youth concert"),
            description=t(
                "- Termin im Herbst\n- Saal anfragen", "- date in autumn\n- ask for a hall"
            ),
            rubric_id=rubrics["Jugend"].id,
            requested_by=_person(members, 4),
            wanted_for=meeting.day,
        ),
    )
    schedule_topic(db, group, topic, _section(db, meeting, rubrics["Jugend"]))
    # The items of the running meeting before stay open and show up for the carry-over
    create_item(
        db,
        group,
        _section(db, meeting, rubrics["Musik"]),
        ItemValues(
            title=t("Probenwochenende", "Rehearsal weekend"),
            preparation=t(
                "**Vorschlag:** Wochenende im September\n\n"
                "- Unterkunft anfragen\n- Kosten pro Person: 60 Euro\n- Register planen\n\n"
                "1. Termin abstimmen\n2. Dirigentin fragen",
                "**Proposal:** weekend in September\n\n"
                "- ask for lodging\n- cost per person: 60 euros\n- plan the sections\n\n"
                "1. agree on a date\n2. ask the conductor",
            ),
        ),
    )
    return meeting


def _topic_store(
    db: Session,
    group: Group,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
    planned: CommitteeMeeting,
) -> None:
    """Adds requested topics to the store; the postponed one is there from the first meeting.

    Two are wished for the planned meeting (its day and its month) so the suggestions on its page
    show the first reason; one is done, one confidential.

    :param db: Database session.
    :param group: The group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    :param planned: The planned meeting.
    """
    t = say(group)
    create_topic(
        db,
        group,
        TopicValues(
            title=t("Probenwochenende im Herbst", "Autumn rehearsal weekend"),
            description=t(
                "- Unterkunft klären\n- Termin im Oktober",
                "- sort out the lodging\n- date in October",
            ),
            rubric_id=rubrics["Musik"].id,
            requested_by=_person(members, 0),
            wanted_for=planned.day,
        ),
    )
    create_topic(
        db,
        group,
        TopicValues(
            title=t("Mitgliedsbeiträge anpassen", "Adjust membership fees"),
            rubric_id=rubrics["Finanzen"].id,
            requested_by=_person(members, 2),
            wanted_for=planned.day.replace(day=1),
        ),
    )
    finished = create_topic(
        db,
        group,
        TopicValues(
            title=t("Notenschränke anschaffen", "Buy sheet music cabinets"),
            rubric_id=rubrics["Musik"].id,
            requested_by=_person(members, 1),
        ),
    )
    set_topic_status(db, finished, TopicStatus.DONE)
    create_topic(
        db,
        group,
        TopicValues(
            title=t("Neue Uniformen", "New uniforms"),
            description=t("Angebote vergleichen.", "Compare offers."),
            rubric_id=rubrics["Finanzen"].id,
            requested_by=_person(members, 2),
        ),
    )
    first_of_next_month = (today().replace(day=1) + timedelta(days=32)).replace(day=1)
    create_topic(
        db,
        group,
        TopicValues(
            title=t("Herbstausflug", "Autumn outing"),
            description=t("Wunsch: im nächsten Monat besprechen.", "Wish: discuss next month."),
            requested_by=_person(members, 1),
            wanted_for=first_of_next_month,
        ),
    )
    create_topic(
        db,
        group,
        TopicValues(
            title=t(
                "Ausschluss eines Mitglieds (vertraulich)", "Expelling a member (confidential)"
            ),
            requested_by=Person(name=t(*AUDITOR)),
            confidential=True,
        ),
    )


# Members responsible for a rubric of the demo committee (#842), as position in the member list;
# "Sonstiges" has none, so the empty state shows too
RUBRIC_RESPONSIBLES: dict[str, list[int]] = {
    "Vorstand": [0],
    "Musik": [3],
    "Jugend": [4],
    "Orga": [1, 2],
    "Finanzen": [2],
    "Marketing": [1],
    "Veranstaltungen": [0, 1],
}


def _responsibles(
    db: Session,
    group: Group,
    rubrics: dict[str, CommitteeRubric],
    members: list[tuple[Membership, User]],
) -> None:
    """Names the responsibles of the rubrics and of a few topics of the store.

    Most rubrics have one or two, "Sonstiges" none. Three topics add one of their own on top of the
    rubric, one has a rubric without responsibles of its own, one has no rubric at all, so every
    state of the lists shows (#842).

    :param db: Database session.
    :param group: The group.
    :param rubrics: Rubrics by German name.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    for german, positions in RUBRIC_RESPONSIBLES.items():
        set_rubric_responsibles(
            db, group, rubrics[german], [_person(members, each).membership_id for each in positions]
        )
    own = {
        t("Probenwochenende im Herbst", "Autumn rehearsal weekend"): 4,
        t("Mitgliedsbeiträge anpassen", "Adjust membership fees"): 0,
        t("Herbstausflug", "Autumn outing"): 3,
        t("Neue Uniformen", "New uniforms"): 1,
    }
    for topic in db.scalars(select(CommitteeTopic).where(CommitteeTopic.group_id == group.id)):
        if topic.title in own:
            set_topic_responsibles(
                db, group, topic, [_person(members, own[topic.title]).membership_id]
            )
    db.flush()


def seed_committee(
    db: Session, settings: Settings, group: Group, members: list[tuple[Membership, User]]
) -> None:
    """Writes the demo committee of one group; the caller commits.

    :param db: Database session.
    :param settings: Settings naming the file store, for the sample documents (#599).
    :param group: The group, with the module ``ausschuss`` switched on.
    :param members: Memberships and users of the group; fewer than two leave the committee empty.
    """
    if len(members) < 2:
        return
    template, rubrics = _setup(db, group, members)
    _living_objects(db, group)
    _first_meeting(db, group, template, rubrics, members)
    _second_meeting(db, group, template, rubrics, members)
    _running_meeting(db, settings, group, template, rubrics, members)
    _signing_meeting(db, group, template, rubrics, members)
    _review_meeting(db, group, template, rubrics, members)
    planned = _planned_meeting(db, group, template, rubrics, members)
    _imported_meeting(db, settings, group, members)
    _topic_store(db, group, rubrics, members, planned)
    _responsibles(db, group, rubrics, members)
    statute = seed_bylaws(db, group, english(group))
    db.flush()
    # Imported here: the file takes ``say`` and the names from this one
    from tutti.seed.ausschuss_schreiben import seed_letters
    from tutti.seed.ausschuss_versammlung import seed_assemblies

    seed_assemblies(db, group, statute, members)
    # The second seat keeps the minutes and writes the letters (#1433)
    seed_letters(db, settings, group, members[1][1], _festival(db, group))
    db.flush()
