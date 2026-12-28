# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the committee gives "Für mich" and the shared task list (#597): the member's own tasks.

``PERSONAL_TASKS`` puts the open tasks of the member into "Alle meine Aufgaben" of the core
(``ModuleSpec.personal_tasks``); each links to the page "Meine Aufgaben aus Sitzungen" of this
module (``mine_routes``). The functions here only read what ``tasks.tasks_of`` allows: title, due
day, day of the meeting, status and note, never the text of the agenda item, and a confidential
task stays visible to the one responsible. The member finishes tasks for 14 days on the page
(``RECENTLY_DONE_DAYS``), so a mistaken tick can be undone.
"""

import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.display_text import shown
from tutti.home_blocks.kinds import LIMIT, BlockContent, HomeBlock, HomeEntry
from tutti.i18n import _, _l, format_day
from tutti.models import CommitteeMeeting, CommitteeTaskStatus
from tutti.models.base import utc_now
from tutti.modules import OverviewTile
from tutti.modules.ausschuss.access import OWN, own_confidential_visible
from tutti.modules.ausschuss.tasks import TASK_STATUS_LABELS, OwnTask, tasks_of
from tutti.personal_tasks.kinds import PersonalTask, PersonalTaskSource

if TYPE_CHECKING:
    from tutti.modules.ausschuss.signing import AwaitingSignature

# Path of the page below ``/g/{slug}``
MINE_PATH = "/committee/mine"
# How long finished tasks stay on the page, so a mistaken tick can be undone
RECENTLY_DONE_DAYS = 14


def my_open_tasks(db: Session, ctx: GroupContext) -> list[OwnTask]:
    """Lists the tasks still to do of the member, the next due first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tasks; empty without membership.
    """
    if not ctx.is_member:
        return []
    return tasks_of(db, ctx.membership, with_confidential=own_confidential_visible(ctx))


def my_recently_done(db: Session, ctx: GroupContext) -> list[OwnTask]:
    """Lists the tasks the member finished in the last days, the latest first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The done tasks, without those of taken-over minutes; empty without membership.
    """
    if not ctx.is_member:
        return []
    since = utc_now() - timedelta(days=RECENTLY_DONE_DAYS)
    candidates = [
        task
        for task in tasks_of(
            db,
            ctx.membership,
            include_closed=True,
            with_confidential=own_confidential_visible(ctx),
        )
        if task.status == CommitteeTaskStatus.DONE
        and task.completed_at is not None
        and task.completed_at >= since
    ]
    # Tasks of taken-over minutes (#603) were settled long ago, they are no recent work
    taken_over = set(
        db.scalars(
            select(CommitteeMeeting.id).where(
                CommitteeMeeting.id.in_({task.meeting_id for task in candidates}),
                CommitteeMeeting.imported.is_(True),
            )
        )
    )
    done = [task for task in candidates if task.meeting_id not in taken_over]
    return sorted(done, key=lambda task: task.completed_at, reverse=True)  # type: ignore[arg-type, return-value]


def sign_path(meeting_id: uuid.UUID) -> str:
    """Builds the path of the page to sign below ``/g/{slug}``.

    :param meeting_id: The meeting.
    :return: ``/committee/meetings/<id>/sign``.
    """
    return f"/committee/meetings/{meeting_id}/sign"


def my_signatures(db: Session, ctx: GroupContext) -> list["AwaitingSignature"]:
    """Lists the lines of closed minutes that wait for the member's signature (#756).

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The lines, the latest meeting first; empty without membership.
    """
    # Imported here: the signing service pulls in the services of the meetings, which import the
    # module registry that imports this file
    from tutti.modules.ausschuss.signing import awaiting_signature

    if not ctx.is_member:
        return []
    return awaiting_signature(db, ctx.group, ctx.user, ctx.membership)


def _signature_id(waiting: "AwaitingSignature") -> uuid.UUID:
    """Gives a line waiting for a signature a stable id for the shared list and the start page.

    :param waiting: The line.
    :return: The same id for the same meeting and role.
    """
    return uuid.uuid5(waiting.meeting.id, waiting.role.value)


def _signature_context(waiting: "AwaitingSignature") -> str:
    """Describes a line waiting for a signature: its role and the meeting or the person.

    :param waiting: The line.
    :return: Translated text.
    """
    if waiting.on_device:
        return _("{label}, am Gerät für {person}").format(
            label=waiting.label, person=waiting.person
        )
    return _("{label}, Sitzung vom {day}").format(
        label=waiting.label, day=format_day(waiting.meeting.day)
    )


def _signature_tasks(db: Session, ctx: GroupContext) -> list[PersonalTask]:
    """Turns the lines waiting for a signature into entries of the shared list.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: One entry per line, linking to the page to sign.
    """
    return [
        PersonalTask(
            module="ausschuss",
            id=_signature_id(waiting),
            title=_("Protokoll unterzeichnen: {title}").format(title=waiting.meeting.title),
            due_on=None,
            status="signing",
            status_label=_("Wartet auf Unterschrift"),
            context=_signature_context(waiting),
            path=sign_path(waiting.meeting.id),
            overdue=False,
            own_block=True,
        )
        for waiting in my_signatures(db, ctx)
    ]


def _own_tasks(db: Session, ctx: GroupContext) -> list[PersonalTask]:
    """Lists the open tasks of the member and the minutes to sign for the shared list.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The signatures first, then the tasks, the next due first.
    """
    return _signature_tasks(db, ctx) + [
        PersonalTask(
            module="ausschuss",
            id=task.id,
            title=task.title,
            due_on=task.due_on,
            status=task.status.value,
            status_label=shown(TASK_STATUS_LABELS[task.status]),
            context=_("Sitzung vom {day}").format(day=format_day(task.meeting_day)),
            path=f"{MINE_PATH}#task-{task.id}",
            overdue=task.overdue,
        )
        for task in my_open_tasks(db, ctx)
    ]


PERSONAL_TASKS = PersonalTaskSource(permission=OWN, tasks=_own_tasks)


def _signature_entries(db: Session, ctx: GroupContext) -> BlockContent:
    """Lists the minutes waiting for the member's signature for the start page (#1365).

    :param db: Database session.
    :param ctx: Group context of a member.
    :return: The lines, the latest meeting first, and their number.
    """
    waiting = my_signatures(db, ctx)
    return [
        HomeEntry(
            label=each.meeting.title,
            path=sign_path(each.meeting.id),
            module="ausschuss",
            id=_signature_id(each),
            detail=_signature_context(each),
        )
        for each in waiting[:LIMIT]
    ], len(waiting)


HOME_BLOCKS = (
    HomeBlock(
        key="signatures",
        label=_l("Wartet auf deine Unterschrift"),
        icon="pen",
        position=30,
        more_path=f"{MINE_PATH}#unterschriften",
        build=_signature_entries,
        permission=OWN,
    ),
)


def personal_tiles(db: Session, ctx: GroupContext) -> list[OverviewTile]:
    """Offers the tile "Aufgaben aus Sitzungen" on the overview while tasks are open.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The tile with the number of open tasks and, while minutes wait for the member's
        signature (#756), a tile for them; empty without the right, membership or either.
    """
    if not ctx.can(OWN) or not ctx.is_member:
        return []
    count = len(my_open_tasks(db, ctx))
    waiting = my_signatures(db, ctx)
    tiles: list[OverviewTile] = []
    if waiting:
        only = waiting[0].meeting.id if len(waiting) == 1 else None
        tiles.append(
            OverviewTile(
                _("Wartet auf Unterschrift ({count})").format(count=len(waiting)),
                sign_path(only) if only else f"{MINE_PATH}#unterschriften",
                permission=OWN,
                icon="pen",
                description=_("Protokolle, die du unterzeichnen sollst."),
                key="ausschuss-sign",
            )
        )
    if not count:
        return tiles
    return [
        *tiles,
        OverviewTile(
            _("Aufgaben aus Sitzungen ({count})").format(count=count),
            MINE_PATH,
            permission=OWN,
            icon="check2-square",
            description=_("Aufgaben, die dir im Ausschuss zugeteilt sind."),
            key="ausschuss-mine",
        ),
    ]
