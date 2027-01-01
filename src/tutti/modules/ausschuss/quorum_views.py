# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the pages that show the rules of procedure and the quorum of a meeting (#754).

``quorum_routes`` keeps the routes and forms, this file collects what the templates show: the
labels of majorities and signature lines, the share choices of the form of the rules, the
header "beschlussfähig, 7 von 12" with the suggestion for the chair, and the proposal for the
result of a vote. Open meetings count live (``quorum.quorum_of``), closed ones read the quorum
frozen in their snapshot, so the page shows what was true when the minutes were closed.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import (
    CommitteeMeeting,
    CommitteeTemplate,
    DecisionResult,
    Majority,
    MeetingKind,
    MeetingStatus,
    QuorumMode,
)
from tutti.modules.ausschuss.access import TEMPLATES, WRITE
from tutti.modules.ausschuss.common import LOCKED_STATUSES, person_label
from tutti.modules.ausschuss.quorum import (
    ChairSuggestion,
    Quorum,
    decide,
    quorum_of,
    rules_from_template,
    rules_of,
    suggested_chair,
)
from tutti.parts import short_number

# Shares offered by the form of a template; anything else is entered as numerator and denominator
SHARE_CHOICES: tuple[tuple[int, int], ...] = ((1, 2), (2, 3), (1, 3), (3, 4))
# Value of the share selection for "another share"
CUSTOM_SHARE = "custom"
# Seconds between two refreshes of the header while the meeting runs
REFRESH_SECONDS = 30
# Statuses in which a quorum is counted live: before, during and while reviewing the meeting
LIVE_STATUSES = (MeetingStatus.PLANNED, MeetingStatus.RUNNING, MeetingStatus.REVIEW)


def share_text(numerator: int, denominator: int) -> str:
    """Writes a share as a fraction.

    :param numerator: Numerator.
    :param denominator: Denominator.
    :return: ``1/2``.
    """
    return f"{numerator}/{denominator}"


def share_choice(numerator: int, denominator: int) -> str:
    """Tells which entry of the share selection a share belongs to.

    :param numerator: Numerator of the rules.
    :param denominator: Denominator of the rules.
    :return: ``1/2`` and so on for a preset share, ``custom`` for any other.
    """
    return (
        share_text(numerator, denominator)
        if (numerator, denominator) in SHARE_CHOICES
        else CUSTOM_SHARE
    )


@dataclass(frozen=True)
class QuorumView:
    """The header "beschlussfähig, 7 von 12" of a meeting.

    :param quorum: The count; ``None`` when nothing is known (taken-over or old minutes).
    :param frozen: Whether it comes from the snapshot of closed minutes.
    :param live: Whether the header refreshes itself while the attendance changes.
    :param chair: Suggestion for the chair after the offices; ``None`` for closed minutes.
    :param chair_label: Display name of the suggested chair, empty without one.
    :param can_adopt: Whether the reader may take the suggested chair over.
    :param adopted: Whether the suggested person already is the chair.
    :param url: Path of the fragment (``GET .../quorum``) the header reloads from.
    :param chair_url: Path the button "übernehmen" posts to.
    :param return_to: Where the button returns to.
    :param assembly: Whether it is a general meeting (#755): it counts heads, has no line-up and
        suggests no chair.
    """

    quorum: Quorum | None
    frozen: bool
    live: bool
    chair: ChairSuggestion | None
    chair_label: str
    can_adopt: bool
    adopted: bool
    url: str
    chair_url: str
    return_to: str
    assembly: bool = False


def frozen_quorum(meeting: CommitteeMeeting) -> Quorum | None:
    """Reads the quorum of closed minutes from their snapshot.

    :param meeting: A meeting in ``signing`` or ``final``.
    :return: The quorum, ``None`` for minutes closed before #754 or taken over.
    """
    entry = ((meeting.snapshot or {}).get("meeting") or {}).get("quorum")
    if not entry:
        return None
    return Quorum(
        mode=QuorumMode(entry["mode"]),
        members=int(entry["members"]),
        present=int(entry["present"]),
        required=int(entry["required"]),
        met=bool(entry["met"]),
    )


def quorum_view(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting, base: str, return_to: str
) -> QuorumView | None:
    """Collects the header of a meeting for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :param base: Path of the page of the meeting.
    :param return_to: Path the button "übernehmen" returns to.
    :return: The view; ``None`` for a cancelled meeting and for taken-over minutes, whose
        attendance says nothing about the line-up of today.
    """
    if meeting.imported or meeting.status == MeetingStatus.CANCELLED:
        return None
    url = f"{base}/quorum"
    assembling = meeting.kind == MeetingKind.GENERAL_ASSEMBLY
    if meeting.status in LOCKED_STATUSES:
        return QuorumView(
            quorum=frozen_quorum(meeting),
            frozen=True,
            live=False,
            chair=None,
            chair_label="",
            can_adopt=False,
            adopted=False,
            url=url,
            chair_url="",
            return_to="",
            assembly=assembling,
        )
    chair = None if assembling else suggested_chair(db, meeting)
    person = chair.person if chair else None
    adopted = person is not None and (
        person.membership_id == meeting.chair_membership_id
        if person.membership_id is not None
        else person.name == meeting.chair_name
    )
    return QuorumView(
        quorum=quorum_of(db, meeting),
        frozen=False,
        live=meeting.status != MeetingStatus.PLANNED,
        chair=chair,
        chair_label=person_label(db, person.membership_id, person.name) or "" if person else "",
        can_adopt=ctx.can(WRITE) and person is not None and not adopted,
        adopted=adopted,
        url=url,
        chair_url=f"{base}/chair",
        return_to=return_to,
        assembly=assembling,
    )


@dataclass(frozen=True)
class RulesView:
    """What the dialog "Regeln" of a planned meeting shows besides the rules themselves (#1449).

    :param share_choice: Entry of the share selection, see ``share_choice``.
    :param template_name: Name of the template the meeting was made from, ``None`` without one or
        when it was deleted.
    :param differs: Whether that template has other rules than the meeting now.
    """

    share_choice: str
    template_name: str | None
    differs: bool


def rules_view(db: Session, ctx: GroupContext, meeting: CommitteeMeeting) -> RulesView | None:
    """Collects the dialog "Regeln" of a meeting.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :return: The view; ``None`` when the reader may not change the rules or the meeting is not
        planned any more, then the page has no dialog.
    """
    if meeting.status != MeetingStatus.PLANNED or not ctx.can(TEMPLATES):
        return None
    template = db.get(CommitteeTemplate, meeting.template_id) if meeting.template_id else None
    return RulesView(
        share_choice=share_choice(meeting.quorum_numerator, meeting.quorum_denominator),
        template_name=template.name if template else None,
        differs=template is not None
        and rules_from_template(meeting, template) != rules_of(meeting),
    )


@dataclass(frozen=True)
class ProposalView:
    """What the dialog "Beschluss" shows below the votes.

    :param result: Result the votes suggest (``accepted`` or ``rejected``); ``None`` without
        counted votes or while a tie waits for the chair.
    :param tie: Whether yes and no are equal under a simple majority and the chair decides.
    :param majority: The majority the proposal went by.
    :param yes: Votes in favour as entered.
    :param no: Votes against as entered.
    :param counted: Whether votes were entered at all.
    :param not_quorate: Whether the committee is not quorate in the meeting right now.
    """

    result: DecisionResult | None
    tie: bool
    majority: Majority
    yes: int
    no: int
    counted: bool
    not_quorate: bool


def parse_count(value: str) -> int | None:
    """Reads a number of votes from a query value, leniently: this only proposes.

    :param value: Text of the field.
    :return: The number, ``None`` when empty, negative or no whole number.
    """
    return short_number(value.strip(), 9)


def parse_majority(value: str, fallback: Majority) -> Majority:
    """Reads a majority from a query value.

    :param value: ``simple``, ``two_thirds`` or ``three_quarters``.
    :param fallback: Majority to use for an empty or unknown value.
    :return: The majority.
    """
    try:
        return Majority(value)
    except ValueError:
        return fallback


def parse_result(value: str) -> DecisionResult | None:
    """Reads the result of the deciding vote from a form value.

    :param value: ``accepted``, ``rejected`` or empty.
    :return: The result, ``None`` when empty or unknown.
    """
    try:
        return DecisionResult(value)
    except ValueError:
        return None


def proposal_of(
    db: Session,
    meeting: CommitteeMeeting,
    majority: str,
    votes_yes: str,
    votes_no: str,
    votes_abstain: str,
    casting_vote: str,
) -> ProposalView:
    """Proposes the result of the entered votes and checks the quorum of the meeting.

    :param db: Database session.
    :param meeting: The meeting; its rules give the default majority and the deciding vote.
    :param majority: Majority chosen in the dialog, empty for the default of the meeting.
    :param votes_yes: Votes in favour as typed.
    :param votes_no: Votes against as typed.
    :param votes_abstain: Abstentions as typed.
    :param casting_vote: What the chair decided on a tie: ``accepted``, ``rejected`` or empty.
    :return: The proposal.
    """
    chosen = parse_majority(majority, meeting.default_majority)
    yes, no = parse_count(votes_yes), parse_count(votes_no)
    proposal = decide(
        yes,
        no,
        parse_count(votes_abstain),
        chosen,
        meeting.casting_vote,
        parse_result(casting_vote),
    )
    counted = yes is not None or no is not None
    # A tie only waits for the chair when the rules give them the deciding vote
    tie = proposal.tie and meeting.casting_vote
    return ProposalView(
        result=proposal.result if counted else None,
        tie=tie and counted,
        majority=chosen,
        yes=yes or 0,
        no=no or 0,
        counted=counted,
        not_quorate=not meeting.imported and not quorum_of(db, meeting).met,
    )
