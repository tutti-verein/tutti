# SPDX-License-Identifier: AGPL-3.0-or-later
"""The block "Meine Mappe" of the start page "Für mich" (#1365).

It lists the setlists a member opens next: the planned events from today on, then the repertoire
folders, each with how many of its pieces have a part for the instruments in the member's profile.
The counting follows the same rule as the folder itself (``scores.service.is_own_file``), but reads
only the columns it needs and asks once for all setlists together.
"""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.home_blocks.kinds import LIMIT, BlockContent, HomeBlock, HomeEntry
from tutti.i18n import _, _l
from tutti.models import ScoreFile, Setlist, SetlistEntry, SetlistEntryKind
from tutti.models.setlist import SetlistKind, SetlistStatus
from tutti.modules.noten.scores.service import is_own_file
from tutti.parts import OwnPart

# The list of all folders below ``/g/{slug}``
FOLDER_PATH = "/folder"


def piece_counts(
    db: Session, setlist_ids: Collection[uuid.UUID], own: Sequence[OwnPart]
) -> dict[uuid.UUID, tuple[int, int]]:
    """Counts the pieces of several setlists and those with a part of the member.

    :param db: Database session.
    :param setlist_ids: Setlists of the group of the request.
    :param own: Instruments of the member's profile.
    :return: Pieces with an own part and all pieces, by setlist; a setlist without a piece is
        missing.
    """
    pieces = db.execute(
        select(SetlistEntry.setlist_id, SetlistEntry.score_set_id).where(
            SetlistEntry.setlist_id.in_(setlist_ids),
            SetlistEntry.kind == SetlistEntryKind.PIECE,
            SetlistEntry.score_set_id.is_not(None),
        )
    ).all()
    files = (
        db.execute(
            select(
                ScoreFile.score_set_id, ScoreFile.instrument_id, ScoreFile.tuning, ScoreFile.part
            ).where(
                ScoreFile.score_set_id.in_({score_set_id for _setlist, score_set_id in pieces}),
                ScoreFile.instrument_id.in_({each.instrument_id for each in own}),
            )
        ).all()
        if own and pieces
        else []
    )
    # A row carries the three attributes the rule reads, like the file itself
    playable = {file.score_set_id for file in files if is_own_file(file, own)}  # type: ignore[arg-type]
    counts: dict[uuid.UUID, tuple[int, int]] = {}
    for setlist_id, score_set_id in pieces:
        have, total = counts.get(setlist_id, (0, 0))
        counts[setlist_id] = (have + (score_set_id in playable), total + 1)
    return counts


def _folder_entries(db: Session, ctx: GroupContext) -> BlockContent:
    """Lists the setlists the member plays from next.

    :param db: Database session.
    :param ctx: Group context of a member.
    :return: The next planned events by day, then the repertoire folders by name, and their
        number; events without a day are only in the whole list.
    """
    where = (
        Setlist.group_id == ctx.group.id,
        or_(
            Setlist.kind == SetlistKind.REPERTOIRE,
            (Setlist.status == SetlistStatus.PLANNED) & (Setlist.event_date >= today()),
        ),
    )
    total = db.scalar(select(func.count()).select_from(Setlist).where(*where)) or 0
    if not total:
        return [], 0
    rows = db.execute(
        select(Setlist.id, Setlist.name, Setlist.kind, Setlist.event_date)
        .where(*where)
        .order_by(
            (Setlist.kind == SetlistKind.REPERTOIRE).asc(),
            Setlist.event_date,
            func.lower(Setlist.name),
            Setlist.id,
        )
        .limit(LIMIT)
    ).all()
    own = ctx.membership.instruments
    counts = piece_counts(db, [row.id for row in rows], own)
    entries = []
    for row in rows:
        have, pieces = counts.get(row.id, (0, 0))
        if not pieces:
            detail = _("noch ohne Stücke")
        elif not own:
            detail = _("Trag dein Instrument im Profil ein, dann stehen hier deine Stimmen.")
        else:
            detail = _("{have} von {pieces} Stücken mit deiner Stimme").format(
                have=have, pieces=pieces
            )
        entries.append(
            HomeEntry(
                label=row.name,
                path=f"{FOLDER_PATH}/{row.id}",
                module="noten",
                id=row.id,
                detail=detail,
                on=None if row.kind == SetlistKind.REPERTOIRE else row.event_date,
            )
        )
    return entries, total


HOME_BLOCKS = (
    HomeBlock(
        key="folder",
        label=_l("Meine Mappe"),
        icon="folder2-open",
        position=60,
        more_path=FOLDER_PATH,
        build=_folder_entries,
        permission="noten.lesen",
        counted=False,
    ),
)
