# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the projects linked to agenda items and decisions on the pages of the committee (#772).

``project_link_routes`` keeps the forms, this file collects what the templates show: below each
agenda item the projects it is linked to, with their state now (while the minutes are open) or the
state that was taken over (once they are closed), and below each decision the projects it names.
Everything goes through ``project_links`` (the services), so a reader without ``organisation.lesen``
or with the organisation switched off gets "Verknüpftes Projekt" without a title, a path or a
state, never an error, and a link never carries content the reader may not see.

- ``project_links_page`` reads the links of the items and decisions of an open meeting. The state
  of a project is not read here: the box of a link loads it when it is opened (``stand_page``,
  htmx), so a page with many links sends the same few queries as one with a single link.
- ``closed_project_links`` reads them from the snapshot of closed minutes (``minutes.minutes``),
  which holds the state as it was taken over, whatever happens to the project later.
- ``decision_projects`` does the same for a list of decisions on their own (the decision book).
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import N_, _
from tutti.models import CommitteeDecision, CommitteeItem, CommitteeMeeting, MeetingStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, WRITE
from tutti.modules.ausschuss.common import LOCKED_STATUSES
from tutti.modules.ausschuss.project_links import (
    ADOPT_STATUSES,
    HIDDEN_LABEL,
    LinkView,
    decision_links,
    item_links,
    views,
    visible_provider,
)
from tutti.project_links.kinds import PARTS, ProjectStand

# Statuses in which projects are linked and unlinked: everything before the minutes are closed
LINK_STATUSES = (MeetingStatus.PLANNED, MeetingStatus.RUNNING, MeetingStatus.REVIEW)
# Names of the parts of a state in the order of the checkboxes, with the label of each
PART_LABELS = {
    "checklists": N_("Checklisten"),
    "tasks": N_("Aufgaben"),
    "milestones": N_("Meilensteine"),
    "notes": N_("Notizen"),
}


def part_labels() -> dict[str, str]:
    """Names the parts of a state in the language of the request.

    :return: The label of each part by its name, in the order of the checkboxes.
    """
    return {name: str(_(label)) for name, label in PART_LABELS.items()}


@dataclass(frozen=True)
class LinkRow:
    """A link to a project as a page shows it.

    :param id: Id of the link, ``None`` for a link read from a snapshot without one.
    :param label: The title to show: the name of the project now, the one kept when it was linked
        for a project that is gone, "Verknüpftes Projekt" for a reader without the right.
    :param shown: Whether the reader may see into the organisation.
    :param gone: The project no longer exists.
    :param path: Page of the project below ``/g/{slug}``, ``None`` when not shown or gone.
    :param status_label: Translated status of the project, ``None`` without one.
    :param detail: Line below the name (kind and event day), ``None`` without one.
    :param live: Whether the box "Stand des Projekts" is offered: a link of an item of open
        minutes to a project that still exists, for a reader who sees into the organisation. The
        box loads the state when it is opened.
    :param adopted: The state taken over into the minutes, ``None`` when never or not shown.
    :param taken_at: When the state was taken over.
    """

    id: uuid.UUID | None
    label: str
    shown: bool
    gone: bool = False
    path: str | None = None
    status_label: str | None = None
    detail: str | None = None
    live: bool = False
    adopted: ProjectStand | None = None
    taken_at: datetime | None = None


@dataclass
class ProjectLinksPage:
    """The links of a meeting for its page.

    :param shown: Whether the reader may see into the organisation (module on, right held).
    :param can_edit: Whether the reader may remove links now: the right to write and minutes that
        are not closed.
    :param can_link: Whether the button "Projekt verknüpfen" shows: ``can_edit`` and ``shown``.
    :param can_adopt: Whether "Stand übernehmen" shows: ``can_link`` and the meeting runs or is in
        review.
    :param items: Links by the id of their item as text (closed minutes know ids only as text),
        in the order they were made.
    :param decisions: Links by the id of their decision as text.
    """

    shown: bool = False
    can_edit: bool = False
    can_link: bool = False
    can_adopt: bool = False
    items: dict[str, list[LinkRow]] = field(default_factory=dict)
    decisions: dict[str, list[LinkRow]] = field(default_factory=dict)
    part_labels: dict[str, str] = field(default_factory=dict)

    @property
    def parts(self) -> tuple[str, ...]:
        """Names the parts of a state the dialog offers.

        :return: The parts in their fixed order.
        """
        return PARTS


def _row(view: LinkView, *, live: bool = False) -> LinkRow:
    """Turns a link as the reader may see it into a row.

    :param view: The link with what the reader may know of the project.
    :param live: Whether the link belongs to an item of open minutes (the box with the state).
    :return: The row; the kept state only for a reader who sees into the organisation.
    """
    link = view.link
    project = view.project
    snapshot = getattr(link, "status_snapshot", None) if view.shown else None
    return LinkRow(
        id=link.id,
        label=view.label,
        shown=view.shown,
        gone=view.gone,
        path=project.path if project else None,
        status_label=project.status_label if project else None,
        detail=project.detail or None if project else None,
        live=live and view.shown and not view.gone,
        adopted=_adopted_of(snapshot) if snapshot else None,
        taken_at=getattr(link, "taken_at", None) if view.shown else None,
    )


def _adopted_of(snapshot: dict[str, Any]) -> ProjectStand | None:
    """Reads the state kept with a link.

    :param snapshot: ``status_snapshot`` of the link.
    :return: The state; ``None`` for a layout that cannot be read.
    """
    try:
        return ProjectStand.from_json(snapshot)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def project_links_page(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    items: Iterable[CommitteeItem],
    decisions: Iterable[CommitteeDecision],
) -> ProjectLinksPage:
    """Collects the links of the items and decisions of an open meeting.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :param items: The items the reader may see.
    :param decisions: The decisions the reader may see.
    :return: The links, with the box for the state now for readers who see into the organisation;
        for closed minutes use ``closed_project_links``.
    """
    shown = visible_provider(ctx) is not None
    can_edit = ctx.can(WRITE) and meeting.status in LINK_STATUSES
    page = ProjectLinksPage(
        shown=shown,
        can_edit=can_edit,
        can_link=can_edit and shown,
        can_adopt=can_edit and shown and meeting.status in ADOPT_STATUSES,
        part_labels=part_labels(),
    )
    by_item = item_links(db, list(items))
    by_decision = decision_links(db, list(decisions))
    # One lookup of the projects for every link of the page, not one per item or decision
    every_link = [
        *(link for links in by_item.values() for link in links),
        *(link for links in by_decision.values() for link in links),
    ]
    seen = iter(views(db, ctx, every_link))
    for item_id, links in by_item.items():
        page.items[str(item_id)] = [_row(next(seen), live=True) for _link in links]
    for decision_id, links in by_decision.items():
        page.decisions[str(decision_id)] = [_row(next(seen)) for _link in links]
    return page


def decision_projects(
    db: Session, ctx: GroupContext, decisions: Iterable[CommitteeDecision]
) -> ProjectLinksPage:
    """Collects the links of decisions of the decision book.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param decisions: The decisions the reader may see.
    :return: Links by decision; the book links and unlinks nothing, so ``can_edit`` stays off
        (the button of a row follows the minutes of its meeting, see the template).
    """
    page = ProjectLinksPage(shown=visible_provider(ctx) is not None)
    for decision_id, links in decision_links(db, list(decisions)).items():
        page.decisions[str(decision_id)] = [_row(view) for view in views(db, ctx, links)]
    return page


def closed_project_links(
    db: Session, ctx: GroupContext, document: dict[str, Any]
) -> ProjectLinksPage:
    """Reads the links of closed minutes from the snapshot.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param document: The minutes as ``minutes.minutes`` returns them; confidential entries are
        already left out for a reader without the right.
    :return: The links with the state that was taken over; no live state. A reader without
        ``organisation.lesen`` gets "Verknüpftes Projekt" and no state.
    """
    provider = visible_provider(ctx)
    page = ProjectLinksPage(shown=provider is not None)
    entries = [*document.get("links", []), *document.get("decision_links", [])]
    known = {}
    if provider is not None and entries:
        known = provider.describe(db, ctx.group.id, {_uuid(entry["ref_id"]) for entry in entries})
    for entry in document.get("links", []):
        page.items.setdefault(str(_uuid(entry["item_id"])), []).append(
            _closed_row(entry, provider is not None, known, with_state=True)
        )
    for entry in document.get("decision_links", []):
        page.decisions.setdefault(str(_uuid(entry["decision_id"])), []).append(
            _closed_row(entry, provider is not None, known, with_state=False)
        )
    return page


def _uuid(value: Any) -> uuid.UUID:
    """Reads an id of a snapshot.

    :param value: Text or id.
    :return: The id.
    """
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _closed_row(entry: dict[str, Any], shown: bool, known: dict, *, with_state: bool) -> LinkRow:
    """Builds a row from a link of a snapshot.

    :param entry: The link as the snapshot holds it.
    :param shown: Whether the reader may see into the organisation.
    :param known: The projects that still exist, by id.
    :param with_state: Whether the entry may hold a state taken over (links of items).
    :return: The row; the name kept at linking time, the path while the project exists.
    """
    if not shown:
        return LinkRow(id=None, label=str(_(HIDDEN_LABEL)), shown=False)
    project = known.get(_uuid(entry["ref_id"]))
    snapshot = entry.get("status_snapshot") if with_state else None
    taken_at = entry.get("taken_at")
    return LinkRow(
        id=None,
        label=entry.get("label") or "",
        shown=True,
        gone=project is None,
        path=project.path if project else None,
        status_label=project.status_label if project else None,
        adopted=_adopted_of(snapshot) if snapshot else None,
        taken_at=datetime.fromisoformat(taken_at) if taken_at else None,
    )


def meeting_project_links(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    items: Iterable[CommitteeItem],
    decisions: Iterable[CommitteeDecision],
) -> ProjectLinksPage:
    """Collects the links for the page of a meeting, whatever its status.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :param items: The items the reader sees (open minutes only).
    :param decisions: The decisions the reader sees (open minutes only).
    :return: Closed minutes (``signing``, ``final``) are read from their snapshot and show the
        state that was taken over; open ones show the links and the state of the projects now.
    """
    if meeting.status in LOCKED_STATUSES:
        # Imported here: ``minutes`` imports the services that import this module's neighbours
        from tutti.modules.ausschuss.minutes import minutes

        return closed_project_links(db, ctx, minutes(db, meeting, ctx.can(CONFIDENTIAL)))
    return project_links_page(db, ctx, meeting, items, decisions)


def links_for_page(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting, page: Any, work: Any
) -> ProjectLinksPage:
    """Collects the links for the page of a meeting from what the page already loaded.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :param page: ``meeting_views.MeetingPage`` with the sections and items, ``None`` for closed
        minutes read from the snapshot.
    :param work: ``work_views.MeetingWork`` with the decisions of the meeting, ``None`` without.
    :return: The links, see ``meeting_project_links``.
    """
    items = [agenda.item for entry in page.sections for agenda in entry.items] if page else []
    decisions = (
        [row.decision for rows in work.decisions.values() for row in rows]
        if work is not None
        else []
    )
    return meeting_project_links(db, ctx, meeting, items, decisions)
