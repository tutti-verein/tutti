# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fields of the organisation module whose input suggests existing values (#443).

Places come from the projects of the group, names of people without an account from the leads,
work packages, tasks and checklist items (#447) of the group that name someone by text. Members
are chosen from a list, so their names are not suggested here. Suggestions belong to the forms and
need the permission to write the planning.
"""

from collections import Counter

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _l
from tutti.models import PlanningChecklistItem, PlanningPackage, PlanningProject, PlanningTask
from tutti.modules.organisation.access import WRITE
from tutti.suggest.fields import SuggestField, Suggestion, distinct_values


def _locations(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds the places of the projects of the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions.
    """
    return distinct_values(
        db, PlanningProject.location, [PlanningProject.group_id == ctx.group.id], text, limit
    )


def _people(db: Session, ctx: GroupContext, text: str, limit: int) -> list[Suggestion]:
    """Finds names of people without an account named in the planning of the group.

    Leads come first, then packages, tasks and checklist items, each in its own order (matches
    first); a name in several sources keeps its first place and counts all its uses.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Text typed so far.
    :param limit: Most suggestions.
    :return: The suggestions.
    """
    sources = (
        (PlanningProject.lead_name, PlanningProject.lead_membership_id, PlanningProject.group_id),
        (
            PlanningPackage.assignee_name,
            PlanningPackage.assignee_membership_id,
            PlanningPackage.group_id,
        ),
        (PlanningTask.assignee_name, PlanningTask.assignee_membership_id, PlanningTask.group_id),
        (
            PlanningChecklistItem.assignee_name,
            PlanningChecklistItem.assignee_membership_id,
            PlanningChecklistItem.group_id,
        ),
    )
    uses: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    for column, membership, group in sources:
        found = distinct_values(
            db, column, [group == ctx.group.id, membership.is_(None)], text, limit
        )
        for suggestion in found:
            first_seen.setdefault(suggestion.value, len(first_seen))
            uses[suggestion.value] += suggestion.count
    ordered = sorted(first_seen, key=first_seen.__getitem__)
    return [Suggestion(value, uses[value]) for value in ordered[:limit]]


FIELDS = (
    SuggestField("organisation.location", _l("Ort"), WRITE, _locations),
    SuggestField("organisation.person", _l("Person ohne Konto"), WRITE, _people),
)
