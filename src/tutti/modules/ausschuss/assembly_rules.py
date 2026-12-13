# SPDX-License-Identifier: AGPL-3.0-or-later
"""The kind of a meeting and the rules of a general meeting after the statute (#755).

``AssemblyRules`` are what a template says ("Mitgliederversammlung": fourteen days notice in the
gazette, motions seven days before) and what a meeting copies when it is made: ``apply_assembly``
writes them, so a later change of the template leaves old meetings as they were, like the rules of
procedure of ``quorum.py``. This file is the light half of the feature, imported by ``meetings`` and
``templates``; the logic that needs offices, regulations and decisions is ``assembly.py``.
"""

from dataclasses import dataclass
from typing import Any

from tutti.i18n import _
from tutti.models import MeetingKind
from tutti.modules.ausschuss.common import CommitteeError, text_or_none

# Longest period the CHECK of the tables allows, in days
MAX_DAYS = 365
# What the neutral default of a general meeting asks: two weeks notice, motions one week before
DEFAULT_NOTICE_DAYS = 14
DEFAULT_MOTION_DAYS = 7


@dataclass(frozen=True)
class AssemblyRules:
    """The kind of a meeting and the rules of a general meeting.

    :param kind: ``committee`` or ``general_assembly``.
    :param notice_days: Days before the meeting the invitation has to be published; ``None`` for
        no rule.
    :param notice_form: How it is published, free text ("Amtsblatt, Website").
    :param motion_days: Days before the meeting motions of members have to be in; ``None`` for no
        rule.
    :param extraordinary: Whether it is an extraordinary meeting (the periods are those of it).
    """

    kind: MeetingKind = MeetingKind.COMMITTEE
    notice_days: int | None = None
    notice_form: str | None = None
    motion_days: int | None = None
    extraordinary: bool = False


# Names of the fields, in order, for copying and for the history
ASSEMBLY_FIELDS: tuple[str, ...] = tuple(AssemblyRules.__dataclass_fields__)


def assembly_rules_of(source: Any) -> AssemblyRules:
    """Reads the kind and the rules of a template or a meeting.

    :param source: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :return: Its kind and rules.
    """
    return AssemblyRules(
        kind=source.kind,
        notice_days=source.notice_days,
        notice_form=source.notice_form,
        motion_days=source.motion_days,
        extraordinary=source.extraordinary,
    )


def apply_assembly(target: Any, rules: AssemblyRules) -> None:
    """Writes kind and rules into a template or a meeting; the caller has checked them.

    :param target: ``CommitteeTemplate`` or ``CommitteeMeeting``.
    :param rules: The rules.
    """
    for name in ASSEMBLY_FIELDS:
        setattr(target, name, getattr(rules, name))


def checked_assembly(rules: AssemblyRules) -> AssemblyRules:
    """Checks entered rules of a general meeting.

    :param rules: Entered rules.
    :return: The rules with the form of publication trimmed.
    :raises CommitteeError: for a period outside 0 to 365 days or a form that is too long.
    """
    for field, days in (("notice_days", rules.notice_days), ("motion_days", rules.motion_days)):
        if days is not None and not 0 <= days <= MAX_DAYS:
            raise CommitteeError(
                _("Die Frist muss zwischen 0 und {limit} Tagen liegen.").format(limit=MAX_DAYS),
                field,
            )
    form = text_or_none(rules.notice_form, "notice_form", _("Die Art der Bekanntmachung"))
    return AssemblyRules(
        kind=rules.kind,
        notice_days=rules.notice_days,
        notice_form=form,
        motion_days=rules.motion_days,
        extraordinary=rules.extraordinary,
    )
