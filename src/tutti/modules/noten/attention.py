# SPDX-License-Identifier: AGPL-3.0-or-later
"""What needs attention and what is coming up in the module "Noten", for its start page (#736).

Four blocks from data that exists anyway: score sets that are incomplete or have no parts,
overdue loans of score sets (only for those who may lend, because they show the recipient), printed
parts musicians wait for (#1467, only for the Notenwart) and the next setlists with a date. Each
block costs a count and a ``LIMIT 5`` query, no query per entry.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.i18n import _
from tutti.models import Piece, ScoreSet, ScoreSetStatus, Setlist, SetlistKind, SetlistStatus
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.catalog.service import GAPS, GAPS_FILTER
from tutti.modules.noten.loans import LEND
from tutti.modules.noten.part_requests.service import open_requests
from tutti.stats.attention import LIMIT, AttentionBlock, AttentionEntry, overdue_loans


def attention_blocks(db: Session, ctx: GroupContext) -> list[AttentionBlock]:
    """Builds the blocks of the start page that the member may see.

    :param db: Database session.
    :param ctx: Group context of the member looking at the page.
    :return: Overdue loans (with the right to lend), printed parts to get (with the right to
        write), score sets with gaps and the next setlists, also those without entries; the template
        draws only those that have some.
    """
    blocks: list[AttentionBlock] = []
    # The block names recipients, so it needs the right itself; ``group_loans`` would show a
    # board member without it nothing anyway
    if ctx.can(LEND):
        blocks.append(overdue_loans(db, ctx, "noten", _("Überfällige Ausleihen"), "clock-history"))
    if ctx.can(WRITE):
        blocks.append(missing_parts(db, ctx))
    blocks.append(score_set_gaps(db, ctx))
    blocks.append(next_setlists(db, ctx))
    return blocks


def missing_parts(db: Session, ctx: GroupContext) -> AttentionBlock:
    """Lists the printed parts musicians wait for.

    :param db: Database session.
    :param ctx: Group context of a member with ``noten.schreiben``.
    :return: Up to five open requests, the oldest first; the total counts all open ones.
    """
    found, total = open_requests(db, ctx.group, LIMIT)
    return AttentionBlock(
        key="noten-part-requests",
        title=_("Fehlende Noten"),
        icon="printer",
        entries=[
            AttentionEntry(
                label=each.piece_title,
                path="/part-requests",
                detail=" · ".join(text for text in (each.part_label, each.name) if text),
            )
            for each in found
        ],
        total=total,
        more_path="/part-requests",
    )


def score_set_gaps(db: Session, ctx: GroupContext) -> AttentionBlock:
    """Lists score sets without parts or with missing ones.

    :param db: Database session.
    :param ctx: Group context.
    :return: Up to five sets, sets without parts first, then by title; the total counts all.
    """
    where = (ScoreSet.group_id == ctx.group.id, ScoreSet.status.in_(GAPS))
    total = db.scalar(select(func.count()).where(*where)) or 0
    rows = db.execute(
        select(ScoreSet.id, ScoreSet.archive_number, ScoreSet.status, Piece.title)
        .join(Piece, Piece.id == ScoreSet.piece_id)
        .where(*where)
        .order_by(ScoreSet.status.desc(), func.lower(Piece.title))
        .limit(LIMIT)
    ).all()
    entries = [
        AttentionEntry(
            label=" ".join(part for part in (number, title) if part),
            path=f"/scores/{set_id}",
            detail=_("ohne Stimmen") if status == ScoreSetStatus.MISSING else _("unvollständig"),
        )
        for set_id, number, status, title in rows
    ]
    return AttentionBlock(
        key="noten-gaps",
        title=_("Notensätze mit Lücken"),
        icon="puzzle",
        entries=entries,
        total=total,
        more_path=f"/scores?status={GAPS_FILTER}",
    )


def next_setlists(db: Session, ctx: GroupContext) -> AttentionBlock:
    """Lists the next planned setlists with a date in the future.

    :param db: Database session.
    :param ctx: Group context.
    :return: Up to five setlists by date; repertoire folders and played setlists are no event.
    """
    where = (
        Setlist.group_id == ctx.group.id,
        Setlist.kind != SetlistKind.REPERTOIRE,
        Setlist.status == SetlistStatus.PLANNED,
        Setlist.event_date >= today(),
    )
    total = db.scalar(select(func.count()).where(*where)) or 0
    rows = db.execute(
        select(Setlist.id, Setlist.name, Setlist.location, Setlist.event_date)
        .where(*where)
        .order_by(Setlist.event_date, Setlist.name)
        .limit(LIMIT)
    ).all()
    entries = [
        AttentionEntry(label=name, path=f"/setlists/{setlist_id}", detail=location or "", on=day)
        for setlist_id, name, location, day in rows
    ]
    return AttentionBlock(
        key="noten-setlists",
        title=_("Nächste Setlists"),
        icon="list-ol",
        entries=entries,
        total=total,
        more_path="/setlists",
        soon=True,
    )
