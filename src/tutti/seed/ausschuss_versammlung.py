# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the general meeting (#755): the template and two general meetings.

Written through the services like the rest of the committee, so checks, history and snapshot are
those of the app. Every demo group gets:

- the template "Mitgliederversammlung" (the fixed points of the agenda, 14 days notice, motions
  7 days before),
- an ordinary general meeting of the year before, closed: head counts, the reports and the cash
  report, the discharge of the board, two elections of the auditors with candidates and votes that
  were taken over into the line-up, so "Besetzung" shows seats from a general meeting,
- an ordinary general meeting a few days ahead, published in time: a motion in time, a late
  motion, the draft of a new version of the statute as a change on the agenda (announced by the
  publication) and the elections that are due as result rows.

Exampleton gets the English texts (``say``). Names and numbers are invented.
"""

from datetime import time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import reset_language, set_language
from tutti.models import (
    CommitteeBylaw,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeOffice,
    CommitteeSection,
    DecisionKind,
    DecisionResult,
    Group,
    ItemOutcome,
    Majority,
    Membership,
    User,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.assembly import (
    AssemblyDetails,
    CandidateValues,
    ElectionValues,
    adopt_election,
    create_assembly_template,
    create_election,
    details_of,
    prepare_elections,
    update_assembly,
)
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionAssembly, DecisionValues, create_decision
from tutti.modules.ausschuss.items import ItemValues, create_item, schedule_topic, set_item_outcome
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    close_meeting,
    create_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.topics import TopicValues, create_topic
from tutti.seed.ausschuss import FREE_NAMES, say, sign_demo

# Days before today of the closed general meeting: over a year, so its year differs from the
# one of the planned meeting
LAST_YEAR_DAYS = 400
# Days from today to the planned general meeting
UPCOMING_IN_DAYS = 5
# The invitation of the planned meeting went out this many days before it (14 days of notice)
PUBLISHED_DAYS_BEFORE = 17
# Names of the people who were voted as auditors, as (German, English); invented
AUDITORS = (
    ("Karla Prüfer", "Karla Auditor"),
    ("Lena Kasse", "Lena Cashbox"),
)


def _sections(db: Session, meeting: CommitteeMeeting) -> list[CommitteeSection]:
    """Lists the sections of a meeting made from the template, in the order of the agenda.

    :param db: Database session.
    :param meeting: The meeting.
    :return: Greeting, reports, discharge, elections, motions, miscellaneous.
    """
    return list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position)
        )
    )


def _auditor_office(db: Session, group: Group) -> CommitteeOffice | None:
    """Finds the office of the auditors, which the general meeting elects.

    :param db: Database session.
    :param group: The group.
    :return: The office with two places, ``None`` when the group has none.
    """
    return db.scalars(
        select(CommitteeOffice).where(
            CommitteeOffice.group_id == group.id,
            CommitteeOffice.seats_max == 2,
            CommitteeOffice.in_committee.is_(False),
        )
    ).first()


def _past_assembly(
    db: Session, group: Group, template, members: list[tuple[Membership, User]]
) -> None:  # noqa: ANN001
    """Writes the closed ordinary general meeting of the year before.

    :param db: Database session.
    :param group: The group.
    :param template: The template "Mitgliederversammlung".
    :param members: Memberships and users of the group.
    """
    t = say(group)
    day = today() - timedelta(days=LAST_YEAR_DAYS)
    meeting = create_meeting(
        db,
        group,
        MeetingValues(
            day=day,
            title=t(
                f"Ordentliche Mitgliederversammlung {day.year}",
                f"Annual general meeting {day.year}",
            ),
            starts_at=time(19, 0),
            ends_at=time(21, 30),
            chair=Person(membership_id=members[0][0].id),
            minutes_by=Person(membership_id=members[1][0].id),
        ),
        template,
    )
    greeting, reports, discharge, elections, _motions, other = _sections(db, meeting)
    create_item(
        db,
        group,
        greeting,
        ItemValues(
            title=t("Feststellung der ordnungsgemäßen Einberufung", "Notice of the meeting"),
            result=t(
                "Die Einladung wurde im Amtsblatt veröffentlicht, die Frist ist gewahrt.",
                "The invitation was published in the gazette, the period was kept.",
            ),
        ),
    )
    create_item(
        db,
        group,
        reports,
        ItemValues(
            title=t("Bericht des Vorstands", "Report of the board"),
            result=t(
                "- Zwei Konzerte und das Sommerfest\n- Zehn neue Mitglieder",
                "- two concerts and the summer festival\n- ten new members",
            ),
        ),
    )
    create_item(
        db,
        group,
        reports,
        ItemValues(
            title=t("Kassenbericht", "Cash report"),
            result=t(
                "Einnahmen und Ausgaben decken sich, das Vereinsvermögen ist stabil.",
                "Income and expenses match, the assets of the club are stable.",
            ),
        ),
    )
    create_item(
        db,
        group,
        reports,
        ItemValues(
            title=t("Bericht der Kassenprüfer", "Report of the auditors"),
            result=t(
                "Die Prüfung ergab keine Beanstandungen.", "The audit found nothing to object to."
            ),
        ),
    )
    relief = create_item(
        db,
        group,
        discharge,
        ItemValues(
            title=t("Entlastung des Vorstands", "Discharge of the board"),
            result=t(
                "Der Vorstand wurde entlastet (44 Ja, 0 Nein, 4 Enthaltungen).",
                "The board was discharged (44 yes, 0 no, 4 abstentions).",
            ),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t("Der Vorstand wird entlastet.", "The board is discharged."),
            item_id=relief.id,
            votes_yes=44,
            votes_no=0,
            votes_abstain=4,
            assembly=DecisionAssembly(DecisionKind.DISCHARGE, t("Vorstand", "Board")),
        ),
    )
    create_item(
        db,
        group,
        other,
        ItemValues(
            title=t("Ausblick auf das nächste Jahr", "Outlook"),
            result=t("Keine weiteren Wortmeldungen.", "No further requests to speak."),
        ),
    )
    update_assembly(
        db,
        group,
        meeting,
        AssemblyDetails(
            details_of(meeting).rules, day - timedelta(days=PUBLISHED_DAYS_BEFORE), 48, 6
        ),
    )
    start_meeting(db, meeting)
    for item in db.scalars(
        select(CommitteeItem).where(
            CommitteeItem.section_id.in_([each.id for each in _sections(db, meeting)])
        )
    ):
        set_item_outcome(db, item, ItemOutcome.DONE, None)
    office = _auditor_office(db, group)
    if office is not None:
        for index, (german, english_name) in enumerate(AUDITORS):
            rival = FREE_NAMES[index][0], FREE_NAMES[index][1]
            election = create_election(
                db,
                group,
                meeting,
                ElectionValues(
                    office_id=office.id,
                    term_starts_on=day,
                    accepted=True,
                    candidates=[
                        CandidateValues(Person(name=t(german, english_name)), 31 - index * 3, True),
                        CandidateValues(Person(name=t(*rival)), 12 + index),
                    ],
                ),
            )
            adopt_election(db, group, election)
    submit_for_review(db, meeting)
    close_meeting(db, meeting, members[0][1], require_signatures=True)
    sign_demo(db, group, meeting, members)


def _statute_draft(db: Session, group: Group, statute: CommitteeBylaw, english: bool):  # noqa: ANN202
    """Starts the draft of the next version of the statute with one added sentence.

    :param db: Database session.
    :param group: The group.
    :param statute: The statute with its two seeded versions.
    :param english: Whether the group is seeded in English.
    :return: The draft.
    """
    draft = bylaws.create_version(db, statute, None, "Version 2027" if english else "Fassung 2027")
    outline = bylaws.outline_of(db, draft)
    sections = [
        SectionInput(
            each.number,
            each.heading,
            [ParagraphInput(paragraph.text, paragraph.number) for paragraph in each.paragraphs],
        )
        for each in outline
    ]
    if sections and sections[-1].paragraphs:
        sections[-1].paragraphs.append(
            ParagraphInput(
                "The board may pass resolutions by circular procedure."
                if english
                else "Der Vorstand kann Beschlüsse im Umlaufverfahren fassen."
            )
        )
        bylaws.replace_outline(db, draft, sections)
    return draft


def _upcoming_assembly(
    db: Session,
    group: Group,
    template,  # noqa: ANN001
    statute: CommitteeBylaw,
    members: list[tuple[Membership, User]],
) -> None:
    """Writes the planned general meeting: published in time, motions, a change of the statute.

    :param db: Database session.
    :param group: The group.
    :param template: The template "Mitgliederversammlung".
    :param statute: The statute of the group.
    :param members: Memberships and users of the group.
    """
    t = say(group)
    day = today() + timedelta(days=UPCOMING_IN_DAYS)
    meeting = create_meeting(
        db,
        group,
        MeetingValues(
            day=day,
            title=t(
                f"Ordentliche Mitgliederversammlung {day.year}",
                f"Annual general meeting {day.year}",
            ),
            chair=Person(membership_id=members[0][0].id),
            minutes_by=Person(membership_id=members[1][0].id),
        ),
        template,
    )
    greeting, reports, discharge, elections, motions, _other = _sections(db, meeting)
    create_item(
        db,
        group,
        greeting,
        ItemValues(
            title=t("Feststellung der ordnungsgemäßen Einberufung", "Notice of the meeting")
        ),
    )
    create_item(
        db, group, reports, ItemValues(title=t("Bericht des Vorstands", "Report of the board"))
    )
    create_item(db, group, reports, ItemValues(title=t("Kassenbericht", "Cash report")))
    create_item(
        db,
        group,
        discharge,
        ItemValues(title=t("Entlastung des Vorstands", "Discharge of the board")),
    )
    on_time = create_topic(
        db,
        group,
        TopicValues(
            title=t(
                "Antrag: Mitgliedsbeitrag für Jugendliche senken", "Motion: lower the youth fee"
            ),
            description=t(
                "Der Beitrag für Mitglieder unter 18 soll halbiert werden.",
                "The fee for members under 18 should be halved.",
            ),
            requested_by=Person(membership_id=members[2 % len(members)][0].id),
            is_motion=True,
            received_on=day - timedelta(days=12),
            motion_by=t("Familie Beispiel", "The Example family"),
        ),
    )
    urgent = create_topic(
        db,
        group,
        TopicValues(
            title=t(
                "Antrag nach der Frist: Probenraum renovieren",
                "Motion after the deadline: renovate the rehearsal room",
            ),
            requested_by=Person(membership_id=members[1][0].id),
            is_motion=True,
            received_on=today() - timedelta(days=1),
            motion_by=t("Silke Schrift", "Sylvia Script"),
        ),
    )
    schedule_topic(db, group, on_time, motions)
    schedule_topic(db, group, urgent, motions)
    draft = _statute_draft(db, group, statute, english=t("de", "en") == "en")
    change = create_item(
        db,
        group,
        motions,
        ItemValues(
            title=t("Änderung der Satzung", "Change of the statute"),
            preparation=t(
                "Neue Fassung: Beschlüsse im Umlaufverfahren (zwei Drittel der Stimmen).",
                "New version: resolutions by circular procedure (two thirds of the votes).",
            ),
        ),
    )
    create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text=t(
                "Die Satzung wird in der Fassung 2027 beschlossen.",
                "The statute is adopted in the 2027 version.",
            ),
            result=DecisionResult.ACCEPTED,
            item_id=change.id,
            majority=Majority.TWO_THIRDS,
            assembly=DecisionAssembly(DecisionKind.BYLAW_CHANGE, None, draft.id),
        ),
    )
    update_assembly(
        db,
        group,
        meeting,
        AssemblyDetails(
            details_of(meeting).rules, day - timedelta(days=PUBLISHED_DAYS_BEFORE), None, None
        ),
    )
    meeting.notice_form = t("Amtsblatt und Website", "Gazette and website")
    prepare_elections(db, group, meeting)
    del elections


def seed_assemblies(
    db: Session,
    group: Group,
    statute: CommitteeBylaw,
    members: list[tuple[Membership, User]],
) -> None:
    """Writes the template and the two general meetings of a demo group.

    :param db: Database session, the caller commits.
    :param group: The group, with the module ``ausschuss`` switched on.
    :param statute: The statute of the group (``seed_bylaws``).
    :param members: Memberships and users of the group; fewer than two write nothing.
    """
    if len(members) < 2:
        return
    use_english = say(group)("de", "en") == "en"
    token = set_language("en" if use_english else "de")
    try:
        template, _created = create_assembly_template(db, group)
        _past_assembly(db, group, template, members)
        _upcoming_assembly(db, group, template, statute, members)
    finally:
        reset_language(token)
