# SPDX-License-Identifier: AGPL-3.0-or-later
"""Answers and inputs of the API for the rules of procedure and the quorum of a meeting (#754).

Shared by the routes of the templates (``setup_api``), the meetings (``meetings_api``) and the
minutes (``minutes_api``); no routes of its own. ``rules`` are the rules of a template and the
copy a meeting made from it, ``quorum`` is the live count of members and people present.
"""

from typing import Any

from pydantic import Field

from tutti.api.models import Omittable, RequestModel, ResponseModel
from tutti.models import CommitteeMeeting, Majority, QuorumMode, SignatureRole
from tutti.modules.ausschuss.quorum import MAX_DENOMINATOR, MAX_SIGNATURE_LINES, Quorum, Rules


class CommitteeQuorumOut(ResponseModel):
    """Whether the committee is quorate in a meeting."""

    mode: QuorumMode = Field(
        description="`share`: a share of the members has to be there, `any`: any number is enough"
    )
    members: int = Field(
        description="Members of the committee on the day of the meeting: people with a seat at an "
        "office that belongs to the committee, each person once (every seat without offices)"
    )
    present: int = Field(
        description="Members who are there: `present`, and `online` when the rules count it"
    )
    required: int = Field(
        description="Fewest members that have to be there, `0` for the mode `any`"
    )
    met: bool = Field(description="`true` when `present` reaches `required`")


class CommitteeRulesOut(ResponseModel):
    """The rules of procedure of a template or a meeting."""

    quorum_mode: QuorumMode = Field(description="`share` or `any` (every meeting is quorate)")
    quorum_numerator: int = Field(description="Share of the members that have to be there: 1")
    quorum_denominator: int = Field(
        description="Share of the members that have to be there: 2 for a half; at least "
        "`members * numerator / denominator` rounded up have to be there"
    )
    online_counts: bool = Field(description="People taking part online count as present")
    default_majority: Majority = Field(
        description="`simple`, `two_thirds` or `three_quarters`: what a new decision starts with"
    )
    casting_vote: bool = Field(description="The chair decides a tie")
    chair_from_offices: bool = Field(description="The chair of the offices is the chair")
    signature_lines: list[SignatureRole] = Field(
        description="Roles of the lines to sign under the minutes: `chair`, `minutes`, `other`"
    )


class CommitteeRulesInput(RequestModel):
    """Rules of procedure; what is left out stays as it is (a new template: the default)."""

    quorum_mode: Omittable[QuorumMode] = Field(
        None, description="Default `share`, for a general meeting `any`"
    )
    quorum_numerator: Omittable[int] = Field(
        None, ge=1, le=MAX_DENOMINATOR, description="Default 1"
    )
    quorum_denominator: Omittable[int] = Field(
        None, ge=1, le=MAX_DENOMINATOR, description="Default 2; the share may not exceed 1"
    )
    online_counts: Omittable[bool] = Field(None, description="Default `true`")
    default_majority: Omittable[Majority] = Field(None, description="Default `simple`")
    casting_vote: Omittable[bool] = Field(None, description="Default `false`")
    chair_from_offices: Omittable[bool] = Field(None, description="Default `false`")
    signature_lines: Omittable[list[SignatureRole]] = Field(
        None,
        max_length=MAX_SIGNATURE_LINES,
        description="Default `[chair, minutes]`; each role counts once",
    )


# Where a request that carries the rules in ``rules`` has the fields the services refuse
RULES_NAMES = {name: f"rules.{name}" for name in CommitteeRulesInput.model_fields}


def quorum_out(quorum: Quorum) -> CommitteeQuorumOut:
    """Converts a quorum.

    :param quorum: The quorum.
    :return: The answer.
    """
    return CommitteeQuorumOut(
        mode=quorum.mode,
        members=quorum.members,
        present=quorum.present,
        required=quorum.required,
        met=quorum.met,
    )


def quorum_from_snapshot(entry: dict[str, Any] | None) -> CommitteeQuorumOut | None:
    """Reads the quorum of closed minutes from their snapshot.

    :param entry: ``meeting.quorum`` of a snapshot, ``None`` for old or taken-over minutes.
    :return: The answer, ``None`` when the snapshot holds none.
    """
    return CommitteeQuorumOut.model_validate(entry) if entry else None


def rules_out(rules: Rules) -> CommitteeRulesOut:
    """Converts rules.

    :param rules: The rules.
    :return: The answer.
    """
    return CommitteeRulesOut(
        quorum_mode=rules.quorum_mode,
        quorum_numerator=rules.quorum_numerator,
        quorum_denominator=rules.quorum_denominator,
        online_counts=rules.online_counts,
        default_majority=rules.default_majority,
        casting_vote=rules.casting_vote,
        chair_from_offices=rules.chair_from_offices,
        signature_lines=[SignatureRole(line) for line in rules.signature_lines],
    )


def merged_rules(base: Rules, entered: CommitteeRulesInput | None) -> Rules:
    """Puts the fields sent over the rules a template has (or the defaults).

    :param base: Rules to start from.
    :param entered: What the request sent, ``None`` when it sent none.
    :return: The rules to write; a field left out keeps its value.
    """
    if entered is None:
        return base
    sent = {
        name: (tuple(role.value for role in value) if name == "signature_lines" else value)
        for name, value in entered.model_dump(exclude_unset=True).items()
    }
    return Rules(**{**vars(base), **sent})


def meeting_quorum_out(meeting: CommitteeMeeting, live: Quorum | None) -> CommitteeQuorumOut | None:
    """Picks the quorum of a meeting: the frozen one of closed minutes, else the live one.

    :param meeting: The meeting.
    :param live: Quorum counted now, ``None`` for taken-over minutes.
    :return: The answer; ``null`` for taken-over minutes and minutes closed before #754.
    """
    snapshot = meeting.snapshot or {}
    if snapshot:
        return quorum_from_snapshot((snapshot.get("meeting") or {}).get("quorum"))
    return quorum_out(live) if live is not None else None
