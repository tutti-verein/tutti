# SPDX-License-Identifier: AGPL-3.0-or-later
"""Projects of the organisation in the minutes (#772): link, read the state, take it over.

An agenda item names one or several projects (``committee_item_links``), a decision names projects
as well (``committee_decision_links``): kind and id only, like ``planning_references``, with the
title of the project copied. The committee imports nothing of the organisation. What it knows of a
project comes through ``ModuleSpec.project_links`` (``tutti.project_links``): the list to choose
from, the current name and the state. A group without the organisation, or a member without
``organisation.lesen``, gets no title and no content, only "verknüpftes Projekt", and never an
error (``views``); choosing, unlinking, reading the state and taking it over need the permission
and raise
``ProjectLinksUnavailable`` (module off) or ``ProjectLinksForbidden`` (no permission).

- **State.** ``item_stand`` reads checklists, tasks, milestones and notes of the project. "Seit der
  letzten Sitzung" reaches back to the moment of the previous meeting of the group that linked
  the same project at a non-confidential item and was held (``since_of``); without one the state
  has no "since" parts.
- **Taking over** (``adopt_stand``) appends the chosen parts as Markdown to the result of the item,
  where it is edited like any text, and keeps the structured state on the link (``status_snapshot``,
  ``taken_at``), so the snapshot of the closed minutes holds it whatever happens to the project.
- Linking, unlinking and taking over need an open meeting (not ``signing`` or ``final``), writing
  the minutes (the callers check ``ausschuss.schreiben``) and leave a history entry. A project that
  is deleted later leaves the link; ``views`` marks it as gone.
- **The way back.** ``discussed`` tells a project where the minutes dealt with it: meetings that
  were held, items linked to it and decisions linked to it, never confidential items.
"""

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import N_, _
from tutti.models import (
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeSection,
    MeetingStatus,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.common import LOCKED_STATUSES, CommitteeError, writable_meeting
from tutti.modules.ausschuss.history import DECISION_KIND, ITEM_KIND
from tutti.modules.ausschuss.project_stand_text import stand_text
from tutti.project_links.kinds import (
    PARTS,
    PROJECT_KIND,
    DiscussedDecision,
    LinkableProject,
    ProjectDiscussion,
    ProjectDiscussionSource,
    ProjectLetter,
    ProjectLetterSource,
    ProjectLinkProvider,
    ProjectStand,
)

# Most projects one item or decision names
MAX_LINKS = 10
# Most projects the list to choose from offers at once
SEARCH_LIMIT = 20
# Meetings that were held: only they "dealt with" a project; planned and cancelled ones did not
HELD_STATUSES = (
    MeetingStatus.RUNNING,
    MeetingStatus.REVIEW,
    MeetingStatus.SIGNING,
    MeetingStatus.FINAL,
)
# Meetings in which a state is taken over: it runs or the draft is reviewed (the page offers the
# same, so the API takes nothing over before the meeting or into closed minutes)
ADOPT_STATUSES = (MeetingStatus.RUNNING, MeetingStatus.REVIEW)
# Characters of a decision shown in the list of a project
DECISION_EXCERPT = 200
# Title of a link the reader may not see into: no name, no content
HIDDEN_LABEL = N_("Verknüpftes Projekt")


class ProjectLinksUnavailable(LookupError):
    """No module offers projects in this group: the organisation is switched off."""


class ProjectLinksForbidden(PermissionError):
    """The member lacks the permission of the module that offers projects."""


@dataclass(frozen=True)
class LinkView:
    """A link as a reader may see it.

    :param link: The stored link of an item or a decision.
    :param shown: Whether the reader may see into the project (module on, permission held).
    :param project: The project as it is today; ``None`` when not shown or gone.
    :param gone: The project no longer exists (only known when ``shown``).
    """

    link: CommitteeItemLink | CommitteeDecisionLink
    shown: bool
    project: LinkableProject | None
    gone: bool

    @property
    def label(self) -> str:
        """Gives the title to show.

        :return: The current name of the project; the title kept at linking time for a gone
            project; "Verknüpftes Projekt" for a reader who may not see into the organisation.
        """
        if not self.shown:
            return _(HIDDEN_LABEL)
        return self.project.name if self.project is not None else self.link.label


@dataclass(frozen=True)
class StandView:
    """The state of a linked project as the page of the item shows it.

    :param stand: The state now; ``None`` when the project is gone.
    :param gone: The project no longer exists.
    :param since: Moment of the previous meeting that linked the project, ``None`` for none.
    """

    stand: ProjectStand | None
    gone: bool
    since: datetime | None


def find_provider(ctx: GroupContext) -> ProjectLinkProvider:
    """Finds the provider of projects the member may use.

    :param ctx: Group context of the request.
    :return: The provider of the organisation.
    :raises ProjectLinksUnavailable: when no enabled module offers projects.
    :raises ProjectLinksForbidden: when the member lacks the permission to see projects.
    """
    # Imported here: the service needs the module registry, which imports this module first
    from tutti.project_links.service import project_provider, projects_announced

    provider = project_provider(ctx)
    if provider is not None:
        return provider
    if projects_announced(ctx):
        raise ProjectLinksForbidden()
    raise ProjectLinksUnavailable()


def visible_provider(ctx: GroupContext) -> ProjectLinkProvider | None:
    """Finds the provider for a reader, without raising.

    :param ctx: Group context of the request.
    :return: The provider, ``None`` while the organisation is off or the reader lacks the right.
    """
    from tutti.project_links.service import project_provider

    return project_provider(ctx)


def hide_projects(document: dict[str, Any]) -> None:
    """Takes titles, ids and kept states out of the links of minutes for a reader who may not see
    into the organisation (#772).

    :param document: The minutes as ``minutes.minutes`` returns them, changed in place: every link
        keeps its place but shows "Verknüpftes Projekt" and nothing else.
    """
    hidden = _(HIDDEN_LABEL)
    document["links"] = [
        {**link, "ref_id": None, "label": hidden, "status_snapshot": None, "taken_at": None}
        for link in document.get("links", [])
    ]
    document["decision_links"] = [
        {**link, "ref_id": None, "label": hidden} for link in document.get("decision_links", [])
    ]


def search_projects(db: Session, ctx: GroupContext, text: str) -> list[LinkableProject]:
    """Lists the projects to choose from, running ones first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Part of the name, empty for all.
    :return: Up to ``SEARCH_LIMIT`` projects.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks the permission.
    """
    return find_provider(ctx).search(db, ctx, text, SEARCH_LIMIT)


def item_links(
    db: Session, items: Iterable[CommitteeItem]
) -> dict[uuid.UUID, list[CommitteeItemLink]]:
    """Reads the links to projects of several items.

    :param db: Database session.
    :param items: Items the reader may see.
    :return: Links by item id in the order they were made; items without links are missing.
    """
    ids = [item.id for item in items]
    if not ids:
        return {}
    found: dict[uuid.UUID, list[CommitteeItemLink]] = {}
    for link in db.scalars(
        select(CommitteeItemLink)
        .where(CommitteeItemLink.item_id.in_(ids), CommitteeItemLink.kind == PROJECT_KIND)
        .order_by(CommitteeItemLink.created_at, CommitteeItemLink.id)
    ):
        found.setdefault(link.item_id, []).append(link)
    return found


def decision_links(
    db: Session, decisions: Iterable[CommitteeDecision]
) -> dict[uuid.UUID, list[CommitteeDecisionLink]]:
    """Reads the links to projects of several decisions.

    :param db: Database session.
    :param decisions: Decisions the reader may see.
    :return: Links by decision id in the order they were made.
    """
    ids = [decision.id for decision in decisions]
    if not ids:
        return {}
    found: dict[uuid.UUID, list[CommitteeDecisionLink]] = {}
    for link in db.scalars(
        select(CommitteeDecisionLink)
        .where(
            CommitteeDecisionLink.decision_id.in_(ids), CommitteeDecisionLink.kind == PROJECT_KIND
        )
        .order_by(CommitteeDecisionLink.created_at, CommitteeDecisionLink.id)
    ):
        found.setdefault(link.decision_id, []).append(link)
    return found


def views(
    db: Session, ctx: GroupContext, links: Collection[CommitteeItemLink | CommitteeDecisionLink]
) -> list[LinkView]:
    """Shows links the way the reader may see them.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param links: Links of items or decisions of the group.
    :return: One view per link, in order. Without the organisation or its read permission the
        views carry no title and no project; a deleted project is marked ``gone``.
    """
    provider = visible_provider(ctx)
    if provider is None:
        return [LinkView(link, shown=False, project=None, gone=False) for link in links]
    found = provider.describe(db, ctx.group.id, {link.ref_id for link in links})
    return [
        LinkView(link, shown=True, project=found.get(link.ref_id), gone=link.ref_id not in found)
        for link in links
    ]


def _described(
    db: Session, ctx: GroupContext, provider: ProjectLinkProvider, project_id: uuid.UUID
) -> LinkableProject:
    """Looks up one project of the group.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param provider: The provider.
    :param project_id: The project.
    :return: The project.
    :raises LookupError: for a project of another group or an unknown one.
    """
    found = provider.describe(db, ctx.group.id, {project_id}).get(project_id)
    if found is None:
        raise LookupError(project_id)
    return found


def link_item(
    db: Session, ctx: GroupContext, item: CommitteeItem, project_id: uuid.UUID
) -> CommitteeItemLink:
    """Links an agenda item to a project of the group.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``ausschuss.schreiben``.
    :param item: The item, loaded with ``loading.item_in_group``.
    :param project_id: The project.
    :return: The new link, flushed.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks ``organisation.lesen``.
    :raises LookupError: for a project of another group or an unknown one.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for a project already linked or too many links.
    """
    from tutti.modules.ausschuss.items import lock_writable_item

    provider = find_provider(ctx)
    project = _described(db, ctx, provider, project_id)
    item, meeting = lock_writable_item(db, item)
    existing = item_links(db, [item]).get(item.id, [])
    if any(link.ref_id == project.id for link in existing):
        raise coded(
            CommitteeError(_("Das Projekt ist an diesem Punkt schon verknüpft.")), "already_exists"
        )
    if len(existing) >= MAX_LINKS:
        raise coded(
            CommitteeError(
                _("Ein Punkt kann höchstens {count} Projekte verknüpfen.").format(count=MAX_LINKS)
            ),
            "limit_reached",
        )
    link = CommitteeItemLink(
        group_id=ctx.group.id,
        item_id=item.id,
        kind=provider.kind,
        ref_id=project.id,
        label=project.name,
        created_by_id=ctx.user.id,
    )
    db.add(link)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise coded(
            CommitteeError(_("Das Projekt ist an diesem Punkt schon verknüpft.")), "already_exists"
        ) from None
    record_event(
        db,
        group_id=ctx.group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="project_linked",
        data={"id": str(project.id), "meeting": str(meeting.id)},
    )
    return link


def link_of_item(db: Session, item: CommitteeItem, link_id: uuid.UUID) -> CommitteeItemLink:
    """Loads a link of an item.

    :param db: Database session.
    :param item: The item, loaded for the group of the request.
    :param link_id: Id of the link.
    :return: The link.
    :raises LookupError: when it does not exist or belongs to another item.
    """
    link = db.get(CommitteeItemLink, link_id)
    if link is None or link.item_id != item.id or link.group_id != item.group_id:
        raise LookupError(link_id)
    return link


def unlink_item(
    db: Session, ctx: GroupContext, item: CommitteeItem, link: CommitteeItemLink
) -> None:
    """Removes the link of an item to a project.

    Needs ``organisation.lesen`` like linking: whoever may not see the project must not untie
    what he cannot see.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``ausschuss.schreiben``.
    :param item: The item the link belongs to.
    :param link: The link, loaded with ``link_of_item``.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks ``organisation.lesen``.
    :raises MeetingLocked: when the minutes are closed.
    """
    from tutti.modules.ausschuss.items import lock_writable_item

    find_provider(ctx)
    item, meeting = lock_writable_item(db, item)
    record_event(
        db,
        group_id=ctx.group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="project_unlinked",
        data={"id": str(link.ref_id), "meeting": str(meeting.id)},
    )
    db.delete(link)
    db.flush()


def _moment(meeting: CommitteeMeeting) -> datetime:
    """Gives the moment a meeting took place, in local time.

    :param meeting: The meeting.
    :return: Its day at the start time; without one the end of that day, so what was done on the
        day itself counts as already known.
    """
    return datetime.combine(meeting.day, meeting.starts_at or time.max).astimezone()


def since_of(db: Session, meeting: CommitteeMeeting, project_id: uuid.UUID) -> datetime | None:
    """Finds the moment of the previous meeting that linked a project.

    :param db: Database session.
    :param meeting: The meeting whose item looks back.
    :param project_id: The project.
    :return: The moment of the latest earlier meeting of the group that was held and had an item,
        not confidential, linked to the project; ``None`` without one.
    """
    this = _moment(meeting)
    rows = db.scalars(
        select(CommitteeMeeting)
        .join(CommitteeSection, CommitteeSection.meeting_id == CommitteeMeeting.id)
        .join(CommitteeItem, CommitteeItem.section_id == CommitteeSection.id)
        .join(CommitteeItemLink, CommitteeItemLink.item_id == CommitteeItem.id)
        .where(
            CommitteeMeeting.group_id == meeting.group_id,
            CommitteeMeeting.id != meeting.id,
            CommitteeMeeting.day <= meeting.day,
            CommitteeMeeting.status.in_(HELD_STATUSES),
            CommitteeItem.confidential.is_(False),
            CommitteeItemLink.kind == PROJECT_KIND,
            CommitteeItemLink.ref_id == project_id,
        )
        .distinct()
    )
    earlier = [moment for moment in (_moment(m) for m in rows) if moment < this]
    return max(earlier, default=None)


def _meeting_of(db: Session, item: CommitteeItem) -> CommitteeMeeting:
    """Loads the meeting of an item.

    :param db: Database session.
    :param item: The item.
    :return: Its meeting.
    """
    section = db.get(CommitteeSection, item.section_id)
    return db.get(CommitteeMeeting, section.meeting_id)  # type: ignore[union-attr, return-value]


def item_stand(
    db: Session,
    ctx: GroupContext,
    item: CommitteeItem,
    link: CommitteeItemLink,
    meeting: CommitteeMeeting | None = None,
) -> StandView:
    """Reads the state of a linked project now.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param item: The item the link belongs to.
    :param link: The link of the item.
    :param meeting: The meeting of the item when the caller has loaded it already.
    :return: The state with the moment of the previous meeting; ``gone`` for a deleted project.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks ``organisation.lesen``.
    """
    provider = find_provider(ctx)
    since = since_of(db, meeting or _meeting_of(db, item), link.ref_id)
    stand = provider.stand(db, ctx, link.ref_id, since)
    return StandView(stand=stand, gone=stand is None, since=since)


def check_parts(parts: Collection[str] | None) -> tuple[str, ...]:
    """Checks the parts of a state to take over.

    :param parts: Names from ``PARTS``; ``None`` for all.
    :return: The parts in their fixed order, without duplicates.
    :raises CommitteeError: for an unknown name or none at all.
    """
    if parts is None:
        return PARTS
    unknown = [name for name in parts if name not in PARTS]
    if unknown or not 0 < len(parts) <= len(PARTS):
        raise CommitteeError(
            _("Unbekannter Teil des Projektstands. Möglich: {parts}.").format(
                parts=", ".join(PARTS)
            ),
            "parts",
        )
    return tuple(name for name in PARTS if name in parts)


def adopt_stand(
    db: Session,
    ctx: GroupContext,
    item: CommitteeItem,
    link: CommitteeItemLink,
    parts: Collection[str] | None,
    version: int | None,
) -> CommitteeItemLink:
    """Takes the state of the linked project over into the minutes.

    The chosen parts are appended as Markdown to the result of the item; the structured state is
    kept on the link with the moment, and the title of the link becomes the name the project has
    now. Taking over again appends another block and replaces the kept state.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``ausschuss.schreiben``.
    :param item: The item the link belongs to.
    :param link: The link of the item.
    :param parts: Parts to take over (``PARTS``), ``None`` for all.
    :param version: Version of the item the caller saw, ``None`` skips the check.
    :return: The link with the kept state.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks ``organisation.lesen``.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody changed the item meanwhile.
    :raises CommitteeError: for a meeting that is not running or in review, a project that is
        gone, unknown parts, nothing to take over, or a result that gets too long.
    """
    from tutti.modules.ausschuss.items import append_to_result

    chosen = check_parts(parts)
    meeting = _meeting_of(db, item)
    status = meeting.status
    # Closed minutes answer "locked" below, like every other change
    if status not in ADOPT_STATUSES and status not in LOCKED_STATUSES:
        raise coded(
            CommitteeError(
                _(
                    "Der Stand lässt sich nur übernehmen, solange die Sitzung läuft "
                    "oder geprüft wird."
                )
            ),
            "conflict",
        )
    viewed = item_stand(db, ctx, item, link, meeting)
    if viewed.stand is None:
        raise coded(CommitteeError(_("Das Projekt gibt es nicht mehr.")), "conflict")
    stand = viewed.stand.only(chosen)
    if stand.empty:
        raise CommitteeError(_("Es gibt nichts zu übernehmen."), "parts")
    append_to_result(db, ctx.group, item, stand_text(stand, today()), version)
    link.status_snapshot = stand.to_json()
    link.taken_at = utc_now()
    link.label = stand.name
    db.flush()
    record_event(
        db,
        group_id=ctx.group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="project_adopted",
        data={
            "id": str(link.ref_id),
            "parts": list(chosen),
            "meeting": str(meeting.id),
        },
    )
    return link


def link_decision(
    db: Session, ctx: GroupContext, decision: CommitteeDecision, project_id: uuid.UUID
) -> CommitteeDecisionLink:
    """Links a decision to a project of the group.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``ausschuss.schreiben``.
    :param decision: The decision, loaded with ``loading.decision_in_group``.
    :param project_id: The project.
    :return: The new link, flushed.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks ``organisation.lesen``.
    :raises LookupError: for a project of another group or an unknown one.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for a project already linked or too many links.
    """
    provider = find_provider(ctx)
    project = _described(db, ctx, provider, project_id)
    meeting = writable_meeting(db, decision.meeting_id)
    existing = decision_links(db, [decision]).get(decision.id, [])
    if any(link.ref_id == project.id for link in existing):
        raise coded(
            CommitteeError(_("Das Projekt ist an diesem Beschluss schon verknüpft.")),
            "already_exists",
        )
    if len(existing) >= MAX_LINKS:
        raise coded(
            CommitteeError(
                _("Ein Beschluss kann höchstens {count} Projekte verknüpfen.").format(
                    count=MAX_LINKS
                )
            ),
            "limit_reached",
        )
    link = CommitteeDecisionLink(
        group_id=ctx.group.id,
        decision_id=decision.id,
        kind=provider.kind,
        ref_id=project.id,
        label=project.name,
        created_by_id=ctx.user.id,
    )
    db.add(link)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise coded(
            CommitteeError(_("Das Projekt ist an diesem Beschluss schon verknüpft.")),
            "already_exists",
        ) from None
    record_event(
        db,
        group_id=ctx.group.id,
        kind=DECISION_KIND,
        object_id=decision.id,
        event="project_linked",
        data={"id": str(project.id), "meeting": str(meeting.id)},
    )
    return link


def link_of_decision(
    db: Session, decision: CommitteeDecision, link_id: uuid.UUID
) -> CommitteeDecisionLink:
    """Loads a link of a decision.

    :param db: Database session.
    :param decision: The decision, loaded for the group of the request.
    :param link_id: Id of the link.
    :return: The link.
    :raises LookupError: when it does not exist or belongs to another decision.
    """
    link = db.get(CommitteeDecisionLink, link_id)
    if link is None or link.decision_id != decision.id or link.group_id != decision.group_id:
        raise LookupError(link_id)
    return link


def unlink_decision(
    db: Session, ctx: GroupContext, decision: CommitteeDecision, link: CommitteeDecisionLink
) -> None:
    """Removes the link of a decision to a project.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``ausschuss.schreiben``.
    :param decision: The decision the link belongs to.
    :param link: The link, loaded with ``link_of_decision``.
    :raises ProjectLinksUnavailable: when the organisation is off.
    :raises ProjectLinksForbidden: when the member lacks ``organisation.lesen``.
    :raises MeetingLocked: when the minutes are closed.
    """
    find_provider(ctx)
    meeting = writable_meeting(db, decision.meeting_id)
    record_event(
        db,
        group_id=ctx.group.id,
        kind=DECISION_KIND,
        object_id=decision.id,
        event="project_unlinked",
        data={"id": str(link.ref_id), "meeting": str(meeting.id)},
    )
    db.delete(link)
    db.flush()


def _excerpt(text: str) -> str:
    """Cuts a decision short.

    :param text: Text of the decision.
    :return: The first characters on one line, ``…`` after a cut.
    """
    flat = " ".join(text.split())
    if len(flat) <= DECISION_EXCERPT:
        return flat
    return flat[: DECISION_EXCERPT - 1].rstrip() + "…"


def _discussed_decision(decision: CommitteeDecision) -> DiscussedDecision:
    """Converts a decision for the list of a project.

    :param decision: The decision.
    :return: Number, beginning of the text and result.
    """
    # Imported here: the decision book pulls in the module registry, which imports this file first
    from tutti.modules.ausschuss.decisions import decision_number

    return DiscussedDecision(
        id=decision.id,
        number=decision_number(decision),
        text=_excerpt(decision.text),
        result=decision.result.value,
    )


def discussed(db: Session, ctx: GroupContext, project_id: uuid.UUID) -> list[ProjectDiscussion]:
    """Lists where the minutes dealt with a project, for the page of the project.

    Only meetings that were held count, and confidential items are never listed, with their
    decisions: the project is read by every member of the group, whatever they may read in the
    committee.

    :param db: Database session.
    :param ctx: Group context of the request, with ``ausschuss.lesen`` (checked by the caller).
    :param project_id: The project, of the group.
    :return: Items linked to the project and decisions linked to it, the newest meeting first; a
        linked decision is listed with its item when that item is linked too.
    """
    places: dict[tuple[uuid.UUID, uuid.UUID | None], dict] = {}
    held = (
        CommitteeMeeting.group_id == ctx.group.id,
        CommitteeMeeting.status.in_(HELD_STATUSES),
    )
    for _link, item, meeting in db.execute(
        select(CommitteeItemLink, CommitteeItem, CommitteeMeeting)
        .join(CommitteeItem, CommitteeItem.id == CommitteeItemLink.item_id)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeSection.meeting_id)
        .where(
            CommitteeItemLink.kind == PROJECT_KIND,
            CommitteeItemLink.ref_id == project_id,
            CommitteeItem.confidential.is_(False),
            *held,
        )
    ):
        places[(meeting.id, item.id)] = {"meeting": meeting, "item": item, "decisions": []}
    for decision, meeting, item in db.execute(
        select(CommitteeDecision, CommitteeMeeting, CommitteeItem)
        .join(CommitteeDecisionLink, CommitteeDecisionLink.decision_id == CommitteeDecision.id)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeDecision.meeting_id)
        .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeDecision.item_id)
        .where(
            CommitteeDecisionLink.kind == PROJECT_KIND,
            CommitteeDecisionLink.ref_id == project_id,
            CommitteeItem.confidential.is_not(True),
            *held,
        )
    ):
        key = (
            meeting.id,
            item.id if item is not None and (meeting.id, item.id) in places else None,
        )
        place = places.setdefault(key, {"meeting": meeting, "item": None, "decisions": []})
        place["decisions"].append(decision)
    entries = []
    for (meeting_id, _item_key), place in places.items():
        meeting = place["meeting"]
        item = place["item"]
        page = f"/committee/meetings/{meeting_id}/minutes"
        entries.append(
            ProjectDiscussion(
                meeting_id=meeting_id,
                day=meeting.day,
                meeting_title=meeting.title,
                item_id=item.id if item is not None else None,
                item_title=item.title if item is not None else None,
                path=f"{page}#item-{item.id}" if item is not None else page,
                decisions=tuple(
                    _discussed_decision(d)
                    for d in sorted(place["decisions"], key=lambda d: (d.year, d.number or 0))
                ),
            )
        )
    return sorted(entries, key=lambda e: (e.day, e.item_title or ""), reverse=True)


def letters_for(db: Session, ctx: GroupContext, project_id: uuid.UUID) -> list[ProjectLetter]:
    """Lists the letters that belong to a project, for its page (#1433).

    :param db: Database session.
    :param ctx: Group context of a member who may read the committee.
    :param project_id: The project, of the group.
    :return: The letters, drafts first, then the newest.
    """
    # Imported here: the module package imports this file when it builds its spec
    from tutti.modules.ausschuss.letters import list_letters

    return [
        ProjectLetter(
            id=letter.id,
            subject=letter.subject,
            day=letter.sent_on or letter.written_on,
            sent=letter.sent_on is not None,
            path=f"/committee/letters/{letter.id}",
        )
        for letter in list_letters(db, ctx.group, project_id=project_id)
    ]


PROJECT_DISCUSSIONS = ProjectDiscussionSource(permission=READ, discussed=discussed)
PROJECT_LETTERS = ProjectLetterSource(permission=READ, letters=letters_for)
